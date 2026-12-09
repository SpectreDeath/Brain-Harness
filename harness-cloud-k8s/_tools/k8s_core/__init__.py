"""Pure-stdlib Kubernetes drift, RBAC/sandbox & Prometheus core seam for ``harness-cloud-k8s``."""

from .drift_diff import diff_k8s_drift, validate_prometheus_exposition
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, redact_sensitive_text, sanitize_path
from .k8s_bundle import (
    K8S_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    export_sarif_findings,
    inspect_k8s_bundle,
    pack_k8s_bundle,
    render_drift_record_markdown,
    verify_envelope_integrity,
)
from .manifest_parser import load_manifests_file, parse_k8s_manifests
from .pipeline import run_k8s_pipeline
from .rbac_audit import audit_k8s_resources
from .resilience_audit import audit_k8s_resilience, check_prometheus_golden_signals

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "K8S_BUNDLE_SCHEMA",
    "TargetFailure",
    "audit_k8s_resilience",
    "audit_k8s_resources",
    "canonical_json",
    "check_prometheus_golden_signals",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "diff_k8s_drift",
    "emit_json",
    "evidence_id",
    "export_knowledge_graph_triples",
    "export_sarif_findings",
    "guarded",
    "inspect_k8s_bundle",
    "load_manifests_file",
    "make_envelope",
    "make_facet",
    "pack_k8s_bundle",
    "parse_k8s_manifests",
    "redact_sensitive_text",
    "render_drift_record_markdown",
    "run_k8s_pipeline",
    "sanitize_path",
    "sha256_hex",
    "validate_prometheus_exposition",
    "verify_envelope_integrity",
]
