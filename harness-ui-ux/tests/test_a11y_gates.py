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


def test_empty_and_missing_sections_fail_closed() -> None:
    # Completely empty spec must never pass
    empty = run_a11y_gates({})["facets"]["a11y_gates"]["data"]
    assert empty["gate_passed"] is False
    assert empty["total_violations"] == 3
    assert empty["touch_targets"]["violations"][0]["code"] == "touch_missing_section"
    assert empty["keyboard"]["violations"][0]["code"] == "kb_missing_section"
    assert empty["reduced_motion"]["violations"][0]["code"] == "motion_missing_section"

    # Empty section dicts must fail closed
    empty_dicts = run_a11y_gates({"touch_targets": {}, "keyboard": {}, "reduced_motion": {}})["facets"]["a11y_gates"]["data"]
    assert empty_dicts["gate_passed"] is False
    assert empty_dicts["total_violations"] == 3

    # Empty lists with no opt-in must fail closed
    empty_lists = run_a11y_gates({
        "touch_targets": {"targets": []},
        "keyboard": {"controls": []},
        "reduced_motion": {"animations": []},
    })["facets"]["a11y_gates"]["data"]
    assert empty_lists["gate_passed"] is False
    assert empty_lists["touch_targets"]["violations"][0]["code"] == "touch_empty_targets"
    assert empty_lists["keyboard"]["violations"][0]["code"] == "kb_empty_controls"
    assert empty_lists["reduced_motion"]["violations"][0]["code"] == "motion_empty_section"

    # Partial spec missing a single section (or null section) must fail closed
    sample = json.loads((HARNESS_ROOT / "fixtures" / "a11y_pass_sample.json").read_text(encoding="utf-8"))
    missing_motion = dict(sample)
    missing_motion.pop("reduced_motion")
    mm_data = run_a11y_gates(missing_motion)["facets"]["a11y_gates"]["data"]
    assert mm_data["gate_passed"] is False
    assert mm_data["reduced_motion"]["violations"][0]["code"] == "motion_missing_section"

    null_kb = dict(sample, keyboard=None)
    nk_data = run_a11y_gates(null_kb)["facets"]["a11y_gates"]["data"]
    assert nk_data["gate_passed"] is False
    assert nk_data["keyboard"]["violations"][0]["code"] == "kb_missing_section"

    # Zero animations IS allowed when prefers_reduced_motion_media_query is explicitly true
    static_ok = dict(sample, reduced_motion={"animations": [], "prefers_reduced_motion_media_query": True})
    assert run_a11y_gates(static_ok)["facets"]["a11y_gates"]["data"]["gate_passed"] is True


def test_non_finite_numbers_fail_closed() -> None:
    touch_nan = check_touch_targets({"targets": [{"id": "nan-w", "width_px": float("nan"), "height_px": 44}]})
    assert touch_nan["gate_passed"] is False
    assert touch_nan["violations"][0]["code"] == "touch_invalid_dimensions"

    touch_inf = check_touch_targets({"targets": [{"id": "inf-h", "width_px": 44, "height_px": float("inf"), "spacing_px": float("nan")}]})
    assert touch_inf["gate_passed"] is False
    assert touch_inf["violations"][0]["code"] == "touch_invalid_dimensions"

    touch_inf_space = check_touch_targets({"targets": [{"id": "inf-s", "width_px": 44, "height_px": 44, "spacing_px": float("inf")}]})
    assert touch_inf_space["gate_passed"] is False
    assert touch_inf_space["violations"][0]["code"] == "touch_invalid_spacing"

    motion_nan_dur = check_reduced_motion({"animations": [{"id": "d-nan", "duration_ms": float("nan"), "respects_reduced_motion": True}]})
    assert motion_nan_dur["gate_passed"] is False
    assert motion_nan_dur["violations"][0]["code"] == "motion_invalid_duration"

    motion_inf_flash = check_reduced_motion({"animations": [{"id": "f-inf", "duration_ms": 200, "flash_hz": float("inf"), "respects_reduced_motion": True}]})
    assert motion_inf_flash["gate_passed"] is False
    assert motion_inf_flash["violations"][0]["code"] == "motion_invalid_flash_hz"

    motion_nan_flash = check_reduced_motion({"animations": [{"id": "f-nan", "duration_ms": 200, "flash_hz": float("nan"), "respects_reduced_motion": True}]})
    assert motion_nan_flash["gate_passed"] is False
    assert motion_nan_flash["violations"][0]["code"] == "motion_invalid_flash_hz"


def test_string_booleans_never_coerce_truthy_and_missing_focus_visible_fails() -> None:
    # String "false" for disabled must NOT skip keyboard checks (and fails kb_invalid_bool)
    kb_str_disabled = check_keyboard({"controls": [{"id": "b1", "tag": "div", "disabled": "false"}]})
    assert kb_str_disabled["gate_passed"] is False
    codes = {v["code"] for v in kb_str_disabled["violations"]}
    assert {"kb_invalid_bool", "kb_not_focusable", "kb_missing_focus_visible"}.issubset(codes)

    # Missing focus_visible on enabled native button must fail closed
    kb_missing_fv = check_keyboard({"controls": [{"id": "b2", "tag": "button", "keys": ["Enter", "Space"]}]})
    assert kb_missing_fv["gate_passed"] is False
    assert kb_missing_fv["violations"][0]["code"] == "kb_missing_focus_visible"

    # String "false" for essential / prefers_reduced_motion_media_query / fallback must fail closed
    motion_str_bools = check_reduced_motion({
        "prefers_reduced_motion_media_query": "false",
        "animations": [
            {"id": "a1", "duration_ms": 300, "essential": "false", "respects_reduced_motion": "false", "reduced_motion_fallback": "false"},
        ],
    })
    assert motion_str_bools["gate_passed"] is False
    mcodes = {v["code"] for v in motion_str_bools["violations"]}
    assert {"motion_invalid_bool", "motion_unguarded_animation"}.issubset(mcodes)

    # String "true" is also rejected as non-boolean
    motion_str_true = check_reduced_motion({
        "prefers_reduced_motion_media_query": "true",
        "animations": [],
    })
    assert motion_str_true["gate_passed"] is False
    assert {"motion_invalid_bool", "motion_empty_section"}.issubset({v["code"] for v in motion_str_true["violations"]})
