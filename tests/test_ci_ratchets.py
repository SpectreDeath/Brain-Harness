"""Unit tests verifying CI Ruff and Mypy ratchet scripts fail on new violations."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.ci_ratchets import _run_ratchet, compare_counts  # noqa: E402


@pytest.mark.unit
def test_compare_counts_detects_new_and_increased_violations() -> None:
    baseline = {"src/a.py::F401": 2, "src/b.py::F841": 1}
    # Same -> clean
    reg, imp = compare_counts(baseline, baseline)
    assert reg == [] and imp == []

    # Improved -> allowed and reported
    reg, imp = compare_counts({"src/a.py::F401": 1, "src/b.py::F841": 1}, baseline)
    assert reg == []
    assert len(imp) == 1

    # New key outside baseline -> fails
    reg, _ = compare_counts({**baseline, "src/new.py::F401": 1}, baseline)
    assert len(reg) == 1 and "src/new.py::F401" in reg[0]

    # Count increased even if another file decreased -> still fails (per-file ratchet)
    reg, imp = compare_counts({"src/a.py::F401": 3, "src/b.py::F841": 0}, baseline)
    assert len(reg) == 1 and "src/a.py::F401" in reg[0]
    assert len(imp) == 1


@pytest.mark.unit
def test_run_ratchet_returns_nonzero_on_regression(tmp_path: Path) -> None:
    bp = tmp_path / "baseline.json"
    bp.write_text(json.dumps({"src/x.py::no-any-return": 1}), encoding="utf-8")
    assert _run_ratchet("mypy", {"src/x.py::no-any-return": 1}, bp) == 0
    assert _run_ratchet("mypy", {"src/x.py::no-any-return": 2}, bp) == 1
    assert _run_ratchet("mypy", {"src/x.py::no-any-return": 1, "src/other.py::arg-type": 1}, bp) == 1
    assert _run_ratchet("mypy", {}, tmp_path / "missing.json") == 2


@pytest.mark.unit
def test_baseline_files_present_and_well_formed() -> None:
    for fname in ("ruff_f401_f841_baseline.json", "mypy_src_harness_baseline.json"):
        bp = _REPO_ROOT / ".ci" / fname
        assert bp.is_file(), f"Missing baseline: {bp}"
        data = json.loads(bp.read_text(encoding="utf-8"))
        assert isinstance(data, dict) and data
        assert all(isinstance(k, str) and "::" in k and isinstance(v, int) and v > 0 for k, v in data.items())
