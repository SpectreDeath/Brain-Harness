"""Ebbinghaus forgetting-curve retention & 8-state epistemic promotion lifecycle."""

from __future__ import annotations

import json
import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex

EPISTEMIC_STATES_8 = ("RAW", "INDEXED", "CORROBORATED", "VERIFIED", "CONTESTED", "STALE", "DECAYED", "ARCHIVED")


def evaluate_ebbinghaus_decay(
    memories: list[dict[str, Any]],
    *,
    retention_floor: float = 0.35,
    source_label: str = "<ebbinghaus_decay>",
) -> dict[str, Any]:
    """Compute R = exp(-elapsed_turns / stability) and epistemic promotion/decay transitions."""
    evaluated: list[dict[str, Any]] = []
    retained_count = 0
    decayed_count = 0

    for idx, m in enumerate(memories):
        mid = str(m.get("memory_id") or f"mem-{idx + 1:03d}")
        elapsed = max(0.0, float(m.get("elapsed_turns", 0.0)))
        retrievals = max(0, int(m.get("retrieval_count", 0)))
        base_stability = max(0.5, float(m.get("base_stability", 3.0)))
        stability = base_stability * (1.0 + 0.5 * retrievals)
        retention = round(math.exp(-elapsed / stability), 6)

        cur_state = str(m.get("state") or "INDEXED").upper()
        if m.get("contradicted"):
            next_state = "CONTESTED"
        elif retention < retention_floor:
            next_state = "DECAYED"
            decayed_count += 1
        elif m.get("verified_isnad") and str(m.get("isnad_receipt") or m.get("receipt_id") or "").startswith(("compb:", "ev:", "memb:", "isnad:")):
            next_state = "VERIFIED"
            retained_count += 1
        elif retrievals >= 2 and cur_state in ("RAW", "INDEXED"):
            next_state = "CORROBORATED"
            retained_count += 1
        else:
            next_state = cur_state if cur_state in EPISTEMIC_STATES_8 else "INDEXED"
            retained_count += 1

        evaluated.append({
            "memory_id": mid,
            "stability": round(stability, 4),
            "retention": retention,
            "previous_state": cur_state,
            "next_state": next_state,
            "above_floor": retention >= retention_floor,
        })

    facets = {
        "ebbinghaus_retention": make_facet(
            "ebbinghaus_retention",
            {
                "retention_floor": retention_floor,
                "memory_count": len(evaluated),
                "retained_count": retained_count,
                "decayed_count": decayed_count,
                "items": evaluated,
            },
            coverage=CoverageDeclaration.complete("decay"),
            item_count=len(evaluated),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="ebbinghaus_decay",
        facets=facets,
        signatures=[make_signature("ebbinghaus", f"floor={retention_floor}", {"retained": retained_count, "decayed": decayed_count})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(evaluated, sort_keys=True)),
    )
