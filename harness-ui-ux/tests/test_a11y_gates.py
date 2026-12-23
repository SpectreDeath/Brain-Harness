"""Tests for failing accessibility gates: touch targets, keyboard, and reduced motion."""

from __future__ import annotations

import json
from pathlib import Path
import sys

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from uiux_core.a11y_gates import (  # noqa: E402
    check_keyboard,
    check_reduced_motion,
    check_touch_targets,
    run_a11y_gates,
)


def test_a11y_gates_pass_fixture_and_strict_mode_fails_28px() -> None:
    sample = json.loads((HARNESS_ROOT / "fixtures" / "a11y_pass_sample.json").read_text(encoding="utf-8"))
    env = run_a11y_gates(sample, strict=False, target_path="fixtures/a11y_pass_sample.json")
    data = env["facets"]["a11y_gates"]["data"]
    assert env["evidence_id"].startswith("ev:")
    assert data["gate_passed"] is True
    assert data["total_violations"] == 0
    assert data["touch_targets"]["warning_count"] == 1

    # Strict 44x44px gate must fail on the 28x28px inline-help button
    strict_env = run_a11y_gates(sample, strict=True)
    strict_data = strict_env["facets"]["a11y_gates"]["data"]
    assert strict_data["gate_passed"] is False
    codes = {v["code"] for v in strict_data["touch_targets"]["violations"]}
    assert "touch_target_too_small" in codes


def test_touch_target_negative_cases() -> None:
    res = check_touch_targets({
        "targets": [
            {"id": "tiny", "width_px": 16, "height_px": 16},
            {"id": "missing"},
            {"id": "zero", "width_px": 0, "height_px": 30},
            {"id": "bad-space", "width_px": 44, "height_px": 44, "spacing_px": -2},
        ]
    })
    assert res["gate_passed"] is False
    codes = {v["code"] for v in res["violations"]}
    assert codes == {
        "touch_target_too_small",
        "touch_missing_dimensions",
        "touch_invalid_dimensions",
        "touch_invalid_spacing",
    }


def test_keyboard_negative_cases() -> None:
    res = check_keyboard({
        "controls": [
            {"id": "div-click", "tag": "div", "has_click_handler": True, "keys": []},
            {"id": "pos-tab", "tag": "button", "tabindex": 3, "focus_visible": False},
            {"id": "trap-modal", "tag": "div", "role": "dialog", "tabindex": 0, "traps_focus": True, "has_escape_exit": False, "keys": []},
            {"id": "bad-tabs", "tag": "div", "role": "tablist", "tabindex": 0, "keys": ["Tab"]},
        ]
    })
    assert res["gate_passed"] is False
    codes = {v["code"] for v in res["violations"]}
    assert {
        "kb_not_focusable",
        "kb_missing_activation_key",
        "kb_positive_tabindex",
        "kb_missing_focus_visible",
        "kb_keyboard_trap",
        "kb_missing_escape",
        "kb_missing_arrow_navigation",
    }.issubset(codes)


def test_reduced_motion_negative_cases() -> None:
    res = check_reduced_motion({
        "prefers_reduced_motion_media_query": False,
        "animations": [
            {"id": "parallax", "duration_ms": 600},
            {"id": "spinner", "duration_ms": 1000, "infinite": True},
            {"id": "strobe", "duration_ms": 500, "flash_hz": 5.0, "respects_reduced_motion": True},
        ],
    })
    assert res["gate_passed"] is False
    codes = {v["code"] for v in res["violations"]}
    assert {
        "motion_unguarded_animation",
        "motion_infinite_unguarded",
        "motion_seizure_flash_rate",
    }.issubset(codes)
