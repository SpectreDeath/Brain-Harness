"""Data quality profiling commands across the 6 DAMA quality dimensions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import yaml

from harness.services.data_management import DataManagementEngine


async def profile_quality_cmd(
    data_path: str | None = None,
    dataset_path: str | None = None,
    rules_path: str | None = None,
    key_field: str = "id",
    pass_threshold: float = 70.0,
    out_markdown: str | None = None,
    out_json: str | None = None,
) -> dict[str, Any]:
    """Profile data records across the 6 DAMA quality dimensions."""
    d_path = data_path or dataset_path
    if not d_path:
        raise ValueError("data_path or dataset_path must be provided")
    d_p = Path(d_path)

    loaded_data = yaml.safe_load(d_p.read_text(encoding="utf-8")) or []
    if isinstance(loaded_data, dict) and "records" in loaded_data:
        loaded_data = loaded_data["records"]
    raw_data: list[dict[str, Any]] = loaded_data if isinstance(loaded_data, list) else []

    req_fields = None
    keys = [key_field] if key_field != "id" else None
    acc_ranges = None
    if rules_path:
        r_p = Path(rules_path)
        if r_p.exists():
            cfg_raw = yaml.safe_load(r_p.read_text(encoding="utf-8"))
            cfg: dict[str, Any] = cfg_raw if isinstance(cfg_raw, dict) else {}
            rules_raw = cfg.get("rules", cfg)
            rules_block: dict[str, Any] = rules_raw if isinstance(rules_raw, dict) else {}
            completeness_block = rules_block.get("completeness")
            req_fields = (
                completeness_block.get("required_fields")
                if isinstance(completeness_block, dict)
                else None
            )
            accuracy_block = rules_block.get("accuracy")
            acc_dict = (
                accuracy_block.get("numeric_ranges")
                if isinstance(accuracy_block, dict)
                else None
            )
            if isinstance(acc_dict, dict):
                acc_ranges = {k: (float(v[0]), float(v[1])) for k, v in acc_dict.items()}
            thresholds_block = cfg.get("thresholds")
            thresh = (
                thresholds_block.get("overall_min_score")
                if isinstance(thresholds_block, dict)
                else None
            )
            if thresh is not None:
                pass_threshold = float(thresh)
            uniqueness_block = rules_block.get("uniqueness")
            uniq_keys = (
                uniqueness_block.get("primary_keys")
                if isinstance(uniqueness_block, dict)
                else None
            )
            if uniq_keys and not keys:
                keys = list(uniq_keys)
    if not keys:
        keys = [key_field]

    engine = DataManagementEngine()
    scorecard = engine.profile_quality(
        raw_data,
        dataset_name=d_p.stem,
        key_fields=keys,
        required_fields=req_fields,
        accuracy_ranges=acc_ranges,
        pass_threshold=pass_threshold,
    )

    ret = {
        "passed": scorecard.passed,
        "overall_score": scorecard.overall_score,
        "total_records": scorecard.total_records,
        "dimensions": {k: v.to_dict() for k, v in scorecard.dimensions.items()},
        "defects_summary": scorecard.defects_summary,
        "scorecard": scorecard,
    }
    if out_json:
        Path(out_json).write_text(
            json.dumps({k: v for k, v in ret.items() if k != "scorecard"}, indent=2),
            encoding="utf-8",
        )
    if out_markdown:
        Path(out_markdown).write_text(scorecard.generate_markdown(), encoding="utf-8")

    return ret
