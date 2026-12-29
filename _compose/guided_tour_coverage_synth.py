"""Synthetic generic-label fixture generator for Skills2 #7 guided tour coverage + diff-impact reader."""

from __future__ import annotations

from typing import Any

from _compose import guided_tour_coverage as gtc

AS_OF_UTC = "2026-12-29T11:00:00Z"
T_REC = "2026-12-29T10:30:00Z"

D_A = "sha256:" + "1a2b" * 16
D_B = "sha256:" + "3c4d" * 16
D_C = "sha256:" + "5e6f" * 16
D_D = "sha256:" + "7890" * 16
D_E = "sha256:" + "abcd" * 16
D_STALE = "sha256:" + "fedc" * 16


def _node(
    node_id: str,
    domain: str,
    digest: str,
    *,
    current_digest: str | None = None,
    in_scope: bool = True,
    summary: str = "Generic component node.",
) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "domain": domain,
        "in_scope": in_scope,
        "source_digest": digest,
        "current_source_digest": digest if current_digest is None else current_digest,
        "summary": summary,
    }


def _edge(
    edge_id: str,
    from_node: str,
    to_node: str,
    *,
    relation: str = "depends_on",
    extraction_method: str = "ast_import",
    parser_kind: str = "deterministic_parser",
    source_span: str = "mod.py:1-10",
    evidence_digest: str = D_E,
    candidate_count: int = 1,
    confidence_bps: int = 9800,
    declared_tier: str | None = None,
) -> dict[str, Any]:
    e: dict[str, Any] = {
        "edge_id": edge_id,
        "from_node": from_node,
        "to_node": to_node,
        "relation": relation,
        "extraction_method": extraction_method,
        "parser_kind": parser_kind,
        "source_span": source_span,
        "evidence_digest": evidence_digest,
        "candidate_count": candidate_count,
        "confidence_bps": confidence_bps,
    }
    if declared_tier is not None:
        e["declared_tier"] = declared_tier
    return e


def _step(
    step_id: str,
    run_id: str,
    artifact_digest: str,
    order_index: int,
    node_id: str,
    dep_edges: list[str],
    summary: str,
    *,
    reanalysis_performed: bool = False,
) -> dict[str, Any]:
    return gtc.build_tour_step(
        step_id=step_id,
        run_id=run_id,
        artifact_digest=artifact_digest,
        order_index=order_index,
        node_id=node_id,
        dependency_edge_ids=dep_edges,
        step_summary=summary,
        reanalysis_performed=reanalysis_performed,
        recorded_at_utc=T_REC,
    )


def make_guided_tour_coverage_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked verdicts."""
    pol = gtc.validate_policy(None)

    # Case A: complete with clean extracted dependency order + out-of-scope note honestly excluded.
    rid_a = "run-a-complete-extracted-tour"
    g_a = gtc.build_graph_artifact(
        artifact_id="art-a1",
        run_id=rid_a,
        recorded_at_utc=T_REC,
        nodes=[
            _node("node-core", "dom-core", D_A, summary="Core schema node."),
            _node("node-svc", "dom-svc", D_B, summary="Service layer node."),
            _node("node-api", "dom-api", D_C, summary="API handler node."),
            _node("node-note", "dom-doc", D_D, in_scope=False, summary="Out-of-scope archive note."),
        ],
        edges=[
            _edge("edge-svc-core", "node-svc", "node-core"),
            _edge("edge-api-svc", "node-api", "node-svc"),
        ],
    )
    ad_a = g_a["artifact_digest"]

    # Case B: complete clean single-domain tour with no diff changes.
    rid_b = "run-b-complete-no-diff-impact"
    g_b = gtc.build_graph_artifact(
        artifact_id="art-b1",
        run_id=rid_b,
        recorded_at_utc=T_REC,
        nodes=[
            _node("b-base", "dom-b", D_A, summary="Base module."),
            _node("b-leaf", "dom-b", D_B, summary="Leaf consumer module."),
        ],
        edges=[_edge("edge-b-leaf-base", "b-leaf", "b-base")],
    )
    ad_b = g_b["artifact_digest"]

    # Case C: partial — omitted node explicitly named, never implied covered.
    rid_c = "run-c-partial-omitted-node"
    g_c = gtc.build_graph_artifact(
        artifact_id="art-c1",
        run_id=rid_c,
        recorded_at_utc=T_REC,
        nodes=[
            _node("c-core", "dom-c", D_A),
            _node("c-svc", "dom-c", D_B),
            _node("c-api", "dom-c", D_C),
        ],
        edges=[
            _edge("edge-c-svc-core", "c-svc", "c-core"),
            _edge("edge-c-api-svc", "c-api", "c-svc"),
        ],
    )
    ad_c = g_c["artifact_digest"]

    # Case D: partial — ambiguous diff-impact listed separately from extracted impact.
    rid_d = "run-d-partial-ambiguous-impact"
    g_d = gtc.build_graph_artifact(
        artifact_id="art-d1",
        run_id=rid_d,
        recorded_at_utc=T_REC,
        nodes=[
            _node("d-core", "dom-d1", D_A),
            _node("d-svc", "dom-d1", D_B),
            _node("d-dyn", "dom-d2", D_C),
        ],
        edges=[
            _edge("edge-d-ext", "d-svc", "d-core"),
            _edge(
                "edge-d-amb",
                "d-dyn",
                "d-core",
                extraction_method="dynamic_dispatch",
                parser_kind="manual_hint",
                candidate_count=3,
                confidence_bps=4500,
            ),
        ],
    )
    ad_d = g_d["artifact_digest"]

    # Case E: unknown — stale node source digest mismatch yields unknown_stale step.
    rid_e = "run-e-unknown-stale-node"
    g_e = gtc.build_graph_artifact(
        artifact_id="art-e1",
        run_id=rid_e,
        recorded_at_utc=T_REC,
        nodes=[
            _node("e-core", "dom-e", D_A, current_digest=D_STALE),
            _node("e-svc", "dom-e", D_B),
        ],
        edges=[_edge("edge-e-svc-core", "e-svc", "e-core")],
    )
    ad_e = g_e["artifact_digest"]

    # Case F: unknown — diff traversal depth truncated at policy max_impact_depth=1.
    rid_f = "run-f-unknown-depth-truncated"
    pol_f = dict(pol, max_impact_depth=1)
    g_f = gtc.build_graph_artifact(
        artifact_id="art-f1",
        run_id=rid_f,
        recorded_at_utc=T_REC,
        nodes=[
            _node("f-core", "dom-f", D_A),
            _node("f-mid", "dom-f", D_B),
            _node("f-top", "dom-f", D_C),
        ],
        edges=[
            _edge("edge-f-mid-core", "f-mid", "f-core"),
            _edge("edge-f-top-mid", "f-top", "f-mid"),
        ],
    )
    ad_f = g_f["artifact_digest"]

    # Case G: blocked — tier upgrade + dependency order inversion.
    rid_g = "run-g-blocked-tier-and-order"
    g_g = gtc.build_graph_artifact(
        artifact_id="art-g1",
        run_id=rid_g,
        recorded_at_utc=T_REC,
        nodes=[
            _node("g-core", "dom-g", D_A),
            _node("g-svc", "dom-g", D_B),
        ],
        edges=[
            _edge("edge-g-ext", "g-svc", "g-core"),
            _edge(
                "edge-g-amb-up",
                "g-svc",
                "g-core",
                relation="calls",
                extraction_method="dynamic_dispatch",
                parser_kind="manual_hint",
                candidate_count=2,
                confidence_bps=5000,
                declared_tier="extracted",
            ),
        ],
    )
    ad_g = g_g["artifact_digest"]

    # Case H: blocked — artifact digest mismatch + reanalysis bypass + favourable label contradiction.
    rid_h = "run-h-blocked-digest-and-reanalysis"
    g_h = gtc.build_graph_artifact(
        artifact_id="art-h1",
        run_id=rid_h,
        recorded_at_utc=T_REC,
        nodes=[_node("h-core", "dom-h", D_A), _node("h-svc", "dom-h", D_B)],
        edges=[_edge("edge-h-svc-core", "h-svc", "h-core")],
    )
    ad_h = g_h["artifact_digest"]

    return {
        "schema": "portal_core.guided_tour_coverage_manifest/1",
        "case_id": "Case-GuidedTourCoverage-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #7 guided tour coverage + diff-impact reader across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": rid_a,
                "surface": "portal_hub",
                "graph_artifact": g_a,
                "tour_steps": [
                    _step("sa-1", rid_a, ad_a, 1, "node-core", [], "Core schema overview."),
                    _step("sa-2", rid_a, ad_a, 2, "node-svc", ["edge-svc-core"], "Service layer walkthrough."),
                    _step("sa-3", rid_a, ad_a, 3, "node-api", ["edge-api-svc"], "API layer walkthrough."),
                ],
                "diff_request": gtc.build_diff_request(
                    diff_id="da-1",
                    run_id=rid_a,
                    artifact_digest=ad_a,
                    changed_node_ids=["node-core"],
                    recorded_at_utc=T_REC,
                    declared_impact_count=2,
                    declared_ambiguous_count=0,
                    declared_covered_count=3,
                ),
                "declared_total_nodes": 3,
                "declared_scope": "all_nodes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_b,
                "surface": "portal_hub",
                "graph_artifact": g_b,
                "tour_steps": [
                    _step("sb-1", rid_b, ad_b, 1, "b-base", [], "Base module."),
                    _step("sb-2", rid_b, ad_b, 2, "b-leaf", ["edge-b-leaf-base"], "Leaf module."),
                ],
                "diff_request": gtc.build_diff_request(
                    diff_id="db-1",
                    run_id=rid_b,
                    artifact_digest=ad_b,
                    changed_node_ids=["b-leaf"],
                    recorded_at_utc=T_REC,
                    declared_impact_count=0,
                    declared_ambiguous_count=0,
                ),
                "declared_total_nodes": 2,
                "declared_scope": "all_nodes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_c,
                "surface": "model_gateway",
                "graph_artifact": g_c,
                "tour_steps": [
                    _step("sc-1", rid_c, ad_c, 1, "c-core", [], "Core node."),
                    _step("sc-2", rid_c, ad_c, 2, "c-svc", ["edge-c-svc-core"], "Service node."),
                ],
                "diff_request": gtc.build_diff_request(
                    diff_id="dc-1",
                    run_id=rid_c,
                    artifact_digest=ad_c,
                    changed_node_ids=["c-api"],
                    recorded_at_utc=T_REC,
                ),
                "declared_total_nodes": 3,
                "declared_scope": "all_nodes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_d,
                "surface": "model_gateway",
                "graph_artifact": g_d,
                "tour_steps": [
                    _step("sd-1", rid_d, ad_d, 1, "d-core", [], "Core node."),
                    _step("sd-2", rid_d, ad_d, 2, "d-svc", ["edge-d-ext"], "Service node."),
                    _step("sd-3", rid_d, ad_d, 3, "d-dyn", [], "Dynamic consumer node."),
                ],
                "diff_request": gtc.build_diff_request(
                    diff_id="dd-1",
                    run_id=rid_d,
                    artifact_digest=ad_d,
                    changed_node_ids=["d-core"],
                    recorded_at_utc=T_REC,
                ),
                "declared_total_nodes": 3,
                "declared_scope": "all_nodes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_e,
                "surface": "model_gateway",
                "graph_artifact": g_e,
                "tour_steps": [
                    _step("se-1", rid_e, ad_e, 1, "e-core", [], "Core node (stale digest)."),
                    _step("se-2", rid_e, ad_e, 2, "e-svc", ["edge-e-svc-core"], "Service node."),
                ],
                "diff_request": None,
                "declared_total_nodes": 2,
                "declared_scope": "all_nodes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_f,
                "surface": "policy_compile",
                "graph_artifact": g_f,
                "tour_steps": [
                    _step("sf-1", rid_f, ad_f, 1, "f-core", [], "Core node."),
                    _step("sf-2", rid_f, ad_f, 2, "f-mid", ["edge-f-mid-core"], "Middle node."),
                    _step("sf-3", rid_f, ad_f, 3, "f-top", ["edge-f-top-mid"], "Top node."),
                ],
                "diff_request": gtc.build_diff_request(
                    diff_id="df-1",
                    run_id=rid_f,
                    artifact_digest=ad_f,
                    changed_node_ids=["f-core"],
                    recorded_at_utc=T_REC,
                ),
                "declared_total_nodes": 3,
                "declared_scope": "all_nodes",
                "declared_label": None,
                "policy": pol_f,
            },
            {
                "run_id": rid_g,
                "surface": "policy_compile",
                "graph_artifact": g_g,
                "tour_steps": [
                    _step("sg-1", rid_g, ad_g, 2, "g-core", [], "Core node out of order."),
                    _step("sg-2", rid_g, ad_g, 1, "g-svc", ["edge-g-ext", "edge-g-amb-up"], "Service step before core."),
                ],
                "diff_request": gtc.build_diff_request(
                    diff_id="dg-1",
                    run_id=rid_g,
                    artifact_digest=ad_g,
                    changed_node_ids=["g-core"],
                    recorded_at_utc=T_REC,
                ),
                "declared_total_nodes": 2,
                "declared_scope": "all_nodes",
                "declared_label": "clean",
                "policy": pol,
            },
            {
                "run_id": rid_h,
                "surface": "policy_compile",
                "graph_artifact": g_h,
                "tour_steps": [
                    _step("sh-1", rid_h, D_STALE, 1, "h-core", [], "Stale artifact binding."),
                    _step("sh-2", rid_h, ad_h, 2, "h-svc", ["edge-h-svc-core"], "Service step."),
                ],
                "diff_request": gtc.build_diff_request(
                    diff_id="dh-1",
                    run_id=rid_h,
                    artifact_digest=ad_h,
                    changed_node_ids=["h-core"],
                    reanalysis_performed=True,
                    recorded_at_utc=T_REC,
                    declared_label="no_impact",
                ),
                "declared_total_nodes": 2,
                "declared_scope": "all_nodes",
                "declared_label": "full_coverage",
                "policy": pol,
            },
        ],
    }
