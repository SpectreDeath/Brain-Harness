# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for Ebbinghaus retention, MinHash/LSH dedup & OKF BM25 scoping."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from mem_core import (
    Budgets,
    configure_utf8_streams,
    curate_dead_end_traps,
    deduplicate_entities_minhash,
    deliver_budgeted_result,
    emit_json,
    evaluate_ebbinghaus_decay,
    export_knowledge_graph_triples,
    guarded,
    inspect_mem_bundle,
    rank_okf_bm25,
    run_mem_pipeline,
)
from mem_core.io_guard import bounded_read_json


@click.group(help="Memory graph: Ebbinghaus retention, MinHash/LSH dedup & OKF BM25 scoping.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("eval-decay")
@click.argument("memories_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--floor", type=float, default=0.35, show_default=True)
@guarded
def cmd_eval_decay(memories_json: Path, floor: float) -> None:
    """Compute Ebbinghaus retention and 8-state epistemic lifecycle transitions."""
    data = bounded_read_json(memories_json, Budgets().max_bytes, operation="eval_decay")
    items = data["memories"] if isinstance(data, dict) else data
    emit_json(evaluate_ebbinghaus_decay(items, retention_floor=floor, source_label=str(memories_json)))


@cli.command("dedup-entities")
@click.argument("entities_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_dedup(entities_json: Path) -> None:
    """Gate low-entropy noise and cluster duplicates via 32-perm MinHash/LSH."""
    data = bounded_read_json(entities_json, Budgets().max_bytes, operation="dedup")
    items = data["entities"] if isinstance(data, dict) else data
    emit_json(deduplicate_entities_minhash(items, source_label=str(entities_json)))


@cli.command("rank-okf")
@click.argument("corpus_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--query", required=True)
@guarded
def cmd_rank_okf(corpus_json: Path, query: str) -> None:
    """Rank OKF knowledge chunks via Okapi BM25."""
    data = bounded_read_json(corpus_json, Budgets().max_bytes, operation="rank_okf")
    docs = data["documents"] if isinstance(data, dict) else data
    emit_json(rank_okf_bm25(docs, query=query, source_label=str(corpus_json)))


@cli.command("curate-traps")
@click.argument("traps_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--max-entries", type=int, default=30, show_default=True)
@guarded
def cmd_curate_traps(traps_json: Path, max_entries: int) -> None:
    """Consolidate killed levers into a capped mechanism-level dead-end traps ledger."""
    data = bounded_read_json(traps_json, Budgets().max_bytes, operation="curate_traps")
    existing = data.get("existing_traps") or () if isinstance(data, dict) else ()
    outcomes = data.get("new_outcomes") or () if isinstance(data, dict) else data
    cap = int(data.get("max_entries", max_entries)) if isinstance(data, dict) else max_entries
    emit_json(curate_dead_end_traps(existing, outcomes, max_entries=cap, source_label=str(traps_json)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_mem_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle))


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end memory-graph pipeline."""
    report = run_mem_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
