"""Elephant-Goldfish 5-stage antagonistic review & 6-layer context stack validator."""

from __future__ import annotations

import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex

CONTEXT_LAYERS_6 = (
    "L1_identity_rules",
    "L2_project_contract",
    "L3_active_skills",
    "L4_session_state",
    "L5_tool_outputs",
    "L6_ephemeral_scratch",
)
REVIEW_STAGES_5 = (
    "S1_spec_check",
    "S2_boundary_audit",
    "S3_cold_walk",
    "S4_adversarial_probe",
    "S5_merge_verdict",
)


def _strict_bool(value: Any, *, default: bool = False, field: str = "") -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    raise ValueError(f"Expected boolean for {field or 'flag'}, got {value!r}")


def evaluate_elephant_goldfish_review(
    spec: dict[str, Any],
    *,
    source_label: str = "<antagonistic_review>",
) -> dict[str, Any]:
    """Verify bifurcated Elephant vs Goldfish 5-stage review & 6-layer context stack budgets."""
    stages = spec.get("stages") or {}
    stage_results: list[dict[str, Any]] = []
    blockers: list[str] = []

    for st in REVIEW_STAGES_5:
        info = stages.get(st) or {}
        elephant_ok = _strict_bool(info.get("elephant_pass"), default=False, field="elephant_pass")
        goldfish_ok = _strict_bool(info.get("goldfish_pass"), default=False, field="goldfish_pass")
        passed = elephant_ok and goldfish_ok
        if not passed:
            blockers.append(f"{st}:elephant={elephant_ok},goldfish={goldfish_ok}")
        stage_results.append({
            "stage": st,
            "elephant_pass": elephant_ok,
            "goldfish_pass": goldfish_ok,
            "passed": passed,
        })

    stack = spec.get("context_stack") or {}
    present_layers = [ly for ly in CONTEXT_LAYERS_6 if ly in stack]
    total_chars = sum(int(stack[ly]) for ly in present_layers)
    char_budget = int(spec.get("context_char_budget", 32_000))
    stack_ok = len(present_layers) == len(CONTEXT_LAYERS_6) and total_chars <= char_budget

    verdict = "APPROVED" if (not blockers and stack_ok) else "BLOCKED"
    facets = {
        "antagonistic_review": make_facet(
            "antagonistic_review",
            {
                "verdict": verdict,
                "stage_count": len(stage_results),
                "passed_stages": sum(1 for r in stage_results if r["passed"]),
                "blockers": blockers,
                "stages": stage_results,
            },
            coverage=CoverageDeclaration.complete("review"),
            item_count=len(stage_results),
        ),
        "context_stack_6layer": make_facet(
            "context_stack_6layer",
            {
                "valid": stack_ok,
                "present_layers": present_layers,
                "missing_layers": [ly for ly in CONTEXT_LAYERS_6 if ly not in stack],
                "total_chars": total_chars,
                "char_budget": char_budget,
            },
            coverage=CoverageDeclaration.complete("context_stack"),
            item_count=len(present_layers),
        ),
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="antagonistic_review",
        facets=facets,
        signatures=[make_signature("elephant_goldfish", verdict, {"blockers": len(blockers)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(spec, sort_keys=True)),
    )
