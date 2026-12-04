"""Streaming pure-stdlib CSV/TSV/JSONL OSINT dataset profiler & secret-scrubbing adapter."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import re
from typing import Any

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, redact_sensitive_text

PLUGIN = "osint_core.tabular_scout"

_EMAIL_RX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,16}$")
_DOMAIN_RX = re.compile(r"^(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,16}$")
_IPV4_RX = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|1?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|1?\d\d?)$")
_LEI_RX = re.compile(r"^[A-Z0-9]{18}\d{2}$")
_EIN_RX = re.compile(r"^\d{2}-\d{7}$")


def _infer_col_type(values: list[str]) -> str:
    non_empty = [v.strip() for v in values if v and v.strip()]
    if not non_empty:
        return "empty"
    sample = non_empty[:50]
    if all(_EMAIL_RX.match(v) for v in sample):
        return "email"
    if all(_IPV4_RX.match(v) for v in sample):
        return "ipv4"
    if all(_LEI_RX.match(v) for v in sample):
        return "lei"
    if all(_EIN_RX.match(v) for v in sample):
        return "ein"
    if all(v.startswith(("http://", "https://")) for v in sample):
        return "url"
    if all(_DOMAIN_RX.match(v) for v in sample):
        return "domain"
    if all(re.fullmatch(r"-?\d+(?:\.\d+)?", v) for v in sample):
        return "numeric"
    return "text"


def inspect_tabular_corpus(
    path: str | Path,
    *,
    delimiter: str | None = None,
    redact_pii: bool = True,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Stream-profile a CSV, TSV, or JSONL OSINT dataset under ``max_bytes`` & ``max_records`` without pandas."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="tabular-ingest")
    text = raw.decode("utf-8", errors="replace")
    stripped = text.lstrip()
    if not stripped:
        raise TargetFailure("truncated", "Tabular dataset is empty", operation="tabular-ingest", path=p)

    rows: list[dict[str, str]] = []
    truncated = False
    omitted = 0
    fmt = "csv"

    if stripped.startswith("{") and "\n" in stripped.strip():
        fmt = "jsonl"
        lines = [ln for ln in stripped.splitlines() if ln.strip()]
        if len(lines) > b.max_records:
            truncated = True
            omitted = len(lines) - b.max_records
        for ln in lines[: b.max_records]:
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError as exc:
                raise TargetFailure("malformed", f"invalid JSONL row: {exc}", operation="tabular-ingest", path=p, format="jsonl") from exc
            if isinstance(obj, dict):
                rows.append({str(k): str(v if v is not None else "") for k, v in obj.items()})
    else:
        eff_delim = delimiter or ("\t" if p.suffix.lower() == ".tsv" else ",")
        fmt = "tsv" if eff_delim == "\t" else "csv"
        reader = csv.DictReader(io.StringIO(text), delimiter=eff_delim)
        if not reader.fieldnames:
            raise TargetFailure("malformed", "CSV/TSV file has no header row", operation="tabular-ingest", path=p, format=fmt)
        for idx, row in enumerate(reader):
            if idx >= b.max_records:
                truncated = True
                omitted += 1
                continue
            rows.append({str(k or f"col_{i}"): str(v or "") for i, (k, v) in enumerate(row.items())})

    columns = sorted({k for r in rows[:100] for k in r.keys()}) if rows else []
    col_values: dict[str, list[str]] = {c: [] for c in columns}
    for r in rows[:200]:
        for c in columns:
            col_values[c].append(r.get(c, ""))

    col_types = {c: _infer_col_type(col_values[c]) for c in columns}
    entity_cols = {c: ct for c, ct in col_types.items() if ct in ("email", "domain", "ipv4", "lei", "ein", "url")}

    extracted_domains: set[str] = set()
    extracted_emails: set[str] = set()
    sample_rows: list[dict[str, str]] = []
    for r in rows[:20]:
        cleaned: dict[str, str] = {}
        for k, v in r.items():
            rv, _ = redact_sensitive_text(v[:256])
            if redact_pii and col_types.get(k) == "email" and "@" in rv:
                dom = rv.split("@", 1)[1].lower()
                rv = f"<REDACTED_EMAIL>@{dom}"
            cleaned[k] = rv
        sample_rows.append(cleaned)

    for c, ct in entity_cols.items():
        if ct == "domain":
            extracted_domains.update(v.strip().lower() for v in col_values[c] if v.strip())
        elif ct == "email" and not redact_pii:
            extracted_emails.update(v.strip().lower() for v in col_values[c] if v.strip())
        elif ct == "email" and redact_pii:
            extracted_domains.update(v.strip().split("@", 1)[1].lower() for v in col_values[c] if "@" in v)

    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="records", truncated=truncated) if truncated else CoverageDeclaration.complete(scope="records")
    data = {
        "format": fmt,
        "row_count": len(rows),
        "column_count": len(columns),
        "columns": columns,
        "column_types": col_types,
        "entity_columns": entity_cols,
        "extracted_domains": sorted(extracted_domains)[:200],
        "extracted_emails": sorted(extracted_emails)[:200],
        "sample_rows": sample_rows,
        "pii_redacted": redact_pii,
    }
    facets = {"tabular_profile": make_facet("tabular_profile", data, coverage=cov, item_count=len(rows))}
    sigs = [make_signature("tabular_entity_col", f"{c}:{t}", {}) for c, t in sorted(entity_cols.items())]
    art = make_artifact(str(p), sha256_hex(raw), len(raw), f"osint_tabular_{fmt}", f"Tabular {fmt.upper()} ({len(rows)} rows, {len(columns)} cols)")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="tabular_scout", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)
