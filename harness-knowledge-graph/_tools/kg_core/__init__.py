"""Pure-stdlib Knowledge Graph core seam for ``harness-knowledge-graph``."""

from .cypher_etl import generate_idempotent_cypher_plan, lint_cypher_file, lint_cypher_query
from .envelope import (
    ENVELOPE_SCHEMA,
    CoverageDeclaration,
    FacetAvailability,
    canonical_json,
    evidence_id,
    make_envelope,
    make_facet,
    sha256_hex,
)
from .graph_fusion import fuse_triple_envelopes
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .kg_bundle import (
    KG_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_kg_triples,
    export_mermaid_graph,
    inspect_kg_bundle,
    pack_kg_bundle,
    render_concept_markdown,
    verify_envelope_integrity,
)
from .ontology_gruber import validate_ontology_file, validate_ontology_spec
from .pipeline import run_kg_pipeline
from .sql_cte_verifier import analyze_recursive_sql_cte, analyze_sql_file, verify_hierarchy_in_sqlite
from .triple_ingest import ingest_triples_file, parse_triples_payload

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "KG_BUNDLE_SCHEMA",
    "TargetFailure",
    "analyze_recursive_sql_cte",
    "analyze_sql_file",
    "canonical_json",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "evidence_id",
    "export_kg_triples",
    "export_mermaid_graph",
    "fuse_triple_envelopes",
    "generate_idempotent_cypher_plan",
    "guarded",
    "ingest_triples_file",
    "inspect_kg_bundle",
    "lint_cypher_file",
    "lint_cypher_query",
    "make_envelope",
    "make_facet",
    "pack_kg_bundle",
    "parse_triples_payload",
    "render_concept_markdown",
    "run_kg_pipeline",
    "sanitize_path",
    "sha256_hex",
    "validate_ontology_file",
    "validate_ontology_spec",
    "verify_envelope_integrity",
    "verify_hierarchy_in_sqlite",
]
