"""Pure-stdlib service layer behind ``_compose/dashboard.py`` (Studio, Triage, Recipes & Test Runner)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Sequence

from .benchmark import DEFAULT_STRATEGIES, evaluate_scenario_pack
from .cards import verify_card_parity
from .catalog import resolve_harness_cli
from .contracts import parse_strict_bool
from .dag_runner import StepExecutor, execute_and_record, invoke_harness_cli, validate_step_timeout
from .decision_engine import DecisionConfig, compare_strategies_on_query, decide_landscape
from .io_guard import Budgets, ComposeFailure, bounded_read_json, bounded_read_text, discover_harness_dirs, parse_iso_utc
from .landscape_kg import WorkspaceSnapshot, compile_landscape_graph, load_workspace_snapshot
from .microkernel import load_microkernel
from .recipe_registry import audit_recipes, find_similar_recipes, load_recipes_map
from .runtime_settings import SettingsRegistry
from .shell_env import build_subprocess_env
from .snap_memory import ebbinghaus_retention, load_snap_memory, record_episode

DASHBOARD_SCHEMA = "compose_core.dashboard/1"
PytestRunner = Callable[[list[str], Path, dict[str, str], int], tuple[int, str, str]]


def _coerce_bool(raw: Any, default: bool, *, field: str, operation: str) -> bool:
    try:
        return parse_strict_bool(raw, default=default, field=field)
    except ValueError as exc:
        raise ComposeFailure("malformed", str(exc), operation=operation) from exc


def _coerce_int(raw: Any, default: int, *, field: str, operation: str) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise ComposeFailure("malformed", f"Field {field!r} expects an integer, got bool", operation=operation)
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ComposeFailure("malformed", f"Invalid integer for {field!r}: {raw!r}", operation=operation) from exc

_TEST_TARGETS: dict[str, tuple[str, list[str], str]] = {
    "compose": ("Root Composition & Ports", ["tests/test_compose.py"], "Tests covering catalog, ports, unkeyed SHA-256 checksum tampering & live recipes"),
    "microkernel": ("Microkernels, Cards & Ontology Spider", ["tests/test_landscape_microkernel.py"], "Pure-stdlib AST, gates, Rule-37 parity, snap memory & .dialog closure"),
    "benchmark_gate": ("A/B/C/D Benchmark & Ablation Gate", ["tests/test_benchmark_landscape_decision.py"], "Asserts Onto-KG + Memory beats md_grep & md_bm25 and verifies ablations"),
    "all_landscape": ("All Root Landscape Suites", ["tests/test_compose.py", "tests/test_landscape_microkernel.py", "tests/test_benchmark_landscape_decision.py"], "Full composition + microkernel + benchmark suite"),
}

_CORE_SUITE_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "osint_core": ("OSINT Core, Case & VirusTotal Suite", "AST purity, RDAP/DNS/EXIF/PDF, case custody, cloud & VirusTotal ingestion"),
    "mlops_core": ("ML Ops Core Suite", "MLP backprop grad checks, DeepSelect TopK, survival KM, dataset & VRAM sizing"),
    "iface_core": ("Interface Studio Core Suite", "UI primitives, WebMCP guard, Gradio DAG, SSE/CORS, HyperFrames & desktop AX"),
    "portal_core": ("Portal-Hub Connector Core Suite", "Local/cloud storage, read-only SQLite/DB connectors, MCP bridges & ACP/A2A handoffs"),
    "stylo_core": ("Stylometry, Watermark & Veracity Suite", "Linguistic fingerprinting, Chi-squared/Zeta/Rolling Delta/Impostors, watermarks, NTS & rhetoric"),
    "viz_core": ("Data Analysis & Visualization Core Suite", "Descriptive EDA, Pearson/Spearman/OLS/chi-square tests & escaped SVG/Vega-Lite/HTML charts"),
}


def discover_test_targets(workspace_root: Path) -> dict[str, dict[str, Any]]:
    """Return curated root targets merged cleanly with dynamically discovered harness core and suite tests."""
    root = Path(workspace_root).resolve()
    targets: dict[str, dict[str, Any]] = {
        k: {"label": v[0], "paths": list(v[1]), "description": v[2]}
        for k, v in _TEST_TARGETS.items()
    }
    known_paths = {p for spec in _TEST_TARGETS.values() for p in spec[1]}

    for root_test in sorted((root / "tests").glob("test_*.py")) if (root / "tests").is_dir() and not (root / "tests").is_symlink() else []:
        if root_test.is_symlink():
            continue
        resolved_rt = root_test.resolve()
        if not resolved_rt.is_relative_to(root):
            continue
        rel = resolved_rt.relative_to(root).as_posix()
        if rel not in known_paths:
            key = root_test.stem
            if key not in targets:
                targets[key] = {"label": f"Root Suite: {root_test.stem}", "paths": [rel], "description": f"Auto-discovered suite ({rel})"}

    for hdir in discover_harness_dirs(root):
        tests_dir = hdir / "tests"
        if tests_dir.is_symlink() or not tests_dir.is_dir():
            continue
        hslug = hdir.name.removeprefix("harness-")
        for htest in sorted(tests_dir.glob("test_*.py")):
            if htest.is_symlink():
                continue
            resolved_ht = htest.resolve()
            if not resolved_ht.is_relative_to(hdir):
                continue
            rel = resolved_ht.relative_to(root).as_posix()
            if rel in known_paths:
                continue
            stem = htest.stem
            if stem.endswith("_core") and stem.startswith("test_"):
                core_key = stem.removeprefix("test_")
                if core_key not in targets:
                    label, desc = _CORE_SUITE_DESCRIPTIONS.get(
                        core_key,
                        (f"{hslug} Core Suite", f"Core unit & contract suite ({rel})"),
                    )
                    targets[core_key] = {"label": label, "paths": [rel], "description": desc}
                continue
            key = f"{hslug}_{stem}".replace("-", "_")
            if key not in targets:
                targets[key] = {"label": f"{hslug}: {stem}", "paths": [rel], "description": f"Auto-discovered harness suite ({rel})"}
    return targets


def build_overview_payload(
    workspace_root: Path,
    *,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """Assemble full Overview tab payload using a single workspace snapshot pass."""
    budgets = settings.resolve_budgets() if settings is not None else None
    snap = load_workspace_snapshot(workspace_root, include_memory=True, prefer_compiled_graph=False, budgets=budgets)
    parity = verify_card_parity(snap.root, snapshot=snap)
    harnesses_summary = [
        {
            "harness": hname,
            "domain": meta["domain"],
            "icm_form": meta["icm_form"],
            "purpose": meta["purpose"],
            "epistemic_stance": meta["epistemic_stance"],
            "capabilities": meta["capabilities"],
            "requires_ports": meta["requires_ports"],
            "provides_ports": meta["provides_ports"],
            "cli": meta["cli"],
            "cli_commands": meta["cli_commands"],
            "invariants": meta["invariants"],
            "stages": meta["stages"],
        }
        for hname, meta in sorted(snap.graph["harnesses"].items())
    ]
    return {
        "schema": DASHBOARD_SCHEMA,
        "harness_count": snap.catalog["harness_count"],
        "connection_count": snap.catalog["connection_count"],
        "capability_count": snap.graph["capability_count"],
        "declared_capability_count": snap.graph["declared_capability_count"],
        "unique_declared_capability_count": snap.graph["unique_declared_capability_count"],
        "ontology_capability_count": snap.graph["ontology_capability_count"],
        "snap_edge_count": snap.graph["snap_edge_count"],
        "triple_count": snap.graph["triple_count"],
        "card_parity_count": parity["verified_count"],
        "episode_count": snap.memory["episode_count"],
        "harnesses": harnesses_summary,
        "snap_edges": snap.graph["snap_edges"],
        "delegations": snap.graph["delegations"],
        "out_of_scope": snap.graph["out_of_scope"],
        "test_targets": discover_test_targets(snap.root),
    }


def run_pytest_target(
    workspace_root: Path,
    target_key: str,
    *,
    settings: SettingsRegistry | None = None,
    budgets: Budgets | None = None,
    runner: PytestRunner | None = None,
) -> dict[str, Any]:
    """Execute a curated or auto-discovered pytest suite target in a bounded subprocess."""
    root = Path(workspace_root).resolve()
    targets = discover_test_targets(root)
    if target_key not in targets:
        raise ComposeFailure("selection", f"Unknown test target {target_key!r}", operation="run_tests")
    entry = targets[target_key]
    label = str(entry["label"])
    rel_paths = list(entry["paths"])
    # Check workspace root and every test directory along rel_paths for symlinked conftest.py / __init__.py
    checked_dirs: set[Path] = {root}
    for rel_p in rel_paths:
        cand = root / rel_p
        if cand.is_symlink() or any(parent.is_symlink() for parent in cand.parents if parent != root and parent.is_relative_to(root)):
            raise ComposeFailure("access", f"Refusing symlinked test target path: {rel_p!r}", operation="run_tests")
        resolved_p = cand.resolve()
        if not resolved_p.is_relative_to(root) or not resolved_p.is_file():
            raise ComposeFailure("access", f"Test target path escapes workspace root or is missing: {rel_p!r}", operation="run_tests")
        for parent in cand.parents:
            if parent.is_relative_to(root):
                checked_dirs.add(parent)
            if parent == root:
                break
    for d in sorted(checked_dirs):
        for hook_name in ("conftest.py", "__init__.py"):
            hook_path = d / hook_name
            if hook_path.is_symlink():
                raise ComposeFailure("access", f"Refusing symlinked pytest hook {hook_path.relative_to(root).as_posix()!r}", operation="run_tests")
            if hook_path.exists() and not hook_path.resolve().is_relative_to(root):
                raise ComposeFailure("access", f"Pytest hook escapes workspace root: {hook_name}", operation="run_tests")
    cmd = [sys.executable, "-m", "pytest", "-vv", *rel_paths]
    raw_timeout = (
        budgets.step_timeout_seconds
        if budgets is not None
        else (settings.resolve_budgets().step_timeout_seconds if settings is not None else 120)
    )
    bounded_timeout = validate_step_timeout(raw_timeout)
    env = build_subprocess_env(root)
    t0 = time.perf_counter()
    if runner is not None:
        returncode, stdout_raw, stderr_raw = runner(cmd, root, env, bounded_timeout)
    else:
        try:
            proc = subprocess.run(
                cmd,
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=bounded_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ComposeFailure(
                "io",
                f"Pytest target {target_key!r} timed out after {bounded_timeout}s",
                operation="run_tests",
            ) from exc
        returncode, stdout_raw, stderr_raw = proc.returncode, proc.stdout, proc.stderr
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    lines = (stdout_raw + "\n" + stderr_raw).splitlines()
    case_rows: list[dict[str, str]] = []
    for line in lines:
        if "::" in line and (" PASSED" in line or " FAILED" in line or " SKIPPED" in line):
            parts = line.split("::", 1)
            status = "PASSED" if " PASSED" in line else ("FAILED" if " FAILED" in line else "SKIPPED")
            name = parts[1].split(" ")[0].strip()
            case_rows.append({"file": parts[0].strip(), "test": name, "status": status})
    return {
        "schema": "compose_core.test_run/1",
        "target": target_key,
        "label": label,
        "passed": returncode == 0,
        "returncode": returncode,
        "duration_ms": elapsed_ms,
        "cases": case_rows,
        "output": "\n".join(lines[-120:]),
    }


def run_fleet_tests(
    workspace_root: Path,
    *,
    target_keys: Sequence[str] | None = None,
    include_root: bool = True,
    include_harnesses: bool = True,
    fail_fast: bool = False,
    settings: SettingsRegistry | None = None,
    budgets: Budgets | None = None,
    runner: PytestRunner | None = None,
) -> dict[str, Any]:
    """Run scoped root and harness pytest suites sequentially without root import-file mismatches."""
    root = Path(workspace_root).resolve()
    all_targets = discover_test_targets(root)
    if target_keys:
        selected = list(dict.fromkeys(str(k).strip() for k in target_keys if str(k).strip()))
        unknown = [k for k in selected if k not in all_targets]
        if unknown:
            raise ComposeFailure("selection", f"Unknown test target(s): {', '.join(unknown)}", operation="run_fleet_tests")
    else:
        selected = []
        for key, spec in all_targets.items():
            if key == "all_landscape":
                continue
            paths = spec.get("paths") or []
            is_root = any(str(p).startswith("tests/") for p in paths)
            is_harness = any(str(p).startswith("harness-") for p in paths)
            if (is_root and include_root) or (is_harness and include_harnesses):
                selected.append(key)

    if not selected:
        raise ComposeFailure("selection", "No pytest targets matched selection filters", operation="run_fleet_tests")

    results: list[dict[str, Any]] = []
    passed_count = 0
    failed_targets: list[str] = []
    t0 = time.perf_counter()
    for key in selected:
        res = run_pytest_target(root, key, settings=settings, budgets=budgets, runner=runner)
        results.append({
            "target": res["target"],
            "label": res["label"],
            "passed": res["passed"],
            "returncode": res["returncode"],
            "duration_ms": res["duration_ms"],
            "case_count": len(res["cases"]),
        })
        if res["passed"]:
            passed_count += 1
        else:
            failed_targets.append(key)
            if fail_fast:
                break

    return {
        "schema": "compose_core.fleet_tests/1",
        "target_count": len(selected),
        "executed_count": len(results),
        "passed_count": passed_count,
        "failed_count": len(failed_targets),
        "passed": len(failed_targets) == 0,
        "failed_targets": failed_targets,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "results": results,
    }


def run_integrity_check(
    workspace_root: Path,
    *,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """Verify microkernel contracts, Rule-37 card parity & landscape graph freshness in one pass."""
    t0 = time.perf_counter()
    policy = SettingsRegistry.coerce_policy(settings)
    snap = load_workspace_snapshot(workspace_root, include_memory=False, prefer_compiled_graph=False, budgets=policy.budgets)
    parity = verify_card_parity(snap.root, snapshot=snap)
    live_g = snap.graph if snap.graph else compile_landscape_graph(snap.root, catalog=snap.catalog, microkernels=snap.microkernels)
    disk_g_path = snap.root / "cards" / "landscape_graph.json"
    disk_sha = (
        bounded_read_json(disk_g_path, policy.budgets.max_bytes, operation="run_integrity_check").get("landscape_sha256")
        if disk_g_path.is_file()
        else ""
    )
    fresh = bool(disk_sha == live_g["landscape_sha256"])
    return {
        "schema": "compose_core.integrity_check/1",
        "microkernel_count": len(snap.microkernels),
        "card_parity_count": parity["verified_count"],
        "landscape_fresh": fresh,
        "landscape_sha256": live_g["landscape_sha256"],
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def triage_ontology_need(
    query: str,
    workspace_root: Path,
    *,
    snapshot: WorkspaceSnapshot | None = None,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """Run the 5-Check Ontology Triage filter to advise plain search vs. multi-harness ontology pipelines."""
    ql = query.strip().lower()
    if not ql:
        raise ComposeFailure("selection", "Triage query cannot be empty", operation="triage_ontology_need")
    toks = set(ql.replace("-", " ").replace("_", " ").split())
    silo_hits = sorted(toks & {"stripe", "postgres", "sqlite", "gdrive", "drive", "s3", "crm", "contract", "osint", "pdf", "mcp"})
    agg_hits = sorted(toks & {"join", "count", "reconcile", "aggregate", "schema", "medallion", "fuse"}) + (["infer-schema"] if "infer-schema" in ql else [])
    def_hits = sorted(toks & {"definition", "metric", "certified", "owner", "drift", "policy", "shacl", "ontology", "answerable"})
    act_hits = sorted(toks & {"refund", "flag", "draft", "approve", "action", "kinetic", "dispatch", "remediate", "write"})

    cross_app = len(silo_hits) >= 2
    multi_agg = bool(agg_hits)
    disputed_defs = bool(def_hits)
    consequential = bool(act_hits)
    single_doc_lookup = not (cross_app or multi_agg or disputed_defs or consequential)

    triggers = sum([cross_app, multi_agg, disputed_defs, consequential])
    if triggers >= 2:
        rec = "ONTOLOGY_RECIPE_RECOMMENDED"
    elif triggers == 1:
        rec = "TARGETED_HARNESS_OK"
    else:
        rec = "PLAIN_SEARCH_OK"

    policy = SettingsRegistry.coerce_policy(settings)
    dec = decide_landscape(
        workspace_root,
        query,
        config=DecisionConfig(strategy="onto_graph_memory", top_k=3, half_life_days=policy.half_life_days),
        snapshot=snapshot,
    )
    return {
        "schema": "compose_core.ontology_triage/1",
        "query": query,
        "checks": {
            "single_doc_lookup": single_doc_lookup,
            "cross_app_entity_resolution": cross_app,
            "multi_source_aggregation": multi_agg,
            "disputed_metric_definitions": disputed_defs,
            "consequential_agent_action": consequential,
        },
        "signals": {"silos": silo_hits, "aggregation": agg_hits, "definitions": def_hits, "actions": act_hits},
        "ontology_triggers": triggers,
        "recommendation": rec,
        "top_harnesses": dec["selected_harnesses"],
    }


def build_recipe_dag(recipe: dict[str, Any] | None, *, step_statuses: dict[str, str] | None = None) -> dict[str, Any]:
    """Project a recipe's step dependencies into DAG nodes and typed edges."""
    if not isinstance(recipe, dict):
        return {"nodes": [], "edges": []}
    statuses = step_statuses or {}
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for st in recipe.get("steps") or []:
        sid = str(st.get("id") or "")
        nodes.append({
            "id": sid,
            "harness": str(st.get("harness") or ""),
            "stdout_port": str(st.get("stdout_port") or "json/any"),
            "status": statuses.get(sid, "ready"),
        })
        for spec in (st.get("inputs") or {}).values():
            if isinstance(spec, dict) and "." in str(spec.get("from") or ""):
                src_sid = str(spec["from"]).split(".", 1)[0]
                edges.append({"from": src_sid, "to": sid, "port": str(spec.get("port") or "json/any")})
    return {"nodes": nodes, "edges": edges}


def list_recipes(
    workspace_root: Path,
    *,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """List all recipe JSON files merged with audit freshness and structural DAG metadata."""
    policy = SettingsRegistry.coerce_policy(settings)
    recipes_dir = workspace_root / "recipes"
    loaded = load_recipes_map(recipes_dir, max_bytes=policy.budgets.max_bytes)
    audit = audit_recipes(workspace_root, loaded_recipes=loaded, settings=settings)
    audit_by_id = {r["recipe_id"]: r for r in audit["recipes"]}
    items: list[dict[str, Any]] = []
    for rid, (rf, doc) in loaded.items():
        steps = doc.get("steps") or []
        arec = audit_by_id.get(rid, {})
        meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
        items.append({
            "recipe_id": rid,
            "filename": rf.name,
            "description": str(doc.get("description") or ""),
            "step_count": len(steps),
            "harnesses": [str(s.get("harness") or "") for s in steps],
            "meta": meta,
            "tier": arec.get("tier") or meta.get("tier") or "unclassified",
            "freshness": arec.get("freshness") or "STALE",
            "last_verified_utc": arec.get("last_verified_utc"),
            "last_receipt_id": arec.get("last_receipt_id"),
            "dag": build_recipe_dag(doc),
        })
    return {
        "schema": "compose_core.recipe_catalog/1",
        "recipe_count": len(items),
        "counts_by_freshness": audit["counts_by_freshness"],
        "near_duplicate_count": audit["near_duplicate_count"],
        "promotion_candidates": audit["promotion_candidates"],
        "recipes": items,
    }


def get_recipe_audit(
    workspace_root: Path,
    *,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """Return recipe governance audit summary for the dashboard."""
    return audit_recipes(workspace_root, settings=settings)


def get_harness_detail(workspace_root: Path, harness_name: str) -> dict[str, Any]:
    """Load microkernel contract and mirrored Rule-37 card for one harness without scanning all harnesses."""
    root = Path(workspace_root).resolve()
    clean = harness_name.strip()
    if not clean.startswith("harness-") or "/" in clean or "\\" in clean or ".." in clean:
        raise ComposeFailure("selection", f"Unknown harness {harness_name!r}", operation="dashboard_harness_detail")
    hdir = (root / clean).resolve()
    if hdir.parent != root or not hdir.is_dir():
        raise ComposeFailure("selection", f"Unknown harness {harness_name!r}", operation="dashboard_harness_detail")
    try:
        mk = load_microkernel(hdir)
    except ComposeFailure as exc:
        if exc.failure_kind == "selection":
            raise ComposeFailure("selection", f"Unknown harness {harness_name!r}", operation="dashboard_harness_detail") from exc
        raise
    card_file = root / "cards" / f"{clean}.md"
    card_md = card_file.read_text(encoding="utf-8") if card_file.is_file() else ""
    return {"harness": clean, "microkernel": mk, "card_markdown": card_md}


def run_benchmark_query(
    workspace_root: Path,
    body: dict[str, Any],
    *,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """Run A/B/C/D landscape evaluation with optional ephemeral custom scenario pack."""
    strats = body.get("strategies") or list(DEFAULT_STRATEGIES)
    custom_pack = body.get("custom_scenarios")
    disable_inhibitory = _coerce_bool(body.get("disable_inhibitory"), False, field="disable_inhibitory", operation="dashboard_benchmark")
    disable_taxonomy = _coerce_bool(body.get("disable_taxonomy"), False, field="disable_taxonomy", operation="dashboard_benchmark")
    disable_memory = _coerce_bool(body.get("disable_memory"), False, field="disable_memory", operation="dashboard_benchmark")
    raw_hl = body.get("half_life_days")
    parsed_hl: float | None = None
    if raw_hl is not None:
        if isinstance(raw_hl, bool):
            raise ComposeFailure("malformed", "Field 'half_life_days' expects a float, got bool", operation="dashboard_benchmark")
        try:
            parsed_hl = float(raw_hl)
        except (TypeError, ValueError) as exc:
            raise ComposeFailure("malformed", f"Invalid float for 'half_life_days': {raw_hl!r}", operation="dashboard_benchmark") from exc
    half_life_days = SettingsRegistry.coerce_policy(settings, half_life_days=parsed_hl).half_life_days

    if custom_pack is None:
        return evaluate_scenario_pack(
            workspace_root,
            scenarios_path=None,
            strategies=strats,
            disable_inhibitory=disable_inhibitory,
            disable_taxonomy=disable_taxonomy,
            disable_memory=disable_memory,
            half_life_days=half_life_days,
            settings=settings,
        )

    with tempfile.TemporaryDirectory(prefix="compose_bench_") as tmpdir:
        tmp_file = Path(tmpdir) / "scenarios.json"
        tmp_file.write_text(json.dumps(custom_pack), encoding="utf-8")
        return evaluate_scenario_pack(
            workspace_root,
            scenarios_path=tmp_file,
            strategies=strats,
            disable_inhibitory=disable_inhibitory,
            disable_taxonomy=disable_taxonomy,
            disable_memory=disable_memory,
            half_life_days=half_life_days,
            settings=settings,
        )


def record_memory_episode(workspace_root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """Record an execution episode into ``cards/snap_memory.json`` and return summary."""
    raw_chain = body.get("harness_chain")
    if not isinstance(raw_chain, list) or not raw_chain or any(not isinstance(h, str) or not h.startswith("harness-") for h in raw_chain):
        raise ComposeFailure("malformed", "Expected non-empty 'harness_chain' list of harness-* names", operation="dashboard_memory_record")
    discovered = {p.name for p in discover_harness_dirs(workspace_root)}
    if discovered and any(h not in discovered for h in raw_chain):
        unknown = [h for h in raw_chain if h not in discovered]
        raise ComposeFailure("selection", f"Unknown harness name(s) in harness_chain: {unknown}", operation="dashboard_memory_record")
    raw_receipt = body.get("receipt_id")
    if raw_receipt is not None and not re.fullmatch(r"compb:[0-9a-f]{64}", str(raw_receipt)):
        raise ComposeFailure("malformed", "Invalid receipt_id format; expected compb:<64-hex>", operation="dashboard_memory_record")
    raw_ports = body.get("ports_used") or []
    raw_tags = body.get("tags") or []
    if not isinstance(raw_ports, list) or not isinstance(raw_tags, list):
        raise ComposeFailure("malformed", "ports_used and tags must be lists", operation="dashboard_memory_record")
    doc = record_episode(
        workspace_root / "cards" / "snap_memory.json",
        query=str(body.get("query") or ""),
        harness_chain=[str(h) for h in raw_chain],
        ports_used=[str(p) for p in raw_ports],
        tags=[str(t) for t in raw_tags],
        outcome=str(body.get("outcome") or "ok"),
        receipt_id=str(raw_receipt) if raw_receipt is not None else None,
    )
    return {"schema": doc["schema"], "episode_count": doc["episode_count"], "latest": doc["episodes"][-1]}


def run_named_recipe(
    workspace_root: Path,
    recipe_id: str,
    *,
    record_memory: bool = False,
    settings: SettingsRegistry | None = None,
    approval_store: Any | None = None,
) -> dict[str, Any]:
    """Execute an existing recipe under ``recipes/`` safely inside an isolated temp run dir."""
    recipes_dir = (workspace_root / "recipes").resolve()
    clean_id = recipe_id.removesuffix(".json").strip()
    if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
        raise ComposeFailure("access", f"Invalid recipe_id {recipe_id!r}", operation="dashboard_run_recipe")
    target = (recipes_dir / f"{clean_id}.json").resolve()
    if target.parent != recipes_dir or not target.is_file():
        raise ComposeFailure("access", f"Recipe {clean_id!r} not found under recipes/", operation="dashboard_run_recipe", path=target)
    budgets = SettingsRegistry.coerce_policy(settings).budgets
    recipe_doc = bounded_read_json(target, budgets.max_bytes, operation="dashboard_run_recipe")
    receipt, verified = execute_and_record(
        recipe_doc,
        workspace_root=workspace_root,
        budgets=budgets,
        record_memory=record_memory,
        memory_query=f"studio:{clean_id}",
        memory_tags=["studio", clean_id],
        approval_store=approval_store,
    )
    step_statuses = {s["id"]: ("ok" if s["returncode"] == 0 else "error") for s in receipt["steps"]}
    return {
        "schema": "compose_core.studio_run/1",
        "recipe_id": clean_id,
        "receipt_id": receipt["receipt_id"],
        "step_count": receipt["step_count"],
        "steps": [{"id": s["id"], "harness": s["harness"], "returncode": s["returncode"]} for s in receipt["steps"]],
        "dag": build_recipe_dag(recipe_doc, step_statuses=step_statuses),
        "verification": verified,
    }


def synthesize_and_run(
    workspace_root: Path,
    query: str,
    *,
    top_k: int = 3,
    execute: bool = False,
    record_memory: bool = False,
    settings: SettingsRegistry | None = None,
    approval_store: Any | None = None,
) -> dict[str, Any]:
    """Triage, synthesize a Rule-55 recipe, check near-duplicates, and optionally execute cleanly."""
    clean_q = query.strip()
    if not clean_q:
        raise ComposeFailure("selection", "Studio synthesis query cannot be empty", operation="studio_synthesize_run")

    policy = SettingsRegistry.coerce_policy(settings)
    budgets = policy.budgets
    half_life = policy.half_life_days
    snap = load_workspace_snapshot(
        workspace_root,
        include_memory=True,
        prefer_compiled_graph=True,
        include_recipes=True,
        budgets=budgets,
    )
    triage = triage_ontology_need(clean_q, workspace_root, snapshot=snap, settings=settings)
    cfg = DecisionConfig(strategy="onto_graph_memory", top_k=top_k, half_life_days=half_life, emit_recipe=True)
    dec = decide_landscape(workspace_root, clean_q, config=cfg, snapshot=snap)
    recipe = dec.get("recipe")
    dag = build_recipe_dag(recipe)
    existing_docs = {rid: rdoc for rid, (_rf, rdoc) in (snap.recipes or {}).items()}
    similar_recipes = find_similar_recipes(recipe, existing_docs, threshold=0.75) if isinstance(recipe, dict) else []
    execution: dict[str, Any] | None = None
    if execute:
        if not recipe or not dec.get("recipe_valid"):
            raise ComposeFailure("selection", "No valid multi-harness recipe synthesized for execution", operation="studio_synthesize_run")
        receipt, verified = execute_and_record(
            recipe,
            workspace_root=snap.root,
            budgets=budgets,
            catalog=snap.catalog,
            record_memory=record_memory,
            memory_query=clean_q,
            memory_tags=["studio", "synthesized"],
            approval_store=approval_store,
        )
        step_statuses = {s["id"]: ("ok" if s["returncode"] == 0 else "error") for s in receipt["steps"]}
        dag = build_recipe_dag(recipe, step_statuses=step_statuses)
        execution = {
            "receipt_id": receipt["receipt_id"],
            "step_count": receipt["step_count"],
            "steps": [{"id": s["id"], "harness": s["harness"], "returncode": s["returncode"]} for s in receipt["steps"]],
            "verification": verified,
            "recorded_memory": bool(record_memory),
        }
    return {
        "schema": "compose_core.studio_synthesize/1",
        "query": clean_q,
        "triage": triage,
        "selected_harnesses": dec["selected_harnesses"],
        "bridge_harnesses": dec["bridge_harnesses"],
        "recipe_valid": dec["recipe_valid"],
        "recipe": recipe,
        "dag": dag,
        "similar_recipes": similar_recipes,
        "interpretation_opinion": dec.get("interpretation_opinion"),
        "interpretation_gate": dec.get("interpretation_gate"),
        "confirm_interpretation": dec.get("confirm_interpretation"),
        "path_opinion": dec.get("path_opinion"),
        "confidence_interval": dec.get("confidence_interval"),
        "path_gate": dec.get("path_gate"),
        "executed": execution is not None,
        "execution": execution,
    }


def synthesize_and_run_request(
    workspace_root: Path,
    body: dict[str, Any],
    *,
    settings: SettingsRegistry | None = None,
    approval_store: Any | None = None,
) -> dict[str, Any]:
    """Coerce HTTP request parameters and delegate to ``synthesize_and_run``."""
    return synthesize_and_run(
        workspace_root,
        str(body.get("query") or ""),
        top_k=_coerce_int(body.get("top_k"), 3, field="top_k", operation="studio_synthesize_run"),
        execute=_coerce_bool(body.get("execute"), False, field="execute", operation="studio_synthesize_run"),
        record_memory=_coerce_bool(body.get("record_memory"), False, field="record_memory", operation="studio_synthesize_run"),
        settings=settings,
        approval_store=approval_store,
    )


def enrich_memory_payload(
    workspace_root: Path,
    *,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """Load snap memory enriched with current Ebbinghaus retention weights via shared ISO parser."""
    policy = SettingsRegistry.coerce_policy(settings)
    mem = load_snap_memory(workspace_root / "cards" / "snap_memory.json", budgets=policy.budgets)
    now_dt = datetime.now(timezone.utc)
    enriched = []
    for ep in mem.get("episodes") or []:
        obs = str(ep.get("observed_at_utc") or "")
        try:
            obs_dt = parse_iso_utc(obs) if obs else now_dt
            age_days = max(0.0, (now_dt - obs_dt).total_seconds() / 86400.0)
        except ValueError:
            age_days = 0.0
        enriched.append({**ep, "retention_weight": ebbinghaus_retention(age_days, stability_days=policy.half_life_days)})
    return {**mem, "episodes": enriched}


def run_experiment_query(
    workspace_root: Path,
    body: dict[str, Any],
    *,
    settings: SettingsRegistry | None = None,
    approval_store: Any | None = None,
) -> dict[str, Any]:
    """Execute 4-strategy comparison on a prompt with optional live recipe execution."""
    query = str(body.get("query") or "")
    top_k = _coerce_int(body.get("top_k"), 3, field="top_k", operation="dashboard_experiment")
    execute = _coerce_bool(body.get("execute"), False, field="execute", operation="dashboard_experiment")
    policy = SettingsRegistry.coerce_policy(settings)
    budgets = policy.budgets
    half_life = policy.half_life_days
    snap = load_workspace_snapshot(workspace_root, include_memory=True, prefer_compiled_graph=True, budgets=budgets)

    res = compare_strategies_on_query(
        workspace_root,
        query,
        top_k=top_k,
        emit_recipe=True,
        snapshot=snap,
        settings=settings,
        half_life_days=half_life,
    )
    disable_inhibitory = _coerce_bool(body.get("disable_inhibitory"), False, field="disable_inhibitory", operation="dashboard_experiment")
    disable_taxonomy = _coerce_bool(body.get("disable_taxonomy"), False, field="disable_taxonomy", operation="dashboard_experiment")
    disable_memory = _coerce_bool(body.get("disable_memory"), False, field="disable_memory", operation="dashboard_experiment")
    if disable_inhibitory or disable_taxonomy or disable_memory:
        cfg = DecisionConfig(
            strategy="onto_graph_memory",
            top_k=top_k,
            use_taxonomy=not disable_taxonomy,
            use_inhibitory=not disable_inhibitory,
            use_memory=not disable_memory,
            half_life_days=half_life,
            emit_recipe=True,
        )
        res["full_results"]["onto_graph_memory"] = decide_landscape(workspace_root, query, config=cfg, snapshot=snap)

    if execute:
        best = res["full_results"]["onto_graph_memory"]
        recipe = best.get("recipe")
        if not recipe or not best.get("recipe_valid"):
            raise ComposeFailure("selection", "No valid multi-harness recipe synthesized for execution", operation="dashboard_experiment")
        _receipt, verified = execute_and_record(
            recipe,
            workspace_root=workspace_root,
            budgets=budgets,
            catalog=snap.catalog,
            approval_store=approval_store,
        )
        res["execution_receipt"] = verified
    return res


def inspect_runtime_settings(settings: SettingsRegistry) -> dict[str, Any]:
    """Return effective settings and revision from the active SettingsRegistry."""
    return settings.inspect_settings()


def update_runtime_settings(settings: SettingsRegistry, body: dict[str, Any]) -> dict[str, Any]:
    """Apply atomic CAS runtime settings changes from a dashboard request body."""
    changes = body.get("changes")
    if not isinstance(changes, list):
        raise ComposeFailure("malformed", "Expected 'changes' list in settings update", operation="update_settings")
    raw_rev = body.get("expected_revision")
    expected_rev = _coerce_int(raw_rev, 0, field="expected_revision", operation="update_settings") if raw_rev is not None else None
    return settings.update_settings(changes, expected_revision=expected_rev)


def _project_stylometry_lab_response(
    report: dict[str, Any],
    *,
    mode: str,
    analyzed_text: str,
    watermark_text: str,
) -> dict[str, Any]:
    envelopes = report.get("bundle", {}).get("envelopes") or []
    by_kind = {str(((e.get("artifact") or {}).get("detected_kind")) or ""): e for e in envelopes if isinstance(e, dict)}
    payload: dict[str, Any] = {
        "schema": "compose_core.stylometry_lab/1",
        "mode": mode,
        "analyzed_text": analyzed_text,
        "watermark_text": watermark_text,
        "fingerprint": (by_kind.get("text_fingerprint") or {}).get("facets", {}).get("fingerprint", {}).get("data"),
        "compare_authors": (by_kind.get("author_comparison") or {}).get("facets", {}).get("stylometry", {}).get("data"),
        "rolling_delta": (by_kind.get("rolling_delta") or {}).get("facets", {}).get("stylometry", {}).get("data"),
        "watermarks": (by_kind.get("watermark_scan") or {}).get("facets", {}).get("watermarks", {}).get("data"),
        "veracity": (by_kind.get("veracity_audit") or {}).get("facets", {}).get("veracity", {}).get("data"),
        "rhetoric_logic": (by_kind.get("rhetoric_logic_audit") or {}).get("facets", {}).get("rhetoric_logic", {}).get("data"),
    }
    if mode == "fixtures":
        payload["pipeline_report"] = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}
        payload["bundle_id"] = report.get("bundle_id")
        payload["kg_triples"] = report.get("kg_triples")
        payload["impostors"] = (by_kind.get("impostors_verification") or {}).get("facets", {}).get("stylometry", {}).get("data")
    return payload


def run_stylometry_analysis(
    workspace_root: Path,
    body: dict[str, Any],
    *,
    settings: SettingsRegistry | None = None,
    executor: StepExecutor | None = None,
) -> dict[str, Any]:
    """Execute isolated ``harness-stylometry-forensics`` analysis via unified harness CLI invocation seam."""
    root = Path(workspace_root).resolve()
    stylo_root = root / "harness-stylometry-forensics"
    policy = SettingsRegistry.coerce_policy(settings)
    cli_path = resolve_harness_cli(root, "harness-stylometry-forensics")

    mode = str(body.get("mode") or "inline").strip().lower()
    if mode not in {"inline", "fixtures"}:
        raise ComposeFailure("selection", f"Unsupported stylometry mode {mode!r}", operation="dashboard_stylometry")

    if mode == "fixtures":
        manifest_path = stylo_root / "fixtures" / "stylo_manifest.json"
        report = invoke_harness_cli(
            root,
            "harness-stylometry-forensics",
            ["run-pipeline", str(manifest_path), "--detail", "complete"],
            cli_path=cli_path,
            budgets=policy.budgets,
            executor=executor,
            operation="stylo_pipeline",
            label="stylo_pipeline",
        )
        if not isinstance(report, dict):
            raise ComposeFailure("malformed", "Expected JSON object from stylo_cli (stylo_pipeline)", operation="stylo_pipeline")
        suspect_txt = bounded_read_text(stylo_root / "fixtures" / "sample_suspect.txt", 256 * 1024, operation="stylo_fixture_read")
        wm_txt = bounded_read_text(stylo_root / "fixtures" / "sample_watermarked.txt", 256 * 1024, operation="stylo_fixture_read")
        return _project_stylometry_lab_response(report, mode="fixtures", analyzed_text=suspect_txt, watermark_text=wm_txt)

    text = str(body.get("text") or "")
    if not text.strip():
        raise ComposeFailure("selection", "Input text cannot be empty for stylometry analysis", operation="dashboard_stylometry")
    if len(text.encode("utf-8")) > 512 * 1024:
        raise ComposeFailure("truncated", "Inline stylometry text exceeds 512 KiB budget", operation="dashboard_stylometry")

    candidates = body.get("candidates")
    if candidates is not None and not isinstance(candidates, dict):
        raise ComposeFailure("malformed", "Optional 'candidates' must be a JSON object mapping author -> texts", operation="dashboard_stylometry")

    spec: dict[str, Any] = {
        "target_text": text,
        "target_label": "inline:dashboard",
        "rolling_window_size": max(15, _coerce_int(body.get("window_size"), 35, field="window_size", operation="dashboard_stylometry")),
        "rolling_step": max(5, _coerce_int(body.get("step"), 15, field="step", operation="dashboard_stylometry")),
    }
    if candidates:
        spec["candidates"] = candidates
    if _coerce_bool(body.get("use_fixture_references"), True, field="use_fixture_references", operation="dashboard_stylometry"):
        vp = stylo_root / "fixtures" / "vault_samples.json"
        sp = stylo_root / "fixtures" / "signatures.json"
        if vp.is_file():
            spec["vault_texts"] = bounded_read_json(vp, 256 * 1024, operation="stylo_vault_read")
        if sp.is_file():
            spec["signatures_doc"] = bounded_read_json(sp, 256 * 1024, operation="stylo_sigs_read")

    report = invoke_harness_cli(
        root,
        "harness-stylometry-forensics",
        ["analyze-json", "-", "--detail", "complete"],
        cli_path=cli_path,
        budgets=policy.budgets,
        executor=executor,
        stdin_text=json.dumps(spec, ensure_ascii=False),
        operation="stylo_analyze_json",
        label="stylo_analyze_json",
    )
    if not isinstance(report, dict):
        raise ComposeFailure("malformed", "Expected JSON object from stylo_cli (stylo_analyze_json)", operation="stylo_analyze_json")
    return _project_stylometry_lab_response(report, mode="inline", analyzed_text=text, watermark_text=text)
