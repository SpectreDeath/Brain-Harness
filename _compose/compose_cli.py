# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for harness discovery, task routing, and multi-harness DAG execution."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import webbrowser

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import click

from _compose.benchmark import DEFAULT_STRATEGIES, evaluate_scenario_pack, render_benchmark_html
from _compose.cards import verify_card_parity, write_all_cards
from _compose.catalog import build_catalog, route_task
from _compose.dag_runner import execute_and_record, inspect_receipt, validate_recipe
from _compose.dashboard import create_dashboard_server
from _compose.dashboard_service import run_fleet_tests
from _compose.decision_engine import DecisionConfig, compare_strategies_on_query, decide_landscape
from _compose.fts_catalog import build_fts_catalog, get_fts_meta, query_fts_catalog, verify_fts_catalog_parity
from _compose.io_guard import Budgets, ComposeFailure, atomic_write_text, bounded_read_json, configure_utf8_streams, emit_json, guarded
from _compose.landscape_kg import write_landscape_artifacts
from _compose.microkernel import load_all_microkernels, load_microkernel
from _compose.recipe_registry import audit_recipes, promote_episode, refresh_recipes
from _compose.runtime_settings import SettingsRegistry
from _compose.snap_memory import record_episode, seed_default_snap_memory


@click.group(help="Snap together spawned harnesses via typed artifact catalogs and DAG recipes.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("build-catalog")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_build_catalog(output: Path | None) -> None:
    """Discover all spawned harnesses, merge port contracts, and emit catalog JSON."""
    emit_json(build_catalog(_REPO_ROOT), output)


@cli.command("route")
@click.argument("query")
@click.option("--top", "top_k", type=int, default=5, show_default=True)
@guarded
def cmd_route(query: str, top_k: int) -> None:
    """Recommend relevant harnesses and snap-together connections for a goal."""
    catalog = build_catalog(_REPO_ROOT)
    emit_json(route_task(query, catalog, top_k=top_k))


@cli.command("list-connections")
@click.option("--from", "from_harness", default=None)
@click.option("--to", "to_harness", default=None)
@click.option("--port", default=None)
@guarded
def cmd_list_connections(from_harness: str | None, to_harness: str | None, port: str | None) -> None:
    """List compatible typed edges across spawned harnesses."""
    catalog = build_catalog(_REPO_ROOT)
    conns = [
        c
        for c in catalog["connections"]
        if (not from_harness or c["from"] == from_harness)
        and (not to_harness or c["to"] == to_harness)
        and (not port or c["port"] == port)
    ]
    emit_json({"schema": "compose_core.connections/1", "connection_count": len(conns), "connections": conns})


@cli.command("validate-recipe")
@click.argument("recipe_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_validate_recipe(recipe_file: Path) -> None:
    """Validate step references, port types, and DAG acyclicity for a recipe."""
    budgets = SettingsRegistry.from_env().resolve_budgets()
    catalog = build_catalog(_REPO_ROOT)
    recipe = bounded_read_json(recipe_file, budgets.max_bytes, operation="validate_recipe")
    emit_json(validate_recipe(recipe, catalog))


@cli.command("check-effects")
@click.argument("recipe_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--strict/--no-strict", default=True, show_default=True, help="Fail closed when any step performs undeclared effects.")
@click.option("--surface", type=click.Choice(["prod", "test"]), default="prod", show_default=True, help="Target execution surface.")
@guarded
def cmd_check_effects(recipe_file: Path, strict: bool, surface: str) -> None:
    """Check recipe step needs{services}/fails{errors} effect declarations (blood-effects checker)."""
    from _compose.blood_effects import BloodEffectsFailure, check_recipe_effects, map_blood_failure_to_compose

    budgets = SettingsRegistry.from_env().resolve_budgets()
    recipe = bounded_read_json(recipe_file, budgets.max_bytes, operation="check_effects")
    try:
        report = check_recipe_effects(recipe, strict=strict, surface=surface)
    except BloodEffectsFailure as exc:
        raise map_blood_failure_to_compose(exc, operation="check_effects") from exc
    emit_json(report)


@cli.command("run")
@click.argument("recipe_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--run-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--dry-run", is_flag=True, default=False)
@click.option("--scrub-secrets/--no-scrub-secrets", default=True, show_default=True, help="Drop *KEY*, *SECRET*, *TOKEN*, *PASSWORD*, *CREDENTIAL*, *AUTH* env vars in child steps.")
@click.option("--record-memory", is_flag=True, default=False, help="Record executed recipe chain into snap_memory JSON.")
@click.option("--memory-file", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--detail", type=click.Choice(["summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run(
    recipe_file: Path,
    run_dir: Path | None,
    dry_run: bool,
    scrub_secrets: bool,
    record_memory: bool,
    memory_file: Path | None,
    detail: str,
    output: Path | None,
) -> None:
    """Execute a multi-harness DAG recipe in isolated subprocesses and emit a SHA-256 integrity receipt."""
    env_policy = {"inherit": "all", "ignore_default_excludes": not scrub_secrets}
    settings = SettingsRegistry.from_env()
    receipt, verified = execute_and_record(
        recipe_file,
        workspace_root=_REPO_ROOT,
        run_dir=run_dir,
        dry_run=dry_run,
        settings=settings,
        env_policy=env_policy,
        record_memory=record_memory,
        memory_file=memory_file,
        memory_tags=[recipe_file.stem],
    )
    if output is not None:
        emit_json(receipt, output)
        if detail == "summary" and not dry_run:
            emit_json(verified, None)
    elif dry_run or detail == "complete":
        emit_json(receipt, None)
    else:
        emit_json(verified, None)


@cli.command("inspect-receipt")
@click.argument("receipt_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--run-dir", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None, help="Verify on-disk step artifacts under this run directory.")
@click.option("--allow-receipt-only", is_flag=True, default=False, help="Allow verifying receipt checksum when on-disk step artifacts are absent.")
@guarded
def cmd_inspect_receipt(receipt_file: Path, run_dir: Path | None, allow_receipt_only: bool) -> None:
    """Verify a compose_core.receipt/1 checksum and on-disk step artifacts."""
    budgets = SettingsRegistry.from_env().resolve_budgets()
    receipt = bounded_read_json(receipt_file, budgets.max_bytes, operation="inspect_receipt")
    eff_run_dir = run_dir
    if eff_run_dir is None and isinstance(receipt, dict):
        parent = receipt_file.resolve().parent
        first_paths = [
            out_meta.get("path")
            for st in (receipt.get("steps") or [])
            if isinstance(st, dict)
            for out_meta in (st.get("outputs") or {}).values()
            if isinstance(out_meta, dict) and out_meta.get("path")
        ]
        if first_paths and (receipt_file.name == "receipt.json" or (parent / str(first_paths[0])).exists()):
            eff_run_dir = parent
        elif first_paths and not allow_receipt_only:
            raise ComposeFailure(
                "selection",
                "On-disk step artifacts are required; pass --run-dir or --allow-receipt-only",
                operation="inspect_receipt",
            )
    emit_json(inspect_receipt(receipt, verify=True, run_dir=eff_run_dir))


@cli.command("microkernel-check")
@click.option("--harness", "harness_name", default=None, help="Inspect one harness microkernel instead of all discovered harnesses.")
@click.option("--workspace", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None, help="Workspace root directory.")
@guarded
def cmd_microkernel_check(harness_name: str | None, workspace: Path | None) -> None:
    """Validate harness microkernel.json schemas, task loops, ports, and boundaries."""
    root = workspace.resolve() if workspace is not None else _REPO_ROOT
    if harness_name:
        mk = load_microkernel(root / harness_name)
        emit_json({"schema": "compose_core.microkernel_check/1", "count": 1, "harnesses": [mk]})
        return
    mks = load_all_microkernels(root)
    if not mks:
        raise ComposeFailure("selection", f"No harness-* microkernels discovered under {root}", operation="microkernel_check")
    emit_json({"schema": "compose_core.microkernel_check/1", "count": len(mks), "harnesses": sorted(mks.keys())})


@cli.command("build-cards")
@click.option("--verify", is_flag=True, default=False, help="Verify SHA-256 parity instead of regenerating.")
@guarded
def cmd_build_cards(verify: bool) -> None:
    """Generate or verify Rule-37 CARD.md files and root cards/ mirrors."""
    emit_json(verify_card_parity(_REPO_ROOT) if verify else write_all_cards(_REPO_ROOT))


@cli.command("build-landscape")
@click.option("--seed-memory", is_flag=True, default=False, help="Also (re)seed reproducible cards/snap_memory.json.")
@guarded
def cmd_build_landscape(seed_memory: bool) -> None:
    """Compile cards/landscape_graph.json, landscape.dialog, and landscape_graph.cypher."""
    graph = write_landscape_artifacts(_REPO_ROOT)
    mem_count = None
    if seed_memory:
        mem = seed_default_snap_memory(_REPO_ROOT / "cards" / "snap_memory.json")
        mem_count = mem["episode_count"]
    emit_json({
        "schema": "compose_core.landscape_build/1",
        "harness_count": graph["harness_count"],
        "capability_count": graph["capability_count"],
        "snap_edge_count": graph["snap_edge_count"],
        "triple_count": graph["triple_count"],
        "landscape_sha256": graph["landscape_sha256"],
        "seeded_episodes": mem_count,
    })


@cli.command("decide")
@click.argument("query")
@click.option("--strategy", type=click.Choice(list(DEFAULT_STRATEGIES)), default="onto_graph_memory", show_default=True)
@click.option("--top", "top_k", type=int, default=4, show_default=True)
@click.option("--emit-recipe", is_flag=True, default=False)
@click.option("--disable-taxonomy", is_flag=True, default=False)
@click.option("--disable-inhibitory", is_flag=True, default=False)
@click.option("--disable-memory", is_flag=True, default=False)
@click.option("--half-life", "half_life_days", type=float, default=None, help="Memory decay half-life in days (defaults to compose.half_life_days / 14.0).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_decide(
    query: str,
    strategy: str,
    top_k: int,
    emit_recipe: bool,
    disable_taxonomy: bool,
    disable_inhibitory: bool,
    disable_memory: bool,
    half_life_days: float | None,
    output: Path | None,
) -> None:
    """Decide harnesses and synthesize snap plans via ontological KG + Rule-55 + snap memory."""
    settings = SettingsRegistry.from_env()
    cfg = DecisionConfig(
        strategy=strategy,
        top_k=top_k,
        use_taxonomy=not disable_taxonomy,
        use_inhibitory=not disable_inhibitory,
        use_memory=not disable_memory,
        half_life_days=settings.resolve_half_life_days(half_life_days),
        emit_recipe=emit_recipe,
    )
    emit_json(decide_landscape(_REPO_ROOT, query, config=cfg), output)


@cli.command("experiment")
@click.argument("query")
@click.option("--top", "top_k", type=int, default=3, show_default=True)
@click.option("--execute", is_flag=True, default=False, help="Run the synthesized onto_graph_memory recipe live via dag_runner.")
@click.option("--record-memory", is_flag=True, default=False, help="Record executed experiment chain into snap_memory JSON.")
@click.option("--memory-file", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--run-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_experiment(
    query: str,
    top_k: int,
    execute: bool,
    record_memory: bool,
    memory_file: Path | None,
    run_dir: Path | None,
    output: Path | None,
) -> None:
    """Side-by-side microscope comparing md_grep, md_bm25, onto_graph_decision, and onto_graph_memory on any prompt."""
    settings = SettingsRegistry.from_env()
    res = compare_strategies_on_query(_REPO_ROOT, query, top_k=top_k, emit_recipe=True, settings=settings)
    if execute:
        best = res["full_results"]["onto_graph_memory"]
        recipe = best.get("recipe")
        if not recipe or not best.get("recipe_valid"):
            raise ComposeFailure("selection", "No valid multi-harness recipe synthesized for live execution", operation="experiment")
        _receipt, verified = execute_and_record(
            recipe,
            workspace_root=_REPO_ROOT,
            run_dir=(run_dir / "run") if run_dir is not None else None,
            settings=settings,
            record_memory=record_memory,
            memory_file=memory_file,
            memory_query=query,
            memory_tags=["experiment"],
        )
        res["execution_receipt"] = verified
    out = {
        "schema": res["schema"],
        "query": res["query"],
        "comparison": res["comparison"],
    }
    if "execution_receipt" in res:
        out["execution_receipt"] = res["execution_receipt"]
    emit_json(out, output)


@cli.command("record-episode")
@click.option("--query", required=True)
@click.option("--chain", required=True, help="Comma-separated harness names.")
@click.option("--ports", default="", help="Comma-separated ports used.")
@click.option("--tags", default="", help="Comma-separated tags.")
@click.option("--outcome", type=click.Choice(["ok", "fail"]), default="ok", show_default=True)
@click.option("--receipt", "receipt_id", default=None)
@guarded
def cmd_record_episode(query: str, chain: str, ports: str, tags: str, outcome: str, receipt_id: str | None) -> None:
    """Record a snap execution episode into cards/snap_memory.json."""
    hchain = [c.strip() for c in chain.split(",") if c.strip()]
    p_used = [p.strip() for p in ports.split(",") if p.strip()]
    t_list = [t.strip() for t in tags.split(",") if t.strip()]
    doc = record_episode(
        _REPO_ROOT / "cards" / "snap_memory.json",
        query=query,
        harness_chain=hchain,
        ports_used=p_used,
        tags=t_list,
        outcome=outcome,
        receipt_id=receipt_id,
    )
    emit_json({"schema": doc["schema"], "episode_count": doc["episode_count"], "latest_episode": doc["episodes"][-1]})


@cli.command("benchmark-landscape")
@click.option("--scenarios", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--strategies", default=",".join(DEFAULT_STRATEGIES), show_default=True)
@click.option("--disable-inhibitory", is_flag=True, default=False)
@click.option("--disable-taxonomy", is_flag=True, default=False)
@click.option("--disable-memory", is_flag=True, default=False)
@click.option("--half-life", "half_life_days", type=float, default=None, help="Memory decay half-life in days (defaults to compose.half_life_days / 14.0).")
@click.option("--execute-recipes", is_flag=True, default=False, help="Actually execute synthesized recipes via dag_runner to measure live_recipe_execution_rate.")
@click.option("--html", "html_out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_benchmark_landscape(
    scenarios: Path | None,
    strategies: str,
    disable_inhibitory: bool,
    disable_taxonomy: bool,
    disable_memory: bool,
    half_life_days: float | None,
    execute_recipes: bool,
    html_out: Path | None,
    output: Path | None,
) -> None:
    """Benchmark md_grep, md_bm25, onto_graph_decision, and onto_graph_memory with ablation toggles."""
    settings = SettingsRegistry.from_env()
    strat_list = [s.strip() for s in strategies.split(",") if s.strip()]
    report = evaluate_scenario_pack(
        _REPO_ROOT,
        scenarios_path=scenarios,
        strategies=strat_list,
        disable_inhibitory=disable_inhibitory,
        disable_taxonomy=disable_taxonomy,
        disable_memory=disable_memory,
        half_life_days=settings.resolve_half_life_days(half_life_days),
        execute_recipes=execute_recipes,
    )
    if html_out is not None:
        atomic_write_text(html_out, render_benchmark_html(report))
    summary = {"schema": report["schema"], "scenario_count": report["scenario_count"], "ablations": report["ablations"], "scorecard": report["scorecard"]}
    emit_json(report if output is not None else summary, output)


@cli.command("audit-recipes")
@click.option("--stale-days", type=float, default=30.0, show_default=True)
@click.option("--dup-threshold", type=float, default=0.80, show_default=True)
@click.option("--fail-on-broken", is_flag=True, default=False, help="Exit non-zero if any recipe is BROKEN or an exact duplicate.")
@guarded
def cmd_audit_recipes(stale_days: float, dup_threshold: float, fail_on_broken: bool) -> None:
    """Audit all recipes/*.json for validity, meta schema, staleness, duplication, and promotion candidates."""
    settings = SettingsRegistry.from_env()
    report = audit_recipes(_REPO_ROOT, stale_days=stale_days, dup_threshold=dup_threshold, settings=settings)
    if fail_on_broken and (report["counts_by_freshness"]["BROKEN"] > 0 or report["exact_duplicate_count"] > 0):
        raise ComposeFailure(
            "integrity",
            f"Recipe audit failed: {report['counts_by_freshness']['BROKEN']} broken, {report['exact_duplicate_count']} exact duplicates",
            operation="audit_recipes",
        )
    emit_json(report)


@cli.command("refresh-recipes")
@click.option("--recipe", "recipe_ids", multiple=True, help="Optional recipe ID(s) to refresh (default: all).")
@click.option("--dry-run", is_flag=True, default=False, help="Verify execution and compb: receipts without writing files.")
@click.option("--record-memory", is_flag=True, default=False, help="Also log refreshed episodes to cards/snap_memory.json.")
@guarded
def cmd_refresh_recipes(recipe_ids: tuple[str, ...], dry_run: bool, record_memory: bool) -> None:
    """Execute recipes cleanly, verify receipts, and stamp fresh meta timestamps."""
    settings = SettingsRegistry.from_env()
    emit_json(
        refresh_recipes(
            _REPO_ROOT,
            recipe_ids=list(recipe_ids) if recipe_ids else None,
            write_meta=not dry_run,
            record_memory=record_memory,
            settings=settings,
        )
    )


@cli.command("promote-episode")
@click.argument("episode_id")
@click.option("--recipe-id", default=None, help="Target recipe ID (defaults to promoted_<episode>).")
@click.option("--tier", type=click.Choice(["experimental", "canonical", "mission"]), default="experimental", show_default=True)
@click.option("--force", is_flag=True, default=False, help="Promote even if >= 80% similar to an existing recipe.")
@guarded
def cmd_promote_episode(episode_id: str, recipe_id: str | None, tier: str, force: bool) -> None:
    """Promote a verified cards/snap_memory.json episode into a deduplicated recipe JSON."""
    emit_json(promote_episode(_REPO_ROOT, episode_id, recipe_id=recipe_id, tier=tier, force=force))


@cli.command("build-fts-index")
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Output SQLite path (defaults to .compose_state/catalog.sqlite).")
@guarded
def cmd_build_fts_index(db_path: Path | None) -> None:
    """Compile canonical cards/*.md and microkernels into a SQLite FTS5 catalog."""
    emit_json(build_fts_catalog(_REPO_ROOT, db_path=db_path))


@cli.command("verify-fts-parity")
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None, help="SQLite catalog path (defaults to .compose_state/catalog.sqlite).")
@guarded
def cmd_verify_fts_parity(db_path: Path | None) -> None:
    """Verify the compiled SQLite FTS5 catalog exactly matches live cards/*.md and microkernels."""
    emit_json(verify_fts_catalog_parity(_REPO_ROOT, db_path=db_path))


@cli.command("search-fts")
@click.argument("query", required=False, default="")
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--domain", default=None)
@click.option("--port", default=None)
@click.option("--capability", default=None)
@click.option("--match", "match_mode", type=click.Choice(["auto", "all", "any", "literal"]), default="auto", show_default=True)
@click.option("--limit", type=int, default=10, show_default=True)
@click.option("--meta-only", is_flag=True, default=False, help="Return context-lean facet metadata without full cards.")
@guarded
def cmd_search_fts(
    query: str,
    db_path: Path | None,
    domain: str | None,
    port: str | None,
    capability: str | None,
    match_mode: str,
    limit: int,
    meta_only: bool,
) -> None:
    """Search the SQLite FTS5 catalog or return context-lean facet metadata."""
    target = db_path or (_REPO_ROOT / ".compose_state" / "catalog.sqlite")
    if not target.is_file():
        build_fts_catalog(_REPO_ROOT, db_path=target)
    if meta_only:
        emit_json(get_fts_meta(target, include_cards=False))
    else:
        emit_json(query_fts_catalog(target, query, domain=domain, port=port, capability=capability, match=match_mode, limit=limit))


@cli.command("inspect-settings")
@guarded
def cmd_inspect_settings() -> None:
    """Inspect effective runtime settings across 4-tier precedence (caller > runtime > env > default)."""
    emit_json(SettingsRegistry.from_env().inspect_settings())


@cli.command("test-fleet")
@click.option("--target", "targets", multiple=True, help="Specific test target key(s) from discover_test_targets.")
@click.option("--root-only", is_flag=True, default=False, help="Run only root tests/ targets.")
@click.option("--harnesses-only", is_flag=True, default=False, help="Run only scoped harness-*/tests/ targets.")
@click.option("--fail-fast", is_flag=True, default=False, help="Stop on first failing target.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_test_fleet(
    targets: tuple[str, ...],
    root_only: bool,
    harnesses_only: bool,
    fail_fast: bool,
    output: Path | None,
) -> None:
    """Run scoped root and harness pytest suites sequentially without root import collisions."""
    if root_only and harnesses_only:
        raise ComposeFailure("conflict", "Cannot specify both --root-only and --harnesses-only", operation="test_fleet")
    settings = SettingsRegistry.from_env()
    report = run_fleet_tests(
        _REPO_ROOT,
        target_keys=list(targets) if targets else None,
        include_root=not harnesses_only,
        include_harnesses=not root_only,
        fail_fast=fail_fast,
        settings=settings,
    )
    emit_json(report, output)
    if not report["passed"]:
        raise ComposeFailure(
            "io",
            f"Fleet tests failed for target(s): {', '.join(report['failed_targets'])}",
            operation="test_fleet",
        )


@cli.command("dashboard")
@click.option("--host", default="127.0.0.1", show_default=True, help="Loopback bind host (127.0.0.1 or localhost).")
@click.option("--port", type=int, default=8765, show_default=True)
@click.option(
    "--approval-store",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Optional JSON path for persisted Approval Inbox state (defaults to .compose_state/approval_inbox.json).",
)
@click.option("--no-open", is_flag=True, default=False, help="Do not auto-open the URL in the default web browser.")
@guarded
def cmd_dashboard(host: str, port: int, approval_store: Path | None, no_open: bool) -> None:
    """Launch the local browser UI testing dashboard for benchmarks, experiments & pytest suites."""
    store_path = approval_store or (_REPO_ROOT / ".compose_state" / "approval_inbox.json")
    server = create_dashboard_server(_REPO_ROOT, host=host, port=port, approval_store_path=store_path)
    bound_host, bound_port = server.server_address[:2]
    url = f"http://{bound_host}:{bound_port}/"
    click.echo(json.dumps({"status": "serving", "url": url, "hint": "Press Ctrl+C to stop"}))
    if not no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


@cli.command("watch-roots")
@click.option(
    "--connections",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Path to connections.json (defaults to repo connections.json).",
)
@click.option(
    "--state-file",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="CDC-lite watcher state file (defaults to .compose_state/root_watch.json).",
)
@click.option(
    "--receipt",
    "receipt_files",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Recipe receipt JSON files to evaluate for freshness against declared roots.",
)
@click.option(
    "--purge-removed",
    is_flag=True,
    default=False,
    help="Explicitly purge watcher baselines for roots removed from connections.json.",
)
@guarded
def cmd_watch_roots(
    connections: Path | None,
    state_file: Path | None,
    receipt_files: tuple[Path, ...],
    purge_removed: bool,
) -> None:
    """Poll declared external roots once (CDC-lite) and flag affected receipts STALE."""
    from _compose.root_watch import load_roots_metadata, poll_root_changes

    conn_path = connections or (_REPO_ROOT / "connections.json")
    st_path = state_file or (_REPO_ROOT / ".compose_state" / "root_watch.json")
    root_policies = load_roots_metadata(conn_path)
    roots_map = {rid: entry["path"] for rid, entry in root_policies.items()}
    receipts = [bounded_read_json(p, Budgets().max_bytes, operation="watch_roots") for p in receipt_files]
    report = poll_root_changes(
        roots_map,
        st_path,
        receipts=receipts,
        root_policies=root_policies,
        purge_removed=purge_removed,
    )
    emit_json(report, None)
    if report["root_errors"]:
        sys.exit(2)
    if (
        report["truncated_roots"]
        or report["changed_roots"]
        or (report["removed_from_registry"] and not purge_removed)
        or report["stale_receipts"]
        or any(r.get("freshness") != "FRESH" for r in report["receipt_freshness"])
    ):
        sys.exit(1)


@cli.command("check-root-freshness")
@click.argument("receipt_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--connections",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Path to connections.json (defaults to repo connections.json).",
)
@guarded
def cmd_check_root_freshness(receipt_file: Path, connections: Path | None) -> None:
    """Check whether a composition receipt is FRESH or STALE against live declared roots."""
    from _compose.root_watch import check_receipt_freshness_against_roots, load_roots_metadata

    conn_path = connections or (_REPO_ROOT / "connections.json")
    root_policies = load_roots_metadata(conn_path)
    roots_map = {rid: entry["path"] for rid, entry in root_policies.items()}
    receipt = bounded_read_json(receipt_file, Budgets().max_bytes, operation="check_root_freshness")
    verdict = check_receipt_freshness_against_roots(receipt, roots_map, root_policies=root_policies)
    emit_json(verdict, None)
    if verdict["freshness"] != "FRESH":
        sys.exit(1)


if __name__ == "__main__":
    cli()
