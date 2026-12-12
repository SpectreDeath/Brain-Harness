"""Pure-stdlib dataset shard/leakage planner and compute/VRAM model tier assessor."""

from __future__ import annotations

import hashlib
import math
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure

BYTES_PER_PARAM = {"fp32": 4.0, "bf16": 2.0, "fp16": 2.0, "int8": 1.0, "int4": 0.5}


def plan_dataset_splits(payload: dict[str, Any], *, target_path: str = "<dataset>") -> dict[str, Any]:
    """Compute Arrow/Parquet shard plan, deterministic hash splits, and duplicate leakage audit."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Dataset spec must be a JSON object", operation="plan_dataset_splits")
    records = payload.get("records")
    has_records = isinstance(records, list) and any(isinstance(r, dict) for r in records)
    dataset_name = str(payload.get("name") or payload.get("source") or "unnamed-dataset")
    total_rows = max(1, int(payload.get("total_rows", len(records) if has_records else 100000)))
    avg_row_bytes = max(32, int(payload.get("avg_row_bytes", 1024)))
    shard_target_mb = max(8, int(payload.get("target_shard_mb", 128)))
    train_ratio = float(payload.get("train_ratio", 0.8))
    val_ratio = float(payload.get("val_ratio", 0.1))
    test_ratio = float(payload.get("test_ratio", 0.1))
    if abs((train_ratio + val_ratio + test_ratio) - 1.0) > 1e-4:
        raise TargetFailure("malformed", "train_ratio + val_ratio + test_ratio must sum to 1.0", operation="plan_dataset_splits")

    total_bytes = total_rows * avg_row_bytes
    shard_bytes = shard_target_mb * 1024 * 1024
    shard_count = max(1, math.ceil(total_bytes / shard_bytes))

    if payload.get("sample_ids") is not None:
        sample_ids = [str(x) for x in payload["sample_ids"]]
    elif has_records:
        sample_ids = []
        for idx, row in enumerate(records):
            if not isinstance(row, dict):
                continue
            sid = None
            for k in ("dataset_id", "source_id", "account_id", "id", "entity", "account_alias"):
                if row.get(k) not in (None, ""):
                    sid = str(row[k])
                    break
            if sid is None:
                sid = f"row-{idx}-" + hashlib.sha256(str(sorted(row.items())).encode("utf-8")).hexdigest()[:8]
            sample_ids.append(sid)
    else:
        sample_ids = []
    seen_buckets: dict[str, str] = {}
    split_counts = {"train": 0, "val": 0, "test": 0}
    duplicate_ids: list[str] = []
    for sid in sample_ids:
        if sid in seen_buckets:
            duplicate_ids.append(sid)
            continue
        bucket = int(hashlib.sha256(sid.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
        split = "train" if bucket < train_ratio else ("val" if bucket < (train_ratio + val_ratio) else "test")
        seen_buckets[sid] = split
        split_counts[split] += 1

    data = {
        "dataset_name": dataset_name,
        "total_rows": total_rows,
        "estimated_raw_gb": round(total_bytes / (1024 ** 3), 4),
        "recommended_shards": shard_count,
        "target_shard_mb": shard_target_mb,
        "row_split_projection": {
            "train": int(round(total_rows * train_ratio)),
            "val": int(round(total_rows * val_ratio)),
            "test": total_rows - int(round(total_rows * train_ratio)) - int(round(total_rows * val_ratio)),
        },
        "sampled_id_count": len(sample_ids),
        "sampled_splits": split_counts,
        "duplicate_leakage_ids": duplicate_ids,
        "zero_leakage": len(duplicate_ids) == 0,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="dataset_shard_plan",
        facets={"dataset_plan": {"state": "available", "data": data}},
    )


def assess_compute_budget(payload: dict[str, Any], *, target_path: str = "<compute>") -> dict[str, Any]:
    """Estimate weights + KV cache + optimizer VRAM GB and route model/thinking tier."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Compute payload must be a JSON object", operation="assess_compute_budget")
    params_b = max(0.01, float(payload.get("params_b", 7.0)))
    dtype = str(payload.get("dtype", "bf16")).lower()
    if dtype not in BYTES_PER_PARAM:
        raise TargetFailure("malformed", f"Unsupported quantization dtype {dtype!r}", operation="assess_compute_budget")
    seq_len = max(128, int(payload.get("seq_len", 8192)))
    batch = max(1, int(payload.get("batch_size", 4)))
    gpu_vram_gb = max(1.0, float(payload.get("gpu_vram_gb", 24.0)))
    mode = str(payload.get("mode", "inference")).lower()
    task_complexity = float(payload.get("task_complexity", 0.72))

    weights_gb = (params_b * 1e9 * BYTES_PER_PARAM[dtype]) / (1024 ** 3)
    # GQA KV cache heuristic: ~0.5 MB per token at 70B scaled linearly by params/70 * batch
    kv_gb = (batch * seq_len * 0.0005 * (params_b / 70.0))
    overhead_gb = weights_gb * (3.0 if mode == "full_train" else (0.45 if mode == "lora" else 0.15))
    total_vram_gb = weights_gb + kv_gb + overhead_gb
    gpus_needed = max(1, math.ceil(total_vram_gb / gpu_vram_gb))

    if task_complexity >= 0.8:
        thinking_budget = "High"
        tier = "frontier_reasoning"
    elif task_complexity >= 0.45:
        thinking_budget = "Medium"
        tier = "balanced_worker"
    else:
        thinking_budget = "Low"
        tier = "fast_flash"

    data = {
        "params_b": params_b,
        "dtype": dtype,
        "mode": mode,
        "weights_gb": round(weights_gb, 3),
        "kv_cache_gb": round(kv_gb, 3),
        "runtime_overhead_gb": round(overhead_gb, 3),
        "total_vram_gb": round(total_vram_gb, 3),
        "gpu_vram_gb": gpu_vram_gb,
        "fits_single_gpu": total_vram_gb <= gpu_vram_gb,
        "min_gpus_required": gpus_needed,
        "recommended_thinking_budget": thinking_budget,
        "recommended_model_tier": tier,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="compute_model_assessment",
        facets={"compute_budget": {"state": "available", "data": data}},
    )
