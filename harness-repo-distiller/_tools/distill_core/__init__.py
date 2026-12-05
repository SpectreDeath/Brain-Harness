"""Pure-stdlib repository & trajectory distillation seam for ``harness-repo-distiller``."""

from __future__ import annotations

from .distill_bundle import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    DISTILL_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    inspect_distill_bundle,
    pack_distill_bundle,
    verify_envelope_integrity,
)
from .dual_ki_stage import stage_dual_ki_bundle
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_distill_pipeline
from .trajectory_okf import harvest_trajectory_okf
from .verbatim_quotes import verify_verbatim_quotes

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "DEFAULT_AGENT_RESULT_BUDGET_BYTES",
    "DISTILL_BUNDLE_SCHEMA",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "TargetFailure",
    "bounded_read_json",
    "bounded_read_text",
    "canonical_json",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "harvest_trajectory_okf",
    "inspect_distill_bundle",
    "make_envelope",
    "make_facet",
    "make_signature",
    "pack_distill_bundle",
    "run_distill_pipeline",
    "sanitize_path",
    "stage_dual_ki_bundle",
    "verify_envelope_integrity",
    "verify_verbatim_quotes",
]
