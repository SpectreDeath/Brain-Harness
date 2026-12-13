"""Localhost testing & experimentation dashboard for spawned-harnesses (pure Python 3.11+ stdlib).

Serves an offline-capable single-page dark-mode browser UI backed by JSON APIs over
``http.server.ThreadingHTTPServer`` bound strictly to loopback (``127.0.0.1``).
"""

from __future__ import annotations

from functools import partial
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any
from urllib.parse import urlparse

from .approval_store import ApprovalStore
from .benchmark import DEFAULT_STRATEGIES, evaluate_scenario_pack
from .cards import verify_card_parity
from .catalog import build_catalog
from .dag_runner import inspect_receipt, run_recipe, validate_recipe
from .decision_engine import DecisionConfig, compare_strategies_on_query, decide_landscape
from .io_guard import Budgets, ComposeFailure, canonical_json, sha256_hex
from .landscape_kg import compile_landscape_graph
from .microkernel import load_all_microkernels
from .recipe_registry import audit_recipes, find_similar_recipes
from .snap_memory import ebbinghaus_retention, load_snap_memory, record_episode

DASHBOARD_SCHEMA = "compose_core.dashboard/1"
_MAX_BODY_BYTES = 256 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_TEST_TARGETS: dict[str, tuple[str, list[str], str]] = {
    "compose": ("Root Composition & Ports", ["tests/test_compose.py"], "10 tests covering catalog, ports, cryptographic tampering & live recipes"),
    "microkernel": ("Microkernels, Cards & Ontology Spider", ["tests/test_landscape_microkernel.py"], "Pure-stdlib AST, gates, Rule-37 parity, snap memory & .dialog closure"),
    "benchmark_gate": ("A/B/C/D Benchmark & Ablation Gate", ["tests/benchmark_landscape_decision.py"], "Asserts Onto-KG + Memory beats md_grep & md_bm25 and verifies ablations"),
    "osint_core": ("OSINT Core, Case & VirusTotal Suite", ["harness-osint/tests/test_osint_core.py"], "AST purity, RDAP/DNS/EXIF/PDF, case custody, cloud & VirusTotal ingestion"),
    "mlops_core": ("ML Ops Core Suite", ["harness-ml-ops/tests/test_mlops_core.py"], "MLP backprop grad checks, DeepSelect TopK, survival KM, dataset & VRAM sizing"),
    "iface_core": ("Interface Studio Core Suite", ["harness-interface-studio/tests/test_iface_core.py"], "UI primitives, WebMCP guard, Gradio DAG, SSE/CORS, HyperFrames & desktop AX"),
    "portal_core": ("Portal-Hub Connector Core Suite", ["harness-portal-hub/tests/test_portal_core.py"], "Local/cloud storage, read-only SQLite/DB connectors, MCP bridges & ACP/A2A handoffs"),
    "all_landscape": ("All Root Landscape Suites", ["tests/test_compose.py", "tests/test_landscape_microkernel.py", "tests/benchmark_landscape_decision.py"], "Full composition + microkernel + benchmark suite"),
}


def _build_overview_payload(workspace_root: Path) -> dict[str, Any]:
    graph = compile_landscape_graph(workspace_root)
    memory = load_snap_memory(workspace_root / "cards" / "snap_memory.json")
    catalog = build_catalog(workspace_root)
    parity = verify_card_parity(workspace_root)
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
        for hname, meta in sorted(graph["harnesses"].items())
    ]
    return {
        "schema": DASHBOARD_SCHEMA,
        "harness_count": catalog["harness_count"],
        "connection_count": catalog["connection_count"],
        "capability_count": graph["capability_count"],
        "declared_capability_count": graph["declared_capability_count"],
        "unique_declared_capability_count": graph["unique_declared_capability_count"],
        "ontology_capability_count": graph["ontology_capability_count"],
        "snap_edge_count": graph["snap_edge_count"],
        "triple_count": graph["triple_count"],
        "card_parity_count": parity["verified_count"],
        "episode_count": memory["episode_count"],
        "harnesses": harnesses_summary,
        "snap_edges": graph["snap_edges"],
        "delegations": graph["delegations"],
        "out_of_scope": graph["out_of_scope"],
        "test_targets": {k: {"label": v[0], "paths": v[1], "description": v[2]} for k, v in _TEST_TARGETS.items()},
    }


def _run_pytest_target(workspace_root: Path, target_key: str) -> dict[str, Any]:
    if target_key not in _TEST_TARGETS:
        raise ComposeFailure("selection", f"Unknown test target {target_key!r}", operation="run_tests")
    label, rel_paths, _ = _TEST_TARGETS[target_key]
    cmd = [sys.executable, "-m", "pytest", "-vv", *rel_paths]
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=workspace_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    lines = (proc.stdout + "\n" + proc.stderr).splitlines()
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
        "passed": proc.returncode == 0,
        "returncode": proc.returncode,
        "duration_ms": elapsed_ms,
        "cases": case_rows,
        "output": "\n".join(lines[-120:]),
    }


def _run_integrity_check(workspace_root: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    mks = load_all_microkernels(workspace_root)
    parity = verify_card_parity(workspace_root)
    live_g = compile_landscape_graph(workspace_root)
    disk_g_path = workspace_root / "cards" / "landscape_graph.json"
    disk_sha = json.loads(disk_g_path.read_text(encoding="utf-8")).get("landscape_sha256") if disk_g_path.is_file() else ""
    fresh = bool(disk_sha == live_g["landscape_sha256"])
    return {
        "schema": "compose_core.integrity_check/1",
        "microkernel_count": len(mks),
        "card_parity_count": parity["verified_count"],
        "landscape_fresh": fresh,
        "landscape_sha256": live_g["landscape_sha256"],
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def triage_ontology_need(query: str, workspace_root: Path) -> dict[str, Any]:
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

    dec = decide_landscape(workspace_root, query, config=DecisionConfig(strategy="onto_graph_memory", top_k=3))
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


def _build_recipe_dag(recipe: dict[str, Any] | None, *, step_statuses: dict[str, str] | None = None) -> dict[str, Any]:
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


def _list_recipes(workspace_root: Path) -> dict[str, Any]:
    recipes_dir = workspace_root / "recipes"
    audit = audit_recipes(workspace_root)
    audit_by_id = {r["recipe_id"]: r for r in audit["recipes"]}
    items: list[dict[str, Any]] = []
    if recipes_dir.is_dir():
        for rf in sorted(recipes_dir.glob("*.json")):
            doc = json.loads(rf.read_text(encoding="utf-8"))
            rid = str(doc.get("recipe_id") or rf.stem)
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
                "dag": _build_recipe_dag(doc),
            })
    return {
        "schema": "compose_core.recipe_catalog/1",
        "recipe_count": len(items),
        "counts_by_freshness": audit["counts_by_freshness"],
        "near_duplicate_count": audit["near_duplicate_count"],
        "promotion_candidates": audit["promotion_candidates"],
        "recipes": items,
    }


def _run_named_recipe(workspace_root: Path, recipe_id: str, *, record_memory: bool = False) -> dict[str, Any]:
    recipes_dir = (workspace_root / "recipes").resolve()
    clean_id = recipe_id.removesuffix(".json").strip()
    if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
        raise ComposeFailure("access", f"Invalid recipe_id {recipe_id!r}", operation="dashboard_run_recipe")
    target = (recipes_dir / f"{clean_id}.json").resolve()
    if target.parent != recipes_dir or not target.is_file():
        raise ComposeFailure("access", f"Recipe {clean_id!r} not found under recipes/", operation="dashboard_run_recipe", path=target)
    recipe_doc = json.loads(target.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="compose_studio_") as tmpdir:
        receipt = run_recipe(target, workspace_root=workspace_root, run_dir=Path(tmpdir) / "run", budgets=Budgets())
    verified = inspect_receipt(receipt, verify=True)
    if record_memory:
        record_episode(
            workspace_root / "cards" / "snap_memory.json",
            query=f"studio:{clean_id}",
            harness_chain=list(dict.fromkeys(str(s["harness"]) for s in receipt.get("steps") or [])),
            ports_used=sorted({str(s.get("stdout_port") or "") for s in receipt.get("steps") or [] if s.get("stdout_port")}),
            tags=["studio", clean_id],
            outcome="ok",
            receipt_id=receipt["receipt_id"],
        )
    step_statuses = {s["id"]: ("ok" if s["returncode"] == 0 else "error") for s in receipt["steps"]}
    return {
        "schema": "compose_core.studio_run/1",
        "recipe_id": clean_id,
        "receipt_id": receipt["receipt_id"],
        "step_count": receipt["step_count"],
        "steps": [{"id": s["id"], "harness": s["harness"], "returncode": s["returncode"]} for s in receipt["steps"]],
        "dag": _build_recipe_dag(recipe_doc, step_statuses=step_statuses),
        "verification": verified,
    }


def _synthesize_and_run(
    workspace_root: Path,
    query: str,
    *,
    top_k: int = 3,
    execute: bool = False,
    record_memory: bool = False,
) -> dict[str, Any]:
    clean_q = query.strip()
    if not clean_q:
        raise ComposeFailure("selection", "Studio synthesis query cannot be empty", operation="studio_synthesize_run")
    triage = triage_ontology_need(clean_q, workspace_root)
    cfg = DecisionConfig(strategy="onto_graph_memory", top_k=top_k, emit_recipe=True)
    dec = decide_landscape(workspace_root, clean_q, config=cfg)
    recipe = dec.get("recipe")
    dag = _build_recipe_dag(recipe)
    existing_docs: dict[str, dict[str, Any]] = {}
    rdir = workspace_root / "recipes"
    if rdir.is_dir():
        for rf in sorted(rdir.glob("*.json")):
            rdoc = json.loads(rf.read_text(encoding="utf-8"))
            existing_docs[str(rdoc.get("recipe_id") or rf.stem)] = rdoc
    similar_recipes = find_similar_recipes(recipe, existing_docs, threshold=0.75) if isinstance(recipe, dict) else []
    execution: dict[str, Any] | None = None
    if execute:
        if not recipe or not dec.get("recipe_valid"):
            raise ComposeFailure("selection", "No valid multi-harness recipe synthesized for execution", operation="studio_synthesize_run")
        validate_recipe(recipe, build_catalog(workspace_root))
        with tempfile.TemporaryDirectory(prefix="compose_synth_run_") as tmpdir:
            rpath = Path(tmpdir) / "synthesized_recipe.json"
            rpath.write_text(json.dumps(recipe, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            receipt = run_recipe(rpath, workspace_root=workspace_root, run_dir=Path(tmpdir) / "run", budgets=Budgets())
        verified = inspect_receipt(receipt, verify=True)
        step_statuses = {s["id"]: ("ok" if s["returncode"] == 0 else "error") for s in receipt["steps"]}
        dag = _build_recipe_dag(recipe, step_statuses=step_statuses)
        recorded = False
        if record_memory:
            record_episode(
                workspace_root / "cards" / "snap_memory.json",
                query=clean_q,
                harness_chain=list(dict.fromkeys(str(s["harness"]) for s in receipt.get("steps") or [])),
                ports_used=sorted({str(s.get("stdout_port") or "") for s in receipt.get("steps") or [] if s.get("stdout_port")}),
                tags=["studio", "synthesized"],
                outcome="ok",
                receipt_id=receipt["receipt_id"],
            )
            recorded = True
        execution = {
            "receipt_id": receipt["receipt_id"],
            "step_count": receipt["step_count"],
            "steps": [{"id": s["id"], "harness": s["harness"], "returncode": s["returncode"]} for s in receipt["steps"]],
            "verification": verified,
            "recorded_memory": recorded,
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


def _portal_eval_action(workspace_root: Path, call: dict[str, Any], catalog_path: Path) -> dict[str, Any]:
    portal_cli = workspace_root / "harness-portal-hub" / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
    with tempfile.TemporaryDirectory(prefix="compose_eval_act_") as tmpdir:
        call_file = Path(tmpdir) / "call.json"
        call_file.write_text(json.dumps(call, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(portal_cli), "eval-action", str(call_file), "--catalog", str(catalog_path)],
            cwd=str(workspace_root / "harness-portal-hub"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
    if proc.returncode != 0:
        raise ComposeFailure("io", f"portal_cli eval-action failed: {proc.stderr or proc.stdout}", operation="portal_eval_action")
    return json.loads(proc.stdout)


def _load_approval_queue(workspace_root: Path, approval_store: ApprovalStore) -> dict[str, Any]:
    silos_dir = workspace_root / "harness-portal-hub" / "fixtures" / "acme_silos"
    catalog_path = silos_dir / "acme_kinetic_catalog.json"
    calls = json.loads((silos_dir / "acme_kinetic_calls.json").read_text(encoding="utf-8"))
    evaluated: list[dict[str, Any]] = []
    for idx, call in enumerate(calls):
        env = _portal_eval_action(workspace_root, call, catalog_path)
        data = env["facets"]["kinetic_action"]["data"]
        evaluated.append({
            "index": idx,
            "call": call,
            "decision": data["decision"],
            "action_audit_id": data["action_audit_id"],
            "evidence_id": env["evidence_id"],
            "opinion": data.get("opinion"),
            "confidence_interval": data.get("confidence_interval"),
            "envelope": env,
        })
    return approval_store.list_state(evaluated)


def _submit_approval(workspace_root: Path, approval_store: ApprovalStore, call: dict[str, Any]) -> dict[str, Any]:
    silos_dir = workspace_root / "harness-portal-hub" / "fixtures" / "acme_silos"
    catalog_path = silos_dir / "acme_kinetic_catalog.json"
    env = _portal_eval_action(workspace_root, call, catalog_path)
    entry = approval_store.submit(call, env)
    state = _load_approval_queue(workspace_root, approval_store)
    return {
        "schema": "compose_core.approval_submit/1",
        "persisted": approval_store.persisted,
        "entry": entry,
        "pending_count": state["pending_count"],
    }


def _decide_approval(workspace_root: Path, approval_store: ApprovalStore, call: dict[str, Any], *, approved: bool, reviewer: str = "operator") -> dict[str, Any]:
    silos_dir = workspace_root / "harness-portal-hub" / "fixtures" / "acme_silos"
    catalog_path = silos_dir / "acme_kinetic_catalog.json"
    if approved:
        updated_call = {**call, "human_approved": True, "reviewer": reviewer}
        env = _portal_eval_action(workspace_root, updated_call, catalog_path)
        data = env["facets"]["kinetic_action"]["data"]
        res = {
            "schema": "compose_core.approval_decision/1",
            "approved": True,
            "reviewer": reviewer,
            "decision": data["decision"],
            "action_audit_id": data["action_audit_id"],
            "evidence_id": env["evidence_id"],
            "envelope": env,
            "persisted": approval_store.persisted,
        }
        approval_store.record_decision(call, res)
        return res
    deny_core = {
        "action_id": str(call.get("action_id") or ""),
        "caller": str(call.get("caller") or "agent"),
        "decision": "DENY",
        "reviewer": reviewer,
        "approved": False,
        "reason": f"Rejected by human operator {reviewer!r}",
    }
    res = {
        "schema": "compose_core.approval_decision/1",
        "approved": False,
        "reviewer": reviewer,
        "decision": "DENY",
        "action_audit_id": "act:" + sha256_hex(canonical_json(deny_core)),
        "reason": deny_core["reason"],
        "persisted": approval_store.persisted,
    }
    approval_store.record_decision(call, res)
    return res


def render_dashboard_html() -> str:
    """Return the standalone offline dark-mode HTML/CSS/JS test suite dashboard."""
    return r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Spawned Harnesses — Testing &amp; Ontological Decision Lab</title>
<style>
  :root {
    --bg: #0d1117; --surface: #161b22; --surface2: #1c222b; --border: #30363d;
    --text: #e6edf3; --muted: #8b949e; --blue: #58a6ff; --green: #3fb950;
    --red: #f85149; --amber: #d29922; --purple: #bc8cff;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.45; }
  code, pre, .mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
  .wrap { max-width: 1320px; margin: 0 auto; padding: 20px 24px 60px; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 14px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 18px; }
  h1 { margin: 0; font-size: 20px; font-weight: 700; display: flex; align-items: center; gap: 10px; }
  .pills { display: flex; flex-wrap: wrap; gap: 8px; }
  .pill { font-size: 12px; padding: 4px 10px; border-radius: 999px; background: var(--surface); border: 1px solid var(--border); color: var(--muted); }
  .pill strong { color: var(--text); }
  .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }
  .tab { background: var(--surface); color: var(--muted); border: 1px solid var(--border); padding: 8px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600; transition: .15s; }
  .tab:hover { color: var(--text); border-color: var(--blue); }
  .tab.active { background: #13233a; color: var(--blue); border-color: var(--blue); }
  .panel { display: none; }
  .panel.active { display: block; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }
  .row { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 16px; }
  .grid-4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; }
  button, .btn { background: #238636; color: #fff; border: 1px solid rgba(240,246,252,.12); padding: 8px 14px; border-radius: 7px; font-size: 13px; font-weight: 600; cursor: pointer; }
  button:hover { filter: brightness(1.1); }
  button.secondary { background: var(--surface2); color: var(--text); border-color: var(--border); }
  button.blue { background: #1f6feb; }
  button.purple { background: #6e40c9; }
  button:disabled { opacity: 0.5; cursor: wait; }
  input[type="text"], input[type="number"], textarea, select {
    background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 7px; padding: 8px 10px; font-size: 13px;
  }
  input[type="text"], textarea { width: 100%; }
  label.chk { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--muted); cursor: pointer; user-select: none; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .04em; background: var(--bg); }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }
  .b-ok { background: rgba(63,185,80,.15); color: var(--green); border: 1px solid rgba(63,185,80,.4); }
  .b-err { background: rgba(248,81,73,.15); color: var(--red); border: 1px solid rgba(248,81,73,.4); }
  .b-warn { background: rgba(210,153,34,.15); color: var(--amber); border: 1px solid rgba(210,153,34,.4); }
  .b-info { background: rgba(88,166,255,.15); color: var(--blue); border: 1px solid rgba(88,166,255,.4); }
  .b-purp { background: rgba(188,140,255,.15); color: var(--purple); border: 1px solid rgba(188,140,255,.4); }
  pre { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 12px; overflow: auto; max-height: 380px; font-size: 12px; color: #c9d1d9; }
  .presets { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .preset { font-size: 12px; padding: 4px 10px; background: var(--bg); border: 1px solid var(--border); color: var(--blue); border-radius: 6px; cursor: pointer; }
  .preset:hover { border-color: var(--blue); }
  svg#kg-svg { width: 100%; height: 470px; background: var(--bg); border: 1px solid var(--border); border-radius: 8px; }
  .muted { color: var(--muted); font-size: 12px; }
  .stat-num { font-size: 24px; font-weight: 700; }
  .iv-wrap { display: inline-flex; align-items: center; gap: 8px; vertical-align: middle; }
  .iv-bar { display: inline-flex; width: 110px; height: 8px; border-radius: 999px; overflow: hidden; background: var(--bg); border: 1px solid var(--border); }
  .iv-b { background: var(--green); height: 100%; }
  .iv-u { background: var(--amber); opacity: 0.65; height: 100%; }
  .iv-d { background: var(--red); opacity: 0.55; height: 100%; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Spawned Harnesses <span class="badge b-info">Testing &amp; Ontological Decision Lab</span></h1>
      <div class="muted" style="margin-top:4px;">Interactive A/B/C/D ablation benchmark, prompt microscope, pytest suite runner, Rule-37 card explorer &amp; snap memory</div>
    </div>
    <div class="pills" id="top-pills">
      <span class="pill">Loading telemetry...</span>
    </div>
  </header>

  <div class="tabs">
    <button class="tab active" data-tab="bench">1. Benchmark &amp; Ablations</button>
    <button class="tab" data-tab="microscope">2. Prompt Microscope</button>
    <button class="tab" data-tab="tests">3. Pytest Suite Runner</button>
    <button class="tab" data-tab="graph">4. Landscape Graph &amp; Cards</button>
    <button class="tab" data-tab="memory">5. Snap Memory Log</button>
    <button class="tab" data-tab="studio">6. Snap Studio &amp; Triage</button>
    <button class="tab" data-tab="approvals">7. Human Approval Inbox</button>
  </div>

  <!-- TAB 1: BENCHMARK & ABLATIONS -->
  <section id="tab-bench" class="panel active">
    <div class="card">
      <div class="row" style="justify-content: space-between;">
        <div class="row">
          <button id="btn-run-bench">Run 26-Scenario A/B/C/D Benchmark</button>
          <label class="chk"><input type="checkbox" id="abl-inh" /> Disable Inhibitory (<code>OUT_OF_SCOPE_FOR</code>)</label>
          <label class="chk"><input type="checkbox" id="abl-tax" /> Disable Taxonomy (<code>SUB_CAPABILITY_OF</code>)</label>
          <label class="chk"><input type="checkbox" id="abl-mem" /> Disable Snap Memory</label>
          <label class="chk">Half-Life (days): <input type="number" id="abl-hl" value="14" min="1" max="365" style="width:72px;" /></label>
        </div>
        <span class="muted" id="bench-status">Ready</span>
      </div>
      <details style="margin-top:12px;">
        <summary class="muted" style="cursor:pointer;">Optional: paste custom scenario pack JSON (leave empty to use checked-in <code>cards/benchmarks/landscape_scenarios.json</code>)</summary>
        <textarea id="custom-scenarios" rows="5" placeholder='{"schema":"compose_core.benchmark_scenarios/1","scenarios":[{"id":"custom_1","category":"boundary_trap","query":"...","expected_harnesses":["harness-osint"],"forbidden_harnesses":["harness-reverse-engineering"],"top_k":2}]}' style="margin-top:8px;"></textarea>
      </details>
    </div>

    <div class="card" id="bench-summary-card" style="display:none;">
      <h3 style="margin-top:0;">Scorecard Comparison</h3>
      <div style="overflow-x:auto;">
        <table id="bench-table">
          <thead>
            <tr>
              <th>Strategy</th><th>Top-K F1</th><th>Precision / Recall</th><th>OOS Violation Rate</th>
              <th>Bridge Recall</th><th>Valid Recipe</th><th>Mean Tokens</th><th>Latency</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <div class="card" id="bench-details-card" style="display:none;">
      <div class="row" style="justify-content:space-between; margin-bottom:10px;">
        <h3 style="margin:0;">Per-Scenario Drilldown</h3>
        <label class="chk"><input type="checkbox" id="bench-only-diff" /> Show only scenarios with errors or differences</label>
      </div>
      <div style="overflow-x:auto; max-height: 460px;">
        <table id="bench-details-table">
          <thead>
            <tr><th>ID &amp; Category</th><th>Expected</th><th><code>md_grep</code></th><th><code>md_bm25</code></th><th><code>onto_graph_decision</code></th><th><code>onto_graph_memory</code></th></tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 2: PROMPT MICROSCOPE -->
  <section id="tab-microscope" class="panel">
    <div class="card">
      <div class="row">
        <div style="flex:1; min-width:280px;">
          <input type="text" id="exp-query" value="use osint recon tools to disassemble firmware and inspect ELF binary" placeholder="Enter any goal, trap, or multi-harness workflow prompt..." />
        </div>
        <button id="btn-run-exp" class="blue">Compare All 4 Strategies</button>
        <button id="btn-run-exec" class="purple">Synthesize &amp; Execute Live Recipe</button>
      </div>
      <div class="presets">
        <span class="muted">Presets:</span>
        <span class="preset" data-q="use osint recon tools to disassemble firmware and inspect ELF binary">Boundary Trap: wrong harness OSINT + ELF</span>
        <span class="preset" data-q="audit kubernetes rbac manifests and ingest sarif into security forensics and knowledge graph">Multi-Hop: K8s -&gt; SARIF -&gt; Security -&gt; KG</span>
        <span class="preset" data-q="run osint recon exif gps geojson export into geospatial gis crs check">Multi-Hop: OSINT -&gt; GeoJSON -&gt; GIS</span>
        <span class="preset" data-q="threat intelligence and digital investigation for malware indicator triage">Taxonomy: threat intel &amp; malware IOC</span>
        <span class="preset" data-q="govern temporal memory knowledge vault shacl audit">Memory: temporal vault + SHACL</span>
      </div>
    </div>

    <div id="exp-results" class="grid-2"></div>
    <div class="card" id="exp-recipe-card" style="display:none;">
      <div class="row" style="justify-content:space-between;">
        <h3 style="margin:0;">Synthesized Recipe &amp; Execution Receipt</h3>
        <button id="btn-save-ep" class="secondary">Record Chain to Snap Memory</button>
      </div>
      <pre id="exp-recipe-pre" style="margin-top:10px;"></pre>
    </div>
  </section>

  <!-- TAB 3: PYTEST RUNNER -->
  <section id="tab-tests" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <div class="row" id="test-buttons"></div>
        <button id="btn-integrity" class="secondary">Check Microkernels, Card Parity &amp; Graph Freshness</button>
      </div>
    </div>
    <div class="card" id="test-output-card" style="display:none;">
      <div class="row" style="justify-content:space-between; margin-bottom:10px;">
        <div id="test-badge"></div>
        <span class="muted" id="test-duration"></span>
      </div>
      <div id="test-cases-list" style="margin-bottom:10px;"></div>
      <pre id="test-raw-log"></pre>
    </div>
  </section>

  <!-- TAB 4: GRAPH & CARDS -->
  <section id="tab-graph" class="panel">
    <div class="grid-2">
      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">Interactive Harness Snap Map</h3>
          <span class="muted">Click any node to inspect microkernel, CARD.md &amp; edges</span>
        </div>
        <svg id="kg-svg" viewBox="0 0 760 470"></svg>
      </div>
      <div class="card" id="card-inspector">
        <div class="row" style="justify-content:space-between; margin-bottom:10px;">
          <h3 style="margin:0;">Harness Card &amp; Microkernel Inspector</h3>
          <select id="harness-select"></select>
        </div>
        <div id="card-detail-body" class="muted">Select a harness node on the map or dropdown.</div>
      </div>
    </div>
  </section>

  <!-- TAB 5: SNAP MEMORY -->
  <section id="tab-memory" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <h3 style="margin:0;">Episodic Snap Memory (<code>cards/snap_memory.json</code>)</h3>
        <button id="btn-reload-mem" class="secondary">Refresh Memory</button>
      </div>
      <p class="muted">Bi-temporal Ebbinghaus retention decay (<span class="mono">R = exp(-age_days / 14.0)</span>) + RRF prior over verified <span class="mono">compb:</span> runs.</p>
      <div style="overflow-x:auto;">
        <table id="mem-table">
          <thead><tr><th>Episode ID</th><th>Outcome</th><th>Harness Chain</th><th>Ports</th><th>Query</th><th>Retention</th><th>Observed UTC</th></tr></thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 6: SNAP STUDIO & TRIAGE -->
  <section id="tab-studio" class="panel">
    <div class="card">
      <h3 style="margin-top:0;">Goal -&gt; Synthesize -&gt; Run (One-Click Dynamic DAG)</h3>
      <div class="row">
        <input type="text" id="studio-goal-query" value="ingest customer records from portal hub, fuse into knowledge graph, and validate SHACL ontology" style="flex:1;" />
        <button id="btn-synth-only" class="secondary">Synthesize DAG</button>
        <button id="btn-synth-run">Synthesize &amp; Run Live</button>
        <label class="chk"><input type="checkbox" id="studio-rec-mem" checked /> Record into Snap Memory</label>
        <span class="muted" id="studio-synth-status">Ready</span>
      </div>
      <div id="studio-synth-meta" class="muted" style="margin-top:8px;">Synthesize any cross-domain goal to preview the typed port DAG and run it live.</div>
    </div>
    <div class="card">
      <div class="row" style="justify-content:space-between; margin-bottom:8px;">
        <h3 style="margin:0;">Live Typed Port DAG Visualizer</h3>
        <span class="muted" id="studio-dag-caption">Select a recipe or synthesize a goal to render the DAG.</span>
      </div>
      <svg id="studio-dag-svg" viewBox="0 0 920 260" style="min-height:240px; width:100%; background:#0a0e14; border:1px solid var(--border); border-radius:8px;"></svg>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">5-Check Ontology Triage Filter</h3>
      <div class="row">
        <input type="text" id="triage-query" value="reconcile Acme Limited failed payments across stripe postgres and gdrive contract before refund" style="flex:1;" />
        <button id="btn-run-triage">Evaluate 5 Checks</button>
      </div>
      <div id="triage-out" class="muted" style="margin-top:10px;">Run triage to test whether plain search or a multi-harness ontology recipe is warranted.</div>
    </div>
    <div class="card">
      <div class="row" style="justify-content:space-between; margin-bottom:6px;">
        <h3 style="margin:0;">Recipe Governance &amp; Health</h3>
        <span class="muted">Freshness · Duplication Guard · Snap-Memory Promotion</span>
      </div>
      <div id="recipe-health-summary" class="muted">Loading recipe governance telemetry...</div>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">Live Multi-Harness Recipe Composer &amp; Runner</h3>
      <div class="row">
        <select id="recipe-select" style="min-width:300px;"></select>
        <button id="btn-run-recipe">Run Selected Recipe</button>
        <label class="chk"><input type="checkbox" id="recipe-rec-mem" checked /> Record into Snap Memory</label>
        <span class="muted" id="recipe-status">Ready</span>
      </div>
      <pre id="recipe-out" style="margin-top:12px;">Select a recipe and click Run Selected Recipe.</pre>
    </div>
  </section>

  <!-- TAB 7: HUMAN APPROVAL INBOX -->
  <section id="tab-approvals" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <h3 style="margin:0;">Kinetic Action Human Approval Inbox</h3>
        <button id="btn-reload-approvals" class="secondary">Refresh Inbox</button>
      </div>
      <p class="muted">High-risk <code>human_approval_gate</code> actions paused for operator sign-off before sealed <code>ALLOW_APPROVED</code> / <code>DENY</code> execution.</p>
      <div id="approvals-list"></div>
      <pre id="approval-receipt" style="margin-top:12px;">No decision submitted yet.</pre>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">Persisted Decision Audit History</h3>
      <div style="overflow-x:auto;">
        <table id="approvals-history-table">
          <thead><tr><th>Action</th><th>Decision</th><th>Reviewer</th><th>Audit ID</th><th>Decided UTC</th></tr></thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </section>
</div>

<script>
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let OVERVIEW = null;
let LAST_EXP = null;

async function api(url, method = 'GET', body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.reason || res.statusText);
  return data;
}

document.querySelectorAll('.tab').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    $('#tab-' + btn.dataset.tab).classList.add('active');
  };
});

async function loadOverview() {
  OVERVIEW = await api('/api/overview');
  $('#top-pills').innerHTML = `
    <span class="pill">Harnesses: <strong>${OVERVIEW.harness_count}</strong></span>
    <span class="pill">Card Parity: <strong>${OVERVIEW.card_parity_count}/${OVERVIEW.harness_count}</strong></span>
    <span class="pill">Capabilities: <strong>${OVERVIEW.declared_capability_count}</strong> declared (${OVERVIEW.ontology_capability_count} ontology)</span>
    <span class="pill">Snap Edges: <strong>${OVERVIEW.snap_edge_count}</strong></span>
    <span class="pill">KG Triples: <strong>${OVERVIEW.triple_count}</strong></span>
    <span class="pill">Episodes: <strong>${OVERVIEW.episode_count}</strong></span>`;
  const sel = $('#harness-select');
  sel.innerHTML = OVERVIEW.harnesses.map(h => `<option value="${esc(h.harness)}">${esc(h.harness)} (${esc(h.domain)})</option>`).join('');
  sel.onchange = () => inspectHarness(sel.value);

  const tb = $('#test-buttons');
  tb.innerHTML = Object.entries(OVERVIEW.test_targets).map(([k, v]) =>
    `<button class="${k==='all_landscape'?'':'secondary'}" onclick="runTestTarget('${esc(k)}')" title="${esc(v.description)}">${esc(v.label)}</button>`
  ).join('');
  renderGraphSVG('harness-osint');
  inspectHarness('harness-osint');
}

function pct(v) { return v == null ? 'n/a' : (v * 100).toFixed(1) + '%'; }
function renderIntervalBar(op, labelPrefix = '') {
  if (!op || op.b == null || op.u == null || op.d == null) return '';
  const bPct = Math.max(0, Math.min(100, op.b * 100));
  const uPct = Math.max(0, Math.min(100 - bPct, op.u * 100));
  const dPct = Math.max(0, 100 - bPct - uPct);
  const lo = (op.interval ? op.interval[0] : op.b).toFixed(2);
  const hi = (op.interval ? op.interval[1] : Math.min(1, op.b + op.u)).toFixed(2);
  return `<span class="iv-wrap" title="b=${op.b.toFixed(3)}, d=${op.d.toFixed(3)}, u=${op.u.toFixed(3)}">
    ${labelPrefix ? `<span class="muted">${esc(labelPrefix)}</span>` : ''}
    <span class="iv-bar"><span class="iv-b" style="width:${bPct.toFixed(1)}%"></span><span class="iv-u" style="width:${uPct.toFixed(1)}%"></span><span class="iv-d" style="width:${dPct.toFixed(1)}%"></span></span>
    <span class="mono" style="font-size:11px;">[${lo}, ${hi}] (u=${op.u.toFixed(2)})</span>
  </span>`;
}

async function runBenchmark() {
  $('#bench-status').textContent = 'Running scenarios...';
  $('#btn-run-bench').disabled = true;
  try {
    let customPack = null;
    const rawCustom = $('#custom-scenarios').value.trim();
    if (rawCustom) customPack = JSON.parse(rawCustom);
    const data = await api('/api/benchmark', 'POST', {
      disable_inhibitory: $('#abl-inh').checked,
      disable_taxonomy: $('#abl-tax').checked,
      disable_memory: $('#abl-mem').checked,
      half_life_days: parseFloat($('#abl-hl').value) || 14,
      custom_scenarios: customPack,
    });
    $('#bench-summary-card').style.display = 'block';
    $('#bench-details-card').style.display = 'block';
    $('#bench-status').textContent = `Evaluated ${data.scenario_count} scenarios`;
    const tbody = $('#bench-table tbody');
    tbody.innerHTML = Object.entries(data.scorecard).map(([s, m]) => {
      const oosCls = m.out_of_scope_violation_rate === 0 ? 'b-ok' : 'b-err';
      const f1Cls = m.f1 >= 0.9 ? 'b-ok' : (m.f1 >= 0.7 ? 'b-warn' : 'b-err');
      return `<tr>
        <td class="mono" style="color:var(--blue);font-weight:600;">${esc(s)}</td>
        <td><span class="badge ${f1Cls}">${pct(m.f1)}</span></td>
        <td>${pct(m.precision)} / ${pct(m.recall)}</td>
        <td><span class="badge ${oosCls}">${pct(m.out_of_scope_violation_rate)}</span></td>
        <td>${pct(m.bridge_discovery_recall)}</td>
        <td>${pct(m.executable_recipe_validity_rate)}</td>
        <td><strong>${m.mean_estimated_tokens}</strong> tok</td>
        <td>${m.mean_latency_ms} ms</td>
      </tr>`;
    }).join('');
    renderBenchDetails(data);
  } catch (e) {
    $('#bench-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#btn-run-bench').disabled = false;
  }
}

function renderBenchDetails(data) {
  const byId = {};
  for (const r of data.details) {
    byId[r.scenario_id] = byId[r.scenario_id] || { id: r.scenario_id, cat: r.category, expected: r.expected, byStrat: {} };
    byId[r.scenario_id].byStrat[r.strategy] = r;
  }
  const onlyDiff = $('#bench-only-diff').checked;
  const rows = Object.values(byId).filter(item => {
    if (!onlyDiff) return true;
    return Object.values(item.byStrat).some(r => r.f1 < 1.0 || r.oos_violation > 0);
  });
  $('#bench-details-table tbody').innerHTML = rows.map(item => {
    const cell = (st) => {
      const r = item.byStrat[st];
      if (!r) return '-';
      const bad = r.oos_violation > 0;
      const badge = bad ? 'b-err' : (r.f1 === 1 ? 'b-ok' : 'b-warn');
      return `<span class="badge ${badge}">F1 ${pct(r.f1)}${bad?' OOS TRAP':''}</span><div class="mono" style="font-size:11px;margin-top:4px;">${esc(r.selected.join(', '))}</div>`;
    };
    return `<tr>
      <td><strong>${esc(item.id)}</strong><div class="muted">${esc(item.cat)}</div></td>
      <td class="mono" style="font-size:11px;color:var(--green);">${esc(item.expected.join(', '))}</td>
      <td>${cell('md_grep')}</td><td>${cell('md_bm25')}</td><td>${cell('onto_graph_decision')}</td><td>${cell('onto_graph_memory')}</td>
    </tr>`;
  }).join('');
  $('#bench-only-diff').onchange = () => renderBenchDetails(data);
}

async function runExperiment(executeLive) {
  const q = $('#exp-query').value.trim();
  if (!q) return;
  $('#btn-run-exp').disabled = true;
  $('#btn-run-exec').disabled = true;
  try {
    const data = await api('/api/experiment', 'POST', { query: q, top_k: 3, execute: executeLive });
    LAST_EXP = data;
    const strats = ['md_grep', 'md_bm25', 'onto_graph_decision', 'onto_graph_memory'];
    $('#exp-results').innerHTML = strats.map(s => {
      const r = data.full_results[s];
      const pruned = (r.pruned_harnesses || []).map(p => `<li><span class="mono">${esc(p.harness)}</span> -&gt; <span class="mono" style="color:var(--green);">${esc(p.delegate_to || 'REFUSE')}</span> (${esc(p.capability)})</li>`).join('');
      return `<div class="card">
        <div class="row" style="justify-content:space-between;margin-bottom:8px;">
          <strong class="mono" style="color:var(--blue);">${esc(s)}</strong>
          <span class="badge b-info">${r.metrics.estimated_tokens} tokens · ${r.metrics.latency_ms} ms</span>
        </div>
        <div><strong>Selected:</strong> <span class="mono">${esc((r.selected_harnesses||[]).join(' -> ') || 'none')}</span></div>
        ${r.path_opinion ? `<div style="margin-top:6px;">${renderIntervalBar(r.path_opinion, 'Path [b,b+u]:')}</div>` : ''}
        ${r.interpretation_opinion ? `<div style="margin-top:4px;">${renderIntervalBar(r.interpretation_opinion, 'Intent:')} ${r.confirm_interpretation ? '<span class="badge b-warn">Confirm Intent</span>' : '<span class="badge b-ok">Clear Intent</span>'}</div>` : ''}
        ${r.bridge_harnesses && r.bridge_harnesses.length ? `<div style="margin-top:4px;"><span class="badge b-purp">Bridges Discovered: ${esc(r.bridge_harnesses.join(', '))}</span></div>` : ''}
        ${pruned ? `<div style="margin-top:6px;"><strong style="color:var(--amber);">Inhibited / Delegated:</strong><ul style="margin:4px 0 0 18px;padding:0;font-size:12px;">${pruned}</ul></div>` : ''}
      </div>`;
    }).join('');
    const best = data.full_results.onto_graph_memory;
    const rc = $('#exp-recipe-card');
    rc.style.display = 'block';
    $('#exp-recipe-pre').textContent = JSON.stringify({
      recipe: best.recipe,
      recipe_valid: best.recipe_valid,
      execution_receipt: data.execution_receipt || null
    }, null, 2);
  } catch (e) {
    $('#exp-results').innerHTML = `<div class="card"><span class="badge b-err">Error</span> ${esc(e.message)}</div>`;
  } finally {
    $('#btn-run-exp').disabled = false;
    $('#btn-run-exec').disabled = false;
  }
}

async function runTestTarget(targetKey) {
  const card = $('#test-output-card');
  card.style.display = 'block';
  $('#test-badge').innerHTML = '<span class="badge b-warn">Running pytest...</span>';
  $('#test-raw-log').textContent = '';
  $('#test-cases-list').innerHTML = '';
  try {
    const res = await api('/api/tests/run', 'POST', { target: targetKey });
    $('#test-badge').innerHTML = res.passed
      ? `<span class="badge b-ok">PASSED (exit 0) — ${esc(res.label)}</span>`
      : `<span class="badge b-err">FAILED (exit ${res.returncode}) — ${esc(res.label)}</span>`;
    $('#test-duration').textContent = `${res.duration_ms} ms`;
    $('#test-cases-list').innerHTML = (res.cases || []).map(c =>
      `<span class="badge ${c.status==='PASSED'?'b-ok':'b-err'}" style="margin:2px;">${esc(c.test)}</span>`
    ).join('');
    $('#test-raw-log').textContent = res.output;
  } catch (e) {
    $('#test-badge').innerHTML = `<span class="badge b-err">Error: ${esc(e.message)}</span>`;
  }
}

async function runIntegrity() {
  const card = $('#test-output-card');
  card.style.display = 'block';
  const res = await api('/api/tests/integrity', 'POST', {});
  const expectedCount = OVERVIEW ? OVERVIEW.harness_count : res.microkernel_count;
  $('#test-badge').innerHTML = res.landscape_fresh && res.microkernel_count === expectedCount && res.card_parity_count === expectedCount
    ? `<span class="badge b-ok">${res.microkernel_count}/${expectedCount} Microkernels, ${res.card_parity_count}/${expectedCount} Card Parity &amp; KG Fresh</span>`
    : `<span class="badge b-err">Drift Detected</span>`;
  $('#test-duration').textContent = `${res.duration_ms} ms`;
  $('#test-cases-list').innerHTML = '';
  $('#test-raw-log').textContent = JSON.stringify(res, null, 2);
}

function renderGraphSVG(selectedHarness) {
  const svg = $('#kg-svg');
  if (!OVERVIEW) return;
  const list = OVERVIEW.harnesses;
  const cx = 380, cy = 235, rx = 310, ry = 185;
  const pos = {};
  list.forEach((h, i) => {
    const a = (i / list.length) * Math.PI * 2 - Math.PI / 2;
    pos[h.harness] = { x: cx + rx * Math.cos(a), y: cy + ry * Math.sin(a) };
  });
  let out = '';
  for (const e of OVERVIEW.snap_edges) {
    const p1 = pos[e.from], p2 = pos[e.to];
    if (!p1 || !p2) continue;
    const active = e.from === selectedHarness || e.to === selectedHarness;
    const stroke = !active ? '#242c37' : (e.port === 'sarif/2.1.0' ? '#f85149' : (e.port === 'geojson/1' ? '#3fb950' : '#58a6ff'));
    out += `<line x1="${p1.x.toFixed(1)}" y1="${p1.y.toFixed(1)}" x2="${p2.x.toFixed(1)}" y2="${p2.y.toFixed(1)}" stroke="${stroke}" stroke-width="${active?2:1}" stroke-opacity="${active?0.9:0.45}" />`;
  }
  for (const h of list) {
    const p = pos[h.harness];
    const isSel = h.harness === selectedHarness;
    const label = h.harness.replace('harness-', '');
    out += `<g style="cursor:pointer;" onclick="selectGraphHarness('${esc(h.harness)}')">
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${isSel?10:6.5}" fill="${isSel?'#58a6ff':'#161b22'}" stroke="${isSel?'#fff':'#58a6ff'}" stroke-width="1.5" />
      <text x="${p.x.toFixed(1)}" y="${(p.y + (p.y < cy ? -12 : 16)).toFixed(1)}" text-anchor="middle" font-size="10" fill="${isSel?'#ffffff':'#8b949e'}">${esc(label)}</text>
    </g>`;
  }
  svg.innerHTML = out;
}

window.selectGraphHarness = (hname) => {
  $('#harness-select').value = hname;
  renderGraphSVG(hname);
  inspectHarness(hname);
};

async function inspectHarness(hname) {
  renderGraphSVG(hname);
  const data = await api('/api/harness/' + encodeURIComponent(hname));
  const mk = data.microkernel;
  const oos = (mk.refuse_and_delegate || []).map(r => `<li><code>${esc(r.capability)}</code> -&gt; <strong>${esc(r.target_harness || 'REFUSE')}</strong></li>`).join('');
  const snaps = (mk.snap_protocol.snap_rules || []).map(s => `<li><code>${esc(s.port)}</code> -&gt; <strong>${esc(s.target_harness)}</strong> (${esc(s.producer_cmd)} -&gt; ${esc(s.consumer_cmd)})</li>`).join('');
  $('#card-detail-body').innerHTML = `
    <div style="margin-bottom:8px;"><span class="badge b-info">${esc(mk.charter.domain)}</span> <span class="badge b-purp">${esc(mk.charter.icm_form)}</span></div>
    <p style="font-size:13px;">${esc(mk.charter.purpose)}</p>
    <p class="muted"><strong>Epistemic Stance:</strong> ${esc(mk.charter.epistemic_stance)}</p>
    <div style="font-size:12px;"><strong>Capabilities:</strong> ${(mk.capabilities||[]).map(c=>`<code>${esc(c)}</code>`).join(' · ')}</div>
    <div style="margin-top:8px;font-size:12px;"><strong>Snap Rules:</strong><ul style="margin:4px 0 0 18px;">${snaps}</ul></div>
    <div style="margin-top:8px;font-size:12px;"><strong>Refuse &amp; Delegate Boundaries:</strong><ul style="margin:4px 0 0 18px;">${oos}</ul></div>
    <details style="margin-top:10px;"><summary class="muted" style="cursor:pointer;">Raw <code>CARD.md</code></summary><pre style="margin-top:8px;">${esc(data.card_markdown)}</pre></details>`;
}

async function loadMemory() {
  const mem = await api('/api/memory');
  $('#mem-table tbody').innerHTML = (mem.episodes || []).map(ep => `<tr>
    <td class="mono" style="font-size:11px;">${esc(ep.episode_id)}</td>
    <td><span class="badge ${ep.outcome==='ok'?'b-ok':'b-err'}">${esc(ep.outcome)}</span></td>
    <td class="mono" style="font-size:11px;">${esc((ep.harness_chain||[]).join(' -> '))}</td>
    <td class="mono" style="font-size:11px;">${esc((ep.ports_used||[]).join(', '))}</td>
    <td style="font-size:12px;">${esc(ep.query)}</td>
    <td><strong>${ep.retention_weight ?? 1.0}</strong></td>
    <td class="mono" style="font-size:11px;">${esc(ep.observed_at_utc)}</td>
  </tr>`).join('');
}

$('#btn-run-bench').onclick = runBenchmark;
$('#btn-run-exp').onclick = () => runExperiment(false);
$('#btn-run-exec').onclick = () => runExperiment(true);
$('#btn-integrity').onclick = runIntegrity;
$('#btn-reload-mem').onclick = loadMemory;
$('#btn-save-ep').onclick = async () => {
  if (!LAST_EXP) return;
  const best = LAST_EXP.full_results.onto_graph_memory;
  await api('/api/memory/record', 'POST', {
    query: LAST_EXP.query,
    harness_chain: best.selected_harnesses,
    outcome: 'ok',
    receipt_id: (LAST_EXP.execution_receipt || {}).receipt_id || null,
  });
  await loadOverview();
  await loadMemory();
  alert('Episode recorded into cards/snap_memory.json');
};
document.querySelectorAll('.preset').forEach(el => {
  el.onclick = () => { $('#exp-query').value = el.dataset.q; runExperiment(false); };
});

let RECIPES_CACHE = [];
function renderStudioDag(dag, captionText = '') {
  const svg = $('#studio-dag-svg');
  if (!svg) return;
  if (captionText) $('#studio-dag-caption').textContent = captionText;
  const nodes = (dag && dag.nodes) || [];
  const edges = (dag && dag.edges) || [];
  if (!nodes.length) {
    svg.innerHTML = '<text x="460" y="130" text-anchor="middle" fill="#8b949e" font-size="13">No steps to display.</text>';
    return;
  }
  const incoming = {};
  nodes.forEach(n => { incoming[n.id] = []; });
  edges.forEach(e => { if (incoming[e.to]) incoming[e.to].push(e.from); });
  const level = {};
  nodes.forEach(n => {
    const deps = incoming[n.id] || [];
    level[n.id] = deps.length ? Math.max(...deps.map(d => (level[d] ?? 0) + 1)) : 0;
  });
  const byLvl = {};
  nodes.forEach(n => { const l = level[n.id] || 0; (byLvl[l] = byLvl[l] || []).push(n); });
  const maxLvl = Math.max(0, ...Object.keys(byLvl).map(Number));
  const w = 920, h = 260;
  const colSpan = maxLvl > 0 ? (w - 170) / maxLvl : 0;
  const pos = {};
  Object.entries(byLvl).forEach(([lStr, group]) => {
    const l = Number(lStr);
    const x = maxLvl === 0 ? w / 2 : 85 + l * colSpan;
    const stepY = h / (group.length + 1);
    group.forEach((n, idx) => { pos[n.id] = { x, y: stepY * (idx + 1), node: n }; });
  });
  let out = '<defs><marker id="dag-arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto"><polygon points="0 0, 8 3, 0 6" fill="#58a6ff" /></marker></defs>';
  for (const e of edges) {
    const p1 = pos[e.from], p2 = pos[e.to];
    if (!p1 || !p2) continue;
    const x1 = p1.x + 64, y1 = p1.y, x2 = p2.x - 68, y2 = p2.y;
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2 - 6;
    out += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#58a6ff" stroke-width="1.6" marker-end="url(#dag-arrow)" />`;
    out += `<text x="${mx.toFixed(1)}" y="${my.toFixed(1)}" text-anchor="middle" font-size="9" fill="#d29922">${esc(e.port)}</text>`;
  }
  for (const n of nodes) {
    const p = pos[n.id];
    const stroke = n.status === 'ok' ? '#3fb950' : (n.status === 'error' ? '#f85149' : '#58a6ff');
    const shortH = n.harness.replace('harness-', '');
    out += `<g>
      <rect x="${(p.x - 64).toFixed(1)}" y="${(p.y - 22).toFixed(1)}" width="128" height="44" rx="7" fill="#161b22" stroke="${stroke}" stroke-width="1.8" />
      <text x="${p.x.toFixed(1)}" y="${(p.y - 4).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="600" fill="#e6edf3">${esc(n.id)}</text>
      <text x="${p.x.toFixed(1)}" y="${(p.y + 12).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="#8b949e">${esc(shortH)}</text>
    </g>`;
  }
  svg.innerHTML = out;
}

async function loadRecipes() {
  const data = await api('/api/recipes');
  RECIPES_CACHE = data.recipes || [];
  const fc = data.counts_by_freshness || {};
  const promos = data.promotion_candidates || [];
  if ($('#recipe-health-summary')) {
    $('#recipe-health-summary').innerHTML = `
      <div class="row">
        <span class="badge b-ok">FRESH: ${fc.FRESH || 0}</span>
        <span class="badge b-warn">AGING: ${fc.AGING || 0}</span>
        <span class="badge b-warn">STALE: ${fc.STALE || 0}</span>
        <span class="badge ${fc.BROKEN ? 'b-err' : 'b-info'}">BROKEN: ${fc.BROKEN || 0}</span>
        <span class="badge b-purp">Near-Duplicates: ${data.near_duplicate_count || 0}</span>
        <span class="badge b-info">Promotion Candidates: ${promos.length}</span>
      </div>`
      + (promos.length ? `<div style="margin-top:8px; font-size:12px;">Top unpromoted Snap Memory candidate: <code>${esc(promos[0].episode_id)}</code> (${esc((promos[0].harness_chain||[]).join(' -&gt; '))})</div>` : '');
  }
  $('#recipe-select').innerHTML = RECIPES_CACHE.map(r =>
    `<option value="${esc(r.recipe_id)}">${esc(r.recipe_id)} (${r.step_count} steps · ${esc(r.tier || 'canonical')} · ${esc(r.freshness || 'STALE')})</option>`
  ).join('');
  if (RECIPES_CACHE.length) {
    const first = RECIPES_CACHE[0];
    renderStudioDag(first.dag, first.recipe_id + ' (' + first.step_count + ' steps)');
  }
}

async function runSynthesizeStudio(execute) {
  const q = $('#studio-goal-query').value.trim();
  if (!q) return;
  $('#studio-synth-status').textContent = execute ? 'Synthesizing & executing...' : 'Synthesizing DAG...';
  $('#btn-synth-only').disabled = true;
  $('#btn-synth-run').disabled = true;
  try {
    const res = await api('/api/studio/synthesize-run', 'POST', {
      query: q,
      execute,
      record_memory: $('#studio-rec-mem').checked,
    });
    renderStudioDag(res.dag, 'Synthesized DAG (' + (res.selected_harnesses || []).join(' -> ') + ')');
    const receiptTxt = res.execution ? (' · Receipt: ' + res.execution.receipt_id) : '';
    $('#studio-synth-status').textContent = (res.recipe_valid ? 'Valid DAG' : 'Invalid') + receiptTxt;
    const dupMatch = (res.similar_recipes || []).find(m => m.similarity >= 0.80);
    const dupHtml = dupMatch
      ? `<div style="margin-top:6px;"><span class="badge b-warn">DEDUP HINT</span> Similar to existing recipe <code>${esc(dupMatch.recipe_id)}</code> (${Math.round(dupMatch.similarity * 100)}%) — consider reusing instead of duplicating.</div>`
      : '';
    $('#studio-synth-meta').innerHTML = `<span class="badge b-info">${esc(res.triage.recommendation)}</span> `
      + `Selected: <span class="mono">${esc((res.selected_harnesses||[]).join(' -> '))}</span>`
      + (res.bridge_harnesses && res.bridge_harnesses.length ? ` · Bridges: <span class="mono">${esc(res.bridge_harnesses.join(', '))}</span>` : '')
      + (res.path_opinion ? `<div style="margin-top:6px;">${renderIntervalBar(res.path_opinion, 'DAG Path:')} · ${renderIntervalBar(res.interpretation_opinion, 'Intent:')} ${res.confirm_interpretation ? '<span class="badge b-warn">Confirm Intent</span>' : '<span class="badge b-ok">Proceed</span>'}</div>` : '')
      + dupHtml;
    $('#recipe-out').textContent = JSON.stringify(res, null, 2);
    if (execute && $('#studio-rec-mem').checked) { await loadOverview(); await loadMemory(); }
  } catch (e) {
    $('#studio-synth-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#btn-synth-only').disabled = false;
    $('#btn-synth-run').disabled = false;
  }
}

async function runTriage() {
  const q = $('#triage-query').value.trim();
  if (!q) return;
  const d = await api('/api/triage', 'POST', { query: q });
  $('#triage-out').innerHTML = `<span class="badge b-info">${esc(d.recommendation)}</span> `
    + `Triggers: <strong>${d.ontology_triggers}/4</strong> · Top Harnesses: <span class="mono">${esc((d.top_harnesses||[]).join(' -> '))}</span>`
    + `<pre style="margin-top:8px;">${esc(JSON.stringify(d.checks, null, 2))}</pre>`;
}

async function runSelectedRecipe() {
  const rid = $('#recipe-select').value;
  if (!rid) return;
  $('#recipe-status').textContent = 'Running recipe...';
  $('#btn-run-recipe').disabled = true;
  try {
    const res = await api('/api/recipes/run', 'POST', { recipe_id: rid, record_memory: $('#recipe-rec-mem').checked });
    $('#recipe-status').textContent = 'Receipt ' + res.receipt_id;
    renderStudioDag(res.dag, rid + ' — ' + res.receipt_id);
    $('#recipe-out').textContent = JSON.stringify(res, null, 2);
    if ($('#recipe-rec-mem').checked) { await loadOverview(); await loadMemory(); }
  } catch (e) {
    $('#recipe-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#btn-run-recipe').disabled = false;
  }
}

let APPROVAL_CACHE = [];
async function loadApprovals() {
  const q = await api('/api/approvals');
  APPROVAL_CACHE = q.pending || [];
  $('#approvals-list').innerHTML = APPROVAL_CACHE.length ? APPROVAL_CACHE.map((item, idx) => `
    <div class="card" style="margin:8px 0;">
      <div class="row" style="justify-content:space-between;">
        <div><strong>${esc(item.call.action_id)}</strong> <span class="badge b-warn">${esc(item.decision)}</span>
        ${item.opinion ? `<div style="margin-top:4px;">${renderIntervalBar(item.opinion, 'Belief [b,b+u]:')}</div>` : ''}
        <div class="mono muted">${esc(JSON.stringify(item.call.params))}</div></div>
        <div class="row">
          <button onclick="decideApproval(${idx}, true)">Approve</button>
          <button class="secondary" onclick="decideApproval(${idx}, false)">Deny</button>
        </div>
      </div>
    </div>`).join('') : '<div class="muted">No pending human_approval_gate calls.</div>';
  $('#approvals-history-table tbody').innerHTML = (q.decisions || []).map(d => `<tr>
    <td><strong>${esc(d.action_id)}</strong></td>
    <td><span class="badge ${d.decision==='ALLOW_APPROVED'?'b-ok':'b-err'}">${esc(d.decision)}</span></td>
    <td>${esc(d.reviewer)}</td>
    <td class="mono" style="font-size:11px;">${esc(d.action_audit_id)}</td>
    <td class="mono" style="font-size:11px;">${esc(d.decided_at_utc)}</td>
  </tr>`).join('') || '<tr><td colspan="5" class="muted">No persisted operator decisions yet.</td></tr>';
}

async function decideApproval(idx, approved) {
  const item = APPROVAL_CACHE[idx];
  if (!item) return;
  const res = await api('/api/approvals/decide', 'POST', { call: item.call, approved });
  $('#approval-receipt').textContent = JSON.stringify(res, null, 2);
  await loadApprovals();
}

$('#btn-synth-only').onclick = () => runSynthesizeStudio(false);
$('#btn-synth-run').onclick = () => runSynthesizeStudio(true);
$('#recipe-select').onchange = () => {
  const found = RECIPES_CACHE.find(r => r.recipe_id === $('#recipe-select').value);
  if (found) renderStudioDag(found.dag, found.recipe_id + ' (' + found.step_count + ' steps)');
};
$('#btn-run-triage').onclick = runTriage;
$('#btn-run-recipe').onclick = runSelectedRecipe;
$('#btn-reload-approvals').onclick = loadApprovals;

loadOverview().then(() => Promise.all([loadMemory(), loadRecipes(), loadApprovals()]));
</script>
</body>
</html>
"""


class DashboardRequestHandler(BaseHTTPRequestHandler):
    """Pure-stdlib HTTP request handler bound to one workspace root."""

    def __init__(self, *args: Any, workspace_root: Path, approval_store: ApprovalStore, **kwargs: Any) -> None:
        self.workspace_root = workspace_root
        self.approval_store = approval_store
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        del format, args

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html_text: str) -> None:
        raw = html_text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length_str = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_str)
        except ValueError as exc:
            raise ComposeFailure("malformed", "Invalid Content-Length header", operation="dashboard_post") from exc
        if length < 0 or length > _MAX_BODY_BYTES:
            raise ComposeFailure("selection", f"Request body exceeds {_MAX_BODY_BYTES} bytes", operation="dashboard_post")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ComposeFailure("malformed", f"Invalid JSON body: {exc}", operation="dashboard_post") from exc
        if not isinstance(obj, dict):
            raise ComposeFailure("malformed", "JSON request body must be an object", operation="dashboard_post")
        return obj

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path == "/" or path == "/index.html":
                self._send_html(render_dashboard_html())
                return
            if path == "/api/overview":
                self._send_json(_build_overview_payload(self.workspace_root))
                return
            if path == "/api/recipes":
                self._send_json(_list_recipes(self.workspace_root))
                return
            if path == "/api/recipes/audit":
                self._send_json(audit_recipes(self.workspace_root))
                return
            if path == "/api/approvals":
                self._send_json(_load_approval_queue(self.workspace_root, self.approval_store))
                return
            if path == "/api/memory":
                mem = load_snap_memory(self.workspace_root / "cards" / "snap_memory.json")
                now_dt = datetime.now(timezone.utc)
                enriched = []
                for ep in mem.get("episodes") or []:
                    obs = str(ep.get("observed_at_utc") or "")
                    try:
                        obs_dt = datetime.fromisoformat(obs.replace("Z", "+00:00")) if obs else now_dt
                        if obs_dt.tzinfo is None:
                            obs_dt = obs_dt.replace(tzinfo=timezone.utc)
                        age_days = max(0.0, (now_dt - obs_dt).total_seconds() / 86400.0)
                    except ValueError:
                        age_days = 0.0
                    enriched.append({**ep, "retention_weight": ebbinghaus_retention(age_days, stability_days=14.0)})
                self._send_json({**mem, "episodes": enriched})
                return
            if path.startswith("/api/harness/"):
                hname = path.removeprefix("/api/harness/").strip("/")
                mks = load_all_microkernels(self.workspace_root)
                if hname not in mks:
                    self._send_json({"status": "error", "reason": f"Unknown harness {hname!r}"}, status=HTTPStatus.NOT_FOUND)
                    return
                card_file = self.workspace_root / "cards" / f"{hname}.md"
                card_md = card_file.read_text(encoding="utf-8") if card_file.is_file() else ""
                self._send_json({"harness": hname, "microkernel": mks[hname], "card_markdown": card_md})
                return
            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except ComposeFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
            if path == "/api/benchmark":
                strats = body.get("strategies") or list(DEFAULT_STRATEGIES)
                custom_pack = body.get("custom_scenarios")
                spath: Path | None = None
                tmp_file: Path | None = None
                try:
                    if custom_pack is not None:
                        tmp_dir = Path(tempfile.mkdtemp(prefix="compose_bench_"))
                        tmp_file = tmp_dir / "scenarios.json"
                        tmp_file.write_text(json.dumps(custom_pack), encoding="utf-8")
                        spath = tmp_file
                    report = evaluate_scenario_pack(
                        self.workspace_root,
                        scenarios_path=spath,
                        strategies=strats,
                        disable_inhibitory=bool(body.get("disable_inhibitory", False)),
                        disable_taxonomy=bool(body.get("disable_taxonomy", False)),
                        disable_memory=bool(body.get("disable_memory", False)),
                        half_life_days=float(body.get("half_life_days", 14.0)),
                    )
                    self._send_json(report)
                finally:
                    if tmp_file and tmp_file.exists():
                        tmp_file.unlink(missing_ok=True)
                return

            if path == "/api/experiment":
                query = str(body.get("query") or "")
                top_k = int(body.get("top_k", 3))
                execute = bool(body.get("execute", False))
                if any(body.get(k) for k in ("disable_inhibitory", "disable_taxonomy", "disable_memory")):
                    # Support custom ablation config alongside comparison
                    cfg = DecisionConfig(
                        strategy="onto_graph_memory",
                        top_k=top_k,
                        use_taxonomy=not bool(body.get("disable_taxonomy", False)),
                        use_inhibitory=not bool(body.get("disable_inhibitory", False)),
                        use_memory=not bool(body.get("disable_memory", False)),
                        emit_recipe=True,
                    )
                    res = compare_strategies_on_query(self.workspace_root, query, top_k=top_k, emit_recipe=True)
                    res["full_results"]["onto_graph_memory"] = decide_landscape(self.workspace_root, query, config=cfg)
                else:
                    res = compare_strategies_on_query(self.workspace_root, query, top_k=top_k, emit_recipe=True)
                if execute:
                    best = res["full_results"]["onto_graph_memory"]
                    recipe = best.get("recipe")
                    if not recipe or not best.get("recipe_valid"):
                        raise ComposeFailure("selection", "No valid multi-harness recipe synthesized for execution", operation="dashboard_experiment")
                    rdir = Path(tempfile.mkdtemp(prefix="compose_ui_run_"))
                    rpath = rdir / "recipe.json"
                    rpath.write_text(json.dumps(recipe, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    receipt = run_recipe(rpath, workspace_root=self.workspace_root, run_dir=rdir / "run", budgets=Budgets())
                    res["execution_receipt"] = inspect_receipt(receipt, verify=True)
                self._send_json(res)
                return

            if path == "/api/tests/run":
                target = str(body.get("target") or "compose")
                self._send_json(_run_pytest_target(self.workspace_root, target))
                return

            if path == "/api/tests/integrity":
                self._send_json(_run_integrity_check(self.workspace_root))
                return

            if path == "/api/memory/record":
                doc = record_episode(
                    self.workspace_root / "cards" / "snap_memory.json",
                    query=str(body.get("query") or ""),
                    harness_chain=list(body.get("harness_chain") or []),
                    ports_used=list(body.get("ports_used") or []),
                    tags=list(body.get("tags") or []),
                    outcome=str(body.get("outcome") or "ok"),
                    receipt_id=body.get("receipt_id"),
                )
                self._send_json({"schema": doc["schema"], "episode_count": doc["episode_count"], "latest": doc["episodes"][-1]})
                return

            if path == "/api/triage":
                self._send_json(triage_ontology_need(str(body.get("query") or ""), self.workspace_root))
                return

            if path == "/api/studio/synthesize-run":
                self._send_json(
                    _synthesize_and_run(
                        self.workspace_root,
                        str(body.get("query") or ""),
                        top_k=int(body.get("top_k", 3)),
                        execute=bool(body.get("execute", False)),
                        record_memory=bool(body.get("record_memory", False)),
                    )
                )
                return

            if path == "/api/recipes/run":
                self._send_json(
                    _run_named_recipe(
                        self.workspace_root,
                        str(body.get("recipe_id") or ""),
                        record_memory=bool(body.get("record_memory", False)),
                    )
                )
                return

            if path == "/api/approvals/submit":
                call_obj = body.get("call")
                if not isinstance(call_obj, dict):
                    raise ComposeFailure("malformed", "Expected 'call' object in approval submission", operation="dashboard_approval_submit")
                self._send_json(_submit_approval(self.workspace_root, self.approval_store, call_obj))
                return

            if path == "/api/approvals/decide":
                call_obj = body.get("call")
                if not isinstance(call_obj, dict):
                    raise ComposeFailure("malformed", "Expected 'call' object in approval request", operation="dashboard_approval")
                self._send_json(
                    _decide_approval(
                        self.workspace_root,
                        self.approval_store,
                        call_obj,
                        approved=bool(body.get("approved", False)),
                        reviewer=str(body.get("reviewer") or "operator"),
                    )
                )
                return

            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except ComposeFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)


def create_dashboard_server(
    workspace_root: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    approval_store_path: str | Path | None = None,
) -> ThreadingHTTPServer:
    """Create a loopback-confined ThreadingHTTPServer for the testing dashboard."""
    if host not in _LOOPBACK_HOSTS:
        raise ComposeFailure("access", f"Dashboard refuses non-loopback bind host {host!r}; use 127.0.0.1", operation="create_dashboard_server")
    root = Path(workspace_root).resolve()
    store = ApprovalStore(root, store_path=approval_store_path)
    handler_cls = partial(DashboardRequestHandler, workspace_root=root, approval_store=store)
    return ThreadingHTTPServer((host, int(port)), handler_cls)
