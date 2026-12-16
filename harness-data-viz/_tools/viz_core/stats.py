"""Descriptive statistics, correlation, regression, binning & chi-square tests (pure stdlib ``math``)."""

from __future__ import annotations

from collections import Counter
import math
from typing import Any, Sequence


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def stdev(values: Sequence[float]) -> float:
    """Sample standard deviation (``n - 1`` denominator); ``0.0`` for fewer than two values."""
    n = len(values)
    if n < 2:
        return 0.0
    m = mean(values)
    return math.sqrt(math.fsum((v - m) ** 2 for v in values) / (n - 1))


def quantile(sorted_values: Sequence[float], q: float) -> float:
    """Linear-interpolated quantile (type-7) over an already sorted sequence."""
    if not sorted_values:
        raise ValueError("quantile requires at least one value")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = (len(sorted_values) - 1) * min(1.0, max(0.0, q))
    lo = math.floor(pos)
    hi = math.ceil(pos)
    frac = pos - lo
    return float(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac)


def describe_numeric(values: Sequence[float], *, max_outlier_samples: int = 5) -> dict[str, Any]:
    """Five-number summary, moments and IQR / z-score outlier fences for a numeric sample."""
    n = len(values)
    if n == 0:
        return {"count": 0}
    ordered = sorted(values)
    m = mean(values)
    sd = stdev(values)
    q1, med, q3 = quantile(ordered, 0.25), quantile(ordered, 0.5), quantile(ordered, 0.75)
    iqr = q3 - q1
    lo_fence, hi_fence = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    iqr_outliers = [v for v in values if v < lo_fence or v > hi_fence]
    z_outliers = [v for v in values if sd > 0 and abs(v - m) / sd > 3.0]
    skew = kurt = 0.0
    if n > 2 and sd > 0:
        pop_sd = math.sqrt(math.fsum((v - m) ** 2 for v in values) / n)
        skew = math.fsum(((v - m) / pop_sd) ** 3 for v in values) / n
        kurt = math.fsum(((v - m) / pop_sd) ** 4 for v in values) / n - 3.0
    return {
        "count": n,
        "mean": _round(m),
        "stdev": _round(sd),
        "min": _round(ordered[0]),
        "q1": _round(q1),
        "median": _round(med),
        "q3": _round(q3),
        "max": _round(ordered[-1]),
        "iqr": _round(iqr),
        "skewness": _round(skew),
        "excess_kurtosis": _round(kurt),
        "iqr_fence": [_round(lo_fence), _round(hi_fence)],
        "iqr_outlier_count": len(iqr_outliers),
        "z3_outlier_count": len(z_outliers),
        "outlier_samples": [_round(v) for v in sorted(iqr_outliers, key=lambda v: -abs(v - med))[:max_outlier_samples]],
    }


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Pearson product-moment correlation; ``None`` when undefined (n < 2 or zero variance)."""
    n = len(xs)
    if n != len(ys) or n < 2:
        return None
    mx, my = mean(xs), mean(ys)
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))


def average_ranks(values: Sequence[float]) -> list[float]:
    """1-based ranks with ties resolved to their average rank."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    return pearson(average_ranks(xs), average_ranks(ys))


def fisher_ci(r: float, n: int, z_crit: float = 1.96) -> list[float] | None:
    """95% confidence interval for a Pearson ``r`` via the Fisher z-transform (needs ``n > 3``)."""
    if n <= 3 or abs(r) >= 1.0:
        return None
    z = math.atanh(r)
    se = 1.0 / math.sqrt(n - 3)
    return [_round(math.tanh(z - z_crit * se), 4), _round(math.tanh(z + z_crit * se), 4)]


def linear_fit(xs: Sequence[float], ys: Sequence[float]) -> dict[str, float] | None:
    """Ordinary least squares ``y = slope * x + intercept`` with coefficient of determination."""
    n = len(xs)
    if n != len(ys) or n < 2:
        return None
    mx, my = mean(xs), mean(ys)
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = math.fsum((y - my) ** 2 for y in ys)
    ss_res = math.fsum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    return {"slope": _round(slope), "intercept": _round(intercept), "r2": _round(r2), "n": float(n)}


def histogram(values: Sequence[float], *, max_bins: int = 30) -> dict[str, Any]:
    """Equal-width histogram using the Freedman-Diaconis rule (Sturges fallback), clamped to ``max_bins``."""
    n = len(values)
    if n == 0:
        return {"edges": [], "counts": [], "bin_count": 0}
    ordered = sorted(values)
    lo, hi = ordered[0], ordered[-1]
    if hi == lo:
        return {"edges": [_round(lo), _round(lo)], "counts": [n], "bin_count": 1}
    iqr = quantile(ordered, 0.75) - quantile(ordered, 0.25)
    if iqr > 0:
        width = 2.0 * iqr / (n ** (1.0 / 3.0))
        bins = int(math.ceil((hi - lo) / width))
    else:
        bins = int(math.ceil(math.log2(n) + 1))
    bins = max(1, min(max_bins, bins))
    step = (hi - lo) / bins
    counts = [0] * bins
    for v in values:
        idx = min(bins - 1, int((v - lo) / step))
        counts[idx] += 1
    edges = [_round(lo + step * i) for i in range(bins)] + [_round(hi)]
    return {"edges": edges, "counts": counts, "bin_count": bins}


def value_counts(values: Sequence[Any], *, top_k: int = 10) -> dict[str, Any]:
    counts = Counter(str(v).strip() for v in values)
    total = sum(counts.values())
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    entropy = -math.fsum((c / total) * math.log2(c / total) for c in counts.values()) if total else 0.0
    return {
        "distinct": len(counts),
        "total": total,
        "top": [[k, c] for k, c in ranked[:top_k]],
        "entropy_bits": _round(entropy, 4),
    }


def _gammainc_lower_series(a: float, x: float) -> float:
    term = 1.0 / a
    total = term
    for k in range(1, 500):
        term *= x / (a + k)
        total += term
        if abs(term) < abs(total) * 1e-15:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gammainc_upper_cf(a: float, x: float) -> float:
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_sf(x: float, dof: int) -> float:
    """Survival function ``P(X >= x)`` of a chi-square distribution via the regularized incomplete gamma."""
    if dof <= 0:
        raise ValueError("dof must be positive")
    if x <= 0:
        return 1.0
    a, half = dof / 2.0, x / 2.0
    if half < a + 1.0:
        return max(0.0, min(1.0, 1.0 - _gammainc_lower_series(a, half)))
    return max(0.0, min(1.0, _gammainc_upper_cf(a, half)))


def chi_square_independence(pairs: Sequence[tuple[str, str]]) -> dict[str, Any] | None:
    """Pearson chi-square test of independence (with Cramer's V) over observed categorical pairs."""
    if len(pairs) < 2:
        return None
    rows = sorted({a for a, _ in pairs})
    cols = sorted({b for _, b in pairs})
    if len(rows) < 2 or len(cols) < 2:
        return None
    observed = Counter(pairs)
    n = len(pairs)
    row_tot = Counter(a for a, _ in pairs)
    col_tot = Counter(b for _, b in pairs)
    chi2 = 0.0
    low_expected = 0
    for r in rows:
        for c in cols:
            exp = row_tot[r] * col_tot[c] / n
            if exp < 5.0:
                low_expected += 1
            chi2 += (observed.get((r, c), 0) - exp) ** 2 / exp
    dof = (len(rows) - 1) * (len(cols) - 1)
    cramers_v = math.sqrt(chi2 / (n * min(len(rows) - 1, len(cols) - 1)))
    return {
        "chi2": _round(chi2, 4),
        "dof": dof,
        "p_value": _round(chi2_sf(chi2, dof), 6),
        "cramers_v": _round(min(1.0, cramers_v), 4),
        "n": n,
        "low_expected_cells": low_expected,
        "table_shape": [len(rows), len(cols)],
    }
