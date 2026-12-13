"""Five-level structural harness evaluation, T0-T4 staging gate & paired t-test regression."""

from __future__ import annotations

import json
import math
from typing import Any, Sequence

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


def _median(values: Sequence[float]) -> float:
    ordered = sorted(float(v) for v in values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _coerce_aa_deltas(aa_deltas: Sequence[float] | None, aa_ratios: Sequence[float] | None) -> list[float]:
    raw: list[float] = []
    if aa_deltas:
        raw.extend(float(x) for x in aa_deltas)
    if aa_ratios:
        raw.extend(float(r) - 1.0 for r in aa_ratios)
    if not raw or not all(math.isfinite(x) for x in raw):
        raise TargetFailure("selection", "aa_deltas or aa_ratios must be non-empty and finite", operation="evaluate_aa_keep_gate")
    return raw


def evaluate_aa_keep_gate(
    *,
    aa_deltas: Sequence[float] = (),
    aa_ratios: Sequence[float] = (),
    discovery_gains: Sequence[float] = (),
    confirmation_gains: Sequence[float] = (),
    candidate_aa_deltas: Sequence[float] = (),
    candidate_aa_ratios: Sequence[float] = (),
    cold_compile_seconds: float | None = None,
    max_cold_compile_seconds: float | None = None,
    min_floor: float = 0.0,
    min_runs: int = 3,
    require_unanimous: bool = True,
    stability_limit: float | None = None,
    source_label: str = "<aa_keep_gate>",
) -> dict[str, Any]:
    """Gate candidate promotion against an empirical A/A noise floor, unanimous run agreement, and fresh confirmation."""
    if min_runs < 1:
        raise TargetFailure("selection", "min_runs must be >= 1", operation="evaluate_aa_keep_gate")
    if not discovery_gains or not all(math.isfinite(float(g)) for g in discovery_gains):
        raise TargetFailure("selection", "discovery_gains must be non-empty and finite", operation="evaluate_aa_keep_gate")

    deltas = _coerce_aa_deltas(aa_deltas, aa_ratios)
    noise_floor = max([max(0.0, float(min_floor)), *(abs(x) for x in deltas)])

    disc = [float(g) for g in discovery_gains]
    disc_med = _median(disc)
    disc_unanimous = all(g > 0.0 for g in disc)
    disc_enough = len(disc) >= min_runs
    disc_clears_floor = disc_med > noise_floor and (disc_unanimous if require_unanimous else True)

    conf = [float(g) for g in confirmation_gains]
    if conf and not all(math.isfinite(g) for g in conf):
        raise TargetFailure("selection", "confirmation_gains must be finite", operation="evaluate_aa_keep_gate")
    conf_med = _median(conf) if conf else None
    conf_present = len(conf) >= min_runs
    conf_unanimous = all(g > 0.0 for g in conf) if conf else False
    conf_clears_floor = bool(conf_present and conf_med is not None and conf_med > noise_floor and (conf_unanimous if require_unanimous else True))

    cand_aa = _coerce_aa_deltas(candidate_aa_deltas, candidate_aa_ratios) if (candidate_aa_deltas or candidate_aa_ratios) else []
    eff_stability_limit = float(stability_limit) if stability_limit is not None else max(noise_floor * 2.0, 0.005)
    cand_aa_max = max((abs(x) for x in cand_aa), default=0.0)
    stability_ok = (cand_aa_max <= eff_stability_limit) if cand_aa else True

    compile_ok = True
    if cold_compile_seconds is not None and max_cold_compile_seconds is not None:
        compile_ok = float(cold_compile_seconds) <= float(max_cold_compile_seconds)

    reasons: list[str] = []
    if not disc_enough:
        reasons.append(f"discovery_runs_below_min:{len(disc)}<{min_runs}")
    if disc_med <= noise_floor:
        reasons.append(f"discovery_median_below_aa_floor:{disc_med:.6f}<={noise_floor:.6f}")
    if require_unanimous and not disc_unanimous:
        reasons.append("discovery_runs_not_unanimously_positive")
    if not conf:
        reasons.append("confirmation_runs_missing")
    elif not conf_present:
        reasons.append(f"confirmation_runs_below_min:{len(conf)}<{min_runs}")
    elif not conf_clears_floor:
        reasons.append(f"confirmation_failed_aa_floor_or_unanimity:{conf_med:.6f}")
    if not stability_ok:
        reasons.append(f"candidate_aa_unstable:{cand_aa_max:.6f}>{eff_stability_limit:.6f}")
    if not compile_ok:
        reasons.append(f"cold_compile_budget_exceeded:{cold_compile_seconds}>{max_cold_compile_seconds}")

    if not (disc_enough and disc_clears_floor and stability_ok and compile_ok):
        verdict = "REJECT"
    elif not conf:
        verdict = "NEEDS_CONFIRMATION"
    elif not conf_clears_floor:
        verdict = "REJECT"
    else:
        verdict = "KEEP"

    data = {
        "verdict": verdict,
        "keep": verdict == "KEEP",
        "noise_floor": round(noise_floor, 6),
        "aa_sample_count": len(deltas),
        "discovery_count": len(disc),
        "discovery_median": round(disc_med, 6),
        "discovery_unanimous": disc_unanimous,
        "confirmation_count": len(conf),
        "confirmation_median": round(conf_med, 6) if conf_med is not None else None,
        "confirmation_unanimous": conf_unanimous if conf else None,
        "candidate_aa_max_abs": round(cand_aa_max, 6) if cand_aa else None,
        "stability_limit": round(eff_stability_limit, 6) if cand_aa else None,
        "stability_ok": stability_ok,
        "compile_ok": compile_ok,
        "reasons": reasons,
    }
    facets = {
        "aa_keep_gate": make_facet(
            "aa_keep_gate",
            data,
            coverage=CoverageDeclaration.complete("regression"),
            item_count=len(disc) + len(conf),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="aa_keep_gate",
        facets=facets,
        signatures=[make_signature("aa_keep_gate", verdict, {"noise_floor": round(noise_floor, 6), "discovery_median": round(disc_med, 6)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
