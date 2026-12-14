"""Pure-stdlib calibration, 3-layer uncertainty & reliability evaluation seam for ``harness-agent-reliability``."""

from .calibration import compute_calibration_report, evaluate_confidence_band
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .independence import VALID_INDEPENDENCE_CLASSES, verify_independence_and_status
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_rel_pipeline
from .rel_bundle import REL_BUNDLE_SCHEMA, deliver_budgeted_result, export_knowledge_graph_triples, inspect_rel_bundle, pack_rel_bundle, verify_envelope_integrity
from .reliability_eval import (
    evaluate_5level_reliability,
    evaluate_aa_keep_gate,
    evaluate_gate_comparability,
    paired_t_test_regression,
)
from .retry_policy import NON_RETRYABLE_CODES, TRANSIENT_HTTP_STATUSES, audit_retry_trace, classify_failure_retry
from .uncertainty_guard import audit_uncertainty_3layer

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "NON_RETRYABLE_CODES",
    "REL_BUNDLE_SCHEMA",
    "TRANSIENT_HTTP_STATUSES",
    "TargetFailure",
    "VALID_INDEPENDENCE_CLASSES",
    "audit_retry_trace",
    "audit_uncertainty_3layer",
    "canonical_json",
    "classify_failure_retry",
    "compute_calibration_report",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "evaluate_5level_reliability",
    "evaluate_aa_keep_gate",
    "evaluate_confidence_band",
    "evaluate_gate_comparability",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "inspect_rel_bundle",
    "make_envelope",
    "make_facet",
    "pack_rel_bundle",
    "paired_t_test_regression",
    "run_rel_pipeline",
    "sanitize_path",
    "sha256_hex",
    "verify_envelope_integrity",
    "verify_independence_and_status",
]
