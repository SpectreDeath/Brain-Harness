"""Pure-stdlib literature & media distillation seam for ``harness-literature-media-forge``."""

from __future__ import annotations

from .dual_lens_distill import distill_dual_lens_skill
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text, configure_utf8_streams, emit_json, guarded, sanitize_path
from .isnad_tfidf import compute_isnad_tfidf_links
from .lit_bundle import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    LIT_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    inspect_lit_bundle,
    pack_lit_bundle,
    verify_envelope_integrity,
)
from .pipeline import run_lit_pipeline, run_webxtract_pipeline
from .transcript_vault import build_isnad_vault_item, parse_transcript_segments
from .webxtract import (
    WEBXTRACT_FIELDS,
    WEBXTRACT_SCHEMA,
    WebxtractBudgets,
    extract_html_file,
    extract_html_stream,
    extract_html_text,
)

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "DEFAULT_AGENT_RESULT_BUDGET_BYTES",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "LIT_BUNDLE_SCHEMA",
    "TargetFailure",
    "WEBXTRACT_FIELDS",
    "WEBXTRACT_SCHEMA",
    "WebxtractBudgets",
    "bounded_read_json",
    "bounded_read_text",
    "build_isnad_vault_item",
    "canonical_json",
    "compute_isnad_tfidf_links",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "distill_dual_lens_skill",
    "emit_json",
    "evidence_id",
    "export_knowledge_graph_triples",
    "extract_html_file",
    "extract_html_stream",
    "extract_html_text",
    "guarded",
    "inspect_lit_bundle",
    "make_envelope",
    "make_facet",
    "make_signature",
    "pack_lit_bundle",
    "parse_transcript_segments",
    "run_lit_pipeline",
    "run_webxtract_pipeline",
    "sanitize_path",
    "verify_envelope_integrity",
]
