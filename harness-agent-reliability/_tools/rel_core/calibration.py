"""Pure-stdlib ECE, Brier decomposition, selectivity curve & ASPEST 3-zone confidence routing."""

from __future__ import annotations

import json
import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def evaluate_confidence_band(
    confidence: float,
    *,
    lower_threshold: float = 0.50,
    upper_threshold: float = 0.80,
) -> dict[str, Any]:
    """Route confidence via ASPEST 3-zone band: ABSTAIN | ESCALATE_HUMAN | ACCEPT."""
    conf = float(confidence)
    low = float(lower_threshold)
    high = float(upper_threshold)
    if not (math.isfinite(conf) and 0.0 <= conf <= 1.0):
        raise TargetFailure("selection", f"confidence must be finite in [0, 1], got {confidence}", operation="evaluate_confidence_band")
    if not (0.0 <= low <= high <= 1.0):
        raise TargetFailure("selection", "Thresholds must satisfy 0 <= lower <= upper <= 1", operation="evaluate_confidence_band")
    if conf < low:
        action = "ABSTAIN"
    elif conf < high:
        action = "ESCALATE_HUMAN"
    else:
        action = "ACCEPT"
    return {
        "confidence": round(conf, 6),
        "lower_threshold": round(low, 6),
        "upper_threshold": round(high, 6),
        "action": action,
        "margin_to_accept": round(max(0.0, high - conf), 6),
    }


def compute_calibration_report(
    probabilities: list[list[float]],
    labels: list[int],
    *,
    num_bins: int = 10,
    thresholds: tuple[float, ...] = (0.5, 0.7, 0.8, 0.9),
    source_label: str = "<calibration>",
) -> dict[str, Any]:
    """Compute ECE, Brier score + 3-term decomposition & coverage-accuracy curve in pure stdlib."""
    if not probabilities or len(probabilities) != len(labels):
        raise TargetFailure("selection", "probabilities and labels must be non-empty and equal length", operation="compute_calibration_report")
    n = len(probabilities)
    k = len(probabilities[0])
    if k < 2:
        raise TargetFailure("selection", "probabilities must have >= 2 classes", operation="compute_calibration_report")

    pred_classes: list[int] = []
    top_confs: list[float] = []
    correct_flags: list[float] = []
    brier_sum = 0.0
    conf_mat = [[0.0 for _ in range(k)] for _ in range(k)]

    for row, yt in zip(probabilities, labels):
        if len(row) != k or not (0 <= yt < k):
            raise TargetFailure("malformed", f"Invalid probability row or label yt={yt}", operation="compute_calibration_report")
        s = sum(max(0.0, float(v)) for v in row) or 1.0
        norm = [max(0.0, float(v)) / s for v in row]
        pc = max(range(k), key=lambda idx: norm[idx])
        tc = norm[pc]
        pred_classes.append(pc)
        top_confs.append(tc)
        correct_flags.append(1.0 if pc == yt else 0.0)
        brier_sum += sum((norm[c] - (1.0 if c == yt else 0.0)) ** 2 for c in range(k))
        conf_mat[pc][yt] += 1.0

    # ECE
    ece = 0.0
    for b in range(num_bins):
        lo = b / num_bins
        hi = (b + 1) / num_bins
        in_bin = [i for i, c in enumerate(top_confs) if (c >= lo if b == 0 else c > lo) and c <= hi]
        if in_bin:
            acc = sum(correct_flags[i] for i in in_bin) / len(in_bin)
            avg_c = sum(top_confs[i] for i in in_bin) / len(in_bin)
            ece += (len(in_bin) / n) * abs(avg_c - acc)

    brier = brier_sum / n
    class_counts = [sum(conf_mat[pc]) for pc in range(k)]
    pbar = [sum(conf_mat[pc][yt] for pc in range(k)) / n for yt in range(k)]
    b_unc = max(0.0, 1.0 - sum(p ** 2 for p in pbar))
    dist_mean = [
        [(conf_mat[pc][yt] / class_counts[pc]) if class_counts[pc] > 0 else 0.0 for yt in range(k)]
        for pc in range(k)
    ]
    b_res = sum(
        (class_counts[pc] / n) * sum((pbar[yt] - dist_mean[pc][yt]) ** 2 for yt in range(k))
        for pc in range(k)
    )
    b_rel = sum(
        sum((dist_mean[pred_classes[i]][c] - (probabilities[i][c] / (sum(max(0.0, float(v)) for v in probabilities[i]) or 1.0))) ** 2 for c in range(k))
        for i in range(n)
    ) / n

    curve = []
    for t in thresholds:
        sel = [i for i, c in enumerate(top_confs) if c >= t]
        cov_cnt = len(sel)
        acc = (sum(correct_flags[i] for i in sel) / cov_cnt) if cov_cnt > 0 else 0.0
        curve.append({
            "threshold": t,
            "accuracy": round(acc, 6),
            "coverage_count": cov_cnt,
            "coverage_ratio": round(cov_cnt / n, 6),
        })

    mean_conf = sum(top_confs) / n
    band = evaluate_confidence_band(mean_conf)
    facets = {
        "calibration_metrics": make_facet(
            "calibration_metrics",
            {
                "sample_count": n,
                "num_classes": k,
                "accuracy": round(sum(correct_flags) / n, 6),
                "mean_confidence": round(mean_conf, 6),
                "ece": round(min(1.0, ece), 6),
                "brier_score": round(brier, 6),
                "brier_uncertainty": round(b_unc, 6),
                "brier_resolution": round(b_res, 6),
                "brier_reliability": round(b_rel, 6),
                "selectivity_curve": curve,
                "mean_confidence_band": band,
            },
            coverage=CoverageDeclaration.complete("calibration"),
            item_count=n,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="uq_calibration",
        facets=facets,
        signatures=[make_signature("uq_calibration", band["action"], {"ece": round(ece, 4), "brier": round(brier, 4)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps({"p": probabilities, "y": labels}, sort_keys=True)),
    )
