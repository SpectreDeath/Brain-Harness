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
    evaluate_grove_ab_test,
    export_knowledge_graph_triples,
    guarded,
    index_candidate_filesystem,
    ingest_corrections_to_lessons,
    inspect_evo_bundle,
    plan_fork_round_and_diversity,
    propose_tool_instruction_revision,
    reflect_file,
    repair_corrupted_toolcall_json,
    rollback_grove_revision,
    run_evo_pipeline,
    run_grove_cycle,
)
from evo_core.grove import _require_non_negative_float, _require_strict_bool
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


@cli.command("grove-lesson")
@click.argument("correction_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_grove_lesson(correction_json: Path) -> None:
    """Parse correction record(s) into inert, non-executable Grove lesson records (data only)."""
    data = bounded_read_json(correction_json, Budgets().max_bytes, operation="grove_lesson")
    if isinstance(data, dict) and isinstance(data.get("corrections"), list):
        items = data["corrections"]
        touched = data.get("touched_paths") or ()
    elif isinstance(data, list):
        items = data
        touched = ()
    else:
        items = [data]
        touched = ()
    emit_json(ingest_corrections_to_lessons(items, touched_paths=touched, source_label=str(correction_json)))


@cli.command("grove-propose")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--allow-flagged", is_flag=True, default=False)
@guarded
def cmd_grove_propose(spec_json: Path, allow_flagged: bool) -> None:
    """Propose a tool-instruction revision from a prior revision snapshot and Grove lesson records."""
    spec = bounded_read_json(spec_json, Budgets().max_bytes, operation="grove_propose")
    lessons = spec.get("lessons")
    if lessons is None and spec.get("corrections") is not None:
        l_env = ingest_corrections_to_lessons(spec["corrections"], source_label=str(spec_json))
        lessons = l_env["facets"]["grove_lessons"]["data"]["lessons"]
    spec_allow_flagged = _require_strict_bool(
        spec.get("allow_flagged_lessons", False),
        field_name="allow_flagged_lessons",
        operation="grove_propose",
    )
    emit_json(
        propose_tool_instruction_revision(
            spec["prior_revision"],
            lessons or [],
            candidate_revision_id=spec.get("candidate_revision_id"),
            allow_flagged_lessons=allow_flagged or spec_allow_flagged,
            source_label=str(spec_json),
        )
    )


@cli.command("grove-ab-test")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--confidence-level", type=float, default=None)
@click.option("--min-lower-bound", type=float, default=None)
@click.option("--min-samples", type=int, default=None)
@guarded
def cmd_grove_ab_test(
    spec_json: Path,
    confidence_level: float | None,
    min_lower_bound: float | None,
    min_samples: int | None,
) -> None:
    """Evaluate a Grove revision proposal on unseen held-out examples gated on CI lower bound."""
    spec = bounded_read_json(spec_json, Budgets().max_bytes, operation="grove_ab_test")
    proposal = spec["proposal"]
    if isinstance(proposal, dict) and "facets" in proposal:
        proposal = proposal["facets"]["grove_revision_proposal"]["data"]
    eff_min_lower = _require_non_negative_float(
        min_lower_bound if min_lower_bound is not None else spec.get("min_lower_bound", 0.0),
        field_name="min_lower_bound",
        operation="grove_ab_test",
    )
    eff_active_is_cand = _require_strict_bool(
        spec.get("active_is_candidate", False),
        field_name="active_is_candidate",
        operation="grove_ab_test",
    )
    emit_json(
        evaluate_grove_ab_test(
            proposal,
            spec.get("held_out_examples") or [],
            training_example_ids=spec.get("training_example_ids") or (),
            touched_paths=spec.get("touched_paths") or (),
            confidence_level=confidence_level if confidence_level is not None else float(spec.get("confidence_level", 0.95)),
            min_lower_bound=eff_min_lower,
            min_samples=min_samples if min_samples is not None else int(spec.get("min_samples", 2)),
            active_is_candidate=eff_active_is_cand,
            source_label=str(spec_json),
        )
    )


@cli.command("grove-rollback")
@click.argument("state_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--reason", type=str, default=None)
@guarded
def cmd_grove_rollback(state_json: Path, reason: str | None) -> None:
    """Roll back an active Grove tool-instruction revision to its prior snapshot."""
    spec = bounded_read_json(state_json, Budgets().max_bytes, operation="grove_rollback")
    emit_json(
        rollback_grove_revision(
            spec,
            reason=reason or str(spec.get("reason") or "regression_on_held_out"),
            evidence_ref=spec.get("evidence_ref"),
            source_label=str(state_json),
        )
    )


@cli.command("grove-cycle")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_grove_cycle(manifest: Path, detail: str, output: Path | None) -> None:
    """Run an end-to-end Grove cycle (lesson -> proposal -> CI A/B gate -> rollback/ship -> KG triples)."""
    report = run_grove_cycle(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
