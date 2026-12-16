"""Pure-stdlib stylometric, watermark, veracity & rhetorical forensics package."""

from .document import CorpusProfile, TextDocument, build_corpus_profiles, normalize_corpora, seal_text_envelope
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, make_envelope, make_facet, make_signature
from .fingerprint import cosine_similarity, extract_fingerprint_metrics, extract_linguistic_fingerprint, mendenhall_word_length_distribution
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded
from .pipeline import AnalysisRequest, ingest_records_payload, run_stylo_analysis, run_stylo_pipeline
from .rhetoric_logic import audit_rhetoric_and_logic
from .stylo_bundle import (
    STYLO_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    inspect_stylo_bundle,
    pack_stylo_bundle,
    verify_envelope_integrity,
)
from .stylometry import analyze_rolling_delta, calculate_zeta_scores, compare_authors, kilgariff_chi_squared, verify_impostors
from .veracity import (
    analyze_model_origin,
    audit_veracity,
    calculate_burstiness,
    calculate_normalized_trust_score,
    calculate_shannon_entropy,
    calculate_vault_proximity,
)
from .watermarks import detect_invisible_markers, scan_watermarks

__all__ = [
    "ENVELOPE_SCHEMA",
    "STYLO_BUNDLE_SCHEMA",
    "AnalysisRequest",
    "Budgets",
    "CorpusProfile",
    "CoverageDeclaration",
    "FacetAvailability",
    "TargetFailure",
    "TextDocument",
    "analyze_model_origin",
    "analyze_rolling_delta",
    "audit_rhetoric_and_logic",
    "audit_veracity",
    "build_corpus_profiles",
    "calculate_burstiness",
    "calculate_normalized_trust_score",
    "calculate_shannon_entropy",
    "calculate_vault_proximity",
    "calculate_zeta_scores",
    "compare_authors",
    "configure_utf8_streams",
    "cosine_similarity",
    "deliver_budgeted_result",
    "detect_invisible_markers",
    "emit_json",
    "export_knowledge_graph_triples",
    "extract_fingerprint_metrics",
    "extract_linguistic_fingerprint",
    "guarded",
    "ingest_records_payload",
    "inspect_stylo_bundle",
    "kilgariff_chi_squared",
    "make_envelope",
    "make_facet",
    "make_signature",
    "mendenhall_word_length_distribution",
    "normalize_corpora",
    "pack_stylo_bundle",
    "run_stylo_analysis",
    "run_stylo_pipeline",
    "scan_watermarks",
    "seal_text_envelope",
    "verify_envelope_integrity",
    "verify_impostors",
]
