"""Capped mechanism-level dead-end traps ledger for ``mem_core``.

Consolidates killed optimization/evolution levers by mechanism, retires promoted
levers, and enforces a hard entry cap so agent context never fills with stale runs.
"""

from __future__ import annotations

import json
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def _norm_tag(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _is_killed(item: dict[str, Any]) -> bool:
    status = str(item.get("status") or "").strip().upper()
    if status == "KEPT":
        return False
    if status == "KILLED":
        return True
    delta = item.get("measured_delta")
    bar = item.get("kill_bar")
    if delta is not None and bar is not None:
        return float(delta) < float(bar)
    return bool(str(item.get("reason_died") or "").strip())


def curate_dead_end_traps(
    existing_traps: Sequence[dict[str, Any]],
    new_outcomes: Sequence[dict[str, Any]] = (),
    *,
    max_entries: int = 30,
    source_label: str = "<dead_end_traps_ledger>",
) -> dict[str, Any]:
    """Consolidate killed levers into a capped mechanism-level traps ledger."""
    if max_entries < 1:
        raise TargetFailure("selection", "max_entries must be >= 1", operation="curate_dead_end_traps")

    by_tag: dict[str, dict[str, Any]] = {}
    retired_kept: list[str] = []

    def _upsert_trap(entry: dict[str, Any], order_idx: int) -> None:
        tag = _norm_tag(entry.get("mechanism_tag") or entry.get("lever"))
        if not tag:
            return
        base = str(entry.get("base_sha") or "").strip()
        hw = str(entry.get("hardware") or "any").strip()
        prev = by_tag.get(tag)
        bases = list(prev["bases_tested"]) if prev else []
        if base and base not in bases:
            bases.append(base)
        for b in entry.get("bases_tested") or ():
            bs = str(b).strip()
            if bs and bs not in bases:
                bases.append(bs)

        occ = (prev["occurrences"] if prev else 0) + max(1, int(entry.get("occurrences", 1)))
        by_tag[tag] = {
            "mechanism_tag": tag,
            "base_sha": base or (prev["base_sha"] if prev else ""),
            "bases_tested": bases,
            "hardware": hw,
            "measured_delta": entry.get("measured_delta"),
            "kill_bar": entry.get("kill_bar"),
            "reason_died": str(entry.get("reason_died") or (prev["reason_died"] if prev else "")).strip(),
            "occurrences": occ,
            "last_seen_order": order_idx,
        }

    order = 0
    for item in existing_traps:
        order += 1
        _upsert_trap(dict(item), order)

    for outcome in new_outcomes:
        order += 1
        tag = _norm_tag(outcome.get("mechanism_tag") or outcome.get("lever"))
        if not tag:
            continue
        status = str(outcome.get("status") or "").strip().upper()
        if status == "KEPT":
            if tag in by_tag:
                by_tag.pop(tag)
            retired_kept.append(tag)
            continue
        if _is_killed(outcome):
            _upsert_trap(dict(outcome), order)

    # Retain most frequently/recently observed mechanisms up to max_entries
    ordered = sorted(
        by_tag.values(),
        key=lambda t: (int(t["occurrences"]), int(t["last_seen_order"])),
        reverse=True,
    )
    kept_traps = [{k: v for k, v in t.items() if k != "last_seen_order"} for t in ordered[:max_entries]]
    evicted_tags = [t["mechanism_tag"] for t in ordered[max_entries:]]

    data = {
        "max_entries": max_entries,
        "active_count": len(kept_traps),
        "evicted_count": len(evicted_tags),
        "evicted_mechanisms": evicted_tags,
        "retired_kept": sorted(set(retired_kept)),
        "traps": kept_traps,
    }
    cov = (
        CoverageDeclaration(scope="lifecycle", status="partial", truncated=True, omitted_count=len(evicted_tags))
        if evicted_tags
        else CoverageDeclaration.complete("lifecycle")
    )
    sigs = [make_signature("dead_end_traps", f"cap={max_entries}", {"active": len(kept_traps), "evicted": len(evicted_tags)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="dead_end_traps_ledger",
        facets={"dead_end_traps_ledger": make_facet("dead_end_traps_ledger", data, coverage=cov, item_count=len(kept_traps))},
        signatures=sigs,
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
