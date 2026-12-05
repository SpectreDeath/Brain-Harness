"""Pure-stdlib self-evolution diagnostics, Compass R3 & endogenous reflection seam for ``harness-self-evolution``."""

from .compass_r3 import evaluate_compass_r3_candidates
from .endogenous_reflector import reflect_file, reflect_on_trajectories
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .evo_bundle import EVO_BUNDLE_SCHEMA, deliver_budgeted_result, export_knowledge_graph_triples, inspect_evo_bundle, pack_evo_bundle, verify_envelope_integrity
from .harness_diagnostics import diagnose_harness_directory
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_evo_pipeline

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "EVO_BUNDLE_SCHEMA",
    "FacetAvailability",
    "TargetFailure",
    "canonical_json",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "diagnose_harness_directory",
    "emit_json",
    "evaluate_compass_r3_candidates",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "inspect_evo_bundle",
    "make_envelope",
    "make_facet",
    "pack_evo_bundle",
    "reflect_file",
    "reflect_on_trajectories",
    "run_evo_pipeline",
    "sanitize_path",
    "sha256_hex",
    "verify_envelope_integrity",
]
