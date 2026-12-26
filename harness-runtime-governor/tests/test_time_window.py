"""Tests for gov_core time_window adapter and CARD parity (Item 1)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = HARNESS_ROOT.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import (  # noqa: E402
    TIME_WINDOW_BOUND_SCHEMA,
    TargetFailure,
    compile_time_window_checked,
    evaluate_time_window_checked,
    verify_time_window_checked,
)


def test_gov_core_time_window_adapter_and_failure_mapping() -> None:
    raw = {
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-gov-1",
        "label": "Subject-1",
        "timezone": "UTC",
        "authorized_windows": [
            {"kind": "absolute", "start": "2026-12-26T09:00:00Z", "end": "2026-12-26T17:00:00Z", "label": "day"}
        ],
        "blackout_windows": [],
    }
    compiled = compile_time_window_checked(raw)
    assert verify_time_window_checked(compiled)["bound_hash"] == compiled["bound_hash"]

    dec = evaluate_time_window_checked("model_gateway", compiled, as_of="2026-12-26T10:00:00Z")
    assert dec["verdict"] == "inside_authorized"
    assert dec["absence_claimable"] is False

    dec_none = evaluate_time_window_checked("model_gateway", None, as_of="2026-12-26T10:00:00Z")
    assert dec_none["verdict"] == "unknown"
    assert dec_none["absence_claimable"] is False

    with pytest.raises(TargetFailure) as exc:
        compile_time_window_checked({**raw, "ignore_blackout": True})
    assert exc.value.failure_kind == "malformed"


def test_card_copies_identical_time_window_item1() -> None:
    src = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    mirror = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert src == mirror
    assert "Time-window bounds scope (`time_window`, `verify-time-window`)" in src
