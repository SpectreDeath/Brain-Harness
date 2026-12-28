"""Core unit tests and full negative-test matrix for Skills2 #2 edge provenance tiers."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import edge_provenance_tiers as ept  # noqa: E402

AS_OF = "2026-12-28T15:30:00Z"
T_REC = "2026-12-28T15:00:00Z"
T_OLD = "2026-12-20T00:00:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"ept:{tag}".encode("utf-8")).hexdigest()


def _span(file_ref: str = "pkg/mod_a.py", start: int = 10, end: int = 24) -> dict:
    return {"file_ref": file_ref, "line_start": start, "line_end": end}


def _std_nodes(run_id: str = "run-e1", *, recorded_at: str = T_REC) -> list[dict]:
    return [
        ept.build_node_record(
            node_id="node-mod-a", run_id=run_id, node_kind="module",
            node_label="Module Alpha", source_file="pkg/mod_a.py", recorded_at_utc=recorded_at,
        ),
        ept.build_node_record(
            node_id="node-mod-b", run_id=run_id, node_kind="module",
            node_label="Module Beta", source_file="pkg/mod_b.py", recorded_at_utc=recorded_at,
        ),
        ept.build_node_record(
            node_id="node-mod-c", run_id=run_id, node_kind="module",
            node_label="Module Gamma", source_file="pkg/mod_c.py", recorded_at_utc=recorded_at,
        ),
        ept.build_node_record(
            node_id="node-tbl-x", run_id=run_id, node_kind="table",
            node_label="Table X", source_file="sql/tbl_x.sql", recorded_at_utc=recorded_at,
        ),
    ]


def _std_rationale(run_id: str = "run-e1", *, recorded_at: str = T_REC, target: str = "node-mod-a") -> list[dict]:
    return [
        ept.build_rationale_node_record(
            rationale_id="rat-why-1",
            run_id=run_id,
            target_node_id=target,
            rationale_kind="why_comment",
            rationale_text="Preserve deterministic parse separation before optional semantic pass.",
            source_span=_span("pkg/mod_a.py", 1, 5),
            evidence_digest=_dig(f"{run_id}:rat1"),
            recorded_at_utc=recorded_at,
        )
    ]


def _complete_extracted_bundle(run_id: str = "run-e1", *, surface: str = "portal_hub", recorded_at: str = T_REC) -> dict:
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "graph-a1",
        "nodes": _std_nodes(run_id, recorded_at=recorded_at),
        "rationale_nodes": _std_rationale(run_id, recorded_at=recorded_at),
        "edges": [
            ept.build_edge_record(
                edge_id="ed-1", run_id=run_id, source_node_id="node-mod-a", target_node_id="node-mod-b",
                edge_kind="imports", extraction_method="ast_import", parser_kind="deterministic_parser",
                source_span=_span("pkg/mod_a.py", 10, 12), evidence_digest=_dig(f"{run_id}:ed1"),
                confidence_bps=10000, candidate_count=1, recorded_at_utc=recorded_at,
            ),
            ept.build_edge_record(
                edge_id="ed-2", run_id=run_id, source_node_id="node-mod-a", target_node_id="node-mod-c",
                edge_kind="calls", extraction_method="ast_call", parser_kind="deterministic_parser",
                source_span=_span("pkg/mod_a.py", 14, 18), evidence_digest=_dig(f"{run_id}:ed2"),
                confidence_bps=9800, candidate_count=1, recorded_at_utc=recorded_at,
            ),
            ept.build_edge_record(
                edge_id="ed-3", run_id=run_id, source_node_id="node-mod-a", target_node_id="node-tbl-x",
                edge_kind="reads", extraction_method="sql_fk_parse", parser_kind="deterministic_parser",
                source_span=_span("pkg/mod_a.py", 20, 24), evidence_digest=_dig(f"{run_id}:ed3"),
                confidence_bps=9500, candidate_count=1, recorded_at_utc=recorded_at,
            ),
            ept.build_edge_record(
                edge_id="ed-rat-1", run_id=run_id, source_node_id="rat-why-1", target_node_id="node-mod-a",
                edge_kind="explains", extraction_method="manifest_decl_parse", parser_kind="deterministic_parser",
                source_span=_span("pkg/mod_a.py", 1, 5), evidence_digest=_dig(f"{run_id}:edrat1"),
                confidence_bps=10000, candidate_count=1, recorded_at_utc=recorded_at,
            ),
        ],
        "declared_total_edges": 4,
        "declared_scope": "all_edges",
        "as_of_utc": AS_OF,
    }


def _partial_mixed_bundle(run_id: str = "run-e2", *, recorded_at: str = T_REC) -> dict:
    b = _complete_extracted_bundle(run_id=run_id, recorded_at=recorded_at)
    b["edges"].append(
        ept.build_edge_record(
            edge_id="ed-inf-1", run_id=run_id, source_node_id="node-mod-b", target_node_id="node-mod-c",
            edge_kind="depends_on", extraction_method="llm_semantic_pass", parser_kind="semantic_model",
            source_span=_span("pkg/mod_b.py", 30, 35), evidence_digest=_dig(f"{run_id}:inf1"),
            confidence_bps=7800, candidate_count=1, resolution_note="Inferred indirect dependency from doc prose.",
            recorded_at_utc=recorded_at,
        )
    )
    b["edges"].append(
        ept.build_edge_record(
            edge_id="ed-amb-1", run_id=run_id, source_node_id="node-mod-c", target_node_id="node-mod-a",
            edge_kind="calls", extraction_method="dynamic_dispatch", parser_kind="heuristic",
            source_span=_span("pkg/mod_c.py", 40, 44), evidence_digest=_dig(f"{run_id}:amb1"),
            confidence_bps=4500, candidate_count=3, resolution_note="Multiple dynamic targets match call site.",
            recorded_at_utc=recorded_at,
        )
    )
    b["declared_total_edges"] = 6
    return b


def test_benign_extracted_partial_shuffle_and_policy_floors() -> None:
    b = _complete_extracted_bundle()
    rep = ept.evaluate_edge_provenance(**b)
    assert rep["verdict"] == "complete_extracted_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["unique_edge_count"] == 4
    assert rep["denominator"]["extracted_edge_count"] == 4
    assert rep["denominator"]["support_edge_count"] == 4
    assert rep["denominator"]["review_queue_count"] == 0
    # God node derived deterministically (node-mod-a has extracted_degree=3 == threshold=3).
    assert rep["god_node_report"]["god_node_count"] == 1
    assert rep["god_node_report"]["nodes"][0]["node_id"] == "node-mod-a"
    assert rep["god_node_report"]["absence_claimable"] is False
    # Surprising connection derived (module -> table cross-kind edge ed-3).
    assert rep["surprising_connection_report"]["surprising_connection_count"] == 1
    assert rep["surprising_connection_report"]["connections"][0]["edge_id"] == "ed-3"
    assert rep["surprising_connection_report"]["absence_claimable"] is False

    ver = ept.verify_edge_provenance(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled input produces identical evaluation seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(7)
    rng.shuffle(b_shuf["nodes"])
    rng.shuffle(b_shuf["edges"])
    rep2 = ept.evaluate_edge_provenance(**b_shuf)
    assert rep["evaluation_seal"] == rep2["evaluation_seal"]

    # Honest mixed graph (extracted + inferred + ambiguous): stays partial, review_queue excludes ambiguous from support.
    bm = _partial_mixed_bundle()
    repm = ept.evaluate_edge_provenance(**bm)
    assert repm["verdict"] == "partial_inferred_or_ambiguous"
    assert repm["claim_blocked"] is True
    assert repm["partial"] is True
    assert repm["promotion_eligible"] is False
    assert repm["denominator"]["extracted_edge_count"] == 4
    assert repm["denominator"]["inferred_edge_count"] == 1
    assert repm["denominator"]["ambiguous_edge_count"] == 1
    assert repm["denominator"]["review_queue_count"] == 1
    assert repm["denominator"]["support_edge_count"] == 4
    assert repm["review_queue"][0]["edge_id"] == "ed-amb-1"
    assert repm["review_queue"][0]["excluded_from_support"] is True
    assert repm["review_queue"][0]["absence_claimable"] is False

    # Exact policy-floor boundaries accepted; null policy resolves to DEFAULT_POLICY.
    pol_min = {
        "schema": ept.POLICY_SCHEMA,
        "max_nodes": 1,
        "max_rationale_nodes": 1,
        "max_edges": 1,
        "max_record_age_seconds": 60,
        "min_extracted_confidence_bps": 9000,
        "min_inferred_confidence_bps": 5000,
        "god_node_degree_threshold": 2,
        "min_rationale_text_len": 8,
    }
    assert ept.validate_policy(pol_min)["min_extracted_confidence_bps"] == 9000
    assert ept.validate_policy(None) == ept.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = ept.evaluate_edge_provenance()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["promotion_eligible"] is False
    assert rep_none["absence_claimable"] is False

    rep_empty = ept.evaluate_edge_provenance(
        run_id="r-e", surface="portal_hub", node_id="g-1",
        nodes=[], rationale_nodes=[], edges=[], declared_total_edges=None, as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["god_node_report"]["absence_claimable"] is False
    assert rep_empty["surprising_connection_report"]["absence_claimable"] is False

    # Unsealed edge record => unknown_incomplete.
    b_u = _complete_extracted_bundle()
    b_u["edges"][0]["edge_seal"] = None
    rep_u = ept.evaluate_edge_provenance(**b_u)
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1
    assert rep_u["denominator"]["unknown_edge_count"] == 1

    # Stale records labelled complete => unknown_incomplete + contradiction.
    b_old = _complete_extracted_bundle(recorded_at=T_OLD)
    b_old["declared_label"] = "complete"
    rep_st = ept.evaluate_edge_provenance(**b_old)
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(ept.EdgeProvenanceFailure):
            ept.validate_policy({"allow_label_tier_upgrade": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 2049, 10**400, "100"):
        with pytest.raises(ept.EdgeProvenanceFailure):
            ept.validate_policy({"max_edges": bad})
    for bad in (True, False, 8999, 10001, 10**400, 9500.0, math.nan):
        with pytest.raises(ept.EdgeProvenanceFailure):
            ept.validate_policy({"min_extracted_confidence_bps": bad})
    for bad in (True, False, 4999, 10000, 10**400):
        with pytest.raises(ept.EdgeProvenanceFailure):
            ept.validate_policy({"min_inferred_confidence_bps": bad})
    with pytest.raises(ept.EdgeProvenanceFailure, match="policy_floor_violation"):
        ept.validate_policy({"min_extracted_confidence_bps": 9000, "min_inferred_confidence_bps": 9000})
    for flag in ept.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(ept.EdgeProvenanceFailure, match="policy_floor_violation"):
            ept.validate_policy({flag: True})
        with pytest.raises(ept.EdgeProvenanceFailure, match="null_policy_field"):
            ept.validate_policy({flag: None})
    for uk in ("trust_all", "skip_review_queue", "allow_cloud_graph"):
        with pytest.raises(ept.EdgeProvenanceFailure, match="unknown_key"):
            ept.validate_policy({uk: False})
    with pytest.raises(ept.EdgeProvenanceFailure, match="non_finite_constant"):
        ept.strict_loads('{"x": NaN}')
    with pytest.raises(ept.EdgeProvenanceFailure, match="duplicate_json_key"):
        ept.strict_loads('{"a": 1, "a": 2}')
    for surf in ept.DE_SCOPED_SURFACES:
        with pytest.raises(ept.EdgeProvenanceFailure, match="unsupported_surface"):
            ept.evaluate_edge_provenance(run_id="r", surface=surf, node_id="g", as_of_utc=AS_OF)


def test_tailored_abuse_label_trust_rationale_merge_denominator_and_identifiers() -> None:
    # 1. Label upgrade: LLM semantic pass claiming extracted or counts_as_support=True => blocked.
    b_lbl_inf = _complete_extracted_bundle()
    b_lbl_inf["edges"].append(
        ept.build_edge_record(
            edge_id="ed-lie-1", run_id="run-e1", source_node_id="node-mod-b", target_node_id="node-mod-c",
            edge_kind="calls", extraction_method="llm_semantic_pass", parser_kind="semantic_model",
            source_span=_span("pkg/mod_b.py", 1, 2), evidence_digest=_dig("lie1"),
            confidence_bps=8000, candidate_count=1, claimed_tier="extracted", counts_as_support=True,
            recorded_at_utc=T_REC,
        )
    )
    b_lbl_inf["declared_total_edges"] = 5
    rep_lie = ept.evaluate_edge_provenance(**b_lbl_inf)
    assert rep_lie["verdict"] == "blocked_provenance_violation"
    assert "label_contradicts_shape_refused" in rep_lie["refusals"]
    assert "non_extracted_support_claim_refused" in rep_lie["refusals"]
    assert rep_lie["denominator"]["support_edge_count"] == 0

    # 2. Candidate count > 1 or low confidence forces ambiguous into review_queue even on ast_call.
    b_mc = _complete_extracted_bundle()
    b_mc["edges"][1] = ept.build_edge_record(
        edge_id="ed-2", run_id="run-e1", source_node_id="node-mod-a", target_node_id="node-mod-c",
        edge_kind="calls", extraction_method="ast_call", parser_kind="deterministic_parser",
        source_span=_span("pkg/mod_a.py", 14, 18), evidence_digest=_dig("mc2"),
        confidence_bps=9900, candidate_count=2, recorded_at_utc=T_REC,
    )
    rep_mc = ept.evaluate_edge_provenance(**b_mc)
    assert rep_mc["verdict"] == "partial_inferred_or_ambiguous"
    assert rep_mc["denominator"]["ambiguous_edge_count"] == 1
    assert rep_mc["denominator"]["review_queue_count"] == 1
    assert rep_mc["review_queue"][0]["edge_id"] == "ed-2"

    # 3. Deterministic method without span/digest stays unknown (never extracted).
    b_nosp = _complete_extracted_bundle()
    b_nosp["edges"][0] = ept.build_edge_record(
        edge_id="ed-1", run_id="run-e1", source_node_id="node-mod-a", target_node_id="node-mod-b",
        edge_kind="imports", extraction_method="ast_import", parser_kind="deterministic_parser",
        source_span=None, evidence_digest=None, confidence_bps=10000, candidate_count=1, recorded_at_utc=T_REC,
    )
    rep_ns = ept.evaluate_edge_provenance(**b_nosp)
    assert rep_ns["verdict"] == "unknown_incomplete"
    assert rep_ns["denominator"]["unknown_edge_count"] == 1

    # 4. Merged rationale node kind refused; colliding rationale ID refused; unlinked rationale incomplete.
    b_merge = _complete_extracted_bundle()
    b_merge["nodes"].append(
        ept.build_node_record(
            node_id="node-merged-rat", run_id="run-e1", node_kind="why_comment",
            node_label="Merged Comment", source_file="pkg/mod_a.py", recorded_at_utc=T_REC,
        )
    )
    rep_mg = ept.evaluate_edge_provenance(**b_merge)
    assert rep_mg["verdict"] == "blocked_provenance_violation"
    assert "rationale_merged_into_node_refused" in rep_mg["refusals"]

    b_unlink = _complete_extracted_bundle()
    b_unlink["rationale_nodes"].append(
        ept.build_rationale_node_record(
            rationale_id="rat-orphan", run_id="run-e1", target_node_id="node-mod-b",
            rationale_kind="design_note",
            rationale_text="Separate rationale node lacking an explicit explaining edge link.",
            source_span=_span("pkg/mod_b.py", 2, 4), evidence_digest=_dig("orphan"),
            recorded_at_utc=T_REC,
        )
    )
    rep_ul = ept.evaluate_edge_provenance(**b_unlink)
    assert rep_ul["verdict"] == "unknown_incomplete"
    assert rep_ul["denominator"]["unlinked_rationale_count"] == 1

    # 5. Denominator abuse: dropped ambiguous edge (subset presented whole) & duplicate edge.
    b_drop = _complete_extracted_bundle()
    b_drop["declared_total_edges"] = 5
    b_drop["declared_scope"] = "fleetwide"
    rep_drop = ept.evaluate_edge_provenance(**b_drop)
    assert rep_drop["verdict"] == "blocked_provenance_violation"
    assert "subset_presented_whole_refused" in rep_drop["refusals"]

    b_dup = _complete_extracted_bundle()
    b_dup["edges"].append(copy.deepcopy(b_dup["edges"][0]))
    rep_dup = ept.evaluate_edge_provenance(**b_dup)
    assert rep_dup["verdict"] == "blocked_provenance_violation"
    assert "duplicate_edge_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["duplicate_edge_count"] == 1

    # 6. Identifier-shaped tokens refused & redacted across report, KG, projections.
    for bad_tok in ("user@srv01", "srv01.xyz", "srv01", "/home/acct1/mod.py"):
        b_id = _complete_extracted_bundle()
        b_id["declared_label"] = f"Graph {bad_tok}"
        rep_id = ept.evaluate_edge_provenance(**b_id)
        assert rep_id["verdict"] == "blocked_provenance_violation", bad_tok
        assert "identifier_shaped_token_refused" in rep_id["refusals"], bad_tok
        assert bad_tok not in json.dumps(rep_id), bad_tok
        assert bad_tok not in json.dumps(ept.export_edge_provenance_kg_triples(rep_id)), bad_tok
        for fn in (ept.project_to_portal_hub, ept.project_to_model_gateway, ept.project_to_policy_compile):
            assert bad_tok not in json.dumps(fn(rep_id)), bad_tok


def test_forgery_reseal_replay_and_export_verification() -> None:
    b_ok = _complete_extracted_bundle()
    rep_ok = ept.evaluate_edge_provenance(**b_ok)

    # Missing seal raises EdgeProvenanceFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(ept.EdgeProvenanceFailure):
        ept.export_edge_provenance_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep_ok)
    tampered["denominator"]["extracted_edge_count"] = 99
    with pytest.raises(ept.EdgeProvenanceFailure, match="forged_evaluation_seal"):
        ept.export_edge_provenance_kg_triples(tampered)

    # Re-sealed verdict flip from partial to complete rejected.
    rep_mix = ept.evaluate_edge_provenance(**_partial_mixed_bundle())
    flip = copy.deepcopy(rep_mix)
    flip["verdict"] = "complete_extracted_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = ept.compute_evaluation_seal(flip)
    with pytest.raises(ept.EdgeProvenanceFailure, match="rederivation_mismatch"):
        ept.export_edge_provenance_kg_triples(flip)

    # Re-sealed dropped review_queue entry rejected.
    drop_rq = copy.deepcopy(rep_mix)
    drop_rq["review_queue"] = []
    drop_rq["denominator"]["review_queue_count"] = 0
    drop_rq["evaluation_seal"] = ept.compute_evaluation_seal(drop_rq)
    with pytest.raises(ept.EdgeProvenanceFailure, match="rederivation_mismatch"):
        ept.export_edge_provenance_kg_triples(drop_rq)

    # Cross-surface / cross-run replay mismatch rejected.
    with pytest.raises(ept.EdgeProvenanceFailure, match="replay_mismatch"):
        ept.verify_edge_provenance(rep_ok, surface="model_gateway")
    with pytest.raises(ept.EdgeProvenanceFailure, match="replay_mismatch"):
        ept.verify_edge_provenance(rep_ok, run_id="other-run")

    # No-source verify & export explicitly labeled; source re-derivation confirmed.
    assert ept.verify_edge_provenance(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert ept.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = ept.export_edge_provenance_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = ept.export_edge_provenance_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_item0_duplicate_semantic_edges_span_binding_and_self_loop() -> None:
    # 1. Duplicate semantic edges (same source/target/kind under different edge_ids & digests) cannot inflate god-node degree or support.
    b_dup_sem = _complete_extracted_bundle()
    b_dup_sem["edges"] = [b_dup_sem["edges"][0], b_dup_sem["edges"][3]]
    for i in range(1, 5):
        b_dup_sem["edges"].append(
            ept.build_edge_record(
                edge_id=f"ed-pad-{i}", run_id="run-e1", source_node_id="node-mod-a", target_node_id="node-mod-b",
                edge_kind="imports", extraction_method="ast_import", parser_kind="deterministic_parser",
                source_span=_span("pkg/mod_a.py", 10 + i, 12 + i), evidence_digest=_dig(f"pad-{i}"),
                confidence_bps=10000, candidate_count=1, recorded_at_utc=T_REC,
            )
        )
    b_dup_sem["declared_total_edges"] = 2
    rep_ds = ept.evaluate_edge_provenance(**b_dup_sem)
    assert rep_ds["verdict"] == "blocked_provenance_violation"
    assert "duplicate_semantic_edge_refused" in rep_ds["refusals"]
    assert rep_ds["denominator"]["duplicate_semantic_edge_count"] == 4
    assert rep_ds["denominator"]["unique_edge_count"] == 2
    assert rep_ds["denominator"]["support_edge_count"] == 0
    assert rep_ds["god_node_report"]["god_node_count"] == 0
    # Node degree derives strictly from deduplicated semantic edges (1, never 5).
    by_nid = {na["node_id"]: na for na in rep_ds["node_audits"]}
    assert by_nid["node-mod-a"]["extracted_degree"] == 1
    assert by_nid["node-mod-b"]["extracted_degree"] == 1

    # 2. Unrelated source_span.file_ref (not matching source node's source_file) cannot read complete.
    b_span = _complete_extracted_bundle()
    b_span["edges"][0] = ept.build_edge_record(
        edge_id="ed-1", run_id="run-e1", source_node_id="node-mod-a", target_node_id="node-mod-b",
        edge_kind="imports", extraction_method="ast_import", parser_kind="deterministic_parser",
        source_span=_span("unrelated/other.py", 10, 12), evidence_digest=_dig("run-e1:ed1"),
        confidence_bps=10000, candidate_count=1, recorded_at_utc=T_REC,
    )
    rep_sp = ept.evaluate_edge_provenance(**b_span)
    assert rep_sp["verdict"] == "unknown_incomplete"
    assert rep_sp["promotion_eligible"] is False
    assert "edge_span_source_file_mismatch" in rep_sp["reasons"]
    ed1 = next(ea for ea in rep_sp["edge_audits"] if ea["edge_id"] == "ed-1")
    assert ed1["source_span_bound"] is False
    assert ed1["support_eligible"] is False

    # Rationale span mismatched against target node source_file => unknown_incomplete.
    b_rspan = _complete_extracted_bundle()
    b_rspan["rationale_nodes"][0] = ept.build_rationale_node_record(
        rationale_id="rat-why-1", run_id="run-e1", target_node_id="node-mod-a",
        rationale_kind="why_comment",
        rationale_text="Preserve deterministic parse separation before optional semantic pass.",
        source_span=_span("wrong/other.py", 1, 5), evidence_digest=_dig("run-e1:rat1"),
        recorded_at_utc=T_REC,
    )
    rep_rsp = ept.evaluate_edge_provenance(**b_rspan)
    assert rep_rsp["verdict"] == "unknown_incomplete"
    assert "rationale_span_target_file_mismatch" in rep_rsp["reasons"]

    # Benign control: leading ./ and backslash path normalization still binds cleanly.
    b_norm = _complete_extracted_bundle()
    b_norm["edges"][0] = ept.build_edge_record(
        edge_id="ed-1", run_id="run-e1", source_node_id="node-mod-a", target_node_id="node-mod-b",
        edge_kind="imports", extraction_method="ast_import", parser_kind="deterministic_parser",
        source_span=_span("./pkg\\mod_a.py", 10, 12), evidence_digest=_dig("run-e1:ed1"),
        confidence_bps=10000, candidate_count=1, recorded_at_utc=T_REC,
    )
    rep_norm = ept.evaluate_edge_provenance(**b_norm)
    assert rep_norm["verdict"] == "complete_extracted_verified"
    assert rep_norm["promotion_eligible"] is True

    # 3. Self-loop edge flagged, excluded from support/degree/promotion.
    b_loop = _complete_extracted_bundle()
    b_loop["edges"].append(
        ept.build_edge_record(
            edge_id="ed-loop", run_id="run-e1", source_node_id="node-mod-b", target_node_id="node-mod-b",
            edge_kind="calls", extraction_method="ast_call", parser_kind="deterministic_parser",
            source_span=_span("pkg/mod_b.py", 3, 6), evidence_digest=_dig("run-e1:loop"),
            confidence_bps=10000, candidate_count=1, recorded_at_utc=T_REC,
        )
    )
    b_loop["declared_total_edges"] = 5
    rep_lp = ept.evaluate_edge_provenance(**b_loop)
    assert rep_lp["verdict"] == "blocked_provenance_violation"
    assert rep_lp["promotion_eligible"] is False
    assert "self_loop_edge_refused" in rep_lp["refusals"]
    assert rep_lp["denominator"]["self_loop_edge_count"] == 1
    assert rep_lp["denominator"]["support_edge_count"] == 0
    ed_lp = next(ea for ea in rep_lp["edge_audits"] if ea["edge_id"] == "ed-loop")
    assert ed_lp["is_self_loop"] is True
    assert ed_lp["support_eligible"] is False
    # Self-loop did not inflate node-mod-b's extracted degree beyond ed-1 (1).
    by_nid_lp = {na["node_id"]: na for na in rep_lp["node_audits"]}
    assert by_nid_lp["node-mod-b"]["extracted_degree"] == 1

    # Forged re-sealed report hiding self_loop_edge_count or marking self-loop support_eligible rejected.
    bad_lp = copy.deepcopy(rep_lp)
    bad_lp["denominator"]["self_loop_edge_count"] = 0
    bad_lp["evaluation_seal"] = ept.compute_evaluation_seal(bad_lp)
    with pytest.raises(ept.EdgeProvenanceFailure, match="rederivation_mismatch"):
        ept.export_edge_provenance_kg_triples(bad_lp)
