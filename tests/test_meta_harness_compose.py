"""Tests for Meta-Harness trace preservation and deterministic stdout JSON salvage in _compose/dag_runner.py."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import _parse_step_stdout_json, inspect_receipt, parse_step_stdout_json, run_recipe, validate_recipe  # noqa: E402
from _compose.decision_engine import DecisionConfig, decide_landscape  # noqa: E402
from _compose.ports import verify_artifact_schema  # noqa: E402
from _compose.snap_memory import load_snap_memory  # noqa: E402


def test_parse_step_stdout_json_salvages_chatter_and_fences() -> None:
    noisy = "WARNING: initializing engine...\n```json\n{\"ok\": true, \"count\": 3}\n```\n"
    assert parse_step_stdout_json(noisy, step_id="s1") == {"ok": True, "count": 3}
    assert _parse_step_stdout_json is parse_step_stdout_json

    prefixed = "Notice: loaded config\n{\"status\": \"ok\"}\n"
    assert parse_step_stdout_json(prefixed, step_id="s2") == {"status": "ok"}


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
    import ast

    icm_dirs = sorted(REPO_ROOT.glob("harness-*/.agents/skills/icm-workspace-architect"))
    assert icm_dirs == [], f"Cloned icm-workspace-architect dirs still present: {icm_dirs}"

    harness_imports: list[str] = []
    for script in sorted(REPO_ROOT.glob("harness-*/.agents/skills/*/scripts/*.py")):
        tree = ast.parse(script.read_text(encoding="utf-8-sig"), filename=str(script))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "harness" or alias.name.startswith("harness."):
                        harness_imports.append(f"{script.relative_to(REPO_ROOT)}:{alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "harness" or node.module.startswith("harness."):
                    harness_imports.append(f"{script.relative_to(REPO_ROOT)}:{node.module}")
    assert harness_imports == [], f"Unexpected harness.* imports in skill scripts: {harness_imports}"

    audit_paths = sorted(REPO_ROOT.glob("harness-*/_tools/audit_docs.py"))
    assert len(audit_paths) == 29, f"Expected 29 copies of audit_docs.py, got {len(audit_paths)}"
    audit_digests = {hashlib.sha256(p.read_bytes()).hexdigest() for p in audit_paths}
    assert len(audit_digests) == 1, f"audit_docs.py drifted across harnesses: {len(audit_digests)} distinct hashes"
    canon_src = audit_paths[0].read_text(encoding="utf-8")
    assert "_check_core_purity" in canon_src and "_resolve_root" in canon_src

    root_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "harness-data-viz" / "_tools" / "audit_docs.py")],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert root_proc.returncode == 0, root_proc.stderr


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
            "fleet_self_audit_mission.json",
            "osint_stylometry_kg_chain.json",
            "hub_ontology_stylo_osint_re_loop.json",
            "portal_lakehouse_dataviz_kg_chain.json",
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
        if name == "hub_ontology_stylo_osint_re_loop.json":
            ob = json.loads((run_dir / "ont_bridge" / "stdout.json").read_text(encoding="utf-8"))
            assert ob["bridge_count"] >= 5
            osh = json.loads((run_dir / "ont_shacl" / "stdout.json").read_text(encoding="utf-8"))["facets"]["shacl_af_filter"]["data"]
            assert osh["allowed_count"] >= 80
            sec_out = json.loads((run_dir / "sec_kg" / "stdout.json").read_text(encoding="utf-8"))
            assert sec_out["triple_count"] >= 1

    mem_doc = load_snap_memory(mem_file)
    assert mem_doc["episode_count"] == 1
    assert "harness-kernel-plugin-dev" in mem_doc["episodes"][0]["harness_chain"]


def test_all_pipeline_bundles_pass_deep_compose_verification() -> None:
    cat = build_catalog(REPO_ROOT)
    recipe_docs = [
        json.loads(rf.read_text(encoding="utf-8"))
        for rf in sorted((REPO_ROOT / "recipes").glob("*.json"))
    ]

    conns_doc = json.loads((REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    conns_map = {
        f"conn:{e['name']}": (REPO_ROOT / e["path"]).resolve()
        for e in (conns_doc.get("connections") or [])
        if isinstance(e, dict) and e.get("name") and e.get("path")
    }
    verified_count = 0
    for entry in sorted(cat["harnesses"], key=lambda item: item["harness"]):
        hname = entry["harness"]
        cli_rel = entry.get("cli")
        default_manifest = entry.get("default_manifest")
        if not cli_rel:
            continue

        hdir = REPO_ROOT / hname
        args: list[str] | None = None
        port = "pipeline_report/1"
        for rec in recipe_docs:
            for step in rec.get("steps") or []:
                if step.get("harness") == hname and step.get("stdout_port") in ("pipeline_report/1", "bundle/2"):
                    candidate_args = [str(a) for a in (step.get("args") or [])]
                    if not any("${steps." in a for a in candidate_args):
                        args = [
                            (conns_map[a].relative_to(hdir).as_posix() if conns_map[a].is_relative_to(hdir) else str(conns_map[a]))
                            if a in conns_map
                            else a
                            for a in candidate_args
                        ]
                        port = str(step.get("stdout_port"))
                        break
            if args:
                break

        if not args and default_manifest:
            args = ["run-pipeline", str(default_manifest), "--detail", "complete"]
        if not args:
            continue
        proc = subprocess.run(
            [sys.executable, str(hdir / cli_rel), *args],
            cwd=str(hdir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, f"{hname} failed ({proc.returncode}): {proc.stderr}"
        out = json.loads(proc.stdout)
        bundle = out.get("bundle") if isinstance(out, dict) and "bundle" in out else (out if port == "bundle/2" else None)
        assert isinstance(bundle, dict), f"{hname} did not emit a bundle/2 dict"
        meta = verify_artifact_schema(bundle, "bundle/2", source_label=f"{hname}:bundle", deep_verify=True)
        assert meta["port"] == "bundle/2"
        verified_count += 1

    assert verified_count >= 27


def test_decide_emitted_portal_kg_ontology_recipe_executes_cleanly(tmp_path: Path) -> None:
    cat = build_catalog(REPO_ROOT)
    goal = "ingest customer records from portal hub, fuse into knowledge graph, and validate SHACL ontology"
    dec = decide_landscape(REPO_ROOT, goal, config=DecisionConfig(emit_recipe=True), catalog=cat)
    assert dec["recipe_valid"] is True
    emitted = dec.get("recipe")
    assert isinstance(emitted, dict)

    recipe_path = tmp_path / "emitted_portal_kg_ont.json"
    recipe_path.write_text(json.dumps(emitted, indent=2), encoding="utf-8")

    vres = validate_recipe(emitted, cat)
    assert vres["valid"] is True

    receipt = run_recipe(recipe_path, workspace_root=REPO_ROOT, run_dir=tmp_path / "run", catalog=cat)
    verified = inspect_receipt(receipt, verify=True)
    assert verified["verified"] is True
    assert receipt["receipt_id"].startswith("compb:")
    assert all(step["returncode"] == 0 for step in receipt["steps"])


def test_docs_match_live_fleet_counts() -> None:
    cat = build_catalog(REPO_ROOT)
    n_harnesses = len(cat["harnesses"])
    n_conns = len(cat["connections"])
    n_recipes = len(list((REPO_ROOT / "recipes").glob("*.json")))
    scenarios_doc = json.loads(
        (REPO_ROOT / "cards" / "benchmarks" / "landscape_scenarios.json").read_text(encoding="utf-8")
    )
    n_scenarios = len(scenarios_doc.get("scenarios") or [])

    agents_txt = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    arch_txt = (REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    cli_txt = (REPO_ROOT / "_compose" / "CLI_REFERENCE.md").read_text(encoding="utf-8")

    assert f"`{n_harnesses}`" in agents_txt
    assert f"{n_harnesses} `harness-*`" in arch_txt
    assert f"`{n_conns}` typed snap edges in `catalog.json`" in arch_txt
    assert f"`{n_recipes}` multi-harness recipes" in arch_txt
    assert f"across all `{n_recipes}` recipes" in arch_txt
    conns_doc = json.loads((REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    conns_list = conns_doc["connections"]
    n_conn_total = len(conns_list)
    n_hash_verified = sum(1 for x in conns_list if x.get("expected_sha256") and x.get("vendored", True))
    n_existence = sum(1 for x in conns_list if x.get("expected_sha256") is None and x.get("vendored", True))
    n_external = sum(1 for x in conns_list if not x.get("vendored", True))
    assert f"`{n_conn_total}` `connections.json` bindings" in arch_txt
    assert f"`connections.json` holds `{n_conn_total}` entries" in agents_txt
    assert f"`{n_hash_verified}` hash-verified local bindings" in agents_txt
    assert f"`{n_existence}` existence-only" in agents_txt
    assert f"`{n_external}` external in-place gateways" in agents_txt
    assert f"{n_scenarios}-scenario" in arch_txt
    assert f"{n_scenarios}-scenario" in cli_txt
    for cmd_name in sorted(compose_cli.cli.commands):
        assert f"`{cmd_name}" in cli_txt, f"CLI_REFERENCE.md missing command `{cmd_name}`"
