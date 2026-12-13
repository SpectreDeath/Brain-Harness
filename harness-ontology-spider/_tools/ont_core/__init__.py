"""Pure-stdlib formal ontology reasoning, Laya entropy, SHACL-AF & PROV-O core seam for ``harness-ontology-spider``."""

from .dialog_reasoner import (
    build_alias_bridge,
    export_dialog_facts,
    extract_entity_labels_from_file,
    load_facts_file,
    parse_facts_payload,
    run_dialog_queries,
)
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .opinions import Opinion, averaging_fuse, cumulative_fuse, discount, from_evidence, from_point_unknown_depth, gate_opinion, vacuous, vacuous_discount
from .laya_entropy import rank_attribute_entropy, score_laya_decision
from .memory_lifecycle import normalize_bitemporal_facts, rerank_mmr, rerank_rrf
from .ont_bundle import ONT_BUNDLE_SCHEMA, deliver_budgeted_result, export_knowledge_graph_triples, inspect_ont_bundle, pack_ont_bundle, render_system_map_markdown, verify_envelope_integrity
from .pipeline import run_ont_pipeline
from .semantic_gate import audit_certified_ontology, check_answerable, verify_grounded_answer
from .shacl_prov import build_provo_named_graphs, filter_triples_shacl_af

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "ONT_BUNDLE_SCHEMA",
    "Opinion",
    "TargetFailure",
    "audit_certified_ontology",
    "averaging_fuse",
    "build_alias_bridge",
    "build_provo_named_graphs",
    "canonical_json",
    "check_answerable",
    "configure_utf8_streams",
    "cumulative_fuse",
    "deliver_budgeted_result",
    "discount",
    "emit_json",
    "evidence_id",
    "export_dialog_facts",
    "export_knowledge_graph_triples",
    "extract_entity_labels_from_file",
    "filter_triples_shacl_af",
    "from_evidence",
    "from_point_unknown_depth",
    "gate_opinion",
    "guarded",
    "inspect_ont_bundle",
    "load_facts_file",
    "make_envelope",
    "make_facet",
    "normalize_bitemporal_facts",
    "pack_ont_bundle",
    "parse_facts_payload",
    "rank_attribute_entropy",
    "render_system_map_markdown",
    "rerank_mmr",
    "rerank_rrf",
    "run_dialog_queries",
    "run_ont_pipeline",
    "sanitize_path",
    "score_laya_decision",
    "sha256_hex",
    "vacuous",
    "vacuous_discount",
    "verify_envelope_integrity",
    "verify_grounded_answer",
]
