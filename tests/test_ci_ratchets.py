"""Unit tests verifying CI Ruff and Mypy ratchet scripts fail on new violations."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.ci_ratchets import (  # noqa: E402
    _run_ratchet,
    collect_mypy_src_harness,
    collect_ruff_f401_f841,
    compare_counts,
    main,
    parse_mypy_output,
    parse_ruff_output,
)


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
    ruff_data = json.loads((_REPO_ROOT / ".ci" / "ruff_f401_f841_baseline.json").read_text(encoding="utf-8"))
    for banned in (".spawns/", ".compose_runs/", "kilo-results/"):
        assert not any(k.startswith(banned) for k in ruff_data), f"Untracked prefix in ruff baseline: {banned}"


@pytest.mark.unit
def test_parse_ruff_output_fails_closed_and_filters_untracked(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        parse_ruff_output("", 2, root=tmp_path)
    with pytest.raises(RuntimeError):
        parse_ruff_output("", 0, root=tmp_path)
    with pytest.raises(RuntimeError):
        parse_ruff_output("not-json", 1, root=tmp_path)
    with pytest.raises(RuntimeError):
        parse_ruff_output("{}", 0, root=tmp_path)
    with pytest.raises(RuntimeError):
        parse_ruff_output("[]", 1, root=tmp_path)
    with pytest.raises(RuntimeError):
        parse_ruff_output('[{"filename": "a.py"}]', 1, root=tmp_path)

    payload = json.dumps(
        [
            {"filename": str(tmp_path / "src" / "tracked.py"), "code": "F401"},
            {"filename": str(tmp_path / ".spawns" / "scratch.py"), "code": "F401"},
        ]
    )
    parsed = parse_ruff_output(payload, 1, root=tmp_path, tracked_files={"src/tracked.py"})
    assert parsed == {"src/tracked.py::F401": 1}


@pytest.mark.unit
def test_parse_mypy_output_fails_closed() -> None:
    with pytest.raises(RuntimeError):
        parse_mypy_output("", 2)
    with pytest.raises(RuntimeError):
        parse_mypy_output("", 1)
    with pytest.raises(RuntimeError):
        parse_mypy_output("mypy crashed before checking", 1)
    assert parse_mypy_output("", 0) == {}
    assert parse_mypy_output("src/a.py:10: error: Boom  [arg-type]\n", 1) == {"src/a.py::arg-type": 1}


@pytest.mark.unit
def test_collect_and_main_fail_closed_on_tool_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import subprocess

    class _BadProc:
        returncode = 2
        stdout = ""
        stderr = b"tool failure"

    monkeypatch.setattr("scripts.ci_ratchets._git_tracked_files", lambda root: {"src/a.py"})
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: _BadProc())

    with pytest.raises(RuntimeError):
        collect_ruff_f401_f841(tmp_path)
    with pytest.raises(RuntimeError):
        collect_mypy_src_harness(tmp_path)
    assert main(["ruff"]) == 2
    assert main(["mypy"]) == 2

    def _raise_missing(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("binary missing")

    monkeypatch.setattr(subprocess, "run", _raise_missing)
    with pytest.raises(RuntimeError):
        collect_ruff_f401_f841(tmp_path)
    with pytest.raises(RuntimeError):
        collect_mypy_src_harness(tmp_path)
