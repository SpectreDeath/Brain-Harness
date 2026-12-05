"""Pure-stdlib causal DAG, Rule 11 monolith scanner & decomposition seam for ``harness-arch-modernizer``."""

from .arch_bundle import (
    ARCH_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    export_mermaid_dag,
    inspect_arch_bundle,
    pack_arch_bundle,
    verify_envelope_integrity,
)
from .causal_dag import map_causal_dependency_dag
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .monolith_scanner import analyze_python_module_metrics, scan_monolith_hotspots
from .pipeline import run_arch_pipeline
from .seam_planner import plan_decomposition_file, plan_monolith_decomposition

__all__ = [
    "ARCH_BUNDLE_SCHEMA",
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "TargetFailure",
    "analyze_python_module_metrics",
    "canonical_json",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "evidence_id",
    "export_knowledge_graph_triples",
    "export_mermaid_dag",
    "guarded",
    "inspect_arch_bundle",
    "make_envelope",
    "make_facet",
    "map_causal_dependency_dag",
    "pack_arch_bundle",
    "plan_decomposition_file",
    "plan_monolith_decomposition",
    "run_arch_pipeline",
    "sanitize_path",
    "scan_monolith_hotspots",
    "sha256_hex",
    "verify_envelope_integrity",
]
