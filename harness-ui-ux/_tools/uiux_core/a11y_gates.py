"""Pure-stdlib accessibility gates (touch targets, keyboard, reduced motion) that fail on violations."""

from __future__ import annotations

import math
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure

MIN_TOUCH_AA_PX = 24
MIN_TOUCH_STRICT_PX = 44
MAX_FLASH_HZ = 3.0

_NATIVE_INTERACTIVE_TAGS = frozenset({"button", "a", "input", "select", "textarea", "summary"})
_OVERLAY_ROLES = frozenset({"dialog", "alertdialog", "menu", "popover"})
_COMPOSITE_ROLES = frozenset({"tablist", "listbox", "menu", "combobox"})


def _is_number(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val)


def _require_bool(obj: dict[str, Any], key: str, *, default: bool = False) -> tuple[bool, bool]:
    """Return (value, is_valid); reject strings or non-bool values instead of truthy coercion."""
    if key not in obj:
        return default, True
    val = obj[key]
    if isinstance(val, bool):
        return val, True
    return False, False


def _valid_reduced_motion_fallback(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    return val.strip().lower() not in {"", "false", "none", "null", "0"}


def check_touch_targets(spec: dict[str, Any], *, strict: bool = False) -> dict[str, Any]:
    """Gate minimum hit-area dimensions and optional spacing for interactive targets."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "touch_targets spec must be a JSON object", operation="check_touch_targets")
    targets = spec.get("targets")
    if not isinstance(targets, list):
        raise TargetFailure("malformed", "touch_targets.targets must be a list", operation="check_touch_targets")

    floor = MIN_TOUCH_STRICT_PX if strict else MIN_TOUCH_AA_PX
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not targets:
        violations.append({
            "code": "touch_empty_targets",
            "message": "touch_targets.targets is empty; cannot pass gate with zero checked targets",
        })

    for idx, tgt in enumerate(targets):
        if not isinstance(tgt, dict):
            violations.append({"code": "touch_malformed_target", "index": idx, "message": "Target entry must be an object"})
            continue
        tid = str(tgt.get("id") or f"target-{idx}")
        w = tgt.get("width_px")
        h = tgt.get("height_px")
        if not _is_number(w) or not _is_number(h):
            code = "touch_invalid_dimensions" if (isinstance(w, (int, float)) or isinstance(h, (int, float))) and not (isinstance(w, bool) or isinstance(h, bool)) else "touch_missing_dimensions"
            violations.append({
                "code": code,
                "target_id": tid,
                "message": f"Target {tid!r} missing finite numeric width_px/height_px",
            })
            continue
        if w <= 0 or h <= 0:
            violations.append({
                "code": "touch_invalid_dimensions",
                "target_id": tid,
                "width_px": w,
                "height_px": h,
                "message": f"Target {tid!r} dimensions must be positive (got {w}x{h}px)",
            })
            continue
        spacing = tgt.get("spacing_px")
        if w < floor or h < floor:
            violations.append({
                "code": "touch_target_too_small",
                "target_id": tid,
                "width_px": w,
                "height_px": h,
                "required_px": floor,
                "message": f"Target {tid!r} is {w}x{h}px, below required {floor}x{floor}px minimum",
            })
        elif not strict and (w < MIN_TOUCH_STRICT_PX or h < MIN_TOUCH_STRICT_PX):
            warnings.append({
                "code": "touch_target_below_recommended",
                "target_id": tid,
                "width_px": w,
                "height_px": h,
                "recommended_px": MIN_TOUCH_STRICT_PX,
                "message": f"Target {tid!r} passes {MIN_TOUCH_AA_PX}px AA floor but is below recommended {MIN_TOUCH_STRICT_PX}px",
            })
        if spacing is not None:
            if not _is_number(spacing) or spacing < 0:
                violations.append({
                    "code": "touch_invalid_spacing",
                    "target_id": tid,
                    "spacing_px": spacing if _is_number(spacing) else str(spacing),
                    "message": f"Target {tid!r} spacing_px must be a finite non-negative number",
                })
            elif spacing < 8:
                warnings.append({
                    "code": "touch_spacing_tight",
                    "target_id": tid,
                    "spacing_px": spacing,
                    "message": f"Target {tid!r} spacing {spacing}px is under recommended 8px",
                })

    return {
        "gate": "touch_targets",
        "strict": strict,
        "required_min_px": floor,
        "checked_count": len(targets),
        "gate_passed": len(violations) == 0,
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "violations": violations,
        "warnings": warnings,
    }


def check_keyboard(spec: dict[str, Any]) -> dict[str, Any]:
    """Gate focusability, tabindex hygiene, escape/exit paths, focus-visible, and composite key support."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "keyboard spec must be a JSON object", operation="check_keyboard")
    controls = spec.get("controls")
    if not isinstance(controls, list):
        raise TargetFailure("malformed", "keyboard.controls must be a list", operation="check_keyboard")

    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not controls:
        violations.append({
            "code": "kb_empty_controls",
            "message": "keyboard.controls is empty; cannot pass gate with zero checked controls",
        })

    for idx, ctrl in enumerate(controls):
        if not isinstance(ctrl, dict):
            violations.append({"code": "kb_malformed_control", "index": idx, "message": "Control entry must be an object"})
            continue
        cid = str(ctrl.get("id") or f"control-{idx}")
        tag = str(ctrl.get("tag") or "").lower()
        role = str(ctrl.get("role") or "").lower()
        native = tag in _NATIVE_INTERACTIVE_TAGS
        tabindex = ctrl.get("tabindex")
        disabled, ok = _require_bool(ctrl, "disabled", default=False)
        if not ok:
            violations.append({
                "code": "kb_invalid_bool",
                "control_id": cid,
                "field": "disabled",
                "message": f"Control {cid!r} field 'disabled' must be a JSON boolean",
            })
        focusable_flag, ok = _require_bool(ctrl, "focusable", default=False)
        if not ok:
            violations.append({
                "code": "kb_invalid_bool",
                "control_id": cid,
                "field": "focusable",
                "message": f"Control {cid!r} field 'focusable' must be a JSON boolean",
            })
        has_click, ok = _require_bool(ctrl, "has_click_handler", default=False)
        if not ok:
            violations.append({
                "code": "kb_invalid_bool",
                "control_id": cid,
                "field": "has_click_handler",
                "message": f"Control {cid!r} field 'has_click_handler' must be a JSON boolean",
            })
        traps_focus, ok = _require_bool(ctrl, "traps_focus", default=False)
        if not ok:
            violations.append({
                "code": "kb_invalid_bool",
                "control_id": cid,
                "field": "traps_focus",
                "message": f"Control {cid!r} field 'traps_focus' must be a JSON boolean",
            })
        has_escape_exit, ok = _require_bool(ctrl, "has_escape_exit", default=False)
        if not ok:
            violations.append({
                "code": "kb_invalid_bool",
                "control_id": cid,
                "field": "has_escape_exit",
                "message": f"Control {cid!r} field 'has_escape_exit' must be a JSON boolean",
            })
        keys = {str(k) for k in (ctrl.get("keys") or [])}

        if tabindex is not None:
            if isinstance(tabindex, bool) or not isinstance(tabindex, int):
                violations.append({
                    "code": "kb_invalid_tabindex",
                    "control_id": cid,
                    "message": f"Control {cid!r} tabindex must be an integer",
                })
            elif tabindex > 0:
                violations.append({
                    "code": "kb_positive_tabindex",
                    "control_id": cid,
                    "tabindex": tabindex,
                    "message": f"Control {cid!r} uses positive tabindex={tabindex} which breaks natural focus order",
                })

        if not disabled:
            focusable = native or (isinstance(tabindex, int) and not isinstance(tabindex, bool) and tabindex >= 0) or focusable_flag
            if not focusable:
                violations.append({
                    "code": "kb_not_focusable",
                    "control_id": cid,
                    "message": f"Interactive control {cid!r} ({tag or role or 'unknown'}) is not keyboard focusable",
                })
            if not native and has_click and not ({"Enter", "Space"} & keys):
                violations.append({
                    "code": "kb_missing_activation_key",
                    "control_id": cid,
                    "message": f"Non-native clickable control {cid!r} missing Enter/Space keyboard activation",
                })
            focus_visible_val, fv_ok = _require_bool(ctrl, "focus_visible", default=False)
            if not fv_ok:
                violations.append({
                    "code": "kb_invalid_bool",
                    "control_id": cid,
                    "field": "focus_visible",
                    "message": f"Control {cid!r} field 'focus_visible' must be a JSON boolean",
                })
            if not focus_visible_val:
                violations.append({
                    "code": "kb_missing_focus_visible",
                    "control_id": cid,
                    "message": f"Control {cid!r} must explicitly declare focus_visible: true",
                })

        if role in _OVERLAY_ROLES:
            if traps_focus and not has_escape_exit:
                violations.append({
                    "code": "kb_keyboard_trap",
                    "control_id": cid,
                    "role": role,
                    "message": f"Overlay {cid!r} ({role}) traps focus without an Escape/exit path",
                })
            if role in {"dialog", "alertdialog"} and "Escape" not in keys and not has_escape_exit:
                violations.append({
                    "code": "kb_missing_escape",
                    "control_id": cid,
                    "role": role,
                    "message": f"Dialog {cid!r} must support Escape dismissal",
                })

        if role in _COMPOSITE_ROLES:
            arrow_keys = {"ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"}
            if not (arrow_keys & keys):
                violations.append({
                    "code": "kb_missing_arrow_navigation",
                    "control_id": cid,
                    "role": role,
                    "message": f"Composite widget {cid!r} ({role}) missing arrow-key navigation",
                })

        if not native and not role:
            warnings.append({
                "code": "kb_missing_role",
                "control_id": cid,
                "message": f"Non-native control {cid!r} does not declare an explicit ARIA role",
            })

    return {
        "gate": "keyboard",
        "checked_count": len(controls),
        "gate_passed": len(violations) == 0,
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "violations": violations,
        "warnings": warnings,
    }


def check_reduced_motion(spec: dict[str, Any]) -> dict[str, Any]:
    """Gate prefers-reduced-motion compliance and reject flashing (>3Hz) or unguarded motion."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "reduced_motion spec must be a JSON object", operation="check_reduced_motion")
    animations = spec.get("animations")
    if not isinstance(animations, list):
        raise TargetFailure("malformed", "reduced_motion.animations must be a list", operation="check_reduced_motion")
    global_opt_in, opt_in_ok = _require_bool(spec, "prefers_reduced_motion_media_query", default=False)

    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not opt_in_ok:
        violations.append({
            "code": "motion_invalid_bool",
            "field": "prefers_reduced_motion_media_query",
            "message": "prefers_reduced_motion_media_query must be a JSON boolean",
        })

    if not animations and not global_opt_in:
        violations.append({
            "code": "motion_empty_section",
            "message": "reduced_motion declares zero animations and no prefers_reduced_motion_media_query opt-in",
        })

    for idx, anim in enumerate(animations):
        if not isinstance(anim, dict):
            violations.append({"code": "motion_malformed_entry", "index": idx, "message": "Animation entry must be an object"})
            continue
        aid = str(anim.get("id") or f"anim-{idx}")
        duration_ms = anim.get("duration_ms", 0)
        if not _is_number(duration_ms) or duration_ms < 0:
            violations.append({
                "code": "motion_invalid_duration",
                "animation_id": aid,
                "message": f"Animation {aid!r} duration_ms must be a finite non-negative number",
            })
            continue
        flash_hz = anim.get("flash_hz")
        if flash_hz is not None:
            if not _is_number(flash_hz) or flash_hz < 0:
                violations.append({
                    "code": "motion_invalid_flash_hz",
                    "animation_id": aid,
                    "message": f"Animation {aid!r} flash_hz must be a finite non-negative number",
                })
            elif flash_hz > MAX_FLASH_HZ:
                violations.append({
                    "code": "motion_seizure_flash_rate",
                    "animation_id": aid,
                    "flash_hz": flash_hz,
                    "max_hz": MAX_FLASH_HZ,
                    "message": f"Animation {aid!r} flashes at {flash_hz}Hz, exceeding {MAX_FLASH_HZ}Hz limit",
                })

        essential, ok = _require_bool(anim, "essential", default=False)
        if not ok:
            violations.append({
                "code": "motion_invalid_bool",
                "animation_id": aid,
                "field": "essential",
                "message": f"Animation {aid!r} field 'essential' must be a JSON boolean",
            })
        respects_flag, ok = _require_bool(anim, "respects_reduced_motion", default=False)
        if not ok:
            violations.append({
                "code": "motion_invalid_bool",
                "animation_id": aid,
                "field": "respects_reduced_motion",
                "message": f"Animation {aid!r} field 'respects_reduced_motion' must be a JSON boolean",
            })
        is_infinite, ok = _require_bool(anim, "infinite", default=False)
        if not ok:
            violations.append({
                "code": "motion_invalid_bool",
                "animation_id": aid,
                "field": "infinite",
                "message": f"Animation {aid!r} field 'infinite' must be a JSON boolean",
            })
        pausable, ok = _require_bool(anim, "pausable", default=False)
        if not ok:
            violations.append({
                "code": "motion_invalid_bool",
                "animation_id": aid,
                "field": "pausable",
                "message": f"Animation {aid!r} field 'pausable' must be a JSON boolean",
            })
        respects = respects_flag or _valid_reduced_motion_fallback(anim.get("reduced_motion_fallback"))

        if duration_ms > 0 and not essential and not respects and not global_opt_in:
            violations.append({
                "code": "motion_unguarded_animation",
                "animation_id": aid,
                "duration_ms": duration_ms,
                "message": f"Non-essential animation {aid!r} ({duration_ms}ms) lacks prefers-reduced-motion handling",
            })
        if is_infinite and not essential and not respects and not pausable:
            violations.append({
                "code": "motion_infinite_unguarded",
                "animation_id": aid,
                "message": f"Infinite animation {aid!r} must respect reduced motion or be pausable",
            })
        if duration_ms > 5000 and not essential:
            warnings.append({
                "code": "motion_long_duration",
                "animation_id": aid,
                "duration_ms": duration_ms,
                "message": f"Animation {aid!r} lasts {duration_ms}ms (>5000ms); verify pause/hide control",
            })

    if animations and not global_opt_in:
        warnings.append({
            "code": "motion_missing_global_media_query",
            "message": "No stylesheet-level prefers-reduced-motion: reduce media query declared",
        })

    return {
        "gate": "reduced_motion",
        "prefers_reduced_motion_media_query": global_opt_in,
        "checked_count": len(animations),
        "gate_passed": len(violations) == 0,
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "violations": violations,
        "warnings": warnings,
    }


def _missing_section_result(gate: str, code: str, message: str, *, strict: bool | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "gate": gate,
        "checked_count": 0,
        "gate_passed": False,
        "violation_count": 1,
        "warning_count": 0,
        "violations": [{"code": code, "message": message}],
        "warnings": [],
    }
    if strict is not None:
        res["strict"] = strict
        res["required_min_px"] = MIN_TOUCH_STRICT_PX if strict else MIN_TOUCH_AA_PX
    return res


def run_a11y_gates(
    spec: dict[str, Any],
    *,
    strict: bool = False,
    target_path: str = "<inline>",
) -> dict[str, Any]:
    """Run touch-target, keyboard, and reduced-motion gates and seal into ev:<sha256> envelope.

    Fails closed when any required section is missing, null, non-dict, or empty.
    """
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "a11y spec must be a JSON object", operation="run_a11y_gates")

    raw_touch = spec.get("touch_targets")
    if not isinstance(raw_touch, dict) or not raw_touch or "targets" not in raw_touch:
        touch = _missing_section_result(
            "touch_targets",
            "touch_missing_section",
            "Missing or empty 'touch_targets' section with 'targets' list",
            strict=strict,
        )
    else:
        touch = check_touch_targets(raw_touch, strict=strict)

    raw_kb = spec.get("keyboard")
    if not isinstance(raw_kb, dict) or not raw_kb or "controls" not in raw_kb:
        keyboard = _missing_section_result(
            "keyboard",
            "kb_missing_section",
            "Missing or empty 'keyboard' section with 'controls' list",
        )
    else:
        keyboard = check_keyboard(raw_kb)

    raw_motion = spec.get("reduced_motion")
    if not isinstance(raw_motion, dict) or not raw_motion or "animations" not in raw_motion:
        motion = _missing_section_result(
            "reduced_motion",
            "motion_missing_section",
            "Missing or empty 'reduced_motion' section with 'animations' list",
        )
    else:
        motion = check_reduced_motion(raw_motion)
    gates = [touch, keyboard, motion]
    total_violations = sum(g["violation_count"] for g in gates)
    total_warnings = sum(g["warning_count"] for g in gates)
    gate_passed = all(g["gate_passed"] for g in gates)
    summary = {
        "name": str(spec.get("name") or "ui-surface"),
        "strict": strict,
        "gate_passed": gate_passed,
        "total_violations": total_violations,
        "total_warnings": total_warnings,
        "touch_targets": touch,
        "keyboard": keyboard,
        "reduced_motion": motion,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="a11y_gate_report",
        facets={"a11y_gates": {"data": summary}},
    )
