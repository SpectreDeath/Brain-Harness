"""Five-level structural harness evaluation, T0-T4 staging gate & paired t-test regression."""

from __future__ import annotations

import json
import math
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def _betacf(a: float, b: float, x: float) -> float:
    """Evaluate Lentz's continued fraction for incomplete beta I_x(a, b)."""
    max_iter = 200
    eps = 3.0e-12
    fpmin = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    """Exact pure-stdlib regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_bt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x)
    bt = math.exp(ln_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _student_t_two_sided_p(t_stat: float, df: int) -> float:
    """Exact two-sided Student's t p-value from regularized incomplete beta."""
    if df <= 0 or not math.isfinite(t_stat):
        return 1.0
    if t_stat == 0.0:
        return 1.0
    t2 = t_stat * t_stat
    x = df / (df + t2)
    return max(0.0, min(1.0, _regularized_incomplete_beta(x, 0.5 * df, 0.5)))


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
        if se > 0.0:
            t_stat = mean_diff / se
            p_approx = _student_t_two_sided_p(t_stat, n - 1)
        else:
            t_stat = 0.0 if mean_diff == 0.0 else math.copysign(999.0, mean_diff)
            p_approx = 1.0 if mean_diff == 0.0 else 0.0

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


def _as_numeric_score(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return float(value)


def evaluate_gate_comparability(
    baseline_tasks: dict[str, float | bool],
    candidate_tasks: dict[str, float | bool],
    *,
    baseline_meta: dict[str, Any] | None = None,
    candidate_meta: dict[str, Any] | None = None,
    golden_ids: Sequence[str] = (),
    on_task_regression: str = "warn",
    on_incomparable: str = "warn",
    score_tolerance: float = 1e-6,
    source_label: str = "<gate_comparability>",
) -> dict[str, Any]:
    """Compare baseline vs candidate per-task results for comparability, per-task regressions & golden gates."""
    valid_policies = {"warn", "fail", "ignore"}
    if on_task_regression not in valid_policies:
        raise TargetFailure("selection", f"Invalid on_task_regression policy: {on_task_regression!r}", operation="evaluate_gate_comparability")
    if on_incomparable not in valid_policies:
        raise TargetFailure("selection", f"Invalid on_incomparable policy: {on_incomparable!r}", operation="evaluate_gate_comparability")
    if not baseline_tasks or not candidate_tasks:
        raise TargetFailure("selection", "baseline_tasks and candidate_tasks must be non-empty", operation="evaluate_gate_comparability")

    warnings: list[str] = []
    if baseline_meta is None or candidate_meta is None:
        comparability = "unverified"
        warnings.append("Missing baseline_meta or candidate_meta; comparability is unverified.")
    else:
        b_cmp = {k: v for k, v in baseline_meta.items() if k not in {"run_id", "timestamp", "completed_at"}}
        c_cmp = {k: v for k, v in candidate_meta.items() if k not in {"run_id", "timestamp", "completed_at"}}
        if b_cmp != c_cmp:
            comparability = "incomparable"
            warnings.append("Execution metadata mismatch between baseline_meta and candidate_meta.")
        else:
            comparability = "comparable"

    common_keys = sorted(set(baseline_tasks) & set(candidate_tasks))
    new_tasks = sorted(set(candidate_tasks) - set(baseline_tasks))
    removed_tasks = sorted(set(baseline_tasks) - set(candidate_tasks))

    if comparability == "comparable" and not common_keys:
        comparability = "incomparable"
        warnings.append("Zero common task IDs between baseline and candidate.")

    task_regressions: list[dict[str, Any]] = []
    base_scores: list[float] = []
    cand_scores: list[float] = []
    for tid in common_keys:
        b_val = _as_numeric_score(baseline_tasks[tid])
        c_val = _as_numeric_score(candidate_tasks[tid])
        base_scores.append(b_val)
        cand_scores.append(c_val)
        if c_val < b_val - score_tolerance:
            task_regressions.append(
                {
                    "task_id": tid,
                    "baseline": round(b_val, 6),
                    "candidate": round(c_val, 6),
                    "delta": round(c_val - b_val, 6),
                }
            )

    agg_base = round(sum(base_scores) / len(base_scores), 6) if base_scores else 0.0
    agg_cand = round(sum(cand_scores) / len(cand_scores), 6) if cand_scores else 0.0
    agg_delta = round(agg_cand - agg_base, 6)

    golden_set = {str(g) for g in golden_ids if str(g).strip()}
    regressed_set = {t["task_id"] for t in task_regressions}
    golden_failures = sorted(golden_set & (regressed_set | set(removed_tasks)))

    if golden_failures:
        outcome = "golden_failure"
    elif comparability == "incomparable":
        outcome = "incomparable"
    elif common_keys and agg_delta < -score_tolerance:
        outcome = "regression"
    elif task_regressions:
        outcome = "task_regression"
    else:
        outcome = "pass"

    if task_regressions and on_task_regression != "ignore":
        warnings.append(f"Detected {len(task_regressions)} per-task regression(s).")

    gate_passed = True
    if outcome in {"golden_failure", "regression"}:
        gate_passed = False
    elif comparability in {"incomparable", "unverified"} and on_incomparable == "fail":
        gate_passed = False
    elif task_regressions and on_task_regression == "fail":
        gate_passed = False

    data = {
        "comparability": comparability,
        "outcome": outcome,
        "gate_passed": gate_passed,
        "aggregate_baseline": agg_base,
        "aggregate_candidate": agg_cand,
        "aggregate_delta": agg_delta,
        "task_regressions": task_regressions,
        "new_tasks": new_tasks,
        "removed_tasks": removed_tasks,
        "golden_failures": golden_failures,
        "warnings": warnings,
    }
    facets = {
        "gate_comparability": make_facet(
            "gate_comparability",
            data,
            coverage=CoverageDeclaration.complete("regression"),
            item_count=len(common_keys),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="gate_comparability",
        facets=facets,
        signatures=[
            make_signature(
                "gate_comparability",
                outcome,
                {"comparability": comparability, "delta": agg_delta, "task_regressions": len(task_regressions)},
            )
        ],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
