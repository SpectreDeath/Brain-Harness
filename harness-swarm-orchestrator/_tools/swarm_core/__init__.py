"""Pure-stdlib Orca turn scheduler, Borda/Condorcet voting & ANN backprop seam for ``harness-swarm-orchestrator``."""

from .consensus_voting import evaluate_independence_weighted_consensus, evaluate_swarm_consensus
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_swarm_pipeline
from .swarm_bundle import SWARM_BUNDLE_SCHEMA, deliver_budgeted_result, export_knowledge_graph_triples, inspect_swarm_bundle, pack_swarm_bundle, verify_envelope_integrity
from .textual_backprop import run_textual_backprop
from .turn_scheduler import schedule_orca_turns

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "SWARM_BUNDLE_SCHEMA",
    "TargetFailure",
    "canonical_json",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "evaluate_independence_weighted_consensus",
    "evaluate_swarm_consensus",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "inspect_swarm_bundle",
    "make_envelope",
    "make_facet",
    "pack_swarm_bundle",
    "run_swarm_pipeline",
    "run_textual_backprop",
    "sanitize_path",
    "schedule_orca_turns",
    "sha256_hex",
    "verify_envelope_integrity",
]
