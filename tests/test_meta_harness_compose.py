"""Tests for Meta-Harness trace preservation and deterministic stdout JSON salvage in _compose/dag_runner.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import _parse_step_stdout_json, run_recipe  # noqa: E402


def test_parse_step_stdout_json_salvages_chatter_and_fences() -> None:
    noisy = "WARNING: initializing engine...\n```json\n{\"ok\": true, \"count\": 3}\n```\n"
    assert _parse_step_stdout_json(noisy, step_id="s1") == {"ok": True, "count": 3}

    prefixed = "Notice: loaded config\n{\"status\": \"ok\"}\n"
    assert _parse_step_stdout_json(prefixed, step_id="s2") == {"status": "ok"}


def test_run_recipe_archives_step_meta_and_stderr(tmp_path: Path) -> None:
    recipe_path = tmp_path / "noisy_recipe.json"
    recipe_path.write_text(
        json.dumps({
            "schema": "compose_core.recipe/1",
            "recipe_id": "meta-trace-test",
            "steps": [
                {"id": "step_one", "harness": "harness-self-evolution", "args": ["diagnose-harness", "."], "stdout_port": "json/any"}
            ],
        }),
        encoding="utf-8",
    )

    def _fake_exec(cli_path, cmd_args, workdir, env, timeout):
        del cli_path, cmd_args, workdir, env, timeout
        return 0, "debug line\n{\"schema\": \"evo_core.envelope/1\", \"ok\": true}\n", "non-fatal stderr trace\n"

    run_dir = tmp_path / "run_out"
    cat = build_catalog(REPO_ROOT)
    receipt = run_recipe(recipe_path, workspace_root=REPO_ROOT, run_dir=run_dir, catalog=cat, executor=_fake_exec)
    assert receipt["step_count"] == 1
    step_dir = run_dir / "step_one"
    assert json.loads((step_dir / "stdout.json").read_text(encoding="utf-8"))["ok"] is True
    assert "non-fatal stderr trace" in (step_dir / "stderr.log").read_text(encoding="utf-8")
    meta = json.loads((step_dir / "step_meta.json").read_text(encoding="utf-8"))
    assert meta["harness"] == "harness-self-evolution"
    assert meta["returncode"] == 0
