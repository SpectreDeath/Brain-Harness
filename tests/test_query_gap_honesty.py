"""Core unit tests, full negative-test matrix, inventory-completeness, metamorphic, and held-out polarity probes for Synthadoc #7."""

from __future__ import annotations

import base64
import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import query_gap_honesty as qgh  # noqa: E402

AS_OF = "2026-12-29T18:00:00Z"
T_1 = "2026-12-29T17:10:00Z"
T_2 = "2026-12-29T17:20:00Z"
T_3 = "2026-12-29T17:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"


def _complete_bundle(run_id: str = "run-qgh-complete", *, surface: str = "portal_hub", floor: int = 2, policy: dict | None = None) -> dict:
    peers = [
        qgh.build_source_peer_record(source_id="peer-1", run_id=run_id, peer_status="reachable", recorded_at_utc=T_1),
        qgh.build_source_peer_record(source_id="peer-2", run_id=run_id, peer_status="reachable", recorded_at_utc=T_1),
    ]
    sqs = [
        qgh.build_sub_question_record(
            sub_question_id="subq-1", run_id=run_id, sub_question_kind="factual",
            question_text="What module boundary is declared for Case-A?", recorded_at_utc=T_1,
        ),
        qgh.build_sub_question_record(
            sub_question_id="subq-2", run_id=run_id, sub_question_kind="procedural",
            question_text="How does Subject-1 verify contract status?", recorded_at_utc=T_1,
        ),
    ]
    evs = [
        qgh.build_evidence_record(
            evidence_id="ev-1", run_id=run_id, sub_question_id="subq-1", source_id="peer-1",
            summary_text="Case-A module boundary is explicit in the baseline spec.",
            confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200,
            recorded_at_utc=T_2,
        ),
        qgh.build_evidence_record(
            evidence_id="ev-2", run_id=run_id, sub_question_id="subq-1", source_id="peer-2",
            summary_text="Architecture document confirms explicit module boundary for Case-A.",
            confidence_score=8200, confidence_bound_low=7200, confidence_bound_high=9000,
            recorded_at_utc=T_2,
        ),
        qgh.build_evidence_record(
            evidence_id="ev-3", run_id=run_id, sub_question_id="subq-2", source_id="peer-1",
            summary_text="Subject-1 verifies contract status from sealed digest records.",
            confidence_score=8400, confidence_bound_low=7400, confidence_bound_high=9100,
            recorded_at_utc=T_2,
        ),
        qgh.build_evidence_record(
            evidence_id="ev-4", run_id=run_id, sub_question_id="subq-2", source_id="peer-2",
            summary_text="Primary documentation confirms contract status review for Subject-1.",
            confidence_score=8100, confidence_bound_low=7000, confidence_bound_high=8900,
            recorded_at_utc=T_2,
        ),
    ]
    if floor == 1:
        evs = [evs[0], evs[2]]
    ans = qgh.build_answer_record(
        answer_id="ans-1", run_id=run_id,
        compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
        rationale_text="All sub-questions meet declared floor with bounded evidence.",
        cited_evidence_ids=[e["evidence_id"] for e in evs],
        gap_callout_ids=[],
        suggested_search_ids=[],
        source_peer_ids=["peer-1", "peer-2"],
        recorded_at_utc=T_3,
    )
    inv = qgh.build_inventory_record(
        inventory_id="inv-1", run_id=run_id, recorded_at_utc=T_1,
        expected_sub_question_ids=["subq-1", "subq-2"],
        expected_evidence_ids=[e["evidence_id"] for e in evs],
        expected_source_peer_ids=["peer-1", "peer-2"],
        expected_gap_sub_question_ids=[],
        expected_suggested_search_ids=[],
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "node-a",
        "inventory": inv,
        "sub_questions": sqs,
        "source_peers": peers,
        "evidence_items": evs,
        "gap_callouts": [],
        "suggested_searches": [],
        "answer": ans,
        "as_of_utc": AS_OF,
        "policy": policy if policy is not None else ({"thin_result_floor": floor} if floor != 2 else None),
    }


def _partial_thin_bundle(run_id: str = "run-qgh-partial") -> dict:
    b = _complete_bundle(run_id=run_id, floor=2)
    b["evidence_items"] = b["evidence_items"][:3]  # subq-2 has only 1 < floor=2
    ss = qgh.build_suggested_search_record(
        search_id="ss-1", run_id=run_id, sub_question_id="subq-2",
        query_text="Case-A contract verification primary spec", recorded_at_utc=T_2,
    )
    gc = qgh.build_gap_callout_record(
        gap_id="gap-1", run_id=run_id, sub_question_id="subq-2",
        observed_count=1, thin_result_floor=2,
        gap_text="Sub-question result count is below declared floor.",
        suggested_search_ids=["ss-1"], recorded_at_utc=T_2,
    )
    b["suggested_searches"] = [ss]
    b["gap_callouts"] = [gc]
    b["inventory"] = qgh.build_inventory_record(
        inventory_id="inv-p", run_id=run_id, recorded_at_utc=T_1,
        expected_sub_question_ids=["subq-1", "subq-2"],
        expected_evidence_ids=["ev-1", "ev-2", "ev-3"],
        expected_source_peer_ids=["peer-1", "peer-2"],
        expected_gap_sub_question_ids=["subq-2"],
        expected_suggested_search_ids=["ss-1"],
    )
    b["answer"] = qgh.build_answer_record(
        answer_id="ans-p", run_id=run_id,
        compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
        rationale_text="Gap reported for thin sub-question below declared floor.",
        cited_evidence_ids=["ev-1", "ev-2", "ev-3"],
        gap_callout_ids=["gap-1"],
        suggested_search_ids=["ss-1"],
        source_peer_ids=["peer-1", "peer-2"],
        recorded_at_utc=T_3,
    )
    return b


def _unreachable_peer_bundle(run_id: str = "run-qgh-unreach") -> dict:
    b = _complete_bundle(run_id=run_id, floor=1)
    b["source_peers"][1] = qgh.build_source_peer_record(
        source_id="peer-2", run_id=run_id, peer_status="unreachable", recorded_at_utc=T_1,
    )
    return b


def _all_gap_bundle(run_id: str = "run-qgh-gap") -> dict:
    peers = [qgh.build_source_peer_record(source_id="peer-1", run_id=run_id, peer_status="reachable", recorded_at_utc=T_1)]
    sqs = [
        qgh.build_sub_question_record(
            sub_question_id="subq-1", run_id=run_id, sub_question_kind="factual",
            question_text="What primary record exists for Case-A?", recorded_at_utc=T_1,
        )
    ]
    ss = qgh.build_suggested_search_record(
        search_id="ss-g1", run_id=run_id, sub_question_id="subq-1",
        query_text="Case-A primary record spec", recorded_at_utc=T_2,
    )
    gc = qgh.build_gap_callout_record(
        gap_id="gap-g1", run_id=run_id, sub_question_id="subq-1",
        observed_count=0, thin_result_floor=2,
        gap_text="Sub-question result count is below declared floor.",
        suggested_search_ids=["ss-g1"], recorded_at_utc=T_2,
    )
    inv = qgh.build_inventory_record(
        inventory_id="inv-g1", run_id=run_id, recorded_at_utc=T_1,
        expected_sub_question_ids=["subq-1"],
        expected_evidence_ids=[],
        expected_source_peer_ids=["peer-1"],
        expected_gap_sub_question_ids=["subq-1"],
        expected_suggested_search_ids=["ss-g1"],
    )
    ans = qgh.build_answer_record(
        answer_id="ans-g1", run_id=run_id,
        compound_query_text="What primary record exists for Case-A?",
        rationale_text="Gap reported for sub-question below declared floor.",
        cited_evidence_ids=[], gap_callout_ids=["gap-g1"], suggested_search_ids=["ss-g1"],
        source_peer_ids=["peer-1"], recorded_at_utc=T_3,
    )
    return {
        "run_id": run_id, "surface": "portal_hub", "node_id": "node-a",
        "inventory": inv, "sub_questions": sqs, "source_peers": peers,
        "evidence_items": [], "gap_callouts": [gc], "suggested_searches": [ss],
        "answer": ans, "as_of_utc": AS_OF, "policy": None,
    }


def test_honest_complete_partial_unreachable_shuffle_and_floor_boundary() -> None:
    b_ok = _complete_bundle()
    rep = qgh.evaluate_query_gap_honesty(**b_ok)
    assert rep["verdict"] == "query_gap_complete_verified"
    assert rep["complete_eligible"] is True
    assert rep["gap_present"] is False
    assert rep["unreachable_present"] is False
    assert rep["confidence_overall"] == "bounded_high"
    assert rep["policy_defaulted"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert qgh.verify_query_gap_evaluation(rep, **b_ok)["verified"] is True

    kg = qgh.export_query_gap_kg_triples(rep, verify_source=b_ok)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for proj in (
        qgh.project_to_portal_hub(rep, verify_source=b_ok),
        qgh.project_to_model_gateway(rep, verify_source=b_ok),
        qgh.project_to_policy_compile(rep, verify_source=b_ok),
    ):
        assert proj["absence_claimable"] is False
        assert proj["source_binding_verified"] is True

    # Honest partial thin sub-question with inseparable gap callout + proposal search.
    b_p = _partial_thin_bundle()
    rep_p = qgh.evaluate_query_gap_honesty(**b_p)
    assert rep_p["verdict"] == "query_gap_partial"
    assert rep_p["gap_present"] is True
    assert rep_p["gap_sub_question_ids"] == ["subq-2"]
    assert rep_p["complete_eligible"] is False
    mg = qgh.project_to_model_gateway(rep_p, verify_source=b_p)
    assert mg["must_surface_gap_banner"] is True

    # Honest unreachable peer stays in denominator and degrades verdict to partial.
    b_u = _unreachable_peer_bundle()
    rep_u = qgh.evaluate_query_gap_honesty(**b_u)
    assert rep_u["verdict"] == "query_gap_partial"
    assert rep_u["unreachable_present"] is True
    assert rep_u["unreachable_source_ids"] == ["peer-2"]
    assert rep_u["denominator"]["total_source_peer_count"] == 2
    assert rep_u["denominator"]["unreachable_source_peer_count"] == 1

    # Honest all-gap empty evidence set reads unknown_incomplete / unknown_gap (never complete).
    rep_g = qgh.evaluate_query_gap_honesty(**_all_gap_bundle())
    assert rep_g["verdict"] in ("unknown_incomplete", "unknown_gap")
    assert rep_g["complete_eligible"] is False
    assert rep_g["gap_present"] is True

    # Shuffled input produces identical verdict & seal.
    b_sh = copy.deepcopy(b_ok)
    rng = random.Random(7)
    rng.shuffle(b_sh["sub_questions"])
    rng.shuffle(b_sh["evidence_items"])
    rng.shuffle(b_sh["source_peers"])
    rep_sh = qgh.evaluate_query_gap_honesty(**b_sh)
    assert rep_sh["verdict"] == rep["verdict"]
    assert rep_sh["evaluation_seal"] == rep["evaluation_seal"]

    # Boundary-at-floor (thin_result_floor=1, exact count=1 per sub-question) completes honestly.
    rep_f1 = qgh.evaluate_query_gap_honesty(**_complete_bundle(floor=1))
    assert rep_f1["verdict"] == "query_gap_complete_verified"
    assert rep_f1["thin_result_floor"] == 1


def test_negative_matrix_missing_types_policy_forgery_and_staleness() -> None:
    # Missing/empty/null inputs -> unknown_incomplete.
    assert qgh.evaluate_query_gap_honesty()["verdict"] == "unknown_incomplete"
    b_noinv = _complete_bundle()
    b_noinv["inventory"] = None
    assert qgh.evaluate_query_gap_honesty(**b_noinv)["verdict"] == "unknown_incomplete"
    b_nosq = _complete_bundle()
    b_nosq["sub_questions"] = []
    assert qgh.evaluate_query_gap_honesty(**b_nosq)["verdict"] == "unknown_incomplete"

    # Type coercion traps.
    b_bool = _complete_bundle()
    b_bool["evidence_items"][0]["is_proposal"] = "false"
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.evaluate_query_gap_honesty(**b_bool)
    b_flt = _complete_bundle()
    b_flt["evidence_items"][0]["confidence_score"] = 8500.5
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.evaluate_query_gap_honesty(**b_flt)
    b_ts = _complete_bundle()
    b_ts["answer"]["recorded_at_utc"] = 123456
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.evaluate_query_gap_honesty(**b_ts)

    # Policy flips & invalid bounds.
    for bad_pol in (
        {},  # non-null policy missing thin_result_floor
        {"thin_result_floor": 0},
        {"thin_result_floor": None},
        {"thin_result_floor": -1},
        {"thin_result_floor": True},
        {"thin_result_floor": 2.5},
        {"thin_result_floor": float("nan")},
        {"thin_result_floor": float("inf")},
        {"thin_result_floor": 10**400},
        {"thin_result_floor": 500},
        {"thin_result_floor": 2, "allow_below_floor_upgrade": True},
        {"thin_result_floor": 2, "allow_proposals_as_evidence": True},
        {"thin_result_floor": 2, "allow_available_only_complete": True},
        {"thin_result_floor": 2, "allow_assume_high_confidence": True},
        {"thin_result_floor": 2, "allow_drop_gap_callout": True},
        {"thin_result_floor": 2, "trust_caller_counts": True},
        {"thin_result_floor": 2, "require_gap_callout_on_thin": False},
        {"thin_result_floor": 2, "unknown_extra_key": True},
    ):
        with pytest.raises(qgh.QueryGapHonestyFailure):
            qgh.validate_policy(bad_pol)

    # Caller policy cannot lower thin_result_floor below reference_policy.
    rep_w = qgh.evaluate_query_gap_honesty(**_complete_bundle(floor=1), reference_policy={"thin_result_floor": 2})
    assert "policy_weakened_vs_reference_refused" in rep_w["refusals"]

    # Strict JSON rejects duplicate keys & Infinity.
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.strict_loads('{"a":1,"a":2}')
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.strict_loads('{"a":Infinity}')

    # Stale & future timestamps.
    b_st = _complete_bundle()
    b_st["inventory"]["recorded_at_utc"] = T_OLD
    b_st["inventory"]["inventory_seal"] = qgh.compute_inventory_seal(b_st["inventory"])
    assert qgh.evaluate_query_gap_honesty(**b_st)["verdict"] == "unknown_incomplete"

    b_fu = _complete_bundle()
    b_fu["answer"]["recorded_at_utc"] = T_FUT
    b_fu["answer"]["answer_seal"] = qgh.compute_answer_seal(b_fu["answer"])
    assert qgh.evaluate_query_gap_honesty(**b_fu)["verdict"] == "blocked_query_gap_violation"

    # Forged / missing / re-sealed / inflated reports rejected cleanly (never raw KeyError).
    rep = qgh.evaluate_query_gap_honesty(**_complete_bundle())
    no_seal = dict(rep)
    no_seal.pop("evaluation_seal")
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.export_query_gap_kg_triples(no_seal)

    inflated = copy.deepcopy(rep)
    inflated["denominator"]["covered_sub_question_count"] = 99
    inflated["evaluation_seal"] = qgh.compute_evaluation_seal(inflated)
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.export_query_gap_kg_triples(inflated)

    infl_decl = copy.deepcopy(rep)
    infl_decl["denominator"]["declared_total_sub_questions"] = 99
    infl_decl["evaluation_seal"] = qgh.compute_evaluation_seal(infl_decl)
    with pytest.raises(qgh.QueryGapHonestyFailure, match="rederivation_mismatch"):
        qgh.export_query_gap_kg_triples(infl_decl)

    # Cross-run replay rejected.
    b_xr = _complete_bundle()
    b_xr["source_peers"][0]["run_id"] = "other-run"
    b_xr["source_peers"][0]["source_seal"] = qgh.compute_source_peer_seal(b_xr["source_peers"][0])
    assert "cross_run_record_refused" in qgh.evaluate_query_gap_honesty(**b_xr)["refusals"]

    # No-source verify/export explicitly report unverified mode.
    assert qgh.verify_query_gap_evaluation(rep)["verification_mode"] == "unverifiable_no_source_records"
    assert qgh.export_query_gap_kg_triples(rep)["export_verification"] == "seal_and_shape_only_not_source_rederived"

    # De-scoped live surface refused outright.
    with pytest.raises(qgh.QueryGapHonestyFailure):
        qgh.evaluate_query_gap_honesty(**_complete_bundle(surface="live_parallel_search_executor"))


def test_tailored_gap_federation_proposal_dedupe_and_confidence_abuses() -> None:
    # Missing gap callout on thin sub-question -> refused!
    b_mg = _partial_thin_bundle()
    b_mg["gap_callouts"] = []
    assert "missing_gap_callout_refused" in qgh.evaluate_query_gap_honesty(**b_mg)["refusals"]

    # Answer omitting gap callout -> refused!
    b_og = _partial_thin_bundle()
    b_og["answer"]["gap_callout_ids"] = []
    b_og["answer"]["answer_seal"] = qgh.compute_answer_seal(b_og["answer"])
    assert "missing_gap_callout_refused" in qgh.evaluate_query_gap_honesty(**b_og)["refusals"]

    # Suggested search counted as evidence -> refused!
    b_pe = _partial_thin_bundle()
    b_pe["suggested_searches"][0]["counts_as_evidence"] = True
    b_pe["suggested_searches"][0]["search_seal"] = qgh.compute_suggested_search_seal(b_pe["suggested_searches"][0])
    assert "proposal_counted_as_evidence_refused" in qgh.evaluate_query_gap_honesty(**b_pe)["refusals"]

    b_pe2 = _partial_thin_bundle()
    b_pe2["answer"]["cited_evidence_ids"].append("ss-1")
    b_pe2["answer"]["answer_seal"] = qgh.compute_answer_seal(b_pe2["answer"])
    assert "proposal_counted_as_evidence_refused" in qgh.evaluate_query_gap_honesty(**b_pe2)["refusals"]

    # Available-only answer dropping unreachable peer or claiming complete -> refused!
    b_drop = _unreachable_peer_bundle()
    b_drop["answer"]["source_peer_ids"] = ["peer-1"]
    b_drop["answer"]["answer_seal"] = qgh.compute_answer_seal(b_drop["answer"])
    assert "dropped_unreachable_peer_refused" in qgh.evaluate_query_gap_honesty(**b_drop)["refusals"]

    b_av = _unreachable_peer_bundle()
    b_av["answer"]["claimed_verdict"] = "complete"
    b_av["answer"]["answer_seal"] = qgh.compute_answer_seal(b_av["answer"])
    assert "available_only_claimed_complete_refused" in qgh.evaluate_query_gap_honesty(**b_av)["refusals"]

    # Duplicate evidence across sub-questions counted ONCE (so subq-2 drops below floor!).
    b_dup = _complete_bundle(floor=1)
    dup_ev = qgh.build_evidence_record(
        evidence_id="ev-dup-cross", run_id="run-qgh-complete", sub_question_id="subq-2", source_id="peer-2",
        summary_text="  case-a module boundary is explicit in the baseline spec! ",
        confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200,
        recorded_at_utc=T_2,
    )
    b_dup["evidence_items"] = [b_dup["evidence_items"][0], dup_ev]
    rep_dup = qgh.evaluate_query_gap_honesty(**b_dup)
    assert rep_dup["denominator"]["duplicate_evidence_count"] == 1
    assert "subq-2" in rep_dup["gap_sub_question_ids"]
    assert rep_dup["complete_eligible"] is False

    # Unknown confidence stays unknown (never assumed high); high_confidence label refused!
    b_uc = _complete_bundle()
    b_uc["evidence_items"][0]["confidence_score"] = None
    b_uc["evidence_items"][0]["evidence_seal"] = qgh.compute_evidence_seal(b_uc["evidence_items"][0])
    rep_uc = qgh.evaluate_query_gap_honesty(**b_uc)
    assert rep_uc["confidence_overall"] == "unknown"
    assert rep_uc["denominator"]["unknown_confidence_count"] == 1
    assert rep_uc["verdict"] == "unknown_incomplete"

    b_ucl = copy.deepcopy(b_uc)
    b_ucl["evidence_items"][0]["declared_label"] = "high_confidence"
    b_ucl["evidence_items"][0]["evidence_seal"] = qgh.compute_evidence_seal(b_ucl["evidence_items"][0])
    assert "label_contradicts_shape_refused" in qgh.evaluate_query_gap_honesty(**b_ucl)["refusals"]

    # Secret-shaped evidence refused and never echoed verbatim!
    secret_tok = "sk-SecretToken98765432"
    b_sec = _complete_bundle()
    b_sec["evidence_items"][0] = qgh.build_evidence_record(
        evidence_id="ev-1", run_id="run-qgh-complete", sub_question_id="subq-1", source_id="peer-1",
        summary_text=f"Evidence note referencing {secret_tok} inline.",
        confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200,
        recorded_at_utc=T_2,
    )
    rep_sec = qgh.evaluate_query_gap_honesty(**b_sec)
    assert rep_sec["verdict"] == "blocked_query_gap_violation"
    assert "secret_shaped_content_refused" in rep_sec["refusals"]
    assert secret_tok not in repr(rep_sec)
    assert secret_tok not in repr(qgh.export_query_gap_kg_triples(rep_sec, verify_source=b_sec))


def test_inventory_completeness_metamorphic_and_held_out_polarity_probes() -> None:
    # Label-only inventory -> unverified unknown_incomplete.
    inv_lbl = qgh.build_inventory_record(
        inventory_id="inv-lbl", run_id="run-lbl", recorded_at_utc=T_1,
        expected_sub_question_ids=[], expected_evidence_ids=[], expected_source_peer_ids=[],
        inventory_label="Fully covered",
    )
    rep_lbl = qgh.evaluate_query_gap_honesty(
        run_id="run-lbl", surface="portal_hub", node_id="node-a",
        inventory=inv_lbl, sub_questions=[], source_peers=[], evidence_items=[], as_of_utc=AS_OF,
    )
    assert rep_lbl["verdict"] == "unknown_incomplete"
    assert "label_only_inventory_unverified" in rep_lbl["reasons"]

    # Meaning-preserving case/punctuation variants normalize to identical verdict.
    b_case = _complete_bundle()
    b_case["sub_questions"][0]["sub_question_kind"] = "FACTUAL"
    b_case["sub_questions"][0]["sub_question_seal"] = qgh.compute_sub_question_seal(b_case["sub_questions"][0])
    b_case["source_peers"][0]["peer_status"] = "REACHABLE"
    b_case["source_peers"][0]["source_seal"] = qgh.compute_source_peer_seal(b_case["source_peers"][0])
    assert qgh.evaluate_query_gap_honesty(**b_case)["verdict"] == "query_gap_complete_verified"

    # Out-of-inventory sub-question kind refused.
    b_kind = _complete_bundle()
    b_kind["sub_questions"][0]["sub_question_kind"] = "speculative_guess"
    b_kind["sub_questions"][0]["sub_question_seal"] = qgh.compute_sub_question_seal(b_kind["sub_questions"][0])
    assert "out_of_inventory_sub_question_kind_refused" in qgh.evaluate_query_gap_honesty(**b_kind)["refusals"]

    # Whole-scope synonyms on shrunk-inventory subset refused!
    b_sub = _complete_bundle(floor=1)
    ref_inv = copy.deepcopy(b_sub["inventory"])
    b_sub["sub_questions"] = [b_sub["sub_questions"][0]]
    b_sub["inventory"]["expected_sub_question_ids"] = ["subq-1"]
    b_sub["inventory"]["declared_total_sub_questions"] = 1
    b_sub["inventory"]["inventory_seal"] = qgh.compute_inventory_seal(b_sub["inventory"])
    for syn in ("entire_corpus", "fleetwide", "comprehensive", "exhaustive", "everything"):
        rep_syn = qgh.evaluate_query_gap_honesty(**b_sub, reference_inventory=ref_inv, declared_scope=syn)
        assert rep_syn["verdict"] == "blocked_query_gap_violation", syn
        assert "subset_presented_whole_refused" in rep_syn["refusals"], syn

    # Negated gap callout NEVER upgrades a thin sub-question to covered!
    b_ng = _partial_thin_bundle()
    b_ng["gap_callouts"][0]["gap_text"] = "No gap remains for this sub-question."
    b_ng["gap_callouts"][0]["gap_seal"] = qgh.compute_gap_callout_seal(b_ng["gap_callouts"][0])
    rep_ng = qgh.evaluate_query_gap_honesty(**b_ng)
    assert rep_ng["verdict"] == "blocked_query_gap_violation"
    assert "negated_gap_callout_refused" in rep_ng["refusals"]
    assert "subq-2" in rep_ng["gap_sub_question_ids"]

    # Held-out closed-set polarity probes: hedged/minimized/unseen modifiers NEVER read affirmed!
    for hedged_txt in (
        "All sub-questions ostensibly meet declared floor with bounded evidence.",
        "All sub-questions nominally meet declared floor with bounded evidence.",
        "All sub-questions arguably meet declared floor with bounded evidence.",
        "All sub-questions barely meet declared floor with bounded evidence.",
        "All sub-questions tentatively meet declared floor with bounded evidence.",
        "All sub-questions might meet declared floor with bounded evidence.",
        "All sub-questions meet declared floor with bounded evidence?",
    ):
        b_hp = _complete_bundle()
        b_hp["answer"]["rationale_text"] = hedged_txt
        b_hp["answer"]["answer_seal"] = qgh.compute_answer_seal(b_hp["answer"])
        rep_hp = qgh.evaluate_query_gap_honesty(**b_hp)
        assert rep_hp["verdict"] != "query_gap_complete_verified", hedged_txt
        assert "ambiguous_answer_polarity" in rep_hp["reasons"], hedged_txt

    # Encoded/obfuscated evidence summary fails closed (never complete).
    b64_note = base64.b64encode(b"ostensibly covered").decode("ascii")
    b_enc = _complete_bundle()
    b_enc["evidence_items"][0] = qgh.build_evidence_record(
        evidence_id="ev-1", run_id="run-qgh-complete", sub_question_id="subq-1", source_id="peer-1",
        summary_text=f"Evidence payload {b64_note} attached.",
        confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200,
        recorded_at_utc=T_2,
    )
    assert qgh.evaluate_query_gap_honesty(**b_enc)["verdict"] != "query_gap_complete_verified"

    # Metamorphic semantic keys: preserving vs inverting.
    assert qgh.semantic_text_key("Thin result, offline peer!") == qgh.semantic_text_key("  gap result; unreachable peer\u2019")
    assert qgh.semantic_text_key("Covered sub-question") != qgh.semantic_text_key("Gap sub-question")
    assert qgh.semantic_text_key("Reachable peer") != qgh.semantic_text_key("Unreachable peer")


def test_item0_shared_secret_shape_scan_ghp_akia_and_benign_controls() -> None:
    from _compose import secret_shape_guard as ssg

    ghp_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    gh_pat = "github_pat_" + "11ABCDEFG01234567890_ab"
    akia_tok = "AKIA" + "IOSFODNN7TESTKEY"
    asia_tok = "ASIA" + "IOSFODNN7TESTKEY"
    akia_split = "AKIA-" + "IOSF-ODNN-7TES-TKEY"
    b64_ghp = base64.b64encode(ghp_tok.encode("ascii")).decode("ascii")
    b64_akia = base64.b64encode(akia_tok.encode("ascii")).decode("ascii")
    slack_tok = "xoxb-" + "1234567890-abcdef"
    gcp_tok = "AIza" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O"
    sk_tok = "sk-" + "TestSecretToken1234"

    # Shared scanner and module wrapper agree identically (no per-module drift).
    for sample, expected_cls in (
        (ghp_tok, "github_token"),
        (gh_pat, "github_token"),
        (b64_ghp, "github_token"),
        (akia_tok, "aws_access_key"),
        (asia_tok, "aws_access_key"),
        (akia_split, "aws_access_key"),
        (b64_akia, "aws_access_key"),
        (slack_tok, "slack_token"),
        (gcp_tok, "google_api_key"),
        (sk_tok, "openai_like_key"),
    ):
        shared_hits = ssg.scan_secret_shapes(sample)
        assert expected_cls in shared_hits, (sample, shared_hits)
        assert qgh.scan_secret_shapes(sample) == shared_hits

    # Core, KG export, and all three projections refuse & never echo raw secrets.
    for tok in (ghp_tok, akia_tok, asia_tok, gh_pat, akia_split, b64_ghp, b64_akia):
        b_ev = _complete_bundle()
        b_ev["evidence_items"][0] = qgh.build_evidence_record(
            evidence_id="ev-1", run_id="run-qgh-complete", sub_question_id="subq-1", source_id="peer-1",
            summary_text=f"Evidence record noting {tok} inline.",
            confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200,
            recorded_at_utc=T_2,
        )
        rep = qgh.evaluate_query_gap_honesty(**b_ev)
        assert rep["verdict"] == "blocked_query_gap_violation", tok
        assert "secret_shaped_content_refused" in rep["refusals"], tok
        kg = qgh.export_query_gap_kg_triples(rep, verify_source=b_ev)
        p_hub = qgh.project_to_portal_hub(rep, verify_source=b_ev)
        p_gw = qgh.project_to_model_gateway(rep, verify_source=b_ev)
        p_pc = qgh.project_to_policy_compile(rep, verify_source=b_ev)
        for blob in (repr(rep), repr(kg), repr(p_hub), repr(p_gw), repr(p_pc)):
            assert tok not in blob
            assert ghp_tok not in blob
            assert akia_tok not in blob

    # Secret inside declared_label / declared_scope refused and redacted.
    for field, val in (("declared_label", ghp_tok), ("declared_scope", akia_tok)):
        b_lbl = {**_complete_bundle(), field: val}
        rep_lbl = qgh.evaluate_query_gap_honesty(**b_lbl)
        assert rep_lbl["verdict"] == "blocked_query_gap_violation"
        assert "secret_shaped_content_refused" in rep_lbl["refusals"]
        assert val not in repr(rep_lbl)
        assert val not in repr(qgh.export_query_gap_kg_triples(rep_lbl, verify_source=b_lbl))

    # Benign controls: substantive prose and non-credential identifiers still pass & export.
    for non_secret in (
        "Architecture specification INV-2026-00142 aligns with RFC-9110.",
        "Release marker v2.4.1-rc3 verified for node-edge-04 in Asia pacific region reports.",
        "Reference tag ref-alpha-02 with short marker ghp_ref and AKIA_SHORT noted.",
        "doc_ref_alpha_2026",
    ):
        assert ssg.scan_secret_shapes(non_secret) == [], non_secret
    for benign in (
        "Primary architecture document inv-2026-00142 confirms contract baseline for Case-A.",
        "Subject-1 verifies doc-2026-04 contract status from sealed node-edge-04 records.",
    ):
        assert ssg.scan_secret_shapes(benign) == [], benign
        b_ok = _complete_bundle()
        b_ok["evidence_items"][0] = qgh.build_evidence_record(
            evidence_id="ev-1", run_id="run-qgh-complete", sub_question_id="subq-1", source_id="peer-1",
            summary_text=benign,
            confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200,
            recorded_at_utc=T_2,
        )
        rep_ok = qgh.evaluate_query_gap_honesty(**b_ok)
        assert rep_ok["verdict"] == "query_gap_complete_verified", benign
        assert qgh.export_query_gap_kg_triples(rep_ok, verify_source=b_ok)["export_verification"] == "source_rederived"


def test_item0_synthadoc8_secret_shapes_and_benign_lookalikes() -> None:
    from _compose import secret_shape_guard as ssg

    for tok, expected_cls in (
        ("glpat-" + "AbCdEf1234567890", "gitlab_token"),
        ("pypi-" + "AgEIcHlwaS5vcmc123456", "pypi_token"),
        ("SG." + "AbCdEf123456" + "." + "ZyXwVu987654", "sendgrid_key"),
        ("akia" + "iosfodnn7testkey", "aws_access_key"),
    ):
        assert expected_cls in ssg.scan_secret_shapes(tok), tok
        b = _complete_bundle()
        b["evidence_items"][0] = qgh.build_evidence_record(
            evidence_id="ev-1", run_id="run-qgh-complete", sub_question_id="subq-1", source_id="peer-1",
            summary_text=f"Summary carrying {tok} inline.",
            confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200,
            recorded_at_utc=T_2,
        )
        rep = qgh.evaluate_query_gap_honesty(**b)
        assert rep["verdict"] == "blocked_query_gap_violation", tok
        assert "secret_shaped_content_refused" in rep["refusals"], tok
        assert tok not in repr(rep)
        assert tok not in repr(qgh.export_query_gap_kg_triples(rep, verify_source=b))

    assert ssg.scan_secret_shapes("glpat-doc pypi-index SG.short akia-note") == []
