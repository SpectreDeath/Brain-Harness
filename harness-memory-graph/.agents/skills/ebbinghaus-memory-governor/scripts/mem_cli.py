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
    create_promotion_proposal,
    curate_dead_end_traps,
    deduplicate_entities_minhash,
    deliver_budgeted_result,
    demote_or_rollback_promotion,
    emit_json,
    evaluate_ebbinghaus_decay,
    evaluate_promotion_gate,
    export_knowledge_graph_triples,
    guarded,
    inspect_mem_bundle,
    rank_okf_bm25,
    run_mem_pipeline,
    run_promotion_pipeline,
    run_session_recall_manifest,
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


@cli.command("propose-promotion")
@click.argument("proposal_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", "as_of_utc", type=str, default=None, help="ISO-8601 UTC timestamp for expiry checks.")
@click.option("--allow-flagged", is_flag=True, default=False, help="Allow human-reviewed flagged statements.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_propose_promotion(proposal_json: Path, as_of_utc: str | None, allow_flagged: bool, output: Path | None) -> None:
    """Create a fail-closed governed promotion proposal from a captured memory JSON file."""
    data = bounded_read_json(proposal_json, Budgets().max_bytes, operation="propose_promotion")
    if not isinstance(data, dict):
        from mem_core.io_guard import TargetFailure

        raise TargetFailure("malformed", "Proposal input must be a JSON object", operation="propose_promotion", path=proposal_json)
    emit_json(
        create_promotion_proposal(
            data.get("memory"),
            prior_asset=data.get("prior_asset"),
            target_kind=str(data.get("target_kind") or "skill"),
            existing_claims=data.get("existing_claims") or (),
            as_of_utc=as_of_utc or data.get("as_of_utc"),
            candidate_revision_id=data.get("candidate_revision_id"),
            allow_flagged=allow_flagged,
            source_label=str(proposal_json),
        ),
        output,
    )


@cli.command("gate-promotion")
@click.argument("gate_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_gate_promotion(gate_json: Path, output: Path | None) -> None:
    """Evaluate a promotion proposal against held-out paired A/B scores via Student-t CI lower bound."""
    data = bounded_read_json(gate_json, Budgets().max_bytes, operation="gate_promotion")
    if not isinstance(data, dict):
        from mem_core.io_guard import TargetFailure

        raise TargetFailure("malformed", "Gate input must be a JSON object", operation="gate_promotion", path=gate_json)
    emit_json(
        evaluate_promotion_gate(
            data.get("proposal"),
            data.get("held_out_examples") or (),
            training_example_ids=data.get("training_example_ids") or (),
            min_samples=data.get("min_samples", 5),
            confidence_level=data.get("confidence_level", 0.95),
            min_lower_bound=data.get("min_lower_bound", 0.0),
            source_label=str(gate_json),
        ),
        output,
    )


@cli.command("demote-promotion")
@click.argument("state_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--reason", required=True, help="Demotion or rollback reason.")
@click.option("--action", type=click.Choice(["demote", "rollback"]), default="rollback", show_default=True)
@click.option("--as-of", "as_of_utc", type=str, default=None, help="ISO-8601 UTC timestamp for transition.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_demote_promotion(state_json: Path, reason: str, action: str, as_of_utc: str | None, output: Path | None) -> None:
    """Non-destructively demote or roll back a promoted memory asset to its prior snapshot."""
    data = bounded_read_json(state_json, Budgets().max_bytes, operation="demote_promotion")
    emit_json(
        demote_or_rollback_promotion(
            data,
            reason=reason,
            action=action,
            as_of_utc=as_of_utc,
            source_label=str(state_json),
        ),
        output,
    )


@cli.command("promotion-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_promotion_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run governed memory promotion proposal, grove A/B CI gate, and optional rollback pipeline."""
    report = run_promotion_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("session-recall")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_session_recall(manifest: Path, detail: str, output: Path | None) -> None:
    """Run raw session recall (zero summarization at ingest), fail-closed secret-scan export gate, and ref-only KG export."""
    report = run_session_recall_manifest(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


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
