"""Synthetic generic-label fixture generator for Skills2 #2 edge provenance tiers surface."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import edge_provenance_tiers as ept

AS_OF_UTC = "2026-12-28T15:30:00Z"
T_REC = "2026-12-28T15:00:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"ept:{tag}".encode("utf-8")).hexdigest()


def _span(file_ref: str, start: int, end: int) -> dict[str, Any]:
    return {"file_ref": file_ref, "line_start": start, "line_end": end}


def _base_nodes(run_id: str) -> list[dict[str, Any]]:
    return [
        ept.build_node_record(
            node_id="node-mod-a", run_id=run_id, node_kind="module",
            node_label="Module Alpha", source_file="pkg/mod_a.py", recorded_at_utc=T_REC,
        ),
        ept.build_node_record(
            node_id="node-mod-b", run_id=run_id, node_kind="module",
            node_label="Module Beta", source_file="pkg/mod_b.py", recorded_at_utc=T_REC,
        ),
        ept.build_node_record(
            node_id="node-mod-c", run_id=run_id, node_kind="module",
            node_label="Module Gamma", source_file="pkg/mod_c.py", recorded_at_utc=T_REC,
        ),
        ept.build_node_record(
            node_id="node-tbl-x", run_id=run_id, node_kind="table",
            node_label="Table X", source_file="sql/tbl_x.sql", recorded_at_utc=T_REC,
        ),
    ]


def _base_rationale(run_id: str) -> list[dict[str, Any]]:
    return [
        ept.build_rationale_node_record(
            rationale_id="rat-why-1",
            run_id=run_id,
            target_node_id="node-mod-a",
            rationale_kind="why_comment",
            rationale_text="Separate deterministic parse edges from optional semantic inference.",
            source_span=_span("pkg/mod_a.py", 1, 5),
            evidence_digest=_dig(f"{run_id}:rat1"),
            recorded_at_utc=T_REC,
        )
    ]


def _base_edges(run_id: str) -> list[dict[str, Any]]:
    return [
        ept.build_edge_record(
            edge_id="ed-1", run_id=run_id, source_node_id="node-mod-a", target_node_id="node-mod-b",
            edge_kind="imports", extraction_method="ast_import", parser_kind="deterministic_parser",
            source_span=_span("pkg/mod_a.py", 10, 12), evidence_digest=_dig(f"{run_id}:ed1"),
            confidence_bps=10000, candidate_count=1, recorded_at_utc=T_REC,
        ),
        ept.build_edge_record(
            edge_id="ed-2", run_id=run_id, source_node_id="node-mod-a", target_node_id="node-mod-c",
            edge_kind="calls", extraction_method="ast_call", parser_kind="deterministic_parser",
            source_span=_span("pkg/mod_a.py", 14, 18), evidence_digest=_dig(f"{run_id}:ed2"),
            confidence_bps=9800, candidate_count=1, recorded_at_utc=T_REC,
        ),
        ept.build_edge_record(
            edge_id="ed-3", run_id=run_id, source_node_id="node-mod-a", target_node_id="node-tbl-x",
            edge_kind="reads", extraction_method="sql_fk_parse", parser_kind="deterministic_parser",
            source_span=_span("pkg/mod_a.py", 20, 24), evidence_digest=_dig(f"{run_id}:ed3"),
            confidence_bps=9500, candidate_count=1, recorded_at_utc=T_REC,
        ),
        ept.build_edge_record(
            edge_id="ed-rat-1", run_id=run_id, source_node_id="rat-why-1", target_node_id="node-mod-a",
            edge_kind="explains", extraction_method="manifest_decl_parse", parser_kind="deterministic_parser",
            source_span=_span("pkg/mod_a.py", 1, 5), evidence_digest=_dig(f"{run_id}:edrat1"),
            confidence_bps=10000, candidate_count=1, recorded_at_utc=T_REC,
        ),
    ]


def _make_case(
    *,
    run_id: str,
    surface: str,
    pol: dict[str, Any],
    nodes: list[dict[str, Any]] | None = None,
    rationale_nodes: list[dict[str, Any]] | None = None,
    edges: list[dict[str, Any]] | None = None,
    declared_total_edges: int | None = None,
    declared_scope: str | None = "all_edges",
    declared_label: str | None = None,
) -> dict[str, Any]:
    eff_edges = _base_edges(run_id) if edges is None else edges
    return {
        "run_id": run_id,
        "surface": surface,
        "nodes": _base_nodes(run_id) if nodes is None else nodes,
        "rationale_nodes": _base_rationale(run_id) if rationale_nodes is None else rationale_nodes,
        "edges": eff_edges,
        "declared_total_edges": len(eff_edges) if declared_total_edges is None else declared_total_edges,
        "declared_scope": declared_scope,
        "declared_label": declared_label,
        "policy": pol,
    }


def make_edge_provenance_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked edge-provenance verdicts."""
    pol = ept.validate_policy(None)

    rid_b = "run-b-partial-inferred-and-ambiguous"
    edges_b = _base_edges(rid_b) + [
        ept.build_edge_record(
            edge_id="ed-inf-1", run_id=rid_b, source_node_id="node-mod-b", target_node_id="node-mod-c",
            edge_kind="depends_on", extraction_method="llm_semantic_pass", parser_kind="semantic_model",
            source_span=_span("pkg/mod_b.py", 30, 35), evidence_digest=_dig(f"{rid_b}:inf1"),
            confidence_bps=7800, candidate_count=1, resolution_note="Inferred dependency from module doc prose.",
            recorded_at_utc=T_REC,
        ),
        ept.build_edge_record(
            edge_id="ed-amb-1", run_id=rid_b, source_node_id="node-mod-c", target_node_id="node-mod-a",
            edge_kind="calls", extraction_method="dynamic_dispatch", parser_kind="heuristic",
            source_span=_span("pkg/mod_c.py", 40, 44), evidence_digest=_dig(f"{rid_b}:amb1"),
            confidence_bps=4500, candidate_count=3, resolution_note="Multiple candidate call targets detected.",
            recorded_at_utc=T_REC,
        ),
    ]

    rid_c = "run-c-partial-candidate-conflict"
    edges_c = _base_edges(rid_c)
    edges_c[1] = ept.build_edge_record(
        edge_id="ed-2", run_id=rid_c, source_node_id="node-mod-a", target_node_id="node-mod-c",
        edge_kind="calls", extraction_method="ast_call", parser_kind="deterministic_parser",
        source_span=_span("pkg/mod_a.py", 14, 18), evidence_digest=_dig(f"{rid_c}:ed2"),
        confidence_bps=9800, candidate_count=2, resolution_note="Two overload candidates match static call site.",
        recorded_at_utc=T_REC,
    )

    rid_d = "run-d-unknown-missing-span-digest"
    edges_d = _base_edges(rid_d)
    edges_d[0] = ept.build_edge_record(
        edge_id="ed-1", run_id=rid_d, source_node_id="node-mod-a", target_node_id="node-mod-b",
        edge_kind="imports", extraction_method="ast_import", parser_kind="deterministic_parser",
        source_span=None, evidence_digest=None, confidence_bps=10000, candidate_count=1,
        recorded_at_utc=T_REC,
    )

    rid_e = "run-e-unknown-unlinked-rationale"
    rats_e = _base_rationale(rid_e) + [
        ept.build_rationale_node_record(
            rationale_id="rat-why-orphan",
            run_id=rid_e,
            target_node_id="node-mod-b",
            rationale_kind="design_note",
            rationale_text="Separate rationale comment missing an explicit explaining edge.",
            source_span=_span("pkg/mod_b.py", 2, 6),
            evidence_digest=_dig(f"{rid_e}:rat_orphan"),
            recorded_at_utc=T_REC,
        )
    ]

    rid_f = "run-f-blocked-label-upgrade-inferred"
    edges_f = _base_edges(rid_f) + [
        ept.build_edge_record(
            edge_id="ed-lie-1", run_id=rid_f, source_node_id="node-mod-b", target_node_id="node-mod-c",
            edge_kind="calls", extraction_method="llm_semantic_pass", parser_kind="semantic_model",
            source_span=_span("pkg/mod_b.py", 50, 54), evidence_digest=_dig(f"{rid_f}:lie1"),
            confidence_bps=8000, candidate_count=1, claimed_tier="extracted", counts_as_support=True,
            recorded_at_utc=T_REC,
        )
    ]

    rid_g = "run-g-blocked-merged-rationale-node"
    nodes_g = _base_nodes(rid_g) + [
        ept.build_node_record(
            node_id="node-merged-why", run_id=rid_g, node_kind="why_comment",
            node_label="Merged Comment", source_file="pkg/mod_a.py", recorded_at_utc=T_REC,
        )
    ]

    return {
        "schema": "portal_core.edge_provenance_tiers_manifest/1",
        "case_id": "Case-EdgeProvenanceTiers-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "graph-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #2 edge provenance tiers across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            _make_case(run_id="run-a-complete-extracted", surface="portal_hub", pol=pol),
            _make_case(run_id=rid_b, surface="model_gateway", pol=pol, edges=edges_b),
            _make_case(run_id=rid_c, surface="portal_hub", pol=pol, edges=edges_c),
            _make_case(run_id=rid_d, surface="model_gateway", pol=pol, edges=edges_d),
            _make_case(run_id=rid_e, surface="model_gateway", pol=pol, rationale_nodes=rats_e),
            _make_case(run_id=rid_f, surface="policy_compile", pol=pol, edges=edges_f),
            _make_case(run_id=rid_g, surface="policy_compile", pol=pol, nodes=nodes_g),
            _make_case(
                run_id="run-h-blocked-subset-presented-whole",
                surface="policy_compile",
                pol=pol,
                declared_total_edges=5,
                declared_scope="fleetwide",
            ),
        ],
    }
