"""Tests verifying the deepened `_compose` architectural seams and pure-stdlib boundaries."""

from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from click.testing import CliRunner

from _compose import (  # noqa: E402
    DASHBOARD_SCHEMA,
    ComposeFailure,
    SettingsRegistry,
    WorkspaceSnapshot,
    compose_cli,
    load_workspace_snapshot,
    render_dashboard_html,
    synthesize_recipe,
)
from _compose.approval_store import ApprovalStore  # noqa: E402
from _compose.cards import verify_card_parity  # noqa: E402
from _compose.catalog import parse_dock_yaml_basic, parse_readme_sections  # noqa: E402
from _compose.contracts import bundle_checksum, compute_evidence_id  # noqa: E402
from _compose.dag_runner import execute_and_record, run_recipe, validate_recipe  # noqa: E402
from _compose.dashboard_service import (  # noqa: E402
    discover_test_targets,
    get_harness_detail,
    inspect_runtime_settings,
    list_recipes,
    record_memory_episode,
    run_benchmark_query,
    triage_ontology_need,
    update_runtime_settings,
)
from _compose.fts_catalog import build_fts_catalog, verify_fts_catalog_parity  # noqa: E402
from _compose.io_guard import atomic_write_json, parse_iso_utc  # noqa: E402
from _compose.ports import verify_artifact_schema  # noqa: E402
from _compose.recipe_registry import audit_recipes  # noqa: E402
from _compose.snap_memory import load_snap_memory  # noqa: E402


def test_foundation_io_guard_and_public_catalog_parsers(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "state.json"
    atomic_write_json(target, {"b": 2, "a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"b": 2, "a": 1}

    dt_z = parse_iso_utc("2026-12-14T12:00:00Z")
    assert dt_z.year == 2026 and dt_z.tzinfo is not None

    dock = parse_dock_yaml_basic("name: demo\ndescription: line1\n  line2\ntools:\n  - t2\n  - t1\n")
    assert dock == {"name": "demo", "description": "line1 line2", "tools": ["t1", "t2"]}
    mission, oos = parse_readme_sections("## Mission\nHello\n\n## Out of Scope\n- Avoid X\n")
    assert mission == "Hello" and oos == ["Avoid X"]


def test_workspace_snapshot_and_recipe_synth_parity() -> None:
    snap = load_workspace_snapshot(REPO_ROOT, include_memory=True, prefer_compiled_graph=False)
    assert isinstance(snap, WorkspaceSnapshot)
    assert len(snap.microkernels) == 27
    assert snap.catalog["harness_count"] == 27
    assert snap.graph["harness_count"] == 27

    # Table-driven synthesizer produces schema-valid DAGs across SARIF and KG convergence edges.
    sarif_recipe = synthesize_recipe(
        ["harness-reverse-engineering", "harness-security-forensics", "harness-knowledge-graph"],
        snap.graph,
    )
    assert sarif_recipe is not None
    validate_recipe(sarif_recipe, snap.catalog)
    assert any(st.get("stdout_port") == "sarif/2.1.0" for st in sarif_recipe["steps"])

    geo_recipe = synthesize_recipe(["harness-osint", "harness-geospatial-gis"], snap.graph)
    assert geo_recipe is not None
    validate_recipe(geo_recipe, snap.catalog)
    assert any(st.get("stdout_port") == "geojson/1" for st in geo_recipe["steps"])


def test_dashboard_service_dynamic_test_discovery_and_reexports(tmp_path: Path) -> None:
    assert DASHBOARD_SCHEMA == "compose_core.dashboard/1"
    assert "Testing &amp; Ontological Decision Lab" in render_dashboard_html()

    targets = discover_test_targets(REPO_ROOT)
    # Curated 8 targets preserved AND new Dec 14 suites discovered automatically.
    assert "compose" in targets and "benchmark_gate" in targets
    assert "test_dec14_adoption_compose" in targets
    assert "reverse_engineering_test_firmware_romfs" in targets

    triage = triage_ontology_need("reconcile stripe and postgres before refund", REPO_ROOT)
    assert triage["recommendation"] == "ONTOLOGY_RECIPE_RECOMMENDED"

    detail = get_harness_detail(REPO_ROOT, "harness-osint")
    assert detail["harness"] == "harness-osint"
    assert detail["microkernel"]["harness"] == "harness-osint"

    bench = run_benchmark_query(
        REPO_ROOT,
        {
            "strategies": ["md_grep", "onto_graph_memory"],
            "custom_scenarios": {
                "schema": "compose_core.benchmark_scenarios/1",
                "scenarios": [
                    {
                        "id": "seam_probe_1",
                        "category": "boundary_trap",
                        "query": "disassemble firmware ELF binary",
                        "expected_harnesses": ["harness-reverse-engineering"],
                        "forbidden_harnesses": ["harness-osint"],
                        "top_k": 2,
                    }
                ],
            },
        },
    )
    assert bench["scorecard"]["onto_graph_memory"]["out_of_scope_violation_rate"] == 0.0

    iso_ws = tmp_path / "iso_ws"
    (iso_ws / "cards").mkdir(parents=True)
    rec = record_memory_episode(iso_ws, {"query": "seam ep", "harness_chain": ["harness-osint"], "outcome": "ok"})
    assert rec["episode_count"] == 1


def test_dag_runner_in_memory_execute_and_record_with_cli_experiment(tmp_path: Path) -> None:
    recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "in-mem-seam-test",
        "description": "In-memory seam execution test",
        "steps": [
            {"id": "s1", "harness": "harness-osint", "args": [], "stdout_port": "geojson/1"},
        ],
    }

    def _fake_exec(cli_path: Path, cmd_args: list[str], workdir: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        del cli_path, cmd_args, workdir, timeout
        assert str(REPO_ROOT) in env.get("PYTHONPATH", "")
        return 0, json.dumps({"type": "FeatureCollection", "features": []}), ""

    mem_file = tmp_path / "snap_memory.json"
    receipt, verified = execute_and_record(
        recipe,
        workspace_root=REPO_ROOT,
        executor=_fake_exec,
        record_memory=True,
        memory_file=mem_file,
        memory_query="in-memory geojson check",
        memory_tags=["seam-test"],
    )
    assert verified["verified"] is True
    assert receipt["receipt_id"].startswith("compb:")
    mem_doc = load_snap_memory(mem_file)
    assert mem_doc["episode_count"] == 1
    assert mem_doc["episodes"][0]["ports_used"] == ["geojson/1"]

    # Also verify run_recipe accepts in-memory dict directly
    direct = run_recipe(recipe, workspace_root=REPO_ROOT, run_dir=tmp_path / "direct_run", executor=_fake_exec)
    assert direct["step_count"] == 1

    # CLI experiment --execute --record-memory records actual ports_used (not hardcoded kg_triples/1)
    runner = CliRunner()
    exp_mem = tmp_path / "exp_mem.json"
    res = runner.invoke(
        compose_cli.cli,
        [
            "experiment",
            "run osint recon exif gps geojson export into geospatial gis crs check",
            "--execute",
            "--record-memory",
            "--memory-file",
            str(exp_mem),
        ],
    )
    assert res.exit_code == 0, res.output
    exp_doc = load_snap_memory(exp_mem)
    assert exp_doc["episode_count"] == 1
    assert "geojson/1" in exp_doc["episodes"][0]["ports_used"]


def test_ports_closes_bundle_checksum_bypass_for_case_and_bnd_bundles() -> None:
    env_body = {
        "schema": "osint_core.envelope/1",
        "artifact": {"path": "a.json", "detected_kind": "osint"},
        "facets": {"summary": {"state": "available", "data": {}}},
        "signatures": [],
        "provider": {"plugin": "osint_core", "tool": "t"},
        "source_provenance": {"source_mode": "offline_capture"},
    }
    env = {**env_body, "evidence_id": compute_evidence_id(env_body), "budgets_applied": {"max_bytes": 1024}}
    assert verify_artifact_schema(env, "envelope/1")["evidence_id"] == env["evidence_id"]

    for prefix, schema in (("case", "osint_core.case_bundle/2"), ("bnd", "re_core.evidence_bundle/2")):
        core_body = {
            "schema": schema,
            "evidence_format": 2,
            "entry_count": 1,
            "entries": [{"evidence_id": env["evidence_id"], "envelope": env}],
        }
        valid_bundle = {**core_body, "bundle_id": bundle_checksum(prefix, core_body)}
        assert verify_artifact_schema(valid_bundle, "bundle/2")["bundle_id"] == valid_bundle["bundle_id"]

        tampered = {**valid_bundle, "entry_count": 999}
        try:
            verify_artifact_schema(tampered, "bundle/2")
            raise AssertionError(f"Expected ComposeFailure('integrity') for tampered {prefix}: bundle")
        except ComposeFailure as exc:
            assert exc.failure_kind == "integrity"


def test_settings_registry_budgets_and_cli_integration(tmp_path: Path, monkeypatch) -> None:
    reg = SettingsRegistry(env={"COMPOSE_MAX_STEPS": "1", "COMPOSE_STEP_TIMEOUT_SECONDS": "45", "COMPOSE_MEMORY_HALF_LIFE_DAYS": "7.5"})
    budgets = reg.resolve_budgets()
    assert budgets.max_steps == 1
    assert budgets.step_timeout_seconds == 45
    assert reg.resolve_half_life_days() == 7.5
    assert reg.resolve_half_life_days(30.0) == 30.0

    # Runner enforces SettingsRegistry max_steps when budgets is omitted
    try:
        run_recipe(
            REPO_ROOT / "recipes" / "cloud_security_kg_chain.json",
            workspace_root=REPO_ROOT,
            run_dir=tmp_path / "run",
            settings=reg,
            executor=lambda *_a, **_k: (0, "{}", ""),
        )
        raise AssertionError("Expected ComposeFailure('truncated') from SettingsRegistry max_steps=1")
    except ComposeFailure as exc:
        assert exc.failure_kind == "truncated"

    # Dashboard settings helpers support atomic CAS updates
    snap_view = inspect_runtime_settings(reg)
    assert snap_view["revision"] == 0
    upd = update_runtime_settings(reg, {"expected_revision": 0, "changes": [{"setting": "compose.max_steps", "action": "set", "value": 8}]})
    assert upd["revision"] == 1
    assert reg.resolve_budgets().max_steps == 8

    monkeypatch.setenv("COMPOSE_MAX_STEPS", "12")
    runner = CliRunner()
    cli_res = runner.invoke(compose_cli.cli, ["inspect-settings"])
    assert cli_res.exit_code == 0, cli_res.output
    cli_json = json.loads(cli_res.output)
    by_id = {row["setting"]: row for row in cli_json["settings"]}
    assert by_id["compose.max_steps"]["effective_value"] == 12
    assert by_id["compose.max_steps"]["source"] == "launch_env"


def test_snapshot_reuse_approval_paths_and_data_driven_synth(tmp_path: Path) -> None:
    snap = load_workspace_snapshot(REPO_ROOT, include_memory=True, prefer_compiled_graph=False, include_recipes=True)
    assert snap.recipes is not None and len(snap.recipes) >= 1

    parity = verify_card_parity(REPO_ROOT, snapshot=snap)
    assert parity["verified_count"] == 27
    audit = audit_recipes(REPO_ROOT, snapshot=snap)
    assert audit["recipe_count"] == len(snap.recipes)
    listed = list_recipes(REPO_ROOT)
    assert listed["recipe_count"] == audit["recipe_count"]

    db_path = tmp_path / "snap_fts.sqlite"
    built = build_fts_catalog(REPO_ROOT, db_path=db_path, snapshot=snap)
    assert built["harness_count"] == 27
    assert verify_fts_catalog_parity(REPO_ROOT, db_path=db_path, snapshot=snap)["verified"] is True

    # Unknown harness raises operation="dashboard_harness_detail" without scanning all 26 harnesses
    try:
        get_harness_detail(REPO_ROOT, "harness-does-not-exist")
        raise AssertionError("Expected ComposeFailure for unknown harness")
    except ComposeFailure as exc:
        assert exc.operation == "dashboard_harness_detail"

    # ApprovalStore custom catalog/calls path injection & accurate pending_count before load_queue()
    custom_calls = tmp_path / "calls.json"
    custom_catalog = tmp_path / "catalog.json"
    custom_calls.write_text(json.dumps([{"action_id": "issue_refund", "caller": "agent-a", "params": {"id": 1}}]), encoding="utf-8")
    custom_catalog.write_text("{}", encoding="utf-8")
    seen_catalogs: list[Path] = []

    def _fake_eval(ws_root: Path, call: dict, cat_path: Path) -> dict:
        del ws_root, call
        seen_catalogs.append(cat_path)
        return {
            "evidence_id": "ev:custom",
            "facets": {"kinetic_action": {"data": {"decision": "REQUIRE_HUMAN_APPROVAL", "action_audit_id": "act:1"}}},
        }

    store = ApprovalStore(
        REPO_ROOT,
        tmp_path / "inbox.json",
        evaluator=_fake_eval,
        catalog_path=custom_catalog,
        calls_path=custom_calls,
    )
    sub = store.submit_call({"action_id": "issue_refund", "caller": "agent-b", "params": {"id": 2}})
    assert sub["pending_count"] == 2
    assert all(p == custom_catalog.resolve() for p in seen_catalogs)

    # recipe_synth honors producer_cmd / consumer_cmd compiled on snap_edges
    synth_graph = {
        "harnesses": {
            "harness-a": {"default_entrypoint": {"args": ["scan"], "stdout_port": "bundle/2", "extract": {"bundle": {"path": "bundle", "port": "bundle/2"}}}},
            "harness-b": {"default_entrypoint": {"args": ["run"], "stdout_port": "envelope/1"}},
        },
        "snap_edges": [
            {
                "from": "harness-a",
                "to": "harness-b",
                "port": "sarif/2.1.0",
                "producer_cmd": "custom-sarif-out",
                "consumer_cmd": "custom-sarif-in",
            }
        ],
    }
    synthesized = synthesize_recipe(["harness-a", "harness-b"], synth_graph)
    assert synthesized is not None
    assert synthesized["steps"][1]["args"][0] == "custom-sarif-out"
    assert synthesized["steps"][2]["args"][0] == "custom-sarif-in"
