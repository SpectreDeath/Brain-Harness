"""Scientific A/B/C/D benchmark and ablation runner comparing Markdown+Grep vs Ontological KG+Memory."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Sequence

from .catalog import build_catalog
from .decision_engine import DecisionConfig, decide_landscape
from .io_guard import ComposeFailure, bounded_read_json
from .landscape_kg import compile_landscape_graph
from .snap_memory import load_snap_memory

BENCHMARK_SCHEMA = "compose_core.landscape_benchmark/1"
DEFAULT_STRATEGIES = ("md_grep", "md_bm25", "onto_graph_decision", "onto_graph_memory")


def evaluate_scenario_pack(
    workspace_root: str | Path,
    scenarios_path: str | Path | None = None,
    *,
    strategies: Sequence[str] = DEFAULT_STRATEGIES,
    disable_inhibitory: bool = False,
    disable_taxonomy: bool = False,
    disable_memory: bool = False,
    half_life_days: float = 14.0,
) -> dict[str, Any]:
    """Run all benchmark scenarios across strategies and return precision/violation/bridge/token metrics."""
    root = Path(workspace_root).resolve()
    spath = Path(scenarios_path) if scenarios_path else (root / "cards" / "benchmarks" / "landscape_scenarios.json")
    pack = bounded_read_json(spath, 2 * 1024 * 1024, operation="load_scenarios")
    scenarios = pack.get("scenarios") if isinstance(pack, dict) else None
    if not isinstance(scenarios, list) or not scenarios:
        raise ComposeFailure("malformed", f"Scenario pack missing non-empty 'scenarios' list: {spath}", operation="evaluate_scenario_pack", path=spath)

    g = compile_landscape_graph(root)
    cat = build_catalog(root)
    mem = load_snap_memory(root / "cards" / "snap_memory.json")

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
            require_recipe = bool(sc.get("require_recipe", False))
            top_k = int(sc.get("top_k", max(3, len(expected))))

            cfg = DecisionConfig(
                strategy=strat,
                top_k=top_k,
                use_taxonomy=not disable_taxonomy,
                use_inhibitory=not disable_inhibitory,
                use_memory=(not disable_memory) and (strat == "onto_graph_memory"),
                half_life_days=half_life_days,
                emit_recipe=require_recipe,
            )
            res = decide_landscape(root, query, config=cfg, graph=g, memory=mem, catalog=cat)
            sel = set(res["selected_harnesses"])

            tp = len(sel & expected)
            prec = tp / len(sel) if sel else 0.0
            rec = tp / len(expected) if expected else 1.0
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
            oos_viol = 1.0 if (sel & forbidden) else 0.0
            bridge_rec = (len(sel & req_bridges) / len(req_bridges)) if req_bridges else None
            rec_ok = (1.0 if res.get("recipe_valid") else 0.0) if require_recipe else None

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

        scorecard[strat] = {
            "scenario_count": len(all_rows),
            "precision": _mean([r["precision"] for r in all_rows]),
            "recall": _mean([r["recall"] for r in all_rows]),
            "f1": _mean([r["f1"] for r in all_rows]),
            "out_of_scope_violation_rate": _mean([r["oos_violation"] for r in all_rows]),
            "bridge_discovery_recall": _mean(bridge_vals) if bridge_vals else None,
            "executable_recipe_validity_rate": _mean(recipe_vals) if recipe_vals else None,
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
            "half_life_days": half_life_days,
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
        rv = f"{round((m['executable_recipe_validity_rate'] or 0) * 100, 1)}%" if m["executable_recipe_validity_rate"] is not None else "n/a"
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
