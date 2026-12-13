"""Value-confirmed semantic FK discovery with dense-integer coincidence & fanout guards (pure stdlib)."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .medallion_profiler import parse_tabular_text

_INT_STR_RX = re.compile(r"^[+-]?\d+$")
_NAME_STOPWORDS = frozenset({"id", "fk", "pk", "key", "ref", "code", "num", "no", "tbl", "table"})


def _name_tokens(text: str) -> set[str]:
    parts = re.split(r"[_\-. ]+", text.strip().lower())
    expanded: set[str] = set()
    for p in parts:
        if not p or p in _NAME_STOPWORDS:
            continue
        expanded.add(p)
        if p.endswith("s") and len(p) > 3:
            expanded.add(p[:-1])
    return expanded


def _parse_int_or_str(val: Any) -> tuple[str, int | str] | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return ("int", val)
    if isinstance(val, float):
        if val.is_integer():
            return ("int", int(val))
        return ("str", str(val).strip())
    s = str(val).strip()
    if not s:
        return None
    if _INT_STR_RX.fullmatch(s):
        try:
            return ("int", int(s))
        except ValueError:
            pass
    return ("str", s)


def _column_profile(rows: list[dict[str, Any]], col: str) -> dict[str, Any]:
    ints: list[int] = []
    strs: list[str] = []
    non_null = 0
    for row in rows:
        parsed = _parse_int_or_str(row.get(col))
        if parsed is None:
            continue
        non_null += 1
        kind, typed_val = parsed
        if kind == "int":
            ints.append(int(typed_val))
        else:
            strs.append(str(typed_val))

    if non_null == 0:
        return {"family": "empty", "values": set(), "non_null": 0, "distinct_count": 0, "distinct_ratio": 0.0}

    if len(ints) == non_null:
        distinct = set(ints)
        return {
            "family": "int",
            "values": distinct,
            "min": min(distinct),
            "max": max(distinct),
            "non_null": non_null,
            "distinct_count": len(distinct),
            "distinct_ratio": round(len(distinct) / non_null, 4),
        }

    distinct_str = set(strs) | {str(i) for i in ints}
    return {
        "family": "str",
        "values": distinct_str,
        "non_null": non_null,
        "distinct_count": len(distinct_str),
        "distinct_ratio": round(len(distinct_str) / non_null, 4),
    }


def _is_dense_coincidence(
    src_table: str,
    src_col: str,
    src_prof: dict[str, Any],
    dst_table: str,
    dst_col: str,
    dst_prof: dict[str, Any],
) -> str | None:
    """Reject coincidental integer range overlap lacking semantic name similarity (NVIDIA pattern)."""
    if src_prof["family"] != "int" or dst_prof["family"] != "int":
        return None
    src_vals: set[int] = src_prof["values"]
    dst_vals: set[int] = dst_prof["values"]
    src_toks = _name_tokens(src_table) | _name_tokens(src_col)
    dst_toks = _name_tokens(dst_table) | _name_tokens(dst_col)
    shares_name = bool(src_toks & dst_toks)

    if src_vals and max(src_vals) <= 16 and min(src_vals) >= 0 and not shares_name:
        return "tiny_unmatched_int_domain_1_to_16"

    span = int(src_prof["max"]) - int(src_prof["min"]) + 1
    if span >= 2 and not shares_name:
        lo, hi = int(src_prof["min"]), int(src_prof["max"])
        covered = sum(1 for v in dst_vals if lo <= v <= hi)
        if (covered / span) >= 0.90 and len(dst_vals) >= max(len(src_vals) * 2, span):
            return "dense_contiguous_target_without_shared_name_token"
    return None


def discover_semantic_fks(
    tables: dict[str, list[dict[str, Any]]],
    *,
    min_containment: float = 0.85,
    unique_threshold: float = 0.95,
    source_label: str = "lake:discover_fks",
) -> dict[str, Any]:
    """Discover value-confirmed semantic foreign-key links with coincidence and fanout checks."""
    if not isinstance(tables, dict) or not tables:
        raise TargetFailure("malformed", "tables must be a non-empty {table_name: [rows]} mapping", operation="discover_semantic_fks")

    profiles: dict[str, dict[str, dict[str, Any]]] = {}
    table_key_profiles: dict[str, dict[str, Any]] = {}
    for tname, rows in sorted(tables.items()):
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise TargetFailure("malformed", f"Table {tname!r} rows must be a list of JSON objects", operation="discover_semantic_fks")
        cols: list[str] = []
        seen: set[str] = set()
        for r in rows:
            for k in r:
                sk = str(k)
                if sk not in seen:
                    seen.add(sk)
                    cols.append(sk)
        t_prof = {c: _column_profile(rows, c) for c in cols}
        profiles[str(tname)] = t_prof
        table_key_profiles[str(tname)] = {
            c: {
                "family": p["family"],
                "distinct_count": p["distinct_count"],
                "distinct_ratio": p["distinct_ratio"],
                "key_candidate": p["distinct_ratio"] >= unique_threshold and p["non_null"] > 0,
            }
            for c, p in t_prof.items()
        }

    confirmed_fks: list[dict[str, Any]] = []
    rejected_coincidences: list[dict[str, Any]] = []

    table_names = sorted(profiles.keys())
    for src_t in table_names:
        for src_c, src_p in profiles[src_t].items():
            if src_p["family"] == "empty" or not src_p["values"]:
                continue
            for dst_t in table_names:
                for dst_c, dst_p in profiles[dst_t].items():
                    if src_t == dst_t and src_c == dst_c:
                        continue
                    if dst_p["family"] == "empty" or src_p["family"] != dst_p["family"]:
                        continue
                    if dst_p["distinct_count"] < src_p["distinct_count"]:
                        continue
                    # Avoid symmetric peer-key equivalence unless src is narrower or self-reference FK
                    overlap = len(src_p["values"] & dst_p["values"])
                    containment = round(overlap / len(src_p["values"]), 4)
                    if containment < min_containment:
                        continue

                    coinc_reason = _is_dense_coincidence(src_t, src_c, src_p, dst_t, dst_c, dst_p)
                    if coinc_reason:
                        rejected_coincidences.append({
                            "from_table": src_t,
                            "from_column": src_c,
                            "to_table": dst_t,
                            "to_column": dst_c,
                            "containment": containment,
                            "reason": coinc_reason,
                        })
                        continue

                    # Require target to look key-like OR src/dst names share semantic token if containment matches cleanly
                    src_toks = _name_tokens(src_t) | _name_tokens(src_c)
                    dst_toks = _name_tokens(dst_t) | _name_tokens(dst_c)
                    is_key_like = dst_p["distinct_ratio"] >= unique_threshold
                    self_ref = src_t == dst_t
                    if not (is_key_like or (src_toks & dst_toks)):
                        continue
                    # Prevent reverse parent_pk -> child_fk edge when sizes match and child column carries target table name
                    if not self_ref and dst_t.lower().rstrip("s") not in dst_c.lower() and _name_tokens(dst_t) <= _name_tokens(src_c):
                        pass
                    elif not self_ref and dst_c != "id" and not (dst_p["distinct_ratio"] >= src_p["distinct_ratio"]):
                        continue

                    confirmed_fks.append({
                        "from_table": src_t,
                        "from_column": src_c,
                        "to_table": dst_t,
                        "to_column": dst_c,
                        "containment": containment,
                        "target_distinct_ratio": dst_p["distinct_ratio"],
                        "fanout_risk": dst_p["distinct_ratio"] < unique_threshold,
                        "self_reference": self_ref,
                        "match_kind": "value_confirmed",
                    })

    confirmed_fks.sort(key=lambda lk: (-float(lk["containment"]), lk["from_table"], lk["from_column"], lk["to_table"], lk["to_column"]))
    kg_triples = [
        {
            "subject": f"{fk['from_table']}:{fk['from_column']}",
            "predicate": "semantic_fk_to",
            "object": f"{fk['to_table']}:{fk['to_column']}",
            "provenance": source_label,
            "inferred": True,
        }
        for fk in confirmed_fks
    ]
    data = {
        "table_count": len(table_names),
        "confirmed_fk_count": len(confirmed_fks),
        "rejected_coincidence_count": len(rejected_coincidences),
        "confirmed_fks": confirmed_fks,
        "rejected_coincidences": rejected_coincidences,
        "table_key_profiles": table_key_profiles,
        "kg_triples": kg_triples,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="semantic_fk_discovery",
        facets={
            "semantic_fks": make_facet(
                "semantic_fks",
                data,
                coverage=CoverageDeclaration.complete("data_contract"),
                item_count=len(confirmed_fks),
            )
        },
        signatures=[
            make_signature(
                "discover_fks",
                "ok",
                {"tables": len(table_names), "confirmed": len(confirmed_fks), "rejected": len(rejected_coincidences)},
            )
        ],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(confirmed_fks)),
    )


def discover_semantic_fks_from_inputs(
    *,
    tables_json: Path | None = None,
    table_specs: list[str] = (),
    min_containment: float = 0.85,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Load tables from a combined JSON file or ``name=path`` CSV/JSON specs and discover semantic FKs."""
    b = budgets or Budgets()
    loaded: dict[str, list[dict[str, Any]]] = {}
    label_parts: list[str] = []

    if tables_json is not None:
        raw = bounded_read_json(tables_json, b.max_bytes, operation="discover_fks_read")
        if not isinstance(raw, dict):
            raise TargetFailure("malformed", "tables_json must be a {table: [rows]} JSON object", operation="discover_fks_read")
        for k, v in raw.items():
            if not isinstance(v, list):
                raise TargetFailure("malformed", f"Entry {k!r} must map to a list of row objects", operation="discover_fks_read")
            loaded[str(k)] = v[: b.max_rows]
        label_parts.append(str(tables_json))

    for spec in table_specs:
        if "=" not in spec:
            raise TargetFailure("malformed", f"Expected --table name=path, got {spec!r}", operation="discover_fks_table")
        tname, raw_path = spec.split("=", 1)
        p = Path(raw_path)
        if p.suffix.lower() == ".json":
            obj = bounded_read_json(p, b.max_bytes, operation="discover_fks_json")
            rows = obj["records"] if isinstance(obj, dict) and isinstance(obj.get("records"), list) else obj
            if not isinstance(rows, list):
                raise TargetFailure("malformed", f"JSON table {p} must be a list or records/1 object", operation="discover_fks_json")
            loaded[tname.strip()] = rows[: b.max_rows]
        else:
            fmt = "jsonl" if p.suffix.lower() == ".jsonl" else "csv"
            rows, _ = parse_tabular_text(bounded_read_text(p, b.max_bytes, operation="discover_fks_tabular"), fmt=fmt, max_rows=b.max_rows)
            loaded[tname.strip()] = rows
        label_parts.append(f"{tname.strip()}={p.name}")

    return discover_semantic_fks(loaded, min_containment=min_containment, source_label=",".join(label_parts) or "lake:discover_fks")
