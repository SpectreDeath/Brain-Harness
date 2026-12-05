"""Pure-stdlib external repo audit & sandboxed plugin validator seam for ``harness-repo-plugin-forge``."""

from __future__ import annotations

from .bridge_pruning import analyze_bridge_trajectory
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, make_signature
from .four_axis_audit import PRUNED_PARTS, run_four_axis_audit
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_rpf_pipeline
from .plugin_validator import validate_sandbox_plugin
from .rpf_bundle import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    RPF_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    inspect_rpf_bundle,
    pack_rpf_bundle,
    verify_envelope_integrity,
)

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "DEFAULT_AGENT_RESULT_BUDGET_BYTES",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "PRUNED_PARTS",
    "RPF_BUNDLE_SCHEMA",
    "TargetFailure",
    "analyze_bridge_trajectory",
    "bounded_read_json",
    "bounded_read_text",
    "canonical_json",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "inspect_rpf_bundle",
    "make_envelope",
    "make_facet",
    "make_signature",
    "pack_rpf_bundle",
    "run_four_axis_audit",
    "run_rpf_pipeline",
    "sanitize_path",
    "validate_sandbox_plugin",
    "verify_envelope_integrity",
]
