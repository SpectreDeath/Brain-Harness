"""Tests for Meta-Harness trace preservation and deterministic stdout JSON salvage in _compose/dag_runner.py."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import _parse_step_stdout_json, run_recipe  # noqa: E402
from _compose.snap_memory import load_snap_memory  # noqa: E402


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


def test_shared_icm_scripts_have_zero_drift() -> None:
    for script_name in ("icm_index.py", "icm_links.py", "icm_quotes.py", "icm_viz.py"):
        paths = sorted(REPO_ROOT.glob(f"harness-*/.agents/skills/*/scripts/{script_name}"))
        assert len(paths) == 25, f"Expected 25 copies of {script_name}, got {len(paths)}"
        digests = {hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        assert len(digests) == 1, f"{script_name} drifted across harnesses: {len(digests)} distinct hashes"


def test_all_26_harnesses_covered_by_executable_recipes(tmp_path: Path) -> None:
    runner = CliRunner()
    recipe_files = sorted((REPO_ROOT / "recipes").glob("*.json"))
    assert len(recipe_files) >= 12

    all_harnesses = {p.name for p in REPO_ROOT.iterdir() if p.is_dir() and p.name.startswith("harness-")}
    covered: set[str] = set()
    for rf in recipe_files:
        doc = json.loads(rf.read_text(encoding="utf-8"))
        for st in doc.get("steps") or []:
            covered.add(str(st["harness"]))
        vres = runner.invoke(compose_cli.cli, ["validate-recipe", str(rf)])
        assert vres.exit_code == 0, vres.output
        assert json.loads(vres.output)["valid"] is True

    assert covered == all_harnesses, f"Uncovered harnesses: {sorted(all_harnesses - covered)}"

    # Live execution check on the 4 new multi-harness recipes + --record-memory loop
    mem_file = tmp_path / "snap_memory.json"
    for idx, name in enumerate(
        (
            "code_arch_kpd_docs_chain.json",
            "memory_literature_ont_audit.json",
            "agent_governance_eval_loop.json",
            "electronics_hardware_ont_chain.json",
            "ml_interface_kg_audit.json",
            "portal_hub_data_kg_pipeline.json",
            "dynamic_ontology_acme_loop.json",
            "peer_to_peer_typed_mesh.json",
        ),
        start=1,
    ):
        run_dir = tmp_path / f"new_run_{idx}"
        rec_out = tmp_path / f"receipt_{idx}.json"
        args = [
            "run",
            str(REPO_ROOT / "recipes" / name),
            "--run-dir",
            str(run_dir),
            "--detail",
            "complete",
            "-o",
            str(rec_out),
        ]
        if idx == 1:
            args.extend(["--record-memory", "--memory-file", str(mem_file)])
        res = runner.invoke(compose_cli.cli, args)
        assert res.exit_code == 0, f"{name} failed: {res.output}"
        receipt = json.loads(rec_out.read_text(encoding="utf-8"))
        assert receipt["receipt_id"].startswith("compb:")
        assert all(s["returncode"] == 0 for s in receipt["steps"])

    mem_doc = load_snap_memory(mem_file)
    assert mem_doc["episode_count"] == 1
    assert "harness-kernel-plugin-dev" in mem_doc["episodes"][0]["harness_chain"]
