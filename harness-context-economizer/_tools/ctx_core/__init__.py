"""Pure-stdlib prompt budget audit, SmartCrusher & repomap seam for ``harness-context-economizer``."""

from .call_trace import ContentAddressedTrace, assert_trace_outside_workspace, mark_cache_points, reconstruct_request
from .ctx_bundle import CTX_BUNDLE_SCHEMA, deliver_budgeted_result, export_knowledge_graph_triples, inspect_ctx_bundle, pack_ctx_bundle, verify_envelope_integrity
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .headroom_crusher import apply_continuation_update, compress_tool_observation, rank_repomap_symbols
from .output_filter import (
    CLAIM_DISCIPLINE_NOTE,
    CONTEXT_FILTER_RECEIPT_SCHEMA,
    apply_output_filter_bytes,
    classify_command_kind,
)
from .snapshot_delta import (
    DEFAULT_SNAPSHOT_MAX_BYTES,
    DEFAULT_SNAPSHOT_TTL_SECONDS,
    build_snapshot_baseline,
    diff_snapshot_since,
)
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_ctx_pipeline
from .prompt_budget_audit import audit_context_budgets
from .residency_planner import (
    RESIDENCY_FACET_SCHEMA,
    RESIDENCY_MANIFEST_SCHEMA,
    RESIDENCY_PIPELINE_REPORT_SCHEMA,
    WIRED_SURFACES,
    evaluate_residency_manifest,
    plan_context_economizer_residency,
    plan_knowledge_image_residency,
    run_residency_manifest,
)
from .slot_protection import (
    SLOT_PROTECTION_FACET_SCHEMA,
    SLOT_PROTECTION_MANIFEST_SCHEMA,
    SLOT_PROTECTION_PIPELINE_REPORT_SCHEMA,
    evaluate_slot_protection_manifest,
    run_slot_protection_manifest,
)
from .transcript_guard import (
    DEFAULT_COMPACTION_SETTINGS,
    adopt_transcript_edit,
    commit_transcript_accepted,
    plan_overflow_compaction,
    rollback_transcript_to_last_good,
)

__all__ = [
    "Budgets",
    "CLAIM_DISCIPLINE_NOTE",
    "CONTEXT_FILTER_RECEIPT_SCHEMA",
    "CTX_BUNDLE_SCHEMA",
    "ContentAddressedTrace",
    "CoverageDeclaration",
    "DEFAULT_COMPACTION_SETTINGS",
    "DEFAULT_SNAPSHOT_MAX_BYTES",
    "DEFAULT_SNAPSHOT_TTL_SECONDS",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "RESIDENCY_FACET_SCHEMA",
    "RESIDENCY_MANIFEST_SCHEMA",
    "RESIDENCY_PIPELINE_REPORT_SCHEMA",
    "SLOT_PROTECTION_FACET_SCHEMA",
    "SLOT_PROTECTION_MANIFEST_SCHEMA",
    "SLOT_PROTECTION_PIPELINE_REPORT_SCHEMA",
    "TargetFailure",
    "WIRED_SURFACES",
    "adopt_transcript_edit",
    "apply_continuation_update",
    "apply_output_filter_bytes",
    "assert_trace_outside_workspace",
    "audit_context_budgets",
    "build_snapshot_baseline",
    "canonical_json",
    "classify_command_kind",
    "commit_transcript_accepted",
    "compress_tool_observation",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "diff_snapshot_since",
    "emit_json",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "inspect_ctx_bundle",
    "make_envelope",
    "make_facet",
    "mark_cache_points",
    "pack_ctx_bundle",
    "plan_context_economizer_residency",
    "plan_knowledge_image_residency",
    "plan_overflow_compaction",
    "rank_repomap_symbols",
    "reconstruct_request",
    "rollback_transcript_to_last_good",
    "run_ctx_pipeline",
    "run_residency_manifest",
    "run_slot_protection_manifest",
    "evaluate_residency_manifest",
    "evaluate_slot_protection_manifest",
    "sanitize_path",
    "sha256_hex",
    "verify_envelope_integrity",
]
