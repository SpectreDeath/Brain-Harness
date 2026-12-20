"""Tests for chunk 6 §B group 1 items (#20 mypy ratchet, #21 dock parser, #27 fixture disclosure)."""

from __future__ import annotations

import json
from pathlib import Path

from _compose.dock_validate import validate_harness_dock
from _compose.io_guard import discover_harness_dirs
from scripts.check_fixture_disclosure import check_disclosure
from scripts.compose_mypy_ratchet import compare_counts, run_ratchet

_ROOT = Path(__file__).resolve().parent.parent


def test_shared_dock_validator_passes_all_28_harnesses() -> None:
    harnesses = discover_harness_dirs(_ROOT, require_non_empty=True)
    assert len(harnesses) == 28
    failures = []
    for hdir in harnesses:
        res = validate_harness_dock(hdir, check_entrypoints=True)
        if not res["valid"]:
            failures.append((hdir.name, res["errors"]))
    assert not failures, f"Dock validation failures: {failures}"


def test_shared_dock_validator_handles_reordered_quoted_yaml_and_catches_missing_script(tmp_path: Path) -> None:
    hdir = tmp_path / "harness-demo"
    (hdir / "_tools").mkdir(parents=True)
    (hdir / "_tools" / "real_cli.py").write_text("print('ok')\n", encoding="utf-8")
    (hdir / "microkernel.json").write_text(
        json.dumps({"snap_protocol": {"requires": ["json/any"], "provides": ["bundle/2"]}}),
        encoding="utf-8",
    )
    # Reordered keys + quoted YAML scalars + valid entrypoint
    (hdir / "dock.yaml").write_text(
        "version: '1.0'\n"
        "entrypoints:\n"
        "  'run':\n"
        "    steps:\n"
        "      - command: 'python _tools/real_cli.py --help'\n"
        "ports:\n"
        '  "provides":\n'
        '    - "bundle/2"\n'
        "  'requires': ['json/any']\n"
        "name: 'harness-demo'\n",
        encoding="utf-8",
    )
    ok = validate_harness_dock(hdir, check_entrypoints=True)
    assert ok["valid"] is True, ok

    # Missing entrypoint script fails closed
    (hdir / "dock.yaml").write_text(
        "ports:\n  requires:\n    - json/any\n  provides:\n    - bundle/2\n"
        "entrypoints:\n  bad:\n    steps:\n      - command: python _tools/does_not_exist.py\n",
        encoding="utf-8",
    )
    bad = validate_harness_dock(hdir, check_entrypoints=True)
    assert bad["valid"] is False
    assert "_tools/does_not_exist.py" in bad["missing_scripts"]


def test_fixture_disclosure_guard_rejects_undisclosed_eval_fixture_edit() -> None:
    ok_none, _ = check_disclosure(["README.md", "_compose/catalog.py"], "docs: update readme")
    assert ok_none is True

    ok_bad, detail = check_disclosure(["harness-skill-factory/fixtures/eval_case.json"], "chore: bump sample")
    assert ok_bad is False
    assert "Fixture-Change:" in detail

    ok_good, _ = check_disclosure(
        ["harness-skill-factory/fixtures/eval_case.json"],
        "chore: adjust eval sample\n\nFixture-Change: increased n=20 -> n=30",
    )
    assert ok_good is True


def test_compose_mypy_ratchet_fails_on_new_error(tmp_path: Path) -> None:
    bp = tmp_path / "mypy_compose.json"
    bp.write_text(json.dumps({"_compose/a.py::arg-type": 1}), encoding="utf-8")
    assert run_ratchet({"_compose/a.py::arg-type": 1}, bp) == 0
    assert run_ratchet({"_compose/a.py::arg-type": 2}, bp) == 1
    assert run_ratchet({"_compose/a.py::arg-type": 1, "_compose/b.py::misc": 1}, bp) == 1
    reg, imp = compare_counts({"_compose/a.py::arg-type": 0}, {"_compose/a.py::arg-type": 1})
    assert reg == [] and len(imp) == 1
