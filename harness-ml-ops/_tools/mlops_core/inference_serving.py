"""Pure-stdlib inference serving evaluators: speculative cost governor and KV-pool/MoE offload sizing.

Grounded in:
- Windowed ratio-of-sums speculative governor with hysteresis, outlier rejection, and batch quorum
- Per-step prefix verify length optimization: maximizing E[accepted | k] / cost(k)
- Worst-case per-rank pinned host KV pool sizing & MoE expert-union offload checks
"""

from __future__ import annotations

from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure


def _validate_nonneg_list(values: Any, name: str) -> list[float]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise TargetFailure("malformed", f"{name} must be a list", operation="evaluate_speculative_governor")
    out = [float(v) for v in values]
    if any(v < 0.0 for v in out):
        raise TargetFailure("malformed", f"{name} values must be >= 0", operation="evaluate_speculative_governor")
    return out


def _choose_optimal_verify_length(
    prefix_probs: list[float],
    verify_costs_ms: list[float],
) -> dict[str, Any] | None:
    if not prefix_probs or not verify_costs_ms or len(verify_costs_ms) <= len(prefix_probs):
        return None
    # verify_costs_ms[k] is step ms for k draft tokens (k=0 is plain decode +1 token)
    best_k = 0
    best_tok_per_ms = (1.0 / verify_costs_ms[0]) if verify_costs_ms[0] > 0.0 else 0.0
    cum_accept = 1.0  # base target token
    prod_p = 1.0
    curve: list[dict[str, Any]] = [{"k": 0, "expected_tokens": 1.0, "cost_ms": round(verify_costs_ms[0], 4), "tok_per_ms": round(best_tok_per_ms, 6)}]

    for idx, p in enumerate(prefix_probs, start=1):
        prob = max(0.0, min(1.0, float(p)))
        prod_p *= prob
        cum_accept += prod_p
        cost = float(verify_costs_ms[idx])
        rate = (cum_accept / cost) if cost > 0.0 else 0.0
        curve.append({"k": idx, "expected_tokens": round(cum_accept, 4), "cost_ms": round(cost, 4), "tok_per_ms": round(rate, 6)})
        if rate > best_tok_per_ms:
            best_tok_per_ms = rate
            best_k = idx

    return {"optimal_k": best_k, "best_tok_per_ms": round(best_tok_per_ms, 6), "candidates": curve}


def evaluate_speculative_governor(payload: dict[str, Any], *, target_path: str = "<speculative_governor>") -> dict[str, Any]:
    """Evaluate adaptive speculative decoding using decayed ratio-of-sums cost, hysteresis, and batch quorum."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Speculative governor payload must be a JSON object", operation="evaluate_speculative_governor")

    steps = payload.get("steps") or []
    if not isinstance(steps, list) or not steps:
        raise TargetFailure("malformed", "steps must be a non-empty list", operation="evaluate_speculative_governor")

    decay = float(payload.get("decay", 15.0 / 16.0))
    plain_alpha = float(payload.get("plain_alpha", 0.1))
    pause_ratio = float(payload.get("pause_ratio", 1.05))
    resume_ratio = float(payload.get("resume_ratio", 0.97))
    min_accept = float(payload.get("min_accept", 0.3))
    min_timed_steps = max(1, int(payload.get("min_timed_steps", 6)))
    warmup_steps = max(0, int(payload.get("warmup_steps", 2)))
    outlier_mult = float(payload.get("outlier_mult", 4.0))
    currently_on = bool(payload.get("currently_on", True))

    spec_seen = 0
    plain_seen = 0
    spec_kept = 0
    outliers_dropped = 0
    sum_spec_ms = 0.0
    sum_spec_tokens = 0.0
    sum_accepted = 0.0
    sum_drafted = 0.0
    plain_ewma: float | None = None
    naive_ratio_sum = 0.0

    for raw in steps:
        if not isinstance(raw, dict):
            raise TargetFailure("malformed", "Each step must be a JSON object", operation="evaluate_speculative_governor")
        kind = str(raw.get("kind") or "spec").lower()
        ms = float(raw.get("ms", 0.0))
        tokens = max(1.0, float(raw.get("tokens", 1.0)))
        if ms <= 0.0:
            raise TargetFailure("malformed", "Step ms must be > 0", operation="evaluate_speculative_governor")

        if kind == "plain":
            plain_seen += 1
            if plain_seen <= warmup_steps:
                continue
            step_rate = ms / tokens
            if plain_ewma is not None and step_rate > outlier_mult * plain_ewma:
                outliers_dropped += 1
                continue
            plain_ewma = step_rate if plain_ewma is None else (plain_alpha * step_rate + (1.0 - plain_alpha) * plain_ewma)
        else:
            spec_seen += 1
            if spec_seen <= warmup_steps:
                continue
            expected = (sum_spec_ms / sum_spec_tokens) if sum_spec_tokens > 0.0 else None
            if expected is not None and (ms / tokens) > outlier_mult * expected:
                outliers_dropped += 1
                continue
            spec_kept += 1
            naive_ratio_sum += ms / tokens
            sum_spec_ms = decay * sum_spec_ms + ms
            sum_spec_tokens = decay * sum_spec_tokens + tokens
            drafted = max(0.0, float(raw.get("drafted", max(0.0, tokens - 1.0))))
            accepted = max(0.0, min(drafted, float(raw.get("accepted", max(0.0, tokens - 1.0)))))
            sum_accepted = decay * sum_accepted + accepted
            sum_drafted = decay * sum_drafted + drafted

    spec_ms_per_tok = (sum_spec_ms / sum_spec_tokens) if sum_spec_tokens > 0.0 else None
    naive_mean_ms_per_tok = (naive_ratio_sum / spec_kept) if spec_kept > 0 else None
    acceptance_rate = (sum_accepted / sum_drafted) if sum_drafted > 0.0 else None

    # Optional batch quorum gate: 2 * guessed >= drafting
    quorum_info: dict[str, Any] | None = None
    quorum_ok = True
    seq_emas = payload.get("sequence_accept_emas")
    if seq_emas is not None:
        emas = _validate_nonneg_list(seq_emas, "sequence_accept_emas")
        threshold = float(payload.get("sequence_ema_floor", 0.5))
        guessed = sum(1 for x in emas if x >= threshold)
        drafting = len(emas)
        quorum_ok = (2 * guessed) >= drafting if drafting > 0 else False
        quorum_info = {"drafting": drafting, "guessed": guessed, "ema_floor": threshold, "quorum_met": quorum_ok}

    decision_reasons: list[str] = []
    next_on = currently_on
    if not quorum_ok:
        next_on = False
        decision_reasons.append("batch_quorum_not_met")
    elif acceptance_rate is not None and acceptance_rate < min_accept:
        next_on = False
        decision_reasons.append(f"acceptance_below_floor:{acceptance_rate:.4f}<{min_accept:.4f}")
    elif spec_ms_per_tok is not None and plain_ewma is not None and spec_kept >= min_timed_steps:
        ratio = spec_ms_per_tok / plain_ewma
        if currently_on and ratio > pause_ratio:
            next_on = False
            decision_reasons.append(f"spec_slower_than_pause_ratio:{ratio:.4f}>{pause_ratio:.4f}")
        elif not currently_on and ratio < resume_ratio:
            next_on = True
            decision_reasons.append(f"spec_faster_than_resume_ratio:{ratio:.4f}<{resume_ratio:.4f}")
        else:
            decision_reasons.append("within_hysteresis_band")
    else:
        decision_reasons.append("insufficient_timed_steps_hold_state")

    prefix_probs = _validate_nonneg_list(payload.get("prefix_accept_probs"), "prefix_accept_probs")
    verify_costs = _validate_nonneg_list(payload.get("verify_costs_ms"), "verify_costs_ms")
    length_plan = _choose_optimal_verify_length(prefix_probs, verify_costs)

    data = {
        "speculation_enabled": next_on,
        "action": "SPECULATE" if next_on else "PLAIN_DECODE",
        "spec_steps_kept": spec_kept,
        "plain_steps_seen": plain_seen,
        "outliers_dropped": outliers_dropped,
        "spec_ms_per_tok": round(spec_ms_per_tok, 6) if spec_ms_per_tok is not None else None,
        "naive_mean_ms_per_tok": round(naive_mean_ms_per_tok, 6) if naive_mean_ms_per_tok is not None else None,
        "plain_ms_per_tok": round(plain_ewma, 6) if plain_ewma is not None else None,
        "acceptance_rate": round(acceptance_rate, 6) if acceptance_rate is not None else None,
        "quorum": quorum_info,
        "optimal_verify_length": length_plan,
        "reasons": decision_reasons,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="speculative_governor",
        facets={"speculative_governor": {"state": "available", "data": data}},
    )


def assess_kv_pool_and_moe_offload(payload: dict[str, Any], *, target_path: str = "<kv_offload>") -> dict[str, Any]:
    """Evaluate worst-case per-rank pinned host KV pools and MoE expert-union offload breakevens."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "KV offload payload must be a JSON object", operation="assess_kv_pool_and_moe_offload")

    tp_ranks = max(1, int(payload.get("tp_ranks", 8)))
    full_gb = max(0.0, float(payload.get("full_gb_per_rank", 48.48)))
    swa_gb = max(0.0, float(payload.get("swa_gb_per_rank", 111.52)))
    draft_gb = max(0.0, float(payload.get("draft_gb_per_rank", 30.30)))
    reserve_gb = max(0.0, float(payload.get("reserve_gb", 10.0)))
    host_available_gb = max(1.0, float(payload.get("host_available_gb", 1850.0)))

    per_rank_total = full_gb + swa_gb + draft_gb
    total_pinned_gb = tp_ranks * per_rank_total + reserve_gb
    # Worst-case staggered pin check where other ranks pin before the last rank's draft pool
    worst_case_order_gb = ((tp_ranks - 1) * per_rank_total) + full_gb + swa_gb + (tp_ranks * draft_gb) + reserve_gb
    required_gb = max(total_pinned_gb, worst_case_order_gb)
    headroom_gb = host_available_gb - required_gb
    fits_host = headroom_gb >= 0.0

    # MoE expert-union verify overhead assessment
    expert_loc = str(payload.get("expert_location", "gpu")).lower()
    if expert_loc not in ("gpu", "cpu", "ssd"):
        raise TargetFailure("malformed", f"Unsupported expert_location {expert_loc!r}", operation="assess_kv_pool_and_moe_offload")
    experts_plain = max(1, int(payload.get("distinct_experts_plain", 8)))
    experts_verify = max(experts_plain, int(payload.get("distinct_experts_verify", experts_plain)))
    expert_amp = experts_verify / experts_plain
    measured_gain = payload.get("measured_draft_speedup_ratio")
    min_gain = float(payload.get("min_calibration_gain", 0.05))
    offload_draft_safe = (expert_loc == "gpu") if measured_gain is None else ((float(measured_gain) - 1.0) > min_gain)

    data = {
        "tp_ranks": tp_ranks,
        "per_rank_gb": round(per_rank_total, 4),
        "total_pinned_gb": round(total_pinned_gb, 4),
        "worst_case_order_gb": round(worst_case_order_gb, 4),
        "required_host_gb": round(required_gb, 4),
        "host_available_gb": round(host_available_gb, 4),
        "headroom_gb": round(headroom_gb, 4),
        "fits_host": fits_host,
        "expert_location": expert_loc,
        "expert_amplification": round(expert_amp, 4),
        "min_calibration_gain": min_gain,
        "drafting_recommended": fits_host and offload_draft_safe,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="kv_offload_sizing",
        facets={"kv_offload_sizing": {"state": "available", "data": data}},
    )
