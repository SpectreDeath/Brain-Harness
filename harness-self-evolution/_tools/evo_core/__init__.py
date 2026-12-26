"""Pure-stdlib self-evolution diagnostics, Compass R3 & endogenous reflection seam for ``harness-self-evolution``."""

from .compass_r3 import evaluate_compass_r3_candidates
from .anti_stall import check_dead_end_traps_gate, plan_fork_round_and_diversity
from .endogenous_reflector import reflect_file, reflect_on_trajectories
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .evo_bundle import EVO_BUNDLE_SCHEMA, deliver_budgeted_result, export_knowledge_graph_triples, inspect_evo_bundle, pack_evo_bundle, verify_envelope_integrity
from .grove import (
    GROVE_AB_GATE_SCHEMA,
    GROVE_LESSON_SCHEMA,
    GROVE_PROPOSAL_SCHEMA,
    GROVE_SCORECARD_GATE_SCHEMA,
    GROVE_STATE_SCHEMA,
    evaluate_grove_ab_test,
    evaluate_grove_scorecard_gate,
    ingest_corrections_to_lessons,
    parse_correction_to_lesson,
    propose_tool_instruction_revision,
    rollback_grove_revision,
    run_grove_cycle,
)
from .harness_diagnostics import diagnose_harness_directory
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .meta_harness_loop import (
    MECHANISM_TRANSFER_MAP,
    assert_no_test_leakage,
    audit_evolution_rollback_safety,
    compute_blended_trial_metrics,
    evaluate_frontier_promotion,
    index_candidate_filesystem,
    repair_corrupted_toolcall_json,
)
from .pipeline import run_evo_pipeline

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "EVO_BUNDLE_SCHEMA",
    "FacetAvailability",
    "GROVE_AB_GATE_SCHEMA",
    "GROVE_LESSON_SCHEMA",
    "GROVE_PROPOSAL_SCHEMA",
    "GROVE_SCORECARD_GATE_SCHEMA",
    "GROVE_STATE_SCHEMA",
    "MECHANISM_TRANSFER_MAP",
    "TargetFailure",
    "assert_no_test_leakage",
    "audit_evolution_rollback_safety",
    "canonical_json",
    "check_dead_end_traps_gate",
    "compute_blended_trial_metrics",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "diagnose_harness_directory",
    "emit_json",
    "evaluate_compass_r3_candidates",
    "evaluate_frontier_promotion",
    "evaluate_grove_ab_test",
    "evaluate_grove_scorecard_gate",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "index_candidate_filesystem",
    "ingest_corrections_to_lessons",
    "inspect_evo_bundle",
    "make_envelope",
    "make_facet",
    "pack_evo_bundle",
    "parse_correction_to_lesson",
    "plan_fork_round_and_diversity",
    "propose_tool_instruction_revision",
    "reflect_file",
    "reflect_on_trajectories",
    "repair_corrupted_toolcall_json",
    "rollback_grove_revision",
    "run_evo_pipeline",
    "run_grove_cycle",
    "sanitize_path",
    "sha256_hex",
    "verify_envelope_integrity",
]
