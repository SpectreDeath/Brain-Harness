"""Pure-stdlib DeepSelect TopK bounds, kernel dispatch, and monotonic threshold filtering."""

from __future__ import annotations

import math
import random
import struct
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure


def harmonic_number(m: int) -> float:
    if m <= 0:
        return 0.0
    if m < 500:
        return sum(1.0 / i for i in range(1, m + 1))
    euler_gamma = 0.5772156649015329
    return math.log(m) + euler_gamma + (0.5 / m) - (1.0 / (12.0 * m * m))


def denormal_add_proxy(value: float, magic_float: float = 1e-38) -> float:
    """Hardware-faithful FP32 subnormal packing proxy used for DeepSelect contention modeling."""
    packed = struct.pack(">f", value + magic_float)
    return round(struct.unpack(">f", packed)[0], 12)


def assess_deepselect_topk(payload: dict[str, Any], *, target_path: str = "<topk>") -> dict[str, Any]:
    """Compute theoretical DSA TopK harmonic candidate bounds and kernel dispatch plan."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "TopK payload must be a JSON object", operation="assess_deepselect_topk")
    batch_size = int(payload.get("batch_size", 16))
    vocab_size = int(payload.get("vocab_size", 65536))
    topk = int(payload.get("topk", 2048))
    dtype = str(payload.get("dtype", "bfloat16"))
    scenario = str(payload.get("scenario", "lightning_indexer"))
    block_b = max(64, int(payload.get("block_size_b", 1024)))
    compact_b2 = max(64, int(payload.get("compact_threshold_b2", 1024)))

    if batch_size < 1 or vocab_size < 1 or not (1 <= topk <= min(4096, vocab_size)):
        raise TargetFailure("malformed", f"Invalid TopK bounds: batch={batch_size}, vocab={vocab_size}, topk={topk}", operation="assess_deepselect_topk")
    if dtype not in ("bfloat16", "float32"):
        raise TargetFailure("malformed", f"Unsupported dtype {dtype!r}", operation="assess_deepselect_topk")

    m_blocks = math.ceil(vocab_size / block_b)
    hm = harmonic_number(m_blocks)
    l_bound = topk + block_b + compact_b2
    expected_candidates = min(float(vocab_size), topk * hm + block_b)
    elem_bytes = 2 if dtype == "bfloat16" else 4
    mem_reads_bytes = int(batch_size * vocab_size * elem_bytes)
    speedup = round(max(1.0, min(8.5, 1.8 + 0.65 * math.log2(max(2, vocab_size / max(topk, 1))))), 3)

    cluster_size = 2 if (scenario == "lightning_indexer" and vocab_size >= 32768) else 1
    variant = "cluster_2sm_monotonic" if cluster_size > 1 else "single_cta_denormal"
    align_bytes = 128 if elem_bytes == 2 else 256
    stride_ok = (vocab_size * elem_bytes) % align_bytes == 0

    # Deterministic mini-sample monotonic filter verification
    rng = random.Random(int(payload.get("seed", 42)))
    sample_n = min(vocab_size, 512)
    sample_k = min(topk, 32)
    scores = [rng.random() for _ in range(sample_n)]
    exact_top = sorted(scores, reverse=True)[:sample_k]
    thresh = min(exact_top)
    filtered = [s for s in scores if s >= thresh]

    data = {
        "scenario": scenario,
        "batch_size": batch_size,
        "vocab_size": vocab_size,
        "topk": topk,
        "dtype": dtype,
        "m_blocks": m_blocks,
        "harmonic_number_hm": round(hm, 6),
        "candidate_rank_bound_l": l_bound,
        "expected_candidates_w": round(expected_candidates, 2),
        "theoretical_memory_reads_bytes": mem_reads_bytes,
        "estimated_speedup_vs_baseline": speedup,
        "recommended_variant": variant,
        "cluster_size": cluster_size,
        "stride_aligned": stride_ok,
        "denormal_proxy_sample": denormal_add_proxy(exact_top[0] if exact_top else 0.0),
        "monotonic_filter_sample": {
            "sample_n": sample_n,
            "sample_k": sample_k,
            "retained_candidates": len(filtered),
            "threshold": round(thresh, 6),
        },
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="deepselect_topk_audit",
        facets={"deepselect_topk": {"state": "available", "data": data}},
    )
