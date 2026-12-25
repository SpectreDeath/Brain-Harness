"""Pure-stdlib skill engineering & assurance seam for ``harness-skill-factory``."""

from __future__ import annotations

from .corpus_compiler import (
    CORPUS_GATE_DECISION_SCHEMA,
    CORPUS_PIPELINE_SCHEMA,
    CORPUS_PROPOSAL_SCHEMA,
    compile_corpus_to_skill,
    compute_proposal_seal,
    evaluate_corpus_promotion_gate,
    run_corpus_compile_manifest,
    verify_corpus_proposal,
)
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_skf_pipeline
from .skf_bundle import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    SKF_BUNDLE_SCHEMA,
    deliver_budgeted_result,
    export_knowledge_graph_triples,
    inspect_skf_bundle,
    pack_skf_bundle,
    verify_envelope_integrity,
)
from .skill_linter import lint_skill_dir
from .skill_scaffolder import build_skill_scaffold
from .wilson_assurance import evaluate_wilson_uplift, wilson_ci_95

__all__ = [
    "Budgets",
    "CORPUS_GATE_DECISION_SCHEMA",
    "CORPUS_PIPELINE_SCHEMA",
    "CORPUS_PROPOSAL_SCHEMA",
    "CoverageDeclaration",
    "DEFAULT_AGENT_RESULT_BUDGET_BYTES",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "SKF_BUNDLE_SCHEMA",
    "TargetFailure",
    "bounded_read_json",
    "bounded_read_text",
    "build_skill_scaffold",
    "canonical_json",
    "compile_corpus_to_skill",
    "compute_proposal_seal",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "evaluate_corpus_promotion_gate",
    "evaluate_wilson_uplift",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "inspect_skf_bundle",
    "lint_skill_dir",
    "make_envelope",
    "make_facet",
    "make_signature",
    "pack_skf_bundle",
    "run_corpus_compile_manifest",
    "run_skf_pipeline",
    "sanitize_path",
    "verify_corpus_proposal",
    "verify_envelope_integrity",
    "wilson_ci_95",
]
