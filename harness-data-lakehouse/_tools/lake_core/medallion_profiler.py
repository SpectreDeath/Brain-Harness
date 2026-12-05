"""Pure-stdlib CSV/JSONL Medallion dataset profiler and deterministic golden-record resolver."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure


def parse_tabular_text(text: str, *, fmt: str = "csv", max_rows: int = 50_000) -> tuple[list[dict[str, Any]], int]:
    """Parse CSV or JSONL text into row dicts with bounded row cap."""
    rows: list[dict[str, Any]] = []
    omitted = 0
    if fmt == "csv":
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise TargetFailure("malformed", "CSV header is empty", operation="parse_tabular_text", format="csv")
        for idx, row in enumerate(reader):
            if idx < max_rows:
                rows.append(dict(row))
            else:
                omitted += 1
        return rows, omitted
    if fmt == "jsonl":
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise TargetFailure("malformed", f"Invalid JSONL line: {exc}", operation="parse_tabular_text", format="jsonl") from exc
            if len(rows) < max_rows:
                rows.append(obj)
            else:
                omitted += 1
        return rows, omitted
    raise TargetFailure("unsupported", f"Unsupported tabular format {fmt!r}", operation="parse_tabular_text", format=fmt)


def resolve_golden_records(
    rows: list[dict[str, Any]],
    *,
    key_field: str = "entity_id",
    source_priority: list[str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Merge duplicate entity rows deterministically by survivorship source priority and completeness."""
    priority = {src: rank for rank, src in enumerate(source_priority or ["erp", "crm", "web"])}
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = str(row.get(key_field) or "").strip()
        if key:
            groups.setdefault(key, []).append(row)

    golden: list[dict[str, Any]] = []
    merged_count = 0
    for key in sorted(groups):
        candidates = groups[key]
        if len(candidates) > 1:
            merged_count += len(candidates) - 1
        ranked = sorted(
            candidates,
            key=lambda r: (
                priority.get(str(r.get("source") or ""), 999),
                -sum(1 for v in r.values() if v not in (None, "")),
            ),
        )
        merged: dict[str, Any] = {}
        for cand in reversed(ranked):
            for k, v in cand.items():
                if v not in (None, "") or k not in merged:
                    merged[k] = v
        golden.append(merged)
    return golden, merged_count


def profile_medallion_dataset(
    rows: list[dict[str, Any]],
    *,
    key_field: str = "entity_id",
    omitted_rows: int = 0,
    source_label: str = "lake:medallion",
) -> dict[str, Any]:
    """Profile completeness, null rates, cardinality, and golden-record deduplication."""
    if not rows:
        raise TargetFailure("selection", "At least one dataset row is required", operation="profile_medallion_dataset")

    columns = sorted({k for row in rows for k in row})
    col_profiles: dict[str, dict[str, Any]] = {}
    total_cells = len(rows) * max(len(columns), 1)
    null_cells = 0

    for col in columns:
        values = [row.get(col) for row in rows]
        nulls = sum(1 for v in values if v is None or v == "")
        null_cells += nulls
        non_null = [str(v) for v in values if v is not None and v != ""]
        col_profiles[col] = {
            "null_count": nulls,
            "null_rate": round(nulls / len(rows), 4),
            "distinct_count": len(set(non_null)),
        }

    golden_rows, merged_duplicates = resolve_golden_records(rows, key_field=key_field)
    completeness = round(1.0 - (null_cells / total_cells), 4)
    tier = "gold" if completeness >= 0.98 and merged_duplicates == 0 else ("silver" if completeness >= 0.9 else "bronze")

    data = {
        "row_count": len(rows),
        "column_count": len(columns),
        "completeness_ratio": completeness,
        "golden_record_count": len(golden_rows),
        "merged_duplicates": merged_duplicates,
        "recommended_tier": tier,
        "columns": col_profiles,
    }
    cov = CoverageDeclaration(scope="medallion_profile", status="partial" if omitted_rows else "complete", truncated=bool(omitted_rows), omitted_count=omitted_rows)
    sigs = [make_signature("medallion_profile", f"tier={tier}", {"completeness": completeness, "golden": len(golden_rows)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="medallion_profile_report",
        facets={"medallion_profile": make_facet("medallion_profile", data, coverage=cov, item_count=len(rows))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{len(rows)}:{completeness}:{len(golden_rows)}"),
    )
