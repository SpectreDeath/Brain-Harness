"""Core unit tests and full negative-test matrix for Skills2 #7 guided tour coverage + diff-impact reader."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import guided_tour_coverage as gtc  # noqa: E402

AS_OF = "2026-12-29T11:00:00Z"
T_REC = "2026-12-29T10:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"

D_A = "sha256:" + "1a2b" * 16
D_B = "sha256:" + "3c4d" * 16
D_C = "sha256:" + "5e6f" * 16
D_D = "sha256:" + "7890" * 16
D_E = "sha256:" + "abcd" * 16
D_STALE = "sha256:" + "fedc" * 16
D_DEGEN = "sha256:" + "0" * 64


def _node(
    node_id: str,
    domain: str,
    digest: str | None = D_A,
    *,
    current_digest: str | None = None,
    in_scope: bool = True,
    summary: str = "Generic component summary.",
) -> dict:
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
    extraction_method: str | None = "ast_import",
    parser_kind: str | None = "deterministic_parser",
    source_span: str | None = "mod.py:1-5",
    evidence_digest: str | None = D_E,
    candidate_count: int | None = 1,
    confidence_bps: int | None = 9800,
    declared_tier: str | None = None,
) -> dict:
    e: dict = {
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


def _complete_bundle(
    run_id: str = "run-gtc1",
    *,
    surface: str = "portal_hub",
    recorded_at: str = T_REC,
    include_out_of_scope: bool = False,
) -> dict:
    nodes = [
        _node("node-core", "dom-core", D_A, summary="Core schema node."),
        _node("node-svc", "dom-svc", D_B, summary="Service node depending on core."),
        _node("node-api", "dom-api", D_C, summary="API node depending on service."),
    ]
    if include_out_of_scope:
        nodes.append(_node("node-doc", "dom-doc", D_D, in_scope=False, summary="Out-of-scope fixture note."))
    edges = [
        _edge("edge-svc-core", "node-svc", "node-core"),
        _edge("edge-api-svc", "node-api", "node-svc"),
    ]
    graph = gtc.build_graph_artifact(
        artifact_id="art-a1",
        run_id=run_id,
        recorded_at_utc=recorded_at,
        nodes=nodes,
        edges=edges,
    )
    ad = graph["artifact_digest"]
    steps = [
        gtc.build_tour_step(
            step_id="step-1",
            run_id=run_id,
            artifact_digest=ad,
            order_index=1,
            node_id="node-core",
            dependency_edge_ids=[],
            step_summary="Start at core schema.",
            recorded_at_utc=recorded_at,
        ),
        gtc.build_tour_step(
            step_id="step-2",
            run_id=run_id,
            artifact_digest=ad,
            order_index=2,
            node_id="node-svc",
            dependency_edge_ids=["edge-svc-core"],
            step_summary="Walk service layer after core.",
            recorded_at_utc=recorded_at,
        ),
        gtc.build_tour_step(
            step_id="step-3",
            run_id=run_id,
            artifact_digest=ad,
            order_index=3,
            node_id="node-api",
            dependency_edge_ids=["edge-api-svc"],
            step_summary="Walk API endpoint after service.",
            recorded_at_utc=recorded_at,
        ),
    ]
    diff_req = gtc.build_diff_request(
        diff_id="diff-1",
        run_id=run_id,
        artifact_digest=ad,
        changed_node_ids=["node-core"],
        recorded_at_utc=recorded_at,
        declared_impact_count=2,
        declared_ambiguous_count=0,
        declared_covered_count=3,
        declared_covered_node_ids=["node-core", "node-svc", "node-api"],
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "repo-a1",
        "graph_artifact": graph,
        "tour_steps": steps,
        "diff_request": diff_req,
        "declared_total_nodes": 3,
        "declared_scope": "all_nodes",
        "as_of_utc": AS_OF,
    }


def test_benign_complete_shuffle_out_of_scope_and_policy_floors() -> None:
    b = _complete_bundle(include_out_of_scope=True)
    rep = gtc.evaluate_guided_tour_audit(**b)
    assert rep["verdict"] == "complete_tour_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["reader_mode"] == "thin_reader_no_reanalysis"
    assert rep["reanalysis_performed"] is False
    assert rep["live_probe_executed"] is False
    assert rep["absence_claimable"] is False
    assert rep["seals_are_unkeyed_tamper_evidence"] is True
    assert rep["records_are_claims_not_attestation"] is True
    assert rep["excluded_out_of_scope_node_ids"] == ["node-doc"]
    d = rep["denominator"]
    assert d["graph_node_count"] == 4
    assert d["scope_node_count"] == 3
    assert d["excluded_out_of_scope_node_count"] == 1
    assert d["covered_node_count"] == 3
    assert d["omitted_node_count"] == 0
    assert d["unknown_node_count"] == 0
    assert d["coverage_bps"] == 10000
    assert d["extracted_impact_count"] == 2
    assert d["ambiguous_impact_count"] == 0
    assert [x["node_id"] for x in rep["impact_set"]] == ["node-api", "node-svc"]
    assert rep["ambiguous_impact_set"] == []
    assert rep["unknown_impact_set"] == []
    assert len(rep["domain_views"]) == 4

    ver = gtc.verify_guided_tour_audit(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled input order produces identical verdict and evaluation seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(42)
    rng.shuffle(b_shuf["tour_steps"])
    rep_shuf = gtc.evaluate_guided_tour_audit(**b_shuf)
    assert rep["evaluation_seal"] == rep_shuf["evaluation_seal"]
    assert rep["verdict"] == rep_shuf["verdict"]

    # Null policy equals DEFAULT_POLICY; boundary-at-floor policy accepted.
    assert gtc.validate_policy(None) == gtc.DEFAULT_POLICY
    pol_floor = {
        "schema": gtc.POLICY_SCHEMA,
        "max_nodes": 1,
        "max_edges": 0,
        "max_steps": 0,
        "max_changed_nodes": 0,
        "max_impact_depth": 1,
        "max_staleness_seconds": 60,
        "min_tour_coverage_bps": 5000,
    }
    assert gtc.validate_policy(pol_floor)["min_tour_coverage_bps"] == 5000


def test_missing_empty_null_unsealed_and_stale_inputs() -> None:
    # No input => unknown_incomplete, never complete.
    rep0 = gtc.evaluate_guided_tour_audit()
    assert rep0["verdict"] == "unknown_incomplete"
    assert rep0["claim_blocked"] is True
    assert rep0["promotion_eligible"] is False
    assert rep0["absence_claimable"] is False

    # Empty graph with declared_total_nodes=0 => unknown_incomplete.
    empty_g = gtc.build_graph_artifact(
        artifact_id="art-empty",
        run_id="run-e",
        recorded_at_utc=T_REC,
        nodes=[],
        edges=[],
    )
    rep_e = gtc.evaluate_guided_tour_audit(
        run_id="run-e",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=empty_g,
        tour_steps=[],
        diff_request=None,
        declared_total_nodes=0,
        as_of_utc=AS_OF,
    )
    assert rep_e["verdict"] == "unknown_incomplete"
    assert "empty_scope_nodes" in rep_e["reasons"]

    # Stale node (source digest mismatch) => unknown_stale step, excluded from covered_node_ids.
    nodes = [
        _node("node-core", "dom-core", D_A, current_digest=D_STALE),
        _node("node-svc", "dom-svc", D_B),
    ]
    edges = [_edge("edge-svc-core", "node-svc", "node-core")]
    g_stale = gtc.build_graph_artifact(
        artifact_id="art-st",
        run_id="run-st",
        recorded_at_utc=T_REC,
        nodes=nodes,
        edges=edges,
    )
    ad = g_stale["artifact_digest"]
    steps = [
        gtc.build_tour_step(
            step_id="s1",
            run_id="run-st",
            artifact_digest=ad,
            order_index=1,
            node_id="node-core",
            dependency_edge_ids=[],
            step_summary="Core node.",
            recorded_at_utc=T_REC,
        ),
        gtc.build_tour_step(
            step_id="s2",
            run_id="run-st",
            artifact_digest=ad,
            order_index=2,
            node_id="node-svc",
            dependency_edge_ids=["edge-svc-core"],
            step_summary="Service node.",
            recorded_at_utc=T_REC,
        ),
    ]
    rep_st = gtc.evaluate_guided_tour_audit(
        run_id="run-st",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_stale,
        tour_steps=steps,
        diff_request=None,
        declared_total_nodes=2,
        as_of_utc=AS_OF,
    )
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["unknown_node_ids"] == ["node-core"]
    assert rep_st["covered_node_ids"] == ["node-svc"]
    assert rep_st["denominator"]["stale_node_count"] == 1
    assert rep_st["denominator"]["unknown_step_count"] == 1
    s1_audit = next(sa for sa in rep_st["step_audits"] if sa["step_id"] == "s1")
    assert s1_audit["step_status"] == "unknown_stale"

    # Unsealed graph artifact => unknown_incomplete.
    b_uns = _complete_bundle()
    b_uns["graph_artifact"]["graph_seal"] = None
    rep_uns = gtc.evaluate_guided_tour_audit(**b_uns)
    assert rep_uns["verdict"] == "unknown_incomplete"
    assert rep_uns["denominator"]["unsealed_record_count"] == 1

    # Stale recorded_at_utc labelled clean => blocked (label contradicts shape).
    b_old = _complete_bundle(recorded_at=T_OLD)
    b_old["declared_label"] = "clean"
    rep_old = gtc.evaluate_guided_tour_audit(**b_old)
    assert rep_old["verdict"] == "blocked_tour_violation"
    assert rep_old["is_stale"] is True
    assert rep_old["label_contradicts_shape"] is True

    # Future timestamp => blocked.
    b_fut = _complete_bundle(recorded_at=T_FUT)
    rep_fut = gtc.evaluate_guided_tour_audit(**b_fut)
    assert rep_fut["verdict"] == "blocked_tour_violation"
    assert "future_timestamp_refused" in rep_fut["refusals"]


def test_type_coercion_policy_flips_and_unknown_keys() -> None:
    for flag in gtc.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(gtc.GuidedTourCoverageFailure, match="policy_floor_violation"):
            gtc.validate_policy({flag: True})
        with pytest.raises(gtc.GuidedTourCoverageFailure, match="null_policy_field"):
            gtc.validate_policy({flag: None})
        for bad in ("false", "true", 1, 0, []):
            with pytest.raises(gtc.GuidedTourCoverageFailure, match="type_error"):
                gtc.validate_policy({flag: bad})

    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 10**400, "10"):
        with pytest.raises(gtc.GuidedTourCoverageFailure):
            gtc.validate_policy({"max_nodes": bad})
        with pytest.raises(gtc.GuidedTourCoverageFailure):
            gtc.validate_policy({"min_tour_coverage_bps": bad})

    # Unknown keys block at policy, graph, node, edge, step, and diff levels.
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="unknown_key"):
        gtc.validate_policy({"skip_stale_check": True})

    b_uk = _complete_bundle()
    b_uk["graph_artifact"]["trust_me"] = True
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="unknown_key"):
        gtc.evaluate_guided_tour_audit(**b_uk)

    b_uk2 = _complete_bundle()
    b_uk2["tour_steps"][0]["skip_deps"] = True
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="unknown_key"):
        gtc.evaluate_guided_tour_audit(**b_uk2)

    b_uk3 = _complete_bundle()
    b_uk3["diff_request"]["trust_impact"] = True
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="unknown_key"):
        gtc.evaluate_guided_tour_audit(**b_uk3)

    # Wrong-type ID, timestamp, string-bool, huge int, NaN JSON, duplicate JSON keys.
    with pytest.raises(gtc.GuidedTourCoverageFailure):
        gtc.build_tour_step(
            step_id="bad id!",
            run_id="r",
            artifact_digest=D_A,
            order_index=1,
            node_id="n",
            step_summary="x",
            recorded_at_utc=T_REC,
        )
    with pytest.raises(gtc.GuidedTourCoverageFailure):
        gtc.build_tour_step(
            step_id="s1",
            run_id="r",
            artifact_digest=D_A,
            order_index=1,
            node_id="n",
            step_summary="x",
            reanalysis_performed="false",  # type: ignore[arg-type]
            recorded_at_utc=T_REC,
        )
    with pytest.raises(gtc.GuidedTourCoverageFailure):
        gtc.build_tour_step(
            step_id="s1",
            run_id="r",
            artifact_digest=D_A,
            order_index=10**400,
            node_id="n",
            step_summary="x",
            recorded_at_utc=T_REC,
        )
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="non_finite_constant"):
        gtc.strict_loads('{"x": NaN}')
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="duplicate_json_key"):
        gtc.strict_loads('{"a": 1, "a": 2}')

    # De-scoped live surfaces rejected.
    for surf in gtc.DE_SCOPED_SURFACES:
        with pytest.raises(gtc.GuidedTourCoverageFailure, match="unsupported_surface"):
            gtc.evaluate_guided_tour_audit(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_omission_order_tiers_ambiguity_reanalysis_and_leaks() -> None:
    # 1. Omitted node named explicitly, never implied covered; favourable label blocked.
    b_om = _complete_bundle()
    b_om["tour_steps"] = b_om["tour_steps"][:2]  # omits node-api
    b_om["diff_request"] = gtc.build_diff_request(
        diff_id="diff-om",
        run_id="run-gtc1",
        artifact_digest=b_om["graph_artifact"]["artifact_digest"],
        changed_node_ids=["node-core"],
        recorded_at_utc=T_REC,
    )
    rep_om = gtc.evaluate_guided_tour_audit(**b_om)
    assert rep_om["verdict"] == "partial_tour_gaps"
    assert rep_om["omitted_node_ids"] == ["node-api"]
    assert rep_om["denominator"]["coverage_bps"] == 6667
    assert rep_om["promotion_eligible"] is False

    b_om_lbl = copy.deepcopy(b_om)
    b_om_lbl["declared_label"] = "full_coverage"
    rep_om_lbl = gtc.evaluate_guided_tour_audit(**b_om_lbl)
    assert rep_om_lbl["verdict"] == "blocked_tour_violation"
    assert "label_contradicts_shape_refused" in rep_om_lbl["refusals"]

    # 2. Ambiguous edge impact listed separately & tier upgrade label refused.
    nodes = [
        _node("n-a", "dom-1", D_A),
        _node("n-b", "dom-1", D_B),
        _node("n-c", "dom-2", D_C),
    ]
    edges = [
        _edge("e-ext", "n-b", "n-a"),
        _edge(
            "e-amb",
            "n-c",
            "n-a",
            extraction_method="dynamic_dispatch",
            parser_kind="manual_hint",
            candidate_count=3,
            confidence_bps=4500,
            declared_tier=None,
        ),
    ]
    g_amb = gtc.build_graph_artifact(
        artifact_id="art-amb",
        run_id="run-amb",
        recorded_at_utc=T_REC,
        nodes=nodes,
        edges=edges,
    )
    ad = g_amb["artifact_digest"]
    steps_amb = [
        gtc.build_tour_step(step_id="s1", run_id="run-amb", artifact_digest=ad, order_index=1, node_id="n-a", step_summary="A", recorded_at_utc=T_REC),
        gtc.build_tour_step(step_id="s2", run_id="run-amb", artifact_digest=ad, order_index=2, node_id="n-b", dependency_edge_ids=["e-ext"], step_summary="B", recorded_at_utc=T_REC),
        gtc.build_tour_step(step_id="s3", run_id="run-amb", artifact_digest=ad, order_index=3, node_id="n-c", step_summary="C", recorded_at_utc=T_REC),
    ]
    diff_amb = gtc.build_diff_request(diff_id="d1", run_id="run-amb", artifact_digest=ad, changed_node_ids=["n-a"], recorded_at_utc=T_REC)
    rep_amb = gtc.evaluate_guided_tour_audit(
        run_id="run-amb",
        surface="model_gateway",
        node_id="repo-a1",
        graph_artifact=g_amb,
        tour_steps=steps_amb,
        diff_request=diff_amb,
        declared_total_nodes=3,
        as_of_utc=AS_OF,
    )
    assert rep_amb["verdict"] == "partial_tour_gaps"
    assert [x["node_id"] for x in rep_amb["impact_set"]] == ["n-b"]
    assert [x["node_id"] for x in rep_amb["ambiguous_impact_set"]] == ["n-c"]
    assert rep_amb["denominator"]["ambiguous_impact_count"] == 1

    # Upgrade ambiguous edge via declared_tier="extracted" => blocked.
    edges_up = copy.deepcopy(edges)
    edges_up[1]["declared_tier"] = "extracted"
    g_up = gtc.build_graph_artifact(artifact_id="art-up", run_id="run-amb", recorded_at_utc=T_REC, nodes=nodes, edges=edges_up)
    rep_up = gtc.evaluate_guided_tour_audit(
        run_id="run-amb",
        surface="policy_compile",
        node_id="repo-a1",
        graph_artifact=g_up,
        tour_steps=steps_amb,
        diff_request=diff_amb,
        declared_total_nodes=3,
        as_of_utc=AS_OF,
    )
    assert rep_up["verdict"] == "blocked_tour_violation"
    assert "tier_upgrade_refused" in rep_up["refusals"]

    # Degenerate digest on supposedly extracted edge => unknown tier.
    assert gtc.derive_edge_tier(_edge("e-d", "n-b", "n-a", evidence_digest=D_DEGEN)) == "unknown"

    # 3. Dependency order inversion => blocked.
    b_ord = _complete_bundle()
    ad2 = b_ord["graph_artifact"]["artifact_digest"]
    b_ord["tour_steps"][1] = gtc.build_tour_step(
        step_id="step-2",
        run_id="run-gtc1",
        artifact_digest=ad2,
        order_index=1,  # same/before node-core!
        node_id="node-svc",
        dependency_edge_ids=["edge-svc-core"],
        step_summary="Out of order service step.",
        recorded_at_utc=T_REC,
    )
    rep_ord = gtc.evaluate_guided_tour_audit(**b_ord)
    assert rep_ord["verdict"] == "blocked_tour_violation"
    assert "dependency_order_violation_refused" in rep_ord["refusals"]

    # 4. Artifact digest mismatch on step/diff => blocked.
    b_ad = _complete_bundle()
    b_ad["tour_steps"][0] = gtc.build_tour_step(
        step_id="step-1",
        run_id="run-gtc1",
        artifact_digest=D_STALE,
        order_index=1,
        node_id="node-core",
        step_summary="Wrong artifact digest.",
        recorded_at_utc=T_REC,
    )
    assert "artifact_digest_mismatch_refused" in gtc.evaluate_guided_tour_audit(**b_ad)["refusals"]

    # 5. Thin reader attempting reanalysis_performed=True => blocked.
    b_re = _complete_bundle()
    b_re["diff_request"] = gtc.build_diff_request(
        diff_id="diff-re",
        run_id="run-gtc1",
        artifact_digest=ad2,
        changed_node_ids=["node-core"],
        reanalysis_performed=True,
        recorded_at_utc=T_REC,
    )
    assert "reanalysis_bypass_refused" in gtc.evaluate_guided_tour_audit(**b_re)["refusals"]

    # 6. Denominator abuse: semantic dup step, subset presented whole, zero_impact label over real impact.
    b_dup = _complete_bundle()
    b_dup["tour_steps"].append(
        gtc.build_tour_step(
            step_id="step-dup",
            run_id="run-gtc1",
            artifact_digest=ad2,
            order_index=9,
            node_id="node-core",
            step_summary="Duplicate coverage under new ID.",
            recorded_at_utc=T_REC,
        )
    )
    assert "semantic_duplicate_step_refused" in gtc.evaluate_guided_tour_audit(**b_dup)["refusals"]

    b_sub = _complete_bundle()
    b_sub["declared_total_nodes"] = 10
    assert "subset_presented_whole_refused" in gtc.evaluate_guided_tour_audit(**b_sub)["refusals"]

    b_zero = _complete_bundle()
    b_zero["declared_label"] = "no_impact"
    assert "label_contradicts_shape_refused" in gtc.evaluate_guided_tour_audit(**b_zero)["refusals"]

    # 7. Depth truncation => unknown_incomplete (never complete blast radius).
    b_depth = _complete_bundle()
    b_depth["diff_request"] = gtc.build_diff_request(
        diff_id="diff-depth",
        run_id="run-gtc1",
        artifact_digest=ad2,
        changed_node_ids=["node-core"],
        recorded_at_utc=T_REC,
    )
    b_depth["policy"] = {"max_impact_depth": 1}
    rep_depth = gtc.evaluate_guided_tour_audit(**b_depth)
    assert rep_depth["verdict"] == "unknown_incomplete"
    assert rep_depth["depth_truncated"] is True

    # 8. Omitted node falsely claimed covered in diff_request => blocked.
    b_fcov = _complete_bundle()
    b_fcov["tour_steps"] = b_fcov["tour_steps"][:2]  # omits node-api
    b_fcov["diff_request"] = gtc.build_diff_request(
        diff_id="diff-fcov",
        run_id="run-gtc1",
        artifact_digest=ad2,
        changed_node_ids=["node-core"],
        declared_covered_node_ids=["node-core", "node-svc", "node-api"],
        recorded_at_utc=T_REC,
    )
    assert "omitted_node_claimed_covered_refused" in gtc.evaluate_guided_tour_audit(**b_fcov)["refusals"]

    # 9. Dependency cycle cannot satisfy strict tour order => blocked.
    cyc_nodes = [_node("c-a", "dom-c", D_A), _node("c-b", "dom-c", D_B)]
    cyc_edges = [_edge("e-ab", "c-a", "c-b"), _edge("e-ba", "c-b", "c-a")]
    g_cyc = gtc.build_graph_artifact(artifact_id="art-cyc", run_id="run-cyc", recorded_at_utc=T_REC, nodes=cyc_nodes, edges=cyc_edges)
    ad_c = g_cyc["artifact_digest"]
    cyc_steps = [
        gtc.build_tour_step(step_id="cs1", run_id="run-cyc", artifact_digest=ad_c, order_index=1, node_id="c-a", dependency_edge_ids=["e-ab"], step_summary="A", recorded_at_utc=T_REC),
        gtc.build_tour_step(step_id="cs2", run_id="run-cyc", artifact_digest=ad_c, order_index=2, node_id="c-b", dependency_edge_ids=["e-ba"], step_summary="B", recorded_at_utc=T_REC),
    ]
    rep_cyc = gtc.evaluate_guided_tour_audit(
        run_id="run-cyc",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_cyc,
        tour_steps=cyc_steps,
        diff_request=None,
        declared_total_nodes=2,
        as_of_utc=AS_OF,
    )
    assert rep_cyc["verdict"] == "blocked_tour_violation"
    assert "dependency_order_violation_refused" in rep_cyc["refusals"]

    # 10. Identifier leak inside node summary / label => refused and redacted.
    b_id = _complete_bundle()
    b_id["declared_label"] = "Owner alice@corp-example.xyz"
    rep_id = gtc.evaluate_guided_tour_audit(**b_id)
    assert "identifier_shaped_token_refused" in rep_id["refusals"]
    assert "alice@corp-example.xyz" not in json.dumps(rep_id)
    assert "alice@corp-example.xyz" not in json.dumps(gtc.export_guided_tour_kg_triples(rep_id))


def test_forgery_reseal_replay_and_export_verification() -> None:
    b_ok = _complete_bundle()
    rep_ok = gtc.evaluate_guided_tour_audit(**b_ok)

    # Missing seal raises GuidedTourCoverageFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(gtc.GuidedTourCoverageFailure):
        gtc.export_guided_tour_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep_ok)
    tampered["denominator"]["covered_node_count"] = 99
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="forged_evaluation_seal"):
        gtc.export_guided_tour_kg_triples(tampered)

    # Re-sealed verdict flip from partial (omitted node) to complete rejected.
    b_om = _complete_bundle()
    b_om["tour_steps"] = b_om["tour_steps"][:2]
    b_om["diff_request"] = gtc.build_diff_request(
        diff_id="d-om",
        run_id=b_om["run_id"],
        artifact_digest=b_om["graph_artifact"]["artifact_digest"],
        changed_node_ids=["node-api"],
        recorded_at_utc=T_REC,
    )
    rep_om = gtc.evaluate_guided_tour_audit(**b_om)
    assert rep_om["verdict"] == "partial_tour_gaps"
    flip = copy.deepcopy(rep_om)
    flip["verdict"] = "complete_tour_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = gtc.compute_evaluation_seal(flip)
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="rederivation_mismatch"):
        gtc.export_guided_tour_kg_triples(flip)

    # Re-sealed stale step flipped to covered rejected.
    st_nodes = [_node("sn-1", "dom-s", D_A, current_digest=D_STALE)]
    g_st = gtc.build_graph_artifact(artifact_id="art-st2", run_id="run-st2", recorded_at_utc=T_REC, nodes=st_nodes, edges=[])
    st_steps = [
        gtc.build_tour_step(
            step_id="ss1",
            run_id="run-st2",
            artifact_digest=g_st["artifact_digest"],
            order_index=1,
            node_id="sn-1",
            step_summary="Stale node.",
            recorded_at_utc=T_REC,
        )
    ]
    rep_st2 = gtc.evaluate_guided_tour_audit(
        run_id="run-st2",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_st,
        tour_steps=st_steps,
        diff_request=None,
        declared_total_nodes=1,
        as_of_utc=AS_OF,
    )
    st_flip = copy.deepcopy(rep_st2)
    st_flip["step_audits"][0]["step_status"] = "covered"
    st_flip["evaluation_seal"] = gtc.compute_evaluation_seal(st_flip)
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="rederivation_mismatch"):
        gtc.export_guided_tour_kg_triples(st_flip)

    # Re-sealed ambiguous entry injected into impact_set rejected.
    amb_flip = copy.deepcopy(rep_ok)
    amb_flip["impact_set"].append(
        {
            "node_id": "node-amb",
            "domain": "dom-amb",
            "tier": "ambiguous",
            "hop_depth": 1,
            "via_edge_ids": ["e-amb"],
            "in_scope": True,
            "is_stale": False,
            "absence_claimable": False,
        }
    )
    amb_flip["evaluation_seal"] = gtc.compute_evaluation_seal(amb_flip)
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="rederivation_mismatch"):
        gtc.export_guided_tour_kg_triples(amb_flip)

    # Cross-surface / cross-run / cross-artifact replay rejected.
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="replay_mismatch"):
        gtc.verify_guided_tour_audit(rep_ok, surface="model_gateway")
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="replay_mismatch"):
        gtc.verify_guided_tour_audit(rep_ok, run_id="other-run")
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="replay_mismatch"):
        gtc.verify_guided_tour_audit(rep_ok, artifact_digest=D_STALE)

    # No-source verify & export explicitly labeled; source re-derivation confirmed.
    assert gtc.verify_guided_tour_audit(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert gtc.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = gtc.export_guided_tour_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = gtc.export_guided_tour_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_item0_edge_inventory_no_source_crosscheck_and_minors() -> None:
    # 1. Ambiguous dependency edge uncited & order-inverted => capped at partial_tour_gaps, never silent complete.
    nodes_amb = [_node("n-a", "dom-a", D_A), _node("n-b", "dom-a", D_B)]
    edges_amb = [
        _edge(
            "e-amb",
            "n-a",
            "n-b",
            extraction_method="dynamic_dispatch",
            parser_kind="manual_hint",
            candidate_count=2,
            confidence_bps=5000,
        )
    ]
    g_amb = gtc.build_graph_artifact(artifact_id="art-amb", run_id="run-amb", recorded_at_utc=T_REC, nodes=nodes_amb, edges=edges_amb)
    ad_amb = g_amb["artifact_digest"]
    rep_amb = gtc.evaluate_guided_tour_audit(
        run_id="run-amb",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_amb,
        tour_steps=[
            gtc.build_tour_step(step_id="s1", run_id="run-amb", artifact_digest=ad_amb, order_index=1, node_id="n-a", dependency_edge_ids=[], step_summary="Step A before B.", recorded_at_utc=T_REC),
            gtc.build_tour_step(step_id="s2", run_id="run-amb", artifact_digest=ad_amb, order_index=2, node_id="n-b", dependency_edge_ids=[], step_summary="Step B.", recorded_at_utc=T_REC),
        ],
        diff_request=gtc.build_diff_request(diff_id="d-amb", run_id="run-amb", artifact_digest=ad_amb, changed_node_ids=["n-a"], recorded_at_utc=T_REC),
        declared_total_nodes=2,
        as_of_utc=AS_OF,
    )
    assert rep_amb["verdict"] == "partial_tour_gaps"
    assert rep_amb["promotion_eligible"] is False
    assert rep_amb["denominator"]["ambiguous_edge_count"] == 1
    assert any("ambiguous_graph_edges" in c for c in rep_amb["caveats"])
    assert any("uncited_or_inverted_non_extracted_dep" in c for c in rep_amb["caveats"])

    # 2. Unknown dependency edge uncited & order-inverted => capped at unknown_incomplete.
    edges_unk = [
        _edge("e-unk", "n-a", "n-b", extraction_method=None, parser_kind=None, source_span=None, evidence_digest=None, candidate_count=None, confidence_bps=None)
    ]
    g_unk = gtc.build_graph_artifact(artifact_id="art-unk", run_id="run-unk", recorded_at_utc=T_REC, nodes=nodes_amb, edges=edges_unk)
    ad_unk = g_unk["artifact_digest"]
    rep_unk = gtc.evaluate_guided_tour_audit(
        run_id="run-unk",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_unk,
        tour_steps=[
            gtc.build_tour_step(step_id="s1", run_id="run-unk", artifact_digest=ad_unk, order_index=1, node_id="n-a", dependency_edge_ids=[], step_summary="Step A.", recorded_at_utc=T_REC),
            gtc.build_tour_step(step_id="s2", run_id="run-unk", artifact_digest=ad_unk, order_index=2, node_id="n-b", dependency_edge_ids=[], step_summary="Step B.", recorded_at_utc=T_REC),
        ],
        diff_request=gtc.build_diff_request(diff_id="d-unk", run_id="run-unk", artifact_digest=ad_unk, changed_node_ids=["n-a"], recorded_at_utc=T_REC),
        declared_total_nodes=2,
        as_of_utc=AS_OF,
    )
    assert rep_unk["verdict"] == "unknown_incomplete"
    assert rep_unk["promotion_eligible"] is False
    assert rep_unk["denominator"]["unknown_edge_count"] == 1
    assert any("unknown_graph_edges" in c for c in rep_unk["caveats"])

    # 3. Ambiguous self-loop => refused as blocked_tour_violation.
    g_sl = gtc.build_graph_artifact(
        artifact_id="art-sl",
        run_id="run-sl",
        recorded_at_utc=T_REC,
        nodes=[_node("n-self", "dom-a", D_A)],
        edges=[_edge("e-sl", "n-self", "n-self", extraction_method="dynamic_dispatch", parser_kind="manual_hint", candidate_count=2, confidence_bps=4000)],
    )
    rep_sl = gtc.evaluate_guided_tour_audit(
        run_id="run-sl",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_sl,
        tour_steps=[gtc.build_tour_step(step_id="s1", run_id="run-sl", artifact_digest=g_sl["artifact_digest"], order_index=1, node_id="n-self", dependency_edge_ids=[], step_summary="Self node.", recorded_at_utc=T_REC)],
        diff_request=gtc.build_diff_request(diff_id="d-sl", run_id="run-sl", artifact_digest=g_sl["artifact_digest"], changed_node_ids=[], recorded_at_utc=T_REC),
        declared_total_nodes=1,
        as_of_utc=AS_OF,
    )
    assert rep_sl["verdict"] == "blocked_tour_violation"
    assert "self_loop_edge_refused" in rep_sl["refusals"]

    # 4. Unknown edge elsewhere in graph (untouched by diff_request) => still caps at unknown_incomplete.
    nodes_ew = [_node("e1", "dom-a", D_A), _node("e2", "dom-a", D_B), _node("e3", "dom-b", D_C), _node("e4", "dom-b", D_D)]
    edges_ew = [
        _edge("ex-1", "e2", "e1"),
        _edge("ex-unk", "e4", "e3", extraction_method="ast_import", parser_kind="deterministic_parser", source_span="TODO", evidence_digest=D_E, candidate_count=1, confidence_bps=9800),
    ]
    g_ew = gtc.build_graph_artifact(artifact_id="art-ew", run_id="run-ew", recorded_at_utc=T_REC, nodes=nodes_ew, edges=edges_ew)
    ad_ew = g_ew["artifact_digest"]
    rep_ew = gtc.evaluate_guided_tour_audit(
        run_id="run-ew",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_ew,
        tour_steps=[
            gtc.build_tour_step(step_id="s1", run_id="run-ew", artifact_digest=ad_ew, order_index=1, node_id="e1", dependency_edge_ids=[], step_summary="E1.", recorded_at_utc=T_REC),
            gtc.build_tour_step(step_id="s2", run_id="run-ew", artifact_digest=ad_ew, order_index=2, node_id="e2", dependency_edge_ids=["ex-1"], step_summary="E2.", recorded_at_utc=T_REC),
            gtc.build_tour_step(step_id="s3", run_id="run-ew", artifact_digest=ad_ew, order_index=3, node_id="e3", dependency_edge_ids=[], step_summary="E3.", recorded_at_utc=T_REC),
            gtc.build_tour_step(step_id="s4", run_id="run-ew", artifact_digest=ad_ew, order_index=4, node_id="e4", dependency_edge_ids=["ex-unk"], step_summary="E4.", recorded_at_utc=T_REC),
        ],
        diff_request=gtc.build_diff_request(diff_id="d-ew", run_id="run-ew", artifact_digest=ad_ew, changed_node_ids=["e2"], recorded_at_utc=T_REC),
        declared_total_nodes=4,
        as_of_utc=AS_OF,
    )
    assert rep_ew["verdict"] == "unknown_incomplete"
    assert rep_ew["denominator"]["unknown_edge_count"] == 1
    assert rep_ew["promotion_eligible"] is False

    # 5. Garbage/TODO source_span never yields extracted tier.
    for bad_span in ("TODO", "TBD", "FIXME line 1", "n/a", "placeholder", "???", "aa", "x"):
        assert gtc.derive_edge_tier(_edge("e-sp", "a", "b", source_span=bad_span)) == "unknown", bad_span

    # 6. Benign extracted/inferred-only tour control still completes cleanly.
    b_ben = _complete_bundle(run_id="run-benign-ext")
    rep_ben = gtc.evaluate_guided_tour_audit(**b_ben)
    assert rep_ben["verdict"] == "complete_tour_verified"
    assert rep_ben["promotion_eligible"] is True

    # 7. No-source ghost covered ids + empty step_audits (counts adjusted consistently) rejected on ALL surfaces.
    ghost = copy.deepcopy(rep_ben)
    ghost["step_audits"] = []
    ghost["covered_node_ids"] = ["ghost-1", "ghost-2", "ghost-3"]
    ghost["denominator"]["tour_step_count"] = 0
    ghost["denominator"]["unique_step_count"] = 0
    ghost["denominator"]["duplicate_step_count"] = 0
    ghost["evaluation_seal"] = gtc.compute_evaluation_seal(ghost)
    for fn in (
        gtc.verify_guided_tour_audit,
        gtc.export_guided_tour_kg_triples,
        gtc.project_to_portal_hub,
        gtc.project_to_model_gateway,
        gtc.project_to_policy_compile,
    ):
        with pytest.raises(gtc.GuidedTourCoverageFailure, match="rederivation_mismatch"):
            fn(ghost)

    # Mismatched domain_views covered count (re-sealed) rejected.
    dm_bad = copy.deepcopy(rep_ben)
    dm_bad["domain_views"][0]["covered_node_count"] = 0
    dm_bad["domain_views"][0]["omitted_node_count"] = dm_bad["domain_views"][0]["in_scope_node_count"]
    dm_bad["domain_views"][0]["coverage_bps"] = 0
    dm_bad["domain_views"][0]["domain_complete"] = False
    dm_bad["evaluation_seal"] = gtc.compute_evaluation_seal(dm_bad)
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="rederivation_mismatch"):
        gtc.project_to_model_gateway(dm_bad)

    # Benign consistent no-source control still projects labelled seal-only.
    mg_ok = gtc.project_to_model_gateway(rep_ben)
    assert mg_ok["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert mg_ok["source_binding_verified"] is False
    assert mg_ok["safe_to_claim_complete_tour"] is True

    # 8. Missing diff_request caps at unknown_incomplete (never complete/promotion).
    b_nodiff = _complete_bundle(run_id="run-nodiff")
    b_nodiff["diff_request"] = None
    rep_nodiff = gtc.evaluate_guided_tour_audit(**b_nodiff)
    assert rep_nodiff["verdict"] == "unknown_incomplete"
    assert rep_nodiff["promotion_eligible"] is False
    assert "missing_diff_request" in rep_nodiff["reasons"]

    # 9. Duplicate semantic edges under second edge_id deduped and refused (unique denominator).
    g_dsem = gtc.build_graph_artifact(
        artifact_id="art-dsem",
        run_id="run-dsem",
        recorded_at_utc=T_REC,
        nodes=[_node("d1", "dom-a", D_A), _node("d2", "dom-a", D_B)],
        edges=[_edge("e-orig", "d2", "d1"), _edge("e-clone", "d2", "d1")],
    )
    ad_ds = g_dsem["artifact_digest"]
    rep_dsem = gtc.evaluate_guided_tour_audit(
        run_id="run-dsem",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_dsem,
        tour_steps=[
            gtc.build_tour_step(step_id="s1", run_id="run-dsem", artifact_digest=ad_ds, order_index=1, node_id="d1", dependency_edge_ids=[], step_summary="D1.", recorded_at_utc=T_REC),
            gtc.build_tour_step(step_id="s2", run_id="run-dsem", artifact_digest=ad_ds, order_index=2, node_id="d2", dependency_edge_ids=["e-clone"], step_summary="D2.", recorded_at_utc=T_REC),
        ],
        diff_request=gtc.build_diff_request(diff_id="d-ds", run_id="run-dsem", artifact_digest=ad_ds, changed_node_ids=["d1"], recorded_at_utc=T_REC),
        declared_total_nodes=2,
        as_of_utc=AS_OF,
    )
    assert rep_dsem["verdict"] == "blocked_tour_violation"
    assert "duplicate_semantic_edge_refused" in rep_dsem["refusals"]
    assert rep_dsem["denominator"]["graph_edge_count"] == 1
    assert rep_dsem["denominator"]["duplicate_semantic_edge_count"] == 1

    # 10. Same (duplicate) order_index blocked; gapped order_index partial.
    b_dup_oi = _complete_bundle(run_id="run-dupoi")
    ad_do = b_dup_oi["graph_artifact"]["artifact_digest"]
    b_dup_oi["tour_steps"] = [
        gtc.build_tour_step(step_id="sa-1", run_id="run-dupoi", artifact_digest=ad_do, order_index=1, node_id="node-core", dependency_edge_ids=[], step_summary="Core.", recorded_at_utc=T_REC),
        gtc.build_tour_step(step_id="sa-2", run_id="run-dupoi", artifact_digest=ad_do, order_index=1, node_id="node-svc", dependency_edge_ids=["edge-svc-core"], step_summary="Svc.", recorded_at_utc=T_REC),
        gtc.build_tour_step(step_id="sa-3", run_id="run-dupoi", artifact_digest=ad_do, order_index=3, node_id="node-api", dependency_edge_ids=["edge-api-svc"], step_summary="Api.", recorded_at_utc=T_REC),
    ]
    rep_do = gtc.evaluate_guided_tour_audit(**b_dup_oi)
    assert rep_do["verdict"] == "blocked_tour_violation"
    assert "duplicate_order_index_refused" in rep_do["refusals"]

    b_gap_oi = _complete_bundle(run_id="run-gapoi")
    ad_go = b_gap_oi["graph_artifact"]["artifact_digest"]
    b_gap_oi["tour_steps"] = [
        gtc.build_tour_step(step_id="sa-1", run_id="run-gapoi", artifact_digest=ad_go, order_index=1, node_id="node-core", dependency_edge_ids=[], step_summary="Core.", recorded_at_utc=T_REC),
        gtc.build_tour_step(step_id="sa-2", run_id="run-gapoi", artifact_digest=ad_go, order_index=3, node_id="node-svc", dependency_edge_ids=["edge-svc-core"], step_summary="Svc.", recorded_at_utc=T_REC),
        gtc.build_tour_step(step_id="sa-3", run_id="run-gapoi", artifact_digest=ad_go, order_index=5, node_id="node-api", dependency_edge_ids=["edge-api-svc"], step_summary="Api.", recorded_at_utc=T_REC),
    ]
    rep_go = gtc.evaluate_guided_tour_audit(**b_gap_oi)
    assert rep_go["verdict"] == "partial_tour_gaps"
    assert rep_go["promotion_eligible"] is False
    assert any("gapped_order_index" in c for c in rep_go["caveats"])

    # 11. Stale out-of-scope changed/impact node => caveat caps promotion at unknown_incomplete.
    nodes_soos = [
        _node("n-in", "dom-a", D_A),
        _node("n-out", "dom-x", D_B, current_digest=D_STALE, in_scope=False),
    ]
    edges_soos = [_edge("e-out-in", "n-out", "n-in")]
    g_soos = gtc.build_graph_artifact(artifact_id="art-soos", run_id="run-soos", recorded_at_utc=T_REC, nodes=nodes_soos, edges=edges_soos)
    ad_soos = g_soos["artifact_digest"]
    rep_soos = gtc.evaluate_guided_tour_audit(
        run_id="run-soos",
        surface="portal_hub",
        node_id="repo-a1",
        graph_artifact=g_soos,
        tour_steps=[gtc.build_tour_step(step_id="s1", run_id="run-soos", artifact_digest=ad_soos, order_index=1, node_id="n-in", dependency_edge_ids=[], step_summary="In-scope node.", recorded_at_utc=T_REC)],
        diff_request=gtc.build_diff_request(diff_id="d-soos", run_id="run-soos", artifact_digest=ad_soos, changed_node_ids=["n-in"], recorded_at_utc=T_REC),
        declared_total_nodes=1,
        as_of_utc=AS_OF,
    )
    assert rep_soos["verdict"] == "unknown_incomplete"
    assert rep_soos["promotion_eligible"] is False
    assert rep_soos["denominator"]["stale_excluded_impact_count"] == 1
    assert any("stale_excluded_impact_nodes" in c for c in rep_soos["caveats"])
