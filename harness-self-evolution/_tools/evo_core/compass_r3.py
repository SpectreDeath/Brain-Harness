"""HarnessCompass + R3 constrained evolutionary candidate scorer & Pareto selector."""

from __future__ import annotations

import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def evaluate_compass_r3_candidates(
    candidates: list[dict[str, Any]],
    *,
    min_generalization: float = 0.75,
    max_token_overhead: float = 0.20,
    max_blast_files: int = 12,
    source_label: str = "<compass_r3>",
) -> dict[str, Any]:
    """Evaluate evolutionary mutations under HarnessCompass generalization & R3 constraints."""
    if not candidates:
        raise TargetFailure("selection", "candidates list cannot be empty", operation="evaluate_compass_r3_candidates", path=source_label)

    evaluated: list[dict[str, Any]] = []
    for idx, c in enumerate(candidates):
        cid = str(c.get("candidate_id") or f"cand-{idx + 1:03d}")
        uplift = float(c.get("reward_uplift", 0.0))
        gen = float(c.get("generalization_score", 0.0))
        overhead = float(c.get("token_overhead_ratio", 0.0))
        blast = int(c.get("blast_radius_files", 0))
        regression_floor_ok = not bool(c.get("regression_detected", False))

        vetoes: list[str] = []
        if not regression_floor_ok:
            vetoes.append("monotonic_regression_veto")
        if gen < min_generalization:
            vetoes.append(f"generalization_below_floor:{gen}<{min_generalization}")
        if overhead > max_token_overhead:
            vetoes.append(f"token_overhead_exceeded:{overhead}>{max_token_overhead}")
        if blast > max_blast_files:
            vetoes.append(f"blast_radius_exceeded:{blast}>{max_blast_files}")
        if uplift <= 0.0:
            vetoes.append("non_positive_uplift")

        admissible = len(vetoes) == 0
        compass_score = round((0.6 * uplift + 0.4 * gen) - 0.3 * max(0.0, overhead), 6)
        evaluated.append({
            "candidate_id": cid,
            "admissible": admissible,
            "compass_score": compass_score,
            "reward_uplift": uplift,
            "generalization_score": gen,
            "token_overhead_ratio": overhead,
            "blast_radius_files": blast,
            "vetoes": vetoes,
        })

    admissible_list = sorted([e for e in evaluated if e["admissible"]], key=lambda x: (-x["compass_score"], x["candidate_id"]))
    winner = admissible_list[0]["candidate_id"] if admissible_list else None

    facets = {
        "compass_r3": make_facet(
            "compass_r3",
            {
                "candidate_count": len(evaluated),
                "admissible_count": len(admissible_list),
                "selected_candidate": winner,
                "candidates": evaluated,
            },
            coverage=CoverageDeclaration.complete("compass"),
            item_count=len(evaluated),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="compass_r3_eval",
        facets=facets,
        signatures=[make_signature("compass_r3", winner or "none_admissible", {"admissible": len(admissible_list)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(evaluated, sort_keys=True)),
    )
