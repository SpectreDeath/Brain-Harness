"""Tests verifying the deepened `_compose` architectural seams and pure-stdlib boundaries."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from click.testing import CliRunner

from _compose import (  # noqa: E402
    DASHBOARD_SCHEMA,
    ComposeFailure,
    DecisionConfig,
    LexicalCorpus,
    RuntimePolicy,
    SettingsRegistry,
    WorkspaceSnapshot,
    atomic_write_text,
    compose_cli,
    decide_landscape,
    invoke_harness_cli,
    load_lexical_corpus,
    load_workspace_snapshot,
    render_dashboard_html,
    resolve_harness_cli,
    synthesize_recipe,
    tokenize_term_set,
    tokenize_terms,
)
from _compose.approval_store import ApprovalStore, eval_portal_action  # noqa: E402
from _compose.benchmark import evaluate_scenario_pack  # noqa: E402
from _compose.cards import verify_card_parity  # noqa: E402
from _compose.catalog import parse_dock_yaml_basic, parse_readme_sections, parse_readme_summary  # noqa: E402
from _compose.io_guard import discover_harness_dirs  # noqa: E402
from _compose.contracts import (  # noqa: E402
    BRIDGEABLE_ENTITY_PREFIXES,
    bundle_checksum,
    compute_evidence_id,
    extract_domain_host,
    extract_record_entities,
    project_record_entity_triples,
)
from _compose.dag_runner import execute_and_record, run_recipe, validate_recipe  # noqa: E402
from _compose.dashboard import create_dashboard_server  # noqa: E402
from _compose.dashboard_service import (  # noqa: E402
    discover_test_targets,
    get_harness_detail,
    inspect_runtime_settings,
    list_recipes,
    record_memory_episode,
    run_benchmark_query,
    run_experiment_query,
    run_fleet_tests,
    run_pytest_target,
    run_stylometry_analysis,
    triage_ontology_need,
    update_runtime_settings,
)
from _compose.decision_engine import compare_strategies_on_query  # noqa: E402
from _compose.fts_catalog import build_fts_catalog, query_fts_catalog, verify_fts_catalog_parity  # noqa: E402
from _compose.io_guard import Budgets, atomic_write_json, parse_iso_utc  # noqa: E402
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
    assert len(snap.microkernels) == 28
    assert snap.catalog["harness_count"] == 28
    assert snap.graph["harness_count"] == 28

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
    assert parity["verified_count"] == 28
    audit = audit_recipes(REPO_ROOT, snapshot=snap)
    assert audit["recipe_count"] == len(snap.recipes)
    listed = list_recipes(REPO_ROOT)
    assert listed["recipe_count"] == audit["recipe_count"]

    db_path = tmp_path / "snap_fts.sqlite"
    built = build_fts_catalog(REPO_ROOT, db_path=db_path, snapshot=snap)
    assert built["harness_count"] == 28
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


def test_unified_cli_invocation_policy_propagation_and_approval_concurrency(tmp_path: Path) -> None:
    # 1. Unified CLI resolution & DI execution across stylometry & portal eval
    portal_cli = resolve_harness_cli(REPO_ROOT, "harness-portal-hub")
    stylo_cli = resolve_harness_cli(REPO_ROOT, "harness-stylometry-forensics")
    assert portal_cli.name == "portal_cli.py" and stylo_cli.name == "stylo_cli.py"

    reg = SettingsRegistry(env={"COMPOSE_STEP_TIMEOUT_SECONDS": "25", "COMPOSE_MEMORY_HALF_LIFE_DAYS": "3.0"})
    policy = SettingsRegistry.coerce_policy(reg)
    assert isinstance(policy, RuntimePolicy)
    assert policy.budgets.step_timeout_seconds == 25
    assert policy.half_life_days == 3.0

    invoked: list[tuple[str, int, str]] = []

    def _fake_cli_exec(cli_path: Path, cmd_args: list[str], workdir: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        del cmd_args, workdir
        invoked.append((cli_path.name, timeout, env.get("PYTHONPATH", "")))
        if cli_path.name == "stylo_cli.py":
            return 0, json.dumps({"bundle": {"envelopes": []}}), ""
        return 0, json.dumps({
            "evidence_id": "ev:portal",
            "facets": {"kinetic_action": {"data": {"decision": "ALLOW_APPROVED", "action_audit_id": "act:ok"}}},
        }), ""

    direct_res = invoke_harness_cli(
        REPO_ROOT,
        "harness-stylometry-forensics",
        ["--help"],
        settings=reg,
        executor=_fake_cli_exec,
    )
    assert "bundle" in direct_res
    stylo_res = run_stylometry_analysis(
        REPO_ROOT,
        {"mode": "inline", "text": "Consistent forensic sample text.", "use_fixture_references": False},
        settings=reg,
        executor=_fake_cli_exec,
    )
    assert stylo_res["schema"] == "compose_core.stylometry_lab/1"
    portal_res = eval_portal_action(
        REPO_ROOT,
        {"action_id": "issue_refund", "caller": "agent-1"},
        REPO_ROOT / "harness-portal-hub" / "fixtures" / "acme_silos" / "acme_kinetic_catalog.json",
        settings=reg,
        executor=_fake_cli_exec,
    )
    assert portal_res["evidence_id"] == "ev:portal"
    assert len(invoked) == 3
    assert all(timeout == 25 and str(REPO_ROOT) in pp for _name, timeout, pp in invoked)

    # 2. SettingsRegistry half_life_days propagates through compare_strategies_on_query, triage, experiment & audit_recipes
    comp = compare_strategies_on_query(REPO_ROOT, "audit kubernetes rbac security forensics", top_k=2, settings=reg)
    assert comp["comparison"]["onto_graph_memory"]["selected_harnesses"]
    tri = triage_ontology_need("reconcile stripe and postgres before refund", REPO_ROOT, settings=reg)
    assert tri["recommendation"] == "ONTOLOGY_RECIPE_RECOMMENDED"
    exp_q = run_experiment_query(REPO_ROOT, {"query": "audit kubernetes rbac security forensics", "top_k": 2}, settings=reg)
    assert exp_q["schema"] == "compose_core.experiment/1"
    audit_hl = audit_recipes(REPO_ROOT, settings=reg, now_utc="2026-12-15T00:00:00Z")
    assert audit_hl["recipe_count"] >= 13

    try:
        run_experiment_query(REPO_ROOT, {"query": "audit kubernetes", "top_k": "not-an-int"})
        raise AssertionError("Expected ComposeFailure('malformed') for non-int top_k")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"

    # 3. ApprovalStore validates governance BEFORE spawning _evaluator, supports 3-party fields, and handles concurrent writes
    eval_calls = 0

    def _counting_eval(_ws: Path, _call: dict, _cat: Path) -> dict:
        nonlocal eval_calls
        eval_calls += 1
        return {
            "evidence_id": "ev:approved",
            "facets": {"kinetic_action": {"data": {"decision": "ALLOW_APPROVED", "action_audit_id": "act:approved"}}},
        }

    store = ApprovalStore(REPO_ROOT, tmp_path / "concurrent_inbox.json", evaluator=_counting_eval, settings=reg)
    try:
        store.decide_call({"action_id": "refund", "caller": "alice"}, approved=True, reviewer="alice")
        raise AssertionError("Expected self-approval rejection")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"
    assert eval_calls == 0, "Pre-flight governance check must reject before invoking evaluator"

    try:
        store.decide_call(
            {"action_id": "refund", "caller": "alice"},
            approved=True,
            reviewer="bob",
            require_independent_review=True,
        )
        raise AssertionError("Expected missing risk_reviewer rejection")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"
    assert eval_calls == 0

    approved_rec = store.decide_call(
        {"action_id": "refund", "caller": "alice"},
        approved=True,
        reviewer="bob",
        risk_reviewer="carol",
        risk_recommendation="proceed-with-caution",
        require_independent_review=True,
        dissent="Needs follow-up audit",
    )
    assert approved_rec["decision"] == "ALLOW_APPROVED"
    assert store.decisions[-1]["risk_reviewer"] == "carol"
    assert store.decisions[-1]["dissent"] == "Needs follow-up audit"

    errors: list[Exception] = []

    def _worker(idx: int) -> None:
        try:
            store.decide_call(
                {"action_id": f"act_{idx}", "caller": "agent", "params": {"i": idx}},
                approved=False,
                reviewer=f"op_{idx}",
                dissent=f"note_{idx}",
            )
        except Exception as exc:  # pragma: no cover - asserted empty below
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    reloaded = ApprovalStore(REPO_ROOT, tmp_path / "concurrent_inbox.json", evaluator=_counting_eval, settings=reg)
    assert len(reloaded.decisions) == 9


def test_shared_tokenization_and_cached_lexical_corpus_parity(monkeypatch) -> None:
    assert tokenize_terms("Audit Kubernetes RBAC and SARIF!", stopwords={"and"}) == ["audit", "kubernetes", "rbac", "sarif"]
    assert tokenize_term_set("A a bb bb cc", min_len=2) == {"bb", "cc"}

    corpus = load_lexical_corpus(REPO_ROOT)
    assert isinstance(corpus, LexicalCorpus)
    assert len(corpus.grep_blobs) == 28 and len(corpus.bm25_docs) == 28

    query = "audit kubernetes rbac sarif security forensics"
    uncached_grep = decide_landscape(REPO_ROOT, query, config=DecisionConfig(strategy="md_grep", top_k=3))
    uncached_bm25 = decide_landscape(REPO_ROOT, query, config=DecisionConfig(strategy="md_bm25", top_k=3))

    # Prove cached queries perform zero disk Markdown reads
    import _compose.decision_engine as dec_mod

    monkeypatch.setattr(dec_mod, "bounded_read_text", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("unexpected disk read")))
    cached_grep = decide_landscape(REPO_ROOT, query, config=DecisionConfig(strategy="md_grep", top_k=3), lexical_corpus=corpus)
    cached_bm25 = decide_landscape(REPO_ROOT, query, config=DecisionConfig(strategy="md_bm25", top_k=3), lexical_corpus=corpus)

    assert cached_grep["matches"] == uncached_grep["matches"]
    assert cached_grep["metrics"]["context_chars_read"] == uncached_grep["metrics"]["context_chars_read"]
    assert cached_bm25["matches"] == uncached_bm25["matches"]
    assert cached_bm25["metrics"]["context_chars_read"] == uncached_bm25["metrics"]["context_chars_read"]


def test_atomic_write_text_pytest_runner_di_and_declarative_http_routes(tmp_path: Path) -> None:
    txt_target = tmp_path / "nested" / "card.md"
    atomic_write_text(txt_target, "# Card\nOK\n")
    assert txt_target.read_text(encoding="utf-8") == "# Card\nOK\n"
    assert [p.name for p in txt_target.parent.iterdir()] == ["card.md"]

    seen_runs: list[tuple[list[str], int, str]] = []

    def _fake_pytest(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        assert cwd == REPO_ROOT
        seen_runs.append((cmd, timeout, env.get("PYTHONPATH", "")))
        return 0, "tests/test_compose.py::test_demo PASSED\n1 passed in 0.01s\n", ""

    reg = SettingsRegistry(env={"COMPOSE_STEP_TIMEOUT_SECONDS": "33"})
    trun = run_pytest_target(REPO_ROOT, "compose", settings=reg, runner=_fake_pytest)
    assert trun["passed"] is True
    assert trun["cases"] == [{"file": "tests/test_compose.py", "test": "test_demo", "status": "PASSED"}]
    assert seen_runs[0][1] == 33 and str(REPO_ROOT) in seen_runs[0][2]

    srv = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0, approval_store_path=tmp_path / "inbox.json", settings=reg)
    host, port = srv.server_address[:2]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://{host}:{port}/api/studio/synthesize-run",
            data=json.dumps({"query": "audit kubernetes", "top_k": "bad"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req, timeout=10)
            raise AssertionError("Expected HTTP 400 for malformed top_k")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
            err_body = json.loads(exc.read().decode("utf-8"))
            assert err_body["failure_kind"] == "malformed"
    finally:
        srv.shutdown()
        srv.server_close()


def test_fts_atomic_build_benchmark_settings_500_boundary_and_fleet_runner(tmp_path: Path, monkeypatch) -> None:
    # 1. FTS atomic build uses unique temp file & single-pass search decode
    db_path = tmp_path / "fts_cycle4.sqlite"
    build_fts_catalog(REPO_ROOT, db_path=db_path, budgets=Budgets())
    assert [p.name for p in tmp_path.iterdir()] == ["fts_cycle4.sqlite"]
    res = query_fts_catalog(db_path, "kubernetes", limit=3)
    assert res["total"] >= 1
    assert "capabilities" in res["items"][0] and "provides_ports" in res["items"][0]

    # 2. evaluate_scenario_pack honors SettingsRegistry half_life_days
    pack_path = tmp_path / "bench.json"
    pack_path.write_text(
        json.dumps({
            "scenarios": [
                {
                    "id": "sc_hl_1",
                    "category": "security",
                    "query": "audit kubernetes rbac",
                    "expected_harnesses": ["harness-cloud-k8s"],
                }
            ]
        }),
        encoding="utf-8",
    )
    reg = SettingsRegistry(env={"COMPOSE_MEMORY_HALF_LIFE_DAYS": "5.0", "COMPOSE_STEP_TIMEOUT_SECONDS": "12"})
    bench = evaluate_scenario_pack(REPO_ROOT, scenarios_path=pack_path, strategies=("onto_graph_memory",), settings=reg)
    assert bench["ablations"]["half_life_days"] == 5.0

    # 3. run_pytest_target maps subprocess.TimeoutExpired to ComposeFailure('io')
    import subprocess as _sp

    monkeypatch.setattr(_sp, "run", lambda *_a, **_k: (_ for _ in ()).throw(_sp.TimeoutExpired(cmd="pytest", timeout=12)))
    try:
        run_pytest_target(REPO_ROOT, "compose", settings=reg)
        raise AssertionError("Expected ComposeFailure('io') on TimeoutExpired")
    except ComposeFailure as exc:
        assert exc.failure_kind == "io" and "timed out" in exc.reason

    # 4. Dashboard structured HTTP 500 JSON boundary on unexpected exceptions
    import _compose.dashboard as dash_mod

    srv = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0, approval_store_path=tmp_path / "inbox500.json", settings=reg)
    host, port = srv.server_address[:2]
    monkeypatch.setitem(dash_mod.DashboardRequestHandler._GET_ROUTES, "/api/settings", lambda _h: (_ for _ in ()).throw(RuntimeError("boom")))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        try:
            urllib.request.urlopen(f"http://{host}:{port}/api/settings", timeout=10)
            raise AssertionError("Expected HTTP 500")
        except urllib.error.HTTPError as exc:
            assert exc.code == 500
            err_body = json.loads(exc.read().decode("utf-8"))
            assert err_body["status"] == "error" and "RuntimeError" in err_body["reason"]
    finally:
        srv.shutdown()
        srv.server_close()

    # 5. Scoped run_fleet_tests & CLI test-fleet fail-fast / conflict behavior
    seen_targets: list[str] = []

    def _fleet_runner(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        del cwd, env, timeout
        seen_targets.append(cmd[-1])
        rc = 1 if "test_compose_dashboard.py" in cmd[-1] else 0
        return rc, "tests/test_compose.py::test_a PASSED\n", ""

    fleet_ok = run_fleet_tests(REPO_ROOT, target_keys=["compose", "benchmark_gate"], runner=_fleet_runner)
    assert fleet_ok["passed"] is True and fleet_ok["executed_count"] == 2

    fleet_ff = run_fleet_tests(
        REPO_ROOT,
        target_keys=["test_compose_dashboard", "compose"],
        fail_fast=True,
        runner=_fleet_runner,
    )
    assert fleet_ff["passed"] is False
    assert fleet_ff["executed_count"] == 1
    assert fleet_ff["failed_targets"] == ["test_compose_dashboard"]

    runner = CliRunner()
    conflict = runner.invoke(compose_cli.cli, ["test-fleet", "--root-only", "--harnesses-only"])
    assert conflict.exit_code == 2


def test_cycle5_contracts_entity_projection_and_recipe_synth_adapters() -> None:
    assert {"ent:", "domain:", "site:", "pivot:"}.issubset(set(BRIDGEABLE_ENTITY_PREFIXES))
    assert extract_domain_host("https://Maritime-Relay.example.org/v1/beacon") == "maritime-relay.example.org"
    assert extract_domain_host("localhost") == ""

    recs = [
        {"entity": "Acme Maritime Holdings, Inc.", "owner": "author_mercer", "website": "https://maritime-relay.example.org", "site": "harbor-study-zone"},
        {"legal_name": "Acme Maritime Holdings, Inc.", "author": "unknown"},
    ]
    extracted = extract_record_entities(recs)
    assert extracted == {
        "entities": ["Acme Maritime Holdings, Inc."],
        "authors": ["author_mercer"],
        "domains": ["maritime-relay.example.org"],
        "sites": ["harbor-study-zone"],
    }
    triples = project_record_entity_triples(recs, subject="ev:test", provenance="ev:test")
    assert {t["object"] for t in triples} == {
        "org:Acme Maritime Holdings, Inc.",
        "actor:author_mercer",
        "pivot:domain:maritime-relay.example.org",
        "site:harbor-study-zone",
    }

    snap = load_workspace_snapshot(REPO_ROOT, include_memory=True, prefer_compiled_graph=False)
    rec_recipe = synthesize_recipe(["harness-portal-hub", "harness-stylometry-forensics"], snap.graph)
    assert rec_recipe is not None
    validate_recipe(rec_recipe, snap.catalog)
    assert any(
        any(inp.get("port") == "records/1" for inp in (st.get("inputs") or {}).values())
        for st in rec_recipe["steps"]
    )

    conv_recipe = synthesize_recipe(
        ["harness-portal-hub", "harness-osint", "harness-knowledge-graph", "harness-ontology-spider"],
        snap.graph,
    )
    assert conv_recipe is not None
    validate_recipe(conv_recipe, snap.catalog)
    assert any(
        st["harness"] == "harness-ontology-spider" and (st.get("args") or [None])[0] == "bridge-aliases"
        for st in conv_recipe["steps"]
    )

    gate_recipe = synthesize_recipe(["harness-ontology-spider", "harness-portal-hub"], snap.graph)
    assert gate_recipe is not None
    validate_recipe(gate_recipe, snap.catalog)
    assert any(
        any(inp.get("port") == "action_proposal/1" for inp in (st.get("inputs") or {}).values())
        for st in gate_recipe["steps"]
    )


def test_cycle6_discovery_readme_summary_dynamic_targets_and_port_adapters(tmp_path: Path) -> None:
    hdirs = discover_harness_dirs(REPO_ROOT)
    assert len(hdirs) == 28
    assert all(p.is_dir() and p.name.startswith("harness-") for p in hdirs)

    readme = "# Demo Harness\n\n## Mission\nLine one.\nLine two.\n\n## Use Cases\n- Use A\n\n## Out of Scope\n- Never X\n"
    summary = parse_readme_summary(readme)
    mission, oos = parse_readme_sections(readme)
    assert summary["title"] == "Demo Harness"
    assert summary["use_cases"] == ["Use A"]
    assert mission == "Line one. Line two."
    assert oos == ["Never X"]

    probe_test = tmp_path / "harness-probe" / "tests" / "test_probe_core.py"
    probe_test.parent.mkdir(parents=True, exist_ok=True)
    probe_test.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    dyn_targets = discover_test_targets(tmp_path)
    assert "probe_core" in dyn_targets
    assert dyn_targets["probe_core"]["paths"] == ["harness-probe/tests/test_probe_core.py"]

    custom_graph = {
        "harnesses": {
            "harness-src": {
                "default_entrypoint": {"args": ["ingest"], "stdout_port": "pipeline_report/1", "extract": {"records": {"path": "records_bundle", "port": "records/1"}}},
                "provides_ports": ["pipeline_report/1", "records/1", "kg_triples/1"],
            },
            "harness-consumer": {
                "default_entrypoint": {"args": ["run"], "stdout_port": "pipeline_report/1"},
                "provides_ports": ["pipeline_report/1", "kg_triples/1"],
                "port_adapters": {
                    "records/1:consumer": {
                        "cmd": "profile",
                        "extra_args": ["--strict-custom"],
                        "stdout_port": "pipeline_report/1",
                        "extract": {"kg_triples": {"path": "kg_triples", "port": "kg_triples/1"}},
                    }
                },
            },
            "harness-bridge": {
                "default_entrypoint": {"args": ["check"], "stdout_port": "pipeline_report/1"},
                "provides_ports": ["pipeline_report/1", "kg_triples/1"],
                "port_adapters": {"kg_triples/1:bridge": {"cmd": "custom-bridge"}},
            },
            "harness-sink": {
                "default_entrypoint": {"args": ["merge"], "stdout_port": "envelope/1"},
                "provides_ports": ["envelope/1", "kg_triples/1"],
                "port_adapters": {
                    "kg_triples/1:consumer": {"cmd": "custom-fuse", "multi_feed": True},
                    "kg_triples/1:sink": {"cmd": "custom-fuse", "multi_feed": True},
                },
            },
        },
        "snap_edges": [
            {"from": "harness-src", "to": "harness-consumer", "port": "records/1", "consumer_cmd": "profile"},
            {"from": "harness-consumer", "to": "harness-sink", "port": "kg_triples/1", "consumer_cmd": "custom-fuse"},
            {"from": "harness-bridge", "to": "harness-sink", "port": "kg_triples/1", "consumer_cmd": "custom-fuse"},
        ],
    }
    synth = synthesize_recipe(["harness-src", "harness-consumer", "harness-bridge", "harness-sink"], custom_graph)
    assert synth is not None
    by_h = {s["harness"]: s for s in synth["steps"]}
    assert "--strict-custom" in by_h["harness-consumer"]["args"]
    assert by_h["harness-consumer"]["stdout_port"] == "pipeline_report/1"
    assert any(
        s["harness"] == "harness-bridge" and (s.get("args") or [None])[0] == "custom-bridge"
        for s in synth["steps"]
    )
    assert by_h["harness-sink"]["args"][0] == "custom-fuse"
