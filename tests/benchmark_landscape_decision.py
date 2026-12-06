"""Falsifiable A/B/C/D benchmark & ablation tests: Markdown+Grep vs Ontological KG + Memory."""

from __future__ import annotations

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.benchmark import evaluate_scenario_pack, render_benchmark_html  # noqa: E402


def test_ontological_graph_and_memory_outperform_grep_and_bm25(tmp_path: Path) -> None:
    report = evaluate_scenario_pack(REPO_ROOT)
    sc = report["scorecard"]

    grep_m = sc["md_grep"]
    bm25_m = sc["md_bm25"]
    graph_m = sc["onto_graph_decision"]
    mem_m = sc["onto_graph_memory"]

    # 1. Ontological Graph + Memory significantly beats Markdown Grep & BM25 on F1 and Recall
    assert graph_m["f1"] > bm25_m["f1"] > grep_m["f1"]
    assert mem_m["f1"] >= graph_m["f1"]
    assert mem_m["f1"] >= 0.90

    # 2. Inhibitory OUT_OF_SCOPE_FOR + DELEGATES_TO holds Out-of-Scope violation rate at 0.0%
    assert grep_m["out_of_scope_violation_rate"] > 0.0
    assert bm25_m["out_of_scope_violation_rate"] > 0.0
    assert graph_m["out_of_scope_violation_rate"] == 0.0
    assert mem_m["out_of_scope_violation_rate"] == 0.0

    # 3. Rule-55 multi-hop path synthesis discovers all required intermediate bridges & valid recipes
    assert graph_m["bridge_discovery_recall"] == 1.0
    assert mem_m["bridge_discovery_recall"] == 1.0
    assert graph_m["executable_recipe_validity_rate"] == 1.0
    assert mem_m["executable_recipe_validity_rate"] == 1.0

    # 4. Graph subgraph lookup consumes >= 5x fewer context tokens than Markdown prose scanning
    assert graph_m["mean_estimated_tokens"] * 5 < grep_m["mean_estimated_tokens"]
    assert mem_m["mean_estimated_tokens"] * 5 < bm25_m["mean_estimated_tokens"]

    # 5. Episodic snap memory strictly improves ambiguous workflow selection over stateless graph
    assert mem_m["by_category"]["memory_disambiguation"]["f1"] > graph_m["by_category"]["memory_disambiguation"]["f1"]

    # 6. Feature ablations prove taxonomy & inhibitory rules measurably contribute to graph accuracy
    no_inh = evaluate_scenario_pack(REPO_ROOT, strategies=["onto_graph_decision"], disable_inhibitory=True)["scorecard"]["onto_graph_decision"]
    no_tax = evaluate_scenario_pack(REPO_ROOT, strategies=["onto_graph_decision"], disable_taxonomy=True)["scorecard"]["onto_graph_decision"]
    assert no_inh["f1"] < graph_m["f1"]
    assert no_tax["f1"] < graph_m["f1"]

    # 7. HTML scorecard renders cleanly for human inspection
    html_out = render_benchmark_html(report)
    assert "onto_graph_memory" in html_out and "md_grep" in html_out
    (tmp_path / "bench.html").write_text(html_out, encoding="utf-8")
