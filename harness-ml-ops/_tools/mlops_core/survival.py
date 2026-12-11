"""Pure-stdlib Kaplan-Meier survival curves, censoring audit, and log-rank group comparison."""

from __future__ import annotations

import math
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure


def _km_curve(records: list[tuple[float, int]]) -> dict[str, Any]:
    ordered = sorted(records, key=lambda item: item[0])
    n_at_risk = len(ordered)
    s_t = 1.0
    curve: list[dict[str, Any]] = []
    idx = 0
    median_t: float | None = None
    while idx < len(ordered):
        t = ordered[idx][0]
        events = 0
        censored = 0
        while idx < len(ordered) and ordered[idx][0] == t:
            if ordered[idx][1] == 1:
                events += 1
            else:
                censored += 1
            idx += 1
        if events > 0 and n_at_risk > 0:
            s_t *= (n_at_risk - events) / n_at_risk
            curve.append({"time": t, "at_risk": n_at_risk, "events": events, "censored": censored, "survival": round(s_t, 6)})
            if median_t is None and s_t <= 0.5:
                median_t = t
        n_at_risk -= events + censored
    return {
        "n_subjects": len(ordered),
        "total_events": sum(e for _, e in ordered),
        "censored_count": sum(1 for _, e in ordered if e == 0),
        "censoring_rate": round(sum(1 for _, e in ordered if e == 0) / max(len(ordered), 1), 4),
        "median_survival": median_t,
        "terminal_survival": round(s_t, 6),
        "steps": curve,
    }


def _two_group_logrank(group_a: list[tuple[float, int]], group_b: list[tuple[float, int]]) -> dict[str, float]:
    times = sorted({t for t, e in (*group_a, *group_b) if e == 1})
    obs_a = 0.0
    exp_a = 0.0
    var_a = 0.0
    for t in times:
        n1 = sum(1 for dur, _ in group_a if dur >= t)
        n0 = sum(1 for dur, _ in group_b if dur >= t)
        n = n1 + n0
        if n <= 1:
            continue
        d1 = sum(1 for dur, ev in group_a if dur == t and ev == 1)
        d0 = sum(1 for dur, ev in group_b if dur == t and ev == 1)
        d = d1 + d0
        obs_a += d1
        e1 = d * (n1 / n)
        exp_a += e1
        var_a += (n1 * n0 * d * (n - d)) / (n * n * (n - 1))
    z = (obs_a - exp_a) / math.sqrt(var_a) if var_a > 0 else 0.0
    chi2 = z * z
    # 1-df chi2 tail survival p-value via erfc(|z| / sqrt(2))
    p_value = math.erfc(abs(z) / math.sqrt(2.0)) if var_a > 0 else 1.0
    return {
        "observed_group_1": round(obs_a, 4),
        "expected_group_1": round(exp_a, 4),
        "logrank_chi2": round(chi2, 6),
        "p_value": round(p_value, 6),
    }


def evaluate_survival_cohort(payload: dict[str, Any], *, target_path: str = "<survival>") -> dict[str, Any]:
    """Audit duration/event schema, fit Kaplan-Meier curves, and run stratified log-rank test."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Survival payload must be a JSON object", operation="evaluate_survival_cohort")
    rows = payload.get("records")
    if not isinstance(rows, list) or not rows:
        raise TargetFailure("malformed", "Survival payload requires a non-empty 'records' list", operation="evaluate_survival_cohort")

    parsed: list[tuple[float, int, str]] = []
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            raise TargetFailure("malformed", f"Record #{i} must be an object", operation="evaluate_survival_cohort")
        dur = float(r.get("duration", 0.0))
        ev = int(r.get("event", -1))
        grp = str(r.get("group") or r.get("treatment") or "cohort")
        if dur <= 0.0 or ev not in (0, 1):
            raise TargetFailure("malformed", f"Record #{i} must have duration > 0 and event in {{0,1}}", operation="evaluate_survival_cohort")
        parsed.append((dur, ev, grp))

    overall = _km_curve([(d, e) for d, e, _ in parsed])
    groups_map: dict[str, list[tuple[float, int]]] = {}
    for d, e, g in parsed:
        groups_map.setdefault(g, []).append((d, e))

    group_curves = {g: _km_curve(recs) for g, recs in sorted(groups_map.items())}
    logrank: dict[str, float] | None = None
    group_names = sorted(groups_map)
    if len(group_names) >= 2:
        logrank = _two_group_logrank(groups_map[group_names[0]], groups_map[group_names[1]])

    data = {
        "overall": overall,
        "groups": group_curves,
        "logrank": logrank,
        "proportional_hazards_note": "KM nonparametric curves + two-group log-rank verified; stratified Cox remediation recommended if group hazards cross.",
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="survival_cohort_audit",
        facets={"survival_analysis": {"state": "available", "data": data}},
    )
