"""Scientific A/B/C/D benchmark and ablation runner comparing Markdown+Grep vs Ontological KG+Memory."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Sequence

from .contracts import parse_strict_bool
from .dag_runner import execute_and_record
from .decision_engine import DecisionConfig, decide_landscape, load_lexical_corpus
from .io_guard import Budgets, ComposeFailure, bounded_read_json
from .landscape_kg import load_workspace_snapshot
from .runtime_settings import SettingsRegistry

BENCHMARK_SCHEMA = "compose_core.landscape_benchmark/1"
DEFAULT_STRATEGIES = ("md_grep", "md_bm25", "onto_graph_decision", "onto_graph_memory")


def _build_seeded_memory(
    base_memory: dict[str, Any],
    scenario_id: str,
    query: str,
    prior_events: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Return an isolated in-memory snap_memory copy with scenario prior_events appended."""
    if not prior_events:
        return base_memory
    base_episodes = list(base_memory.get("episodes") or [])
    seeded: list[dict[str, Any]] = []
    for idx, ev in enumerate(prior_events):
        if not isinstance(ev, dict):
            continue
        ts = str(ev.get("observed_at_utc") or "2026-12-14T00:00:00Z")
        seeded.append(
            {
                "episode_id": str(ev.get("episode_id") or f"seed:{scenario_id}:{idx}"),
                "query": str(ev.get("query") or query),
                "harness_chain": [str(h) for h in (ev.get("harness_chain") or [])],
                "ports_used": [str(p) for p in (ev.get("ports_used") or [])],
                "tags": sorted({str(t).lower() for t in (ev.get("tags") or []) if str(t).strip()}),
                "outcome": str(ev.get("outcome") or "ok"),
                "receipt_id": str(ev.get("receipt_id") or f"seed:{scenario_id}:{idx}"),
                "latency_ms": round(float(ev.get("latency_ms", 0.0)), 2),
                "observed_at_utc": ts,
                "valid_at_utc": str(ev.get("valid_at_utc") or ts),
            }
        )
    combined = [*base_episodes, *seeded]
    return {
        **base_memory,
        "episodes": combined,
        "episode_count": len(combined),
    }


def evaluate_scenario_pack(
    workspace_root: str | Path,
    scenarios_path: str | Path | None = None,
    *,
    strategies: Sequence[str] = DEFAULT_STRATEGIES,
    disable_inhibitory: bool = False,
    disable_taxonomy: bool = False,
    disable_memory: bool = False,
    half_life_days: float | None = None,
    execute_recipes: bool = False,
    settings: SettingsRegistry | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run all benchmark scenarios across strategies and return precision/violation/bridge/token metrics."""
    policy = SettingsRegistry.coerce_policy(settings, budgets=budgets, half_life_days=half_life_days)
    root = Path(workspace_root).resolve()
    spath = Path(scenarios_path) if scenarios_path else (root / "cards" / "benchmarks" / "landscape_scenarios.json")
    pack = bounded_read_json(spath, min(2 * 1024 * 1024, policy.budgets.max_bytes), operation="load_scenarios")
    scenarios = pack.get("scenarios") if isinstance(pack, dict) else None
    if not isinstance(scenarios, list) or not scenarios:
        raise ComposeFailure("malformed", f"Scenario pack missing non-empty 'scenarios' list: {spath}", operation="evaluate_scenario_pack", path=spath)

    snap = load_workspace_snapshot(root, prefer_compiled_graph=False, budgets=policy.budgets)
    g = snap.graph
    cat = snap.catalog
    mem = snap.memory
    lexical_corpus = load_lexical_corpus(root, budgets=policy.budgets) if any(s in {"md_grep", "md_bm25"} for s in strategies) else None

    scorecard: dict[str, Any] = {}
    scenario_rows: list[dict[str, Any]] = []

    for strat in strategies:
        per_cat: dict[str, list[dict[str, Any]]] = {}
        all_rows: list[dict[str, Any]] = []

        for sc in scenarios:
            sid = str(sc["id"])
            cat_name = str(sc["category"])
            query = str(sc["query"])
            expected = set(sc.get("expected_harnesses") or [])
            forbidden = set(sc.get("forbidden_harnesses") or [])
            req_bridges = set(sc.get("required_bridges") or [])
            require_recipe = parse_strict_bool(sc.get("require_recipe"), default=False, field="require_recipe")
            top_k = int(sc.get("top_k", max(3, len(expected))))

            prior_events = sc.get("prior_events")
            scenario_mem = _build_seeded_memory(
                mem,
                sid,
                query,
                prior_events if isinstance(prior_events, list) else None,
            )

            cfg = DecisionConfig(
                strategy=strat,
                top_k=top_k,
                use_taxonomy=not disable_taxonomy,
                use_inhibitory=not disable_inhibitory,
                use_memory=(not disable_memory) and (strat == "onto_graph_memory"),
                half_life_days=policy.half_life_days,
                emit_recipe=require_recipe,
            )
            res = decide_landscape(root, query, config=cfg, graph=g, memory=scenario_mem, catalog=cat, lexical_corpus=lexical_corpus)
            sel = set(res["selected_harnesses"])

            tp = len(sel & expected)
            prec = tp / len(sel) if sel else 0.0
            rec = tp / len(expected) if expected else 1.0
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
            oos_viol = 1.0 if (sel & forbidden) else 0.0
            bridge_rec = (len(sel & req_bridges) / len(req_bridges)) if req_bridges else None
            rec_ok = (1.0 if res.get("recipe_valid") else 0.0) if require_recipe else None
            live_ok: float | None = None
            if execute_recipes and require_recipe and res.get("recipe_valid") and isinstance(res.get("recipe"), dict):
                try:
                    _rcpt, verified = execute_and_record(
                        res["recipe"],
                        workspace_root=root,
                        budgets=policy.budgets,
                        catalog=cat,
                    )
                    live_ok = 1.0 if verified.get("verified") else 0.0
                except ComposeFailure:
                    live_ok = 0.0
            elif execute_recipes and require_recipe:
                live_ok = 0.0

            row = {
                "scenario_id": sid,
                "category": cat_name,
                "strategy": strat,
                "selected": sorted(sel),
                "expected": sorted(expected),
                "forbidden_hit": sorted(sel & forbidden),
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "oos_violation": oos_viol,
                "bridge_recall": bridge_rec,
                "recipe_valid": rec_ok,
                "live_recipe_ok": live_ok,
                "estimated_tokens": res["metrics"]["estimated_tokens"],
                "latency_ms": res["metrics"]["latency_ms"],
                "trace_complete": 1.0 if res["metrics"]["trace_complete"] else 0.0,
            }
            all_rows.append(row)
            per_cat.setdefault(cat_name, []).append(row)
            scenario_rows.append(row)

        def _mean(vals: list[float]) -> float:
            return round(sum(vals) / len(vals), 4) if vals else 0.0

        bridge_vals = [float(r["bridge_recall"]) for r in all_rows if r["bridge_recall"] is not None]
        recipe_vals = [float(r["recipe_valid"]) for r in all_rows if r["recipe_valid"] is not None]
        live_vals = [float(r["live_recipe_ok"]) for r in all_rows if r["live_recipe_ok"] is not None]

        scorecard[strat] = {
            "scenario_count": len(all_rows),
            "precision": _mean([r["precision"] for r in all_rows]),
            "recall": _mean([r["recall"] for r in all_rows]),
            "f1": _mean([r["f1"] for r in all_rows]),
            "out_of_scope_violation_rate": _mean([r["oos_violation"] for r in all_rows]),
            "bridge_discovery_recall": _mean(bridge_vals) if bridge_vals else None,
            "static_recipe_validity_rate": _mean(recipe_vals) if recipe_vals else None,
            "live_recipe_execution_rate": (_mean(live_vals) if live_vals else None) if execute_recipes else None,
            "mean_estimated_tokens": round(sum(r["estimated_tokens"] for r in all_rows) / len(all_rows), 1),
            "mean_latency_ms": round(sum(r["latency_ms"] for r in all_rows) / len(all_rows), 2),
            "trace_completeness": _mean([r["trace_complete"] for r in all_rows]),
            "by_category": {
                cname: {
                    "count": len(crows),
                    "f1": _mean([r["f1"] for r in crows]),
                    "oos_violation_rate": _mean([r["oos_violation"] for r in crows]),
                    "mean_tokens": round(sum(r["estimated_tokens"] for r in crows) / len(crows), 1),
                }
                for cname, crows in sorted(per_cat.items())
            },
        }

    return {
        "schema": BENCHMARK_SCHEMA,
        "scenario_count": len(scenarios),
        "ablations": {
            "disable_inhibitory": disable_inhibitory,
            "disable_taxonomy": disable_taxonomy,
            "disable_memory": disable_memory,
            "half_life_days": policy.half_life_days,
        },
        "scorecard": scorecard,
        "details": scenario_rows,
    }


def render_benchmark_html(report: dict[str, Any]) -> str:
    """Render a self-contained dark-mode interactive HTML comparison scorecard."""
    sc = report["scorecard"]
    abl = report["ablations"]
    rows_html: list[str] = []
    for strat, m in sc.items():
        br = f"{round((m['bridge_discovery_recall'] or 0) * 100, 1)}%" if m["bridge_discovery_recall"] is not None else "n/a"
        rv = f"{round((m['static_recipe_validity_rate'] or 0) * 100, 1)}%" if m["static_recipe_validity_rate"] is not None else "n/a"
        rows_html.append(
            f"<tr class='border-t border-[#30363d]'>"
            f"<td class='py-3 px-4 font-mono text-blue-300'>{html.escape(strat)}</td>"
            f"<td class='py-3 px-4'>{round(m['f1'] * 100, 1)}%</td>"
            f"<td class='py-3 px-4'>{round(m['precision'] * 100, 1)}% / {round(m['recall'] * 100, 1)}%</td>"
            f"<td class='py-3 px-4'>{round(m['out_of_scope_violation_rate'] * 100, 1)}%</td>"
            f"<td class='py-3 px-4'>{br}</td>"
            f"<td class='py-3 px-4'>{rv}</td>"
            f"<td class='py-3 px-4'>{m['mean_estimated_tokens']}</td>"
            f"<td class='py-3 px-4'>{m['mean_latency_ms']} ms</td>"
            f"</tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en" class="dark">
<head>
  <meta charset="UTF-8" />
  <title>Spawned Harnesses Benchmark — Grep/BM25 vs Ontological KG + Memory</title>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-[#0d1117] text-[#e6edf3] p-8 font-sans">
  <div class="max-w-5xl mx-auto space-y-6">
    <header class="border-b border-[#30363d] pb-4">
      <h1 class="text-2xl font-bold text-white">Landscape Decision &amp; Memory Benchmark</h1>
      <p class="text-sm text-[#8b949e] mt-1">
        Scenarios: {report['scenario_count']} |
        Ablations: inhibitory={'OFF' if abl['disable_inhibitory'] else 'ON'},
        taxonomy={'OFF' if abl['disable_taxonomy'] else 'ON'},
        memory={'OFF' if abl['disable_memory'] else 'ON'},
        half_life={abl['half_life_days']}d
      </p>
    </header>
    <div class="overflow-x-auto rounded-xl bg-[#161b22] border border-[#30363d]">
      <table class="w-full text-left text-sm">
        <thead class="bg-[#0d1117] text-[#8b949e] uppercase text-xs">
          <tr>
            <th class="py-3 px-4">Strategy</th>
            <th class="py-3 px-4">Top-K F1</th>
            <th class="py-3 px-4">Prec / Rec</th>
            <th class="py-3 px-4">OOS Violation</th>
            <th class="py-3 px-4">Bridge Recall</th>
            <th class="py-3 px-4">Valid Recipe</th>
            <th class="py-3 px-4">Mean Tokens</th>
            <th class="py-3 px-4">Latency</th>
          </tr>
        </thead>
        <tbody>{"".join(rows_html)}</tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""


def _scenario_key(row: dict[str, Any]) -> tuple[str, str]:
    strat = str(row.get("strategy") or "default")
    sid = str(row.get("scenario_id") or row.get("id") or "")
    return (strat, sid)


def compare_benchmark_runs(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    on_task_regression: str = "warn",
    on_incomparable: str = "warn",
    golden_ids: tuple[str, ...] | list[str] = (),
    tolerance: float = 1e-6,
) -> dict[str, Any]:
    """Compare two benchmark reports for cross-run comparability and per-task regressions."""
    valid_policies = {"warn", "fail", "ignore"}
    if on_task_regression not in valid_policies:
        raise ValueError(f"Invalid on_task_regression policy: {on_task_regression!r}")
    if on_incomparable not in valid_policies:
        raise ValueError(f"Invalid on_incomparable policy: {on_incomparable!r}")

    base_abl = baseline.get("ablations")
    cand_abl = candidate.get("ablations")
    base_details = baseline.get("details")
    cand_details = candidate.get("details")

    warnings: list[str] = []
    if not isinstance(base_abl, dict) or not isinstance(cand_abl, dict) or not isinstance(base_details, list) or not isinstance(cand_details, list):
        comparability = "unverified"
        warnings.append("Missing ablations or details metadata; comparability is unverified.")
    elif baseline.get("schema") != candidate.get("schema") or base_abl != cand_abl:
        comparability = "incomparable"
        warnings.append("Benchmark schema or ablations differ between baseline and candidate.")
    else:
        comparability = "comparable"

    base_map = {_scenario_key(r): r for r in (base_details or []) if isinstance(r, dict)}
    cand_map = {_scenario_key(r): r for r in (cand_details or []) if isinstance(r, dict)}
    common_keys = sorted(set(base_map) & set(cand_map))
    new_keys = sorted(set(cand_map) - set(base_map))
    removed_keys = sorted(set(base_map) - set(cand_map))

    if comparability == "comparable" and not common_keys:
        comparability = "incomparable"
        warnings.append("Zero overlapping (strategy, scenario_id) tasks between baseline and candidate.")

    task_regressions: list[dict[str, Any]] = []
    base_f1s: list[float] = []
    cand_f1s: list[float] = []
    for key in common_keys:
        b_row = base_map[key]
        c_row = cand_map[key]
        b_f1 = float(b_row.get("top_k_f1", b_row.get("f1", 0.0)))
        c_f1 = float(c_row.get("top_k_f1", c_row.get("f1", 0.0)))
        base_f1s.append(b_f1)
        cand_f1s.append(c_f1)
        delta = round(c_f1 - b_f1, 6)
        b_raw_oos = b_row.get("oos_violation")
        c_raw_oos = c_row.get("oos_violation")
        b_oos = float(b_raw_oos) > 0.0 if isinstance(b_raw_oos, float) else parse_strict_bool(b_raw_oos, default=False, field="oos_violation")
        c_oos = float(c_raw_oos) > 0.0 if isinstance(c_raw_oos, float) else parse_strict_bool(c_raw_oos, default=False, field="oos_violation")
        if c_f1 < b_f1 - tolerance or (not b_oos and c_oos):
            task_regressions.append(
                {
                    "strategy": key[0],
                    "scenario_id": key[1],
                    "baseline_f1": round(b_f1, 6),
                    "candidate_f1": round(c_f1, 6),
                    "delta_f1": delta,
                    "oos_regression": (not b_oos and c_oos),
                }
            )

    agg_base = round(sum(base_f1s) / len(base_f1s), 6) if base_f1s else 0.0
    agg_cand = round(sum(cand_f1s) / len(cand_f1s), 6) if cand_f1s else 0.0
    agg_delta = round(agg_cand - agg_base, 6)

    golden_set = {str(g) for g in golden_ids if str(g).strip()}
    regressed_ids = {t["scenario_id"] for t in task_regressions}
    removed_ids = {k[1] for k in removed_keys}
    golden_failures = sorted(golden_set & (regressed_ids | removed_ids))

    if golden_failures:
        outcome = "golden_failure"
    elif comparability == "incomparable":
        outcome = "incomparable"
    elif common_keys and agg_delta < -tolerance:
        outcome = "regression"
    elif task_regressions:
        outcome = "task_regression"
    else:
        outcome = "pass"

    if task_regressions and on_task_regression != "ignore":
        warnings.append(f"Detected {len(task_regressions)} per-task regression(s).")

    gate_passed = True
    if outcome in {"golden_failure", "regression"}:
        gate_passed = False
    elif comparability in {"incomparable", "unverified"} and on_incomparable == "fail":
        gate_passed = False
    elif task_regressions and on_task_regression == "fail":
        gate_passed = False

    return {
        "comparability": comparability,
        "outcome": outcome,
        "gate_passed": gate_passed,
        "aggregate_baseline_f1": agg_base,
        "aggregate_candidate_f1": agg_cand,
        "aggregate_delta_f1": agg_delta,
        "task_regressions": task_regressions,
        "new_tasks": [f"{k[0]}:{k[1]}" for k in new_keys],
        "removed_tasks": [f"{k[0]}:{k[1]}" for k in removed_keys],
        "golden_failures": golden_failures,
        "warnings": warnings,
    }
