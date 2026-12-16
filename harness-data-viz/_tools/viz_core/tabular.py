"""Bounded CSV / TSV / JSONL / JSON ``records/1`` loading and logical column typing (pure stdlib)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
import io
import json
import math
from pathlib import Path
import re
from typing import Any

from .io_guard import Budgets, TargetFailure, bounded_read_text

_MISSING_TOKENS = frozenset({"", "na", "n/a", "nan", "null", "none", "nil", "-"})
_BOOL_TOKENS = {"true": True, "false": False, "yes": True, "no": False}
_NUM_RX = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")

NUMERIC = "numeric"
CATEGORICAL = "categorical"
DATETIME = "datetime"
BOOLEAN = "boolean"
TEXT = "text"


def is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and value.strip().lower() in _MISSING_TOKENS


def to_number(value: Any) -> float | None:
    """Return a finite float for numeric-looking values, else ``None`` (booleans are not numbers)."""
    if isinstance(value, bool) or is_missing(value):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str) and _NUM_RX.match(value.strip()):
        num = float(value.strip())
    else:
        return None
    return num if math.isfinite(num) else None


def to_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _BOOL_TOKENS.get(value.strip().lower())
    return None


def to_timestamp(value: Any) -> float | None:
    """Parse ISO-8601 dates/datetimes into POSIX-like seconds (naive values are treated as UTC-agnostic)."""
    if not isinstance(value, str) or is_missing(value) or _NUM_RX.match(value.strip()):
        return None
    try:
        return datetime.fromisoformat(value.strip()).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


@dataclass(slots=True)
class Table:
    """Column-oriented view of a bounded tabular dataset."""

    name: str
    columns: list[str]
    data: dict[str, list[Any]]
    row_count: int
    truncated: bool = False
    types: dict[str, str] = field(default_factory=dict)

    def column(self, name: str) -> list[Any]:
        return self.data[name]

    def numeric_values(self, name: str) -> list[float]:
        return [n for n in (to_number(v) for v in self.data[name]) if n is not None]

    def columns_of(self, logical_type: str) -> list[str]:
        return [c for c in self.columns if self.types.get(c) == logical_type]


def infer_column_type(values: list[Any], *, max_categories: int = 12) -> str:
    present = [v for v in values if not is_missing(v)]
    if not present:
        return TEXT
    if all(to_bool(v) is not None for v in present):
        return BOOLEAN
    if all(to_number(v) is not None for v in present):
        return NUMERIC
    if all(to_timestamp(v) is not None for v in present):
        return DATETIME
    distinct = len({str(v).strip() for v in present})
    if distinct <= max(max_categories, int(0.2 * len(present))) and distinct < len(present):
        return CATEGORICAL
    if distinct <= max_categories:
        return CATEGORICAL
    return TEXT


def _safe_name(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw.strip()).strip("_")
    return cleaned or "dataset"


def build_table(rows: list[dict[str, Any]], *, name: str, budgets: Budgets | None = None, truncated: bool = False) -> Table:
    b = budgets or Budgets()
    if not rows:
        raise TargetFailure("selection", "Dataset contains no rows", operation="build_table")
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            k = str(key)
            if k not in seen:
                seen.add(k)
                columns.append(k)
    if len(columns) > b.max_columns:
        columns = columns[: b.max_columns]
        truncated = True
    data = {c: [row.get(c) for row in rows] for c in columns}
    table = Table(name=_safe_name(name), columns=columns, data=data, row_count=len(rows), truncated=truncated)
    table.types = {c: infer_column_type(data[c], max_categories=b.max_categories) for c in columns}
    return table


def _rows_from_json(payload: Any, source_name: str) -> tuple[list[dict[str, Any]], str]:
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)], source_name
    if isinstance(payload, dict):
        for key in ("records", "rows", "data"):
            items = payload.get(key)
            if isinstance(items, list):
                label = str(payload.get("dataset") or payload.get("source") or source_name)
                return [r for r in items if isinstance(r, dict)], label
    raise TargetFailure("malformed", "JSON dataset must be a list of objects or a records/1 object", operation="load_table")


def load_table(path: str | Path, *, budgets: Budgets | None = None) -> Table:
    """Load a CSV/TSV/JSONL/JSON dataset (``records/1`` aware) into a bounded column-oriented ``Table``."""
    b = budgets or Budgets()
    p = Path(path)
    text = bounded_read_text(p, b.max_bytes, operation="load_table")
    suffix = p.suffix.lower()
    name = p.stem
    if suffix in (".csv", ".tsv"):
        reader = csv.DictReader(io.StringIO(text), delimiter="\t" if suffix == ".tsv" else ",")
        rows = [{(k or "").strip(): v for k, v in rec.items() if k is not None} for rec in reader]
    elif suffix == ".jsonl":
        rows = []
        for idx, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise TargetFailure("malformed", f"Invalid JSONL at line {idx}: {exc.msg}", operation="load_table") from exc
            if isinstance(obj, dict):
                rows.append(obj)
    elif suffix == ".json":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"Invalid JSON in {p.name}: {exc.msg}", operation="load_table") from exc
        rows, name = _rows_from_json(payload, name)
    else:
        raise TargetFailure("unsupported", f"Unsupported dataset format {suffix!r} (use .csv, .tsv, .jsonl or .json)", operation="load_table")

    truncated = len(rows) > b.max_rows
    return build_table(rows[: b.max_rows], name=name, budgets=b, truncated=truncated)
