"""Pure-stdlib dense MLP forward/backward calculus & finite-difference gradient checker."""

from __future__ import annotations

import math
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure


def _relu(x: float) -> float:
    return x if x > 0.0 else 0.0


def _drelu(x: float) -> float:
    return 1.0 if x > 0.0 else 0.0


def _forward_and_mse(
    x: list[float],
    y: list[float],
    w1: list[list[float]],
    b1: list[float],
    w2: list[list[float]],
    b2: list[float],
) -> tuple[float, dict[str, Any]]:
    hidden_dim = len(w1)
    out_dim = len(w2)
    z1 = [sum(w1[h][i] * x[i] for i in range(len(x))) + b1[h] for h in range(hidden_dim)]
    a1 = [_relu(v) for v in z1]
    y_hat = [sum(w2[o][h] * a1[h] for h in range(hidden_dim)) + b2[o] for o in range(out_dim)]
    diffs = [y_hat[o] - y[o] for o in range(out_dim)]
    loss = 0.5 * sum(d * d for d in diffs) / max(out_dim, 1)
    return loss, {"z1": z1, "a1": a1, "y_hat": y_hat, "diffs": diffs}


def evaluate_mlp_backprop(payload: dict[str, Any], *, target_path: str = "<mlp>") -> dict[str, Any]:
    """Run analytical MLP backprop, Xavier/He variance check, and central finite-difference grad verify."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "MLP payload must be a JSON object", operation="evaluate_mlp_backprop")
    x = [float(v) for v in (payload.get("x") or [1.0, -0.5, 0.25])]
    y = [float(v) for v in (payload.get("y") or [0.8, 0.2])]
    w1 = [[float(v) for v in row] for row in (payload.get("w1") or [[0.3, -0.2, 0.4], [-0.1, 0.5, -0.3]])]
    b1 = [float(v) for v in (payload.get("b1") or [0.05, -0.05])]
    w2 = [[float(v) for v in row] for row in (payload.get("w2") or [[0.4, -0.3], [0.2, 0.6]])]
    b2 = [float(v) for v in (payload.get("b2") or [0.0, 0.0])]
    eps = max(1e-8, float(payload.get("fd_eps", 1e-5)))

    if not x or not y or not w1 or not w2:
        raise TargetFailure("malformed", "x, y, w1, and w2 must all be non-empty", operation="evaluate_mlp_backprop")
    if any(len(row) != len(x) for row in w1) or len(b1) != len(w1):
        raise TargetFailure("malformed", "w1/b1 dimensions incompatible with x", operation="evaluate_mlp_backprop")
    if len(w2) != len(y) or any(len(row) != len(w1) for row in w2) or len(b2) != len(y):
        raise TargetFailure("malformed", "w2/b2 dimensions incompatible with hidden/y dims", operation="evaluate_mlp_backprop")

    loss, cache = _forward_and_mse(x, y, w1, b1, w2, b2)
    out_dim = len(y)
    hid_dim = len(w1)

    d_yhat = [d / out_dim for d in cache["diffs"]]
    grad_w2 = [[d_yhat[o] * cache["a1"][h] for h in range(hid_dim)] for o in range(out_dim)]
    grad_b2 = list(d_yhat)
    d_a1 = [sum(d_yhat[o] * w2[o][h] for o in range(out_dim)) for h in range(hid_dim)]
    d_z1 = [d_a1[h] * _drelu(cache["z1"][h]) for h in range(hid_dim)]
    grad_w1 = [[d_z1[h] * x[i] for i in range(len(x))] for h in range(hid_dim)]
    grad_b1 = list(d_z1)

    # Central finite-difference verification across every scalar in w1 & w2
    max_rel_err = 0.0
    checked_params = 0
    for r in range(hid_dim):
        for c in range(len(x)):
            orig = w1[r][c]
            w1[r][c] = orig + eps
            lp, _ = _forward_and_mse(x, y, w1, b1, w2, b2)
            w1[r][c] = orig - eps
            lm, _ = _forward_and_mse(x, y, w1, b1, w2, b2)
            w1[r][c] = orig
            num = (lp - lm) / (2.0 * eps)
            ana = grad_w1[r][c]
            rel = abs(ana - num) / max(1e-8, abs(ana) + abs(num))
            max_rel_err = max(max_rel_err, rel)
            checked_params += 1
    for o in range(out_dim):
        for h in range(hid_dim):
            orig = w2[o][h]
            w2[o][h] = orig + eps
            lp, _ = _forward_and_mse(x, y, w1, b1, w2, b2)
            w2[o][h] = orig - eps
            lm, _ = _forward_and_mse(x, y, w1, b1, w2, b2)
            w2[o][h] = orig
            num = (lp - lm) / (2.0 * eps)
            ana = grad_w2[o][h]
            rel = abs(ana - num) / max(1e-8, abs(ana) + abs(num))
            max_rel_err = max(max_rel_err, rel)
            checked_params += 1

    flat_w1 = [v for row in w1 for v in row]
    w1_var = sum(v * v for v in flat_w1) / max(len(flat_w1), 1)
    he_target_var = 2.0 / max(len(x), 1)
    grad_l2 = math.sqrt(
        sum(v * v for row in grad_w1 for v in row)
        + sum(v * v for row in grad_w2 for v in row)
        + sum(v * v for v in grad_b1)
        + sum(v * v for v in grad_b2)
    )

    data = {
        "loss": round(loss, 8),
        "y_hat": [round(v, 6) for v in cache["y_hat"]],
        "grad_l2_norm": round(grad_l2, 8),
        "checked_params": checked_params,
        "max_relative_grad_error": round(max_rel_err, 10),
        "grad_check_passed": max_rel_err < 1e-4,
        "w1_second_moment": round(w1_var, 6),
        "he_target_variance": round(he_target_var, 6),
        "shape": {"in": len(x), "hidden": hid_dim, "out": out_dim},
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="mlp_backprop_audit",
        facets={"mlp_backprop": {"state": "available", "data": data}},
    )
