"""Pure-stdlib data lakehouse seam for ``harness-data-lakehouse``."""

from __future__ import annotations

from .data_contract import validate_data_contract
from .schema_typing import (
    detect_contract_drift,
    detect_contract_drift_file,
    infer_dataset_schema,
    infer_dataset_schema_file,
    merge_curated_contract,
    merge_curated_contract_files,
)
from .semantic_fk import discover_semantic_fks, discover_semantic_fks_from_inputs
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text, configure_utf8_streams, emit_json, guarded, sanitize_path
from .lake_bundle import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    LAKE_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    inspect_lake_bundle,
    pack_lake_bundle,
    verify_envelope_integrity,
)
from .medallion_profiler import parse_tabular_text, profile_medallion_dataset, resolve_golden_records
from .pipeline import run_lake_pipeline
from .sql_dag_verifier import verify_sql_dag

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "DEFAULT_AGENT_RESULT_BUDGET_BYTES",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "LAKE_BUNDLE_SCHEMA",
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
    "inspect_lake_bundle",
    "make_envelope",
    "make_facet",
    "make_signature",
    "pack_lake_bundle",
    "parse_tabular_text",
    "profile_medallion_dataset",
    "resolve_golden_records",
    "run_lake_pipeline",
    "sanitize_path",
    "detect_contract_drift",
    "detect_contract_drift_file",
    "discover_semantic_fks",
    "discover_semantic_fks_from_inputs",
    "infer_dataset_schema",
    "infer_dataset_schema_file",
    "merge_curated_contract",
    "merge_curated_contract_files",
    "validate_data_contract",
    "verify_envelope_integrity",
    "verify_sql_dag",
]
