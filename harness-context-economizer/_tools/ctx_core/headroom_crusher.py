"""Headroom SmartCrusher log/JSON compressor & PageRanked AST repomap context pruner."""

from __future__ import annotations

import ast
import json
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def compress_tool_observation(
    text: str,
    *,
    max_lines: int = 40,
    source_label: str = "<observation>",
    offline_mode: bool = False,
    reference_tokens: int | None = None,
) -> dict[str, Any]:
    """Deterministically deduplicate repeated lines & apply SmartCrusher head+tail budget."""
    raw_lines = text.splitlines()
    raw_chars = len(text)
    deduped: list[str] = []
    prev = None
    repeat_cnt = 0

    for ln in raw_lines:
        if ln == prev:
            repeat_cnt += 1
        else:
            if repeat_cnt > 0:
                deduped.append(f"... [{repeat_cnt} identical line(s) elided]")
                repeat_cnt = 0
            deduped.append(ln)
            prev = ln
    if repeat_cnt > 0:
        deduped.append(f"... [{repeat_cnt} identical line(s) elided]")

    if len(deduped) > max_lines:
        half = max(1, max_lines // 2)
        omitted = len(deduped) - 2 * half
        crushed = deduped[:half] + [f"... [SmartCrusher elided {omitted} middle line(s)]"] + deduped[-half:]
    else:
        crushed = deduped

    out_text = "\n".join(crushed)
    out_chars = len(out_text)
    comp_tokens = max(1, out_chars // 4)
    savings_pct = round((1.0 - (out_chars / max(1, raw_chars))) * 100.0, 2)

    if reference_tokens is None:
        reference_available = False
        exact_matches: int | None = None
        avg_error_percent: float | None = None
        reference_status = "offline_unavailable" if offline_mode else "unavailable"
    else:
        ref_t = max(1, int(reference_tokens))
        reference_available = True
        exact_matches = 1 if comp_tokens == ref_t else 0
        avg_error_percent = round((abs(comp_tokens - ref_t) / ref_t) * 100.0, 2)
        reference_status = "verified"

    facets = {
        "headroom_compression": make_facet(
            "headroom_compression",
            {
                "raw_lines": len(raw_lines),
                "compressed_lines": len(crushed),
                "raw_est_tokens": max(1, raw_chars // 4),
                "compressed_est_tokens": comp_tokens,
                "savings_percent": max(0.0, savings_pct),
                "compressed_text": out_text,
                "offline_mode": bool(offline_mode),
                "reference_available": reference_available,
                "reference_status": reference_status,
                "exact_matches": exact_matches,
                "avg_error_percent": avg_error_percent,
            },
            coverage=CoverageDeclaration.complete("crusher"),
            item_count=len(crushed),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="headroom_compression",
        facets=facets,
        signatures=[make_signature("smart_crusher", f"saved_{max(0.0, savings_pct)}pct", {"lines": len(crushed)})],
        source_mode="derived",
        sha256=sha256_hex(text),
    )


def rank_repomap_symbols(
    files_code: dict[str, str],
    *,
    token_budget: int = 2000,
    source_label: str = "<repomap>",
) -> dict[str, Any]:
    """Compute PageRank-like symbol/file importance and pack within token_budget."""
    defined: dict[str, str] = {}
    references: dict[str, int] = {fp: 0 for fp in files_code}

    for fp, code in files_code.items():
        try:
            tree = ast.parse(code)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined[node.name] = fp

    for fp, code in files_code.items():
        for sym, owner in defined.items():
            if owner != fp and sym in code:
                references[owner] += 1

    ranked = sorted(
        [
            {"path": fp, "in_refs": references[fp], "est_tokens": max(1, len(code) // 4)}
            for fp, code in files_code.items()
        ],
        key=lambda x: (-x["in_refs"], x["est_tokens"], x["path"]),
    )

    packed: list[dict[str, Any]] = []
    used = 0
    for item in ranked:
        if used + item["est_tokens"] <= token_budget or not packed:
            packed.append(item)
            used += item["est_tokens"]

    facets = {
        "repomap_packing": make_facet(
            "repomap_packing",
            {
                "token_budget": token_budget,
                "used_est_tokens": used,
                "candidate_files": len(ranked),
                "packed_count": len(packed),
                "packed": packed,
            },
            coverage=CoverageDeclaration.complete("repomap"),
            item_count=len(packed),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="repomap_packing",
        facets=facets,
        signatures=[make_signature("repomap", "budget_packed", {"used": used, "budget": token_budget})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(packed, sort_keys=True)),
    )


def apply_continuation_update(
    raw_batches: Sequence[dict[str, Any]],
    step_index: int,
    updates: dict[str, Any],
) -> list[dict[str, Any]]:
    """Replace only the targeted continuation batch entry without mutating history or deep-copying sibling steps."""
    if step_index < 0 or step_index >= len(raw_batches):
        raise TargetFailure(
            "selection",
            f"step_index {step_index} out of bounds for {len(raw_batches)} raw batch(es)",
            operation="apply_continuation_update",
        )
    target = raw_batches[step_index]
    if not isinstance(target, dict) or not isinstance(updates, dict):
        raise TargetFailure("selection", "raw batch element and updates must be dicts", operation="apply_continuation_update")

    out = list(raw_batches)
    updated_entry = dict(target)
    for k, v in updates.items():
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            updated_entry[k] = {**target[k], **v}
        else:
            updated_entry[k] = v
    out[step_index] = updated_entry
    return out
