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

    # Empty trailer must fail closed (including when followed by another commit message line)
    ok_empty, _ = check_disclosure(
        ["harness-skill-factory/fixtures/eval_case.json"],
        "chore: bump sample\n\nFixture-Change:   ",
    )
    assert ok_empty is False
    ok_concat, _ = check_disclosure(
        ["harness-skill-factory/fixtures/eval_case.json"],
        "chore: bump sample\n\nFixture-Change:   \nnext commit subject",
    )
    assert ok_concat is False

    ok_good, _ = check_disclosure(
        ["harness-skill-factory/fixtures/eval_case.json"],
        "chore: adjust eval sample\n\nFixture-Change: increased n=20 -> n=30",
    )
    assert ok_good is True


def test_compose_mypy_ratchet_fails_on_new_error_and_tool_error(tmp_path: Path) -> None:
    import pytest
    from scripts.compose_mypy_ratchet import parse_mypy_output

    bp = tmp_path / "mypy_compose.json"
    bp.write_text(json.dumps({"_compose/a.py::arg-type": 1}), encoding="utf-8")
    assert run_ratchet({"_compose/a.py::arg-type": 1}, bp) == 0
    assert run_ratchet({"_compose/a.py::arg-type": 2}, bp) == 1
    assert run_ratchet({"_compose/a.py::arg-type": 1, "_compose/b.py::misc": 1}, bp) == 1
    reg, imp = compare_counts({"_compose/a.py::arg-type": 0}, {"_compose/a.py::arg-type": 1})
    assert reg == [] and len(imp) == 1

    # Fail-closed on unexpected return code or empty error output
    with pytest.raises(RuntimeError):
        parse_mypy_output("", 2)
    with pytest.raises(RuntimeError):
        parse_mypy_output("", 1)


def test_directory_connection_integrity_detects_tamper(tmp_path: Path) -> None:
    import shutil
    import sys
    import pytest

    portal_tools = str(_ROOT / "harness-portal-hub" / "_tools")
    if portal_tools not in sys.path:
        sys.path.insert(0, portal_tools)
    from portal_core.connections import _dir_tree_sha256, connections_health, verify_connection
    from portal_core.io_guard import TargetFailure

    ws = tmp_path / "ws"
    ws.mkdir()
    sample = ws / "sample_dir"
    shutil.copytree(_ROOT / "harness-mind-artifact-miner" / "fixtures" / "conversations_sample", sample)
    digest = _dir_tree_sha256(sample)
    reg = {
        "schema": "portal_core.connections/1",
        "root_count": 0,
        "connection_count": 1,
        "updated_at_utc": "2026-12-20T00:00:00Z",
        "roots": [],
        "connections": [
            {
                "name": "sample-dir",
                "ref": "conn:sample-dir",
                "kind": "directory",
                "path": "sample_dir",
                "read_only": True,
                "expected_sha256": digest,
            }
        ],
    }
    (ws / "connections.json").write_text(json.dumps(reg), encoding="utf-8")

    ok = verify_connection(ws, "conn:sample-dir")
    assert ok["verified"] is True and ok["integrity_level"] == "hash-verified"
    assert connections_health(ws)["healthy"] is True

    # Tamper with one file inside the bound directory -> integrity failure & degraded health
    files = sorted(p for p in sample.rglob("*") if p.is_file())
    assert files
    files[0].write_bytes(files[0].read_bytes() + b"\n# tamper\n")
    with pytest.raises(TargetFailure) as exc_info:
        verify_connection(ws, "conn:sample-dir")
    assert exc_info.value.failure_kind == "integrity"
    health = connections_health(ws)
    assert health["healthy"] is False
    assert health["status"] == "degraded"
    assert health["failed_count"] == 1


def test_dock_validator_flow_style_ports_on_line_and_multi_item(tmp_path: Path) -> None:
    hdir = tmp_path / "harness-flow"
    (hdir / "_tools").mkdir(parents=True)
    (hdir / "_tools" / "cli.py").write_text("print('ok')\n", encoding="utf-8")
    (hdir / "microkernel.json").write_text(
        json.dumps({"snap_protocol": {"requires": ["json/any", "records/1"], "provides": ["bundle/2", "kg_triples/1"]}}),
        encoding="utf-8",
    )
    (hdir / "dock.yaml").write_text(
        "ports: {requires: ['json/any', 'records/1'], provides: [\"bundle/2\", \"kg_triples/1\"]}\n"
        "entrypoints:\n  run:\n    steps:\n      - command: python _tools/cli.py\n",
        encoding="utf-8",
    )
    res = validate_harness_dock(hdir, check_entrypoints=True)
    assert res["valid"] is True, res


def test_dag_runner_executes_conversation_reflection_recipe_with_dir_conn(tmp_path: Path) -> None:
    from _compose.dag_runner import _load_connections_map, _resolve_args, run_recipe

    conns, roots = _load_connections_map(_ROOT)
    step_conns: list[dict] = []
    args = _resolve_args(
        ["conn:mind-artifact-miner-conversations-sample"],
        {},
        tmp_path,
        root=_ROOT,
        conns_map=conns,
        roots_map=roots,
        step_conns=step_conns,
    )
    assert args
    assert step_conns[0]["sha256"] == conns["conn:mind-artifact-miner-conversations-sample"]["expected_sha256"]

    recipe = json.loads((_ROOT / "recipes" / "conversation_reflection_ontology_loop.json").read_text(encoding="utf-8"))
    run_dir = tmp_path / "recipe_run"
    receipt = run_recipe(recipe, workspace_root=_ROOT, run_dir=run_dir)
    assert receipt["receipt_id"].startswith("compb:")
    assert receipt["step_count"] == len(recipe["steps"])
