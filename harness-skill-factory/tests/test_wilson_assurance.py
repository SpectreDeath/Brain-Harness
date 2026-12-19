"""Unit tests for skf_core.wilson_assurance exact Wilson CI and uplift gates."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from skf_core.io_guard import TargetFailure  # noqa: E402
from skf_core.wilson_assurance import evaluate_wilson_uplift, wilson_ci_95  # noqa: E402


def test_wilson_ci_95_bounds_and_invalid_inputs() -> None:
    rate, lo, hi = wilson_ci_95(9, 10)
    assert rate == 0.9
    assert 0.5 < lo < rate < hi <= 1.0

    with pytest.raises(TargetFailure):
        wilson_ci_95(0, 0)
    with pytest.raises(TargetFailure):
        wilson_ci_95(11, 10)


def test_evaluate_wilson_uplift_pass_and_fail() -> None:
    env_pass = evaluate_wilson_uplift(
        skill_name="skill-a",
        baseline_passed=5,
        baseline_total=20,
        candidate_passed=18,
        candidate_total=20,
        min_uplift=0.2,
    )
    assert env_pass["facets"]["wilson_assurance"]["data"]["pass_gate"] is True

    env_fail = evaluate_wilson_uplift(
        skill_name="skill-b",
        baseline_passed=10,
        baseline_total=20,
        candidate_passed=10,
        candidate_total=20,
        min_uplift=0.1,
    )
    assert env_fail["facets"]["wilson_assurance"]["data"]["pass_gate"] is False

    # Overlapping CIs with large point uplift still have non_overlapping_improvement=False
    env_overlap = evaluate_wilson_uplift(
        skill_name="skill-c",
        baseline_passed=5,
        baseline_total=10,
        candidate_passed=7,
        candidate_total=10,
        min_uplift=0.1,
    )
    assert env_overlap["facets"]["wilson_assurance"]["data"]["non_overlapping_ci"] is False
    assert env_overlap["facets"]["wilson_assurance"]["data"]["pass_gate"] is False
