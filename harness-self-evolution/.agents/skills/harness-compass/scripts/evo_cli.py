# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for 5-part harness diagnostics, Compass R3 & endogenous reflection."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from evo_core import (
    Budgets,
    audit_evolution_rollback_safety,
    check_dead_end_traps_gate,
    configure_utf8_streams,
    deliver_budgeted_result,
    diagnose_harness_directory,
    emit_json,
    evaluate_compass_r3_candidates,
    evaluate_frontier_promotion,
    export_knowledge_graph_triples,
    guarded,
    index_candidate_filesystem,
    inspect_evo_bundle,
    plan_fork_round_and_diversity,
    reflect_file,
    repair_corrupted_toolcall_json,
    run_evo_pipeline,
)
from evo_core.io_guard import bounded_read_json, bounded_read_text


@click.group(help="Self-evolution: 5-part/4-gate diagnostics, Compass R3 & endogenous reflection.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("diagnose-harness")
@click.argument("harness_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@guarded
def cmd_diagnose(harness_dir: Path) -> None:
    """Audit a materialized harness directory against 5-part & 4-gate invariants."""
    emit_json(diagnose_harness_directory(harness_dir))


@cli.command("eval-compass")
@click.argument("candidates_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_eval_compass(candidates_json: Path) -> None:
    """Evaluate evolutionary mutations under HarnessCompass & R3 veto gates."""
    data = bounded_read_json(candidates_json, Budgets().max_bytes, operation="eval_compass")
    cands = data["candidates"] if isinstance(data, dict) else data
    emit_json(evaluate_compass_r3_candidates(cands, source_label=str(candidates_json)))


@cli.command("reflect")
@click.argument("trajectories_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--min-recurrence", type=int, default=2, show_default=True)
@guarded
def cmd_reflect(trajectories_json: Path, min_recurrence: int) -> None:
    """Extract recurring failure motifs and stage non-auto-adopted proposal drafts."""
    emit_json(reflect_file(trajectories_json, min_recurrence=min_recurrence, budgets=Budgets()))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_evo_bundle(bundle, verify=True))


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
    """Run the end-to-end self-evolution pipeline."""
    report = run_evo_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("meta-promote")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_meta_promote(spec_json: Path) -> None:
    """Evaluate a candidate vs incumbent harness under the Meta-Harness blended score and leakage guard."""
    spec = bounded_read_json(spec_json, Budgets().max_bytes, operation="meta_promote")
    env = evaluate_frontier_promotion(
        incumbent_trials=spec["incumbent_trials"],
        candidate_trials=spec["candidate_trials"],
        candidate_id=str(spec.get("candidate_id") or "cand-001"),
        mechanism_kind=str(spec.get("mechanism_kind") or "code_deliverable_gate"),
        is_mixed_edit=bool(spec.get("is_mixed_edit", False)),
        touched_paths=spec.get("touched_paths") or (),
        min_delta=float(spec.get("min_delta", 1.0)),
        source_label=str(spec_json),
    )
    emit_json(env)


@cli.command("repair-toolcall")
@click.argument("payload_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_repair_toolcall(payload_file: Path) -> None:
    """Deterministically repair markdown-fenced, trailing-comma, or truncated tool-call JSON."""
    raw = bounded_read_text(payload_file, Budgets().max_bytes, operation="repair_toolcall")
    parsed, repairs = repair_corrupted_toolcall_json(raw)
    emit_json({"schema": "evo_core.toolcall_repair/1", "repairs": repairs, "payload": parsed})


@cli.command("index-history")
@click.argument("archive_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--max-files", type=int, default=256, show_default=True)
@guarded
def cmd_index_history(archive_dir: Path, max_files: int) -> None:
    """Index candidate harness code, scores, and execution trace clues on disk."""
    emit_json(index_candidate_filesystem(archive_dir, max_files=max_files, budgets=Budgets()))


@cli.command("fork-round")
@click.argument("round_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_fork_round(round_json: Path) -> None:
    """Plan a Fork-and-Flush diversity round from lane scores, misses, and dead-end traps."""
    spec = bounded_read_json(round_json, Budgets().max_bytes, operation="fork_round")
    env = plan_fork_round_and_diversity(
        spec["lanes"],
        traps=spec.get("traps") or (),
        miss_escalation_steps=spec.get("miss_escalation_steps") or (2, 4, 6),
        explore_ratio=float(spec.get("explore_ratio", 0.2)),
        max_traps_carried=int(spec.get("max_traps_carried", 30)),
        source_label=str(round_json),
    )
    emit_json(env)


@cli.command("check-traps")
@click.argument("gate_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_check_traps(gate_json: Path) -> None:
    """Block retries of killed mechanisms unless why reason_died no longer holds is named."""
    spec = bounded_read_json(gate_json, Budgets().max_bytes, operation="check_traps")
    env = check_dead_end_traps_gate(
        spec["candidate"],
        spec.get("traps") or (),
        max_traps=int(spec.get("max_traps", 30)),
        source_label=str(gate_json),
    )
    emit_json(env)


@cli.command("audit-rollback-safety")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_audit_rollback_safety(spec_json: Path) -> None:
    """Verify external git alternates snapshot isolation and fsmonitor safety for evolution trials."""
    spec = bounded_read_json(spec_json, Budgets().max_bytes, operation="audit_rollback_safety")
    emit_json(audit_evolution_rollback_safety(spec, source_label=str(spec_json)))


if __name__ == "__main__":
    cli()
