"""Pure-stdlib documentation architecture seam for ``harness-docs-architect``."""

from __future__ import annotations

from .ast_doc_sync import (
    check_ast_doc_sync,
    extract_documented_symbols,
    extract_public_symbols,
    ranked_drift_findings,
)
from .llms_bundle import (
    build_llms_bundle,
    escape_llms_delimiters,
    sanitize_llms_summary,
    strip_doc_comments,
)
from .cross_linker import link_markdown_references
from .diagram_topo import validate_architecture_diagram
from .diataxis_lint import classify_diataxis_quadrant, lint_diataxis_docs
from .doc_bundle import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    DOC_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    inspect_doc_bundle,
    pack_doc_bundle,
    verify_envelope_integrity,
)
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_doc_pipeline

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "DEFAULT_AGENT_RESULT_BUDGET_BYTES",
    "DOC_BUNDLE_SCHEMA",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "TargetFailure",
    "bounded_read_json",
    "bounded_read_text",
    "build_llms_bundle",
    "canonical_json",
    "check_ast_doc_sync",
    "classify_diataxis_quadrant",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "escape_llms_delimiters",
    "evidence_id",
    "export_knowledge_graph_triples",
    "extract_documented_symbols",
    "extract_public_symbols",
    "guarded",
    "inspect_doc_bundle",
    "link_markdown_references",
    "lint_diataxis_docs",
    "make_envelope",
    "make_facet",
    "make_signature",
    "pack_doc_bundle",
    "ranked_drift_findings",
    "run_doc_pipeline",
    "sanitize_llms_summary",
    "sanitize_path",
    "strip_doc_comments",
    "validate_architecture_diagram",
    "verify_envelope_integrity",
]
