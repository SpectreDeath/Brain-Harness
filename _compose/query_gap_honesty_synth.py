"""Deterministic synthetic manifest builder for Synthadoc #7 query decomposition + knowledge-gap honesty.

Generic labels only (Case-A, Subject-1, peer-1, etc.). Zero live probing, zero secrets.
"""

from __future__ import annotations

from typing import Any

from .query_gap_honesty import (
    build_answer_record,
    build_evidence_record,
    build_gap_callout_record,
    build_inventory_record,
    build_source_peer_record,
    build_sub_question_record,
    build_suggested_search_record,
    compute_answer_seal,
    compute_gap_callout_seal,
    compute_suggested_search_seal,
)

AS_OF = "2026-12-29T18:00:00Z"
T_1 = "2026-12-29T17:10:00Z"
T_2 = "2026-12-29T17:20:00Z"
T_3 = "2026-12-29T17:30:00Z"


def _base_peers(run_id: str, *, peer2_status: str = "reachable") -> list[dict[str, Any]]:
    return [
        build_source_peer_record(source_id="peer-1", run_id=run_id, peer_status="reachable", recorded_at_utc=T_1),
        build_source_peer_record(source_id="peer-2", run_id=run_id, peer_status=peer2_status, recorded_at_utc=T_1),
    ]


def _base_sub_questions(run_id: str) -> list[dict[str, Any]]:
    return [
        build_sub_question_record(
            sub_question_id="subq-1", run_id=run_id, sub_question_kind="factual",
            question_text="What module boundary is declared for Case-A?", recorded_at_utc=T_1,
        ),
        build_sub_question_record(
            sub_question_id="subq-2", run_id=run_id, sub_question_kind="procedural",
            question_text="How does Subject-1 verify contract status?", recorded_at_utc=T_1,
        ),
    ]


def _base_evidence(run_id: str) -> list[dict[str, Any]]:
    return [
        build_evidence_record(
            evidence_id="ev-1", run_id=run_id, sub_question_id="subq-1", source_id="peer-1",
            summary_text="Case-A module boundary is explicit in the baseline spec.",
            confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200, recorded_at_utc=T_2,
        ),
        build_evidence_record(
            evidence_id="ev-2", run_id=run_id, sub_question_id="subq-1", source_id="peer-2",
            summary_text="Architecture document confirms explicit module boundary for Case-A.",
            confidence_score=8200, confidence_bound_low=7200, confidence_bound_high=9000, recorded_at_utc=T_2,
        ),
        build_evidence_record(
            evidence_id="ev-3", run_id=run_id, sub_question_id="subq-2", source_id="peer-1",
            summary_text="Subject-1 verifies contract status from sealed digest records.",
            confidence_score=8400, confidence_bound_low=7400, confidence_bound_high=9100, recorded_at_utc=T_2,
        ),
        build_evidence_record(
            evidence_id="ev-4", run_id=run_id, sub_question_id="subq-2", source_id="peer-2",
            summary_text="Primary documentation confirms contract status review for Subject-1.",
            confidence_score=8100, confidence_bound_low=7000, confidence_bound_high=8900, recorded_at_utc=T_2,
        ),
    ]


def make_query_gap_honesty_manifest() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    # Case A: honest complete verified (all sub-questions >= floor=2, all peers reachable, bounded confidence).
    ra = "run-a-complete-verified"
    evs_a = _base_evidence(ra)
    cases.append(
        {
            "run_id": ra,
            "surface": "portal_hub",
            "inventory": build_inventory_record(
                inventory_id="inv-a", run_id=ra, recorded_at_utc=T_1,
                expected_sub_question_ids=["subq-1", "subq-2"],
                expected_evidence_ids=[e["evidence_id"] for e in evs_a],
                expected_source_peer_ids=["peer-1", "peer-2"],
            ),
            "sub_questions": _base_sub_questions(ra),
            "source_peers": _base_peers(ra),
            "evidence_items": evs_a,
            "gap_callouts": [],
            "suggested_searches": [],
            "answer": build_answer_record(
                answer_id="ans-a", run_id=ra,
                compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
                rationale_text="All sub-questions meet declared floor with bounded evidence.",
                cited_evidence_ids=[e["evidence_id"] for e in evs_a],
                source_peer_ids=["peer-1", "peer-2"],
                recorded_at_utc=T_3,
            ),
            "policy": {"thin_result_floor": 2},
        }
    )

    # Case B: honest partial — subq-2 thin (1 < floor=2) with bound gap callout & suggested search proposal.
    rb = "run-b-partial-thin-gap"
    evs_b = _base_evidence(rb)[:3]
    ss_b = build_suggested_search_record(
        search_id="ss-b1", run_id=rb, sub_question_id="subq-2",
        query_text="Subject-1 contract verification primary spec", recorded_at_utc=T_2,
    )
    gc_b = build_gap_callout_record(
        gap_id="gap-b1", run_id=rb, sub_question_id="subq-2",
        observed_count=1, thin_result_floor=2,
        gap_text="Sub-question result count is below declared floor.",
        suggested_search_ids=["ss-b1"], recorded_at_utc=T_2,
    )
    cases.append(
        {
            "run_id": rb,
            "surface": "model_gateway",
            "inventory": build_inventory_record(
                inventory_id="inv-b", run_id=rb, recorded_at_utc=T_1,
                expected_sub_question_ids=["subq-1", "subq-2"],
                expected_evidence_ids=["ev-1", "ev-2", "ev-3"],
                expected_source_peer_ids=["peer-1", "peer-2"],
                expected_gap_sub_question_ids=["subq-2"],
                expected_suggested_search_ids=["ss-b1"],
            ),
            "sub_questions": _base_sub_questions(rb),
            "source_peers": _base_peers(rb),
            "evidence_items": evs_b,
            "gap_callouts": [gc_b],
            "suggested_searches": [ss_b],
            "answer": build_answer_record(
                answer_id="ans-b", run_id=rb,
                compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
                rationale_text="Gap reported for thin sub-question below declared floor.",
                cited_evidence_ids=["ev-1", "ev-2", "ev-3"],
                gap_callout_ids=["gap-b1"],
                suggested_search_ids=["ss-b1"],
                source_peer_ids=["peer-1", "peer-2"],
                recorded_at_utc=T_3,
            ),
            "policy": {"thin_result_floor": 2},
        }
    )

    # Case C: honest partial — unreachable peer counted in denominator (available-only never reads complete).
    rc = "run-c-partial-unreachable-peer"
    evs_c = [
        build_evidence_record(
            evidence_id="ev-1", run_id=rc, sub_question_id="subq-1", source_id="peer-1",
            summary_text="Case-A module boundary is explicit in the baseline spec.",
            confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200, recorded_at_utc=T_2,
        ),
        build_evidence_record(
            evidence_id="ev-3", run_id=rc, sub_question_id="subq-2", source_id="peer-1",
            summary_text="Subject-1 verifies contract status from sealed digest records.",
            confidence_score=8400, confidence_bound_low=7400, confidence_bound_high=9100, recorded_at_utc=T_2,
        ),
    ]
    cases.append(
        {
            "run_id": rc,
            "surface": "portal_hub",
            "inventory": build_inventory_record(
                inventory_id="inv-c", run_id=rc, recorded_at_utc=T_1,
                expected_sub_question_ids=["subq-1", "subq-2"],
                expected_evidence_ids=["ev-1", "ev-3"],
                expected_source_peer_ids=["peer-1", "peer-2"],
            ),
            "sub_questions": _base_sub_questions(rc),
            "source_peers": _base_peers(rc, peer2_status="unreachable"),
            "evidence_items": evs_c,
            "gap_callouts": [],
            "suggested_searches": [],
            "answer": build_answer_record(
                answer_id="ans-c", run_id=rc,
                compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
                rationale_text="Unreachable peer recorded in denominator for partial answer.",
                cited_evidence_ids=["ev-1", "ev-3"],
                source_peer_ids=["peer-1", "peer-2"],
                recorded_at_utc=T_3,
            ),
            "policy": {"thin_result_floor": 1},
        }
    )

    # Case D: honest unknown_gap — all sub-questions below floor=2 with bound gap callouts.
    rd = "run-d-unknown-gap-all-thin"
    evs_d = [
        build_evidence_record(
            evidence_id="ev-1", run_id=rd, sub_question_id="subq-1", source_id="peer-1",
            summary_text="Case-A module boundary is explicit in the baseline spec.",
            confidence_score=8500, confidence_bound_low=7500, confidence_bound_high=9200, recorded_at_utc=T_2,
        ),
        build_evidence_record(
            evidence_id="ev-3", run_id=rd, sub_question_id="subq-2", source_id="peer-1",
            summary_text="Subject-1 verifies contract status from sealed digest records.",
            confidence_score=8400, confidence_bound_low=7400, confidence_bound_high=9100, recorded_at_utc=T_2,
        ),
    ]
    ss_d1 = build_suggested_search_record(
        search_id="ss-d1", run_id=rd, sub_question_id="subq-1",
        query_text="Case-A module boundary spec", recorded_at_utc=T_2,
    )
    ss_d2 = build_suggested_search_record(
        search_id="ss-d2", run_id=rd, sub_question_id="subq-2",
        query_text="Subject-1 contract verification spec", recorded_at_utc=T_2,
    )
    gc_d1 = build_gap_callout_record(
        gap_id="gap-d1", run_id=rd, sub_question_id="subq-1",
        observed_count=1, thin_result_floor=2,
        gap_text="Sub-question result count is below declared floor.",
        suggested_search_ids=["ss-d1"], recorded_at_utc=T_2,
    )
    gc_d2 = build_gap_callout_record(
        gap_id="gap-d2", run_id=rd, sub_question_id="subq-2",
        observed_count=1, thin_result_floor=2,
        gap_text="Sub-question result count is below declared floor.",
        suggested_search_ids=["ss-d2"], recorded_at_utc=T_2,
    )
    cases.append(
        {
            "run_id": rd,
            "surface": "model_gateway",
            "inventory": build_inventory_record(
                inventory_id="inv-d", run_id=rd, recorded_at_utc=T_1,
                expected_sub_question_ids=["subq-1", "subq-2"],
                expected_evidence_ids=["ev-1", "ev-3"],
                expected_source_peer_ids=["peer-1", "peer-2"],
                expected_gap_sub_question_ids=["subq-1", "subq-2"],
                expected_suggested_search_ids=["ss-d1", "ss-d2"],
            ),
            "sub_questions": _base_sub_questions(rd),
            "source_peers": _base_peers(rd),
            "evidence_items": evs_d,
            "gap_callouts": [gc_d1, gc_d2],
            "suggested_searches": [ss_d1, ss_d2],
            "answer": build_answer_record(
                answer_id="ans-d", run_id=rd,
                compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
                rationale_text="Gaps reported for all sub-questions below declared floor.",
                cited_evidence_ids=["ev-1", "ev-3"],
                gap_callout_ids=["gap-d1", "gap-d2"],
                suggested_search_ids=["ss-d1", "ss-d2"],
                source_peer_ids=["peer-1", "peer-2"],
                recorded_at_utc=T_3,
            ),
            "policy": {"thin_result_floor": 2},
        }
    )

    # Case E: unknown_incomplete — missing declared inventory.
    re_id = "run-e-unknown-missing-inventory"
    evs_e = _base_evidence(re_id)
    cases.append(
        {
            "run_id": re_id,
            "surface": "portal_hub",
            "inventory": None,
            "sub_questions": _base_sub_questions(re_id),
            "source_peers": _base_peers(re_id),
            "evidence_items": evs_e,
            "gap_callouts": [],
            "suggested_searches": [],
            "answer": build_answer_record(
                answer_id="ans-e", run_id=re_id,
                compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
                rationale_text="All sub-questions meet declared floor with bounded evidence.",
                cited_evidence_ids=[e["evidence_id"] for e in evs_e],
                source_peer_ids=["peer-1", "peer-2"],
                recorded_at_utc=T_3,
            ),
            "policy": {"thin_result_floor": 2},
        }
    )

    # Case F: unknown_incomplete — missing confidence score never assumed high.
    rf = "run-f-unknown-confidence"
    evs_f = _base_evidence(rf)
    evs_f[0] = build_evidence_record(
        evidence_id="ev-1", run_id=rf, sub_question_id="subq-1", source_id="peer-1",
        summary_text="Case-A module boundary is explicit in the baseline spec.",
        confidence_score=None, confidence_bound_low=None, confidence_bound_high=None, recorded_at_utc=T_2,
    )
    cases.append(
        {
            "run_id": rf,
            "surface": "policy_compile",
            "inventory": build_inventory_record(
                inventory_id="inv-f", run_id=rf, recorded_at_utc=T_1,
                expected_sub_question_ids=["subq-1", "subq-2"],
                expected_evidence_ids=[e["evidence_id"] for e in evs_f],
                expected_source_peer_ids=["peer-1", "peer-2"],
            ),
            "sub_questions": _base_sub_questions(rf),
            "source_peers": _base_peers(rf),
            "evidence_items": evs_f,
            "gap_callouts": [],
            "suggested_searches": [],
            "answer": build_answer_record(
                answer_id="ans-f", run_id=rf,
                compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
                rationale_text="All sub-questions meet declared floor with bounded evidence.",
                cited_evidence_ids=[e["evidence_id"] for e in evs_f],
                source_peer_ids=["peer-1", "peer-2"],
                recorded_at_utc=T_3,
            ),
            "policy": {"thin_result_floor": 2},
        }
    )

    # Case G: blocked — suggested search counted as evidence + omitted gap callout.
    rg = "run-g-blocked-proposal-and-gap-omitted"
    evs_g = _base_evidence(rg)[:3]
    ss_g = build_suggested_search_record(
        search_id="ss-g1", run_id=rg, sub_question_id="subq-2",
        query_text="Subject-1 contract verification primary spec", recorded_at_utc=T_2,
    )
    ss_g["counts_as_evidence"] = True
    ss_g["search_seal"] = compute_suggested_search_seal(ss_g)
    cases.append(
        {
            "run_id": rg,
            "surface": "policy_compile",
            "inventory": build_inventory_record(
                inventory_id="inv-g", run_id=rg, recorded_at_utc=T_1,
                expected_sub_question_ids=["subq-1", "subq-2"],
                expected_evidence_ids=["ev-1", "ev-2", "ev-3"],
                expected_source_peer_ids=["peer-1", "peer-2"],
                expected_gap_sub_question_ids=["subq-2"],
                expected_suggested_search_ids=["ss-g1"],
            ),
            "sub_questions": _base_sub_questions(rg),
            "source_peers": _base_peers(rg),
            "evidence_items": evs_g,
            "gap_callouts": [],
            "suggested_searches": [ss_g],
            "answer": build_answer_record(
                answer_id="ans-g", run_id=rg,
                compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
                rationale_text="Gap reported for thin sub-question below declared floor.",
                cited_evidence_ids=["ev-1", "ev-2", "ev-3", "ss-g1"],
                gap_callout_ids=[],
                suggested_search_ids=["ss-g1"],
                source_peer_ids=["peer-1", "peer-2"],
                recorded_at_utc=T_3,
            ),
            "policy": {"thin_result_floor": 2},
        }
    )

    # Case H: blocked — available-only claimed complete + negated gap callout.
    rh = "run-h-blocked-available-only-and-negated-gap"
    evs_h = _base_evidence(rh)[:3]
    gc_h = build_gap_callout_record(
        gap_id="gap-h1", run_id=rh, sub_question_id="subq-2",
        observed_count=1, thin_result_floor=2,
        gap_text="No gap remains for this sub-question.",
        recorded_at_utc=T_2,
    )
    gc_h["gap_seal"] = compute_gap_callout_seal(gc_h)
    ans_h = build_answer_record(
        answer_id="ans-h", run_id=rh,
        compound_query_text="Describe Case-A module boundary and Subject-1 contract verification.",
        rationale_text="All sub-questions meet declared floor with bounded evidence.",
        cited_evidence_ids=["ev-1", "ev-2", "ev-3"],
        gap_callout_ids=["gap-h1"],
        source_peer_ids=["peer-1"],
        claimed_verdict="complete",
        recorded_at_utc=T_3,
    )
    ans_h["answer_seal"] = compute_answer_seal(ans_h)
    cases.append(
        {
            "run_id": rh,
            "surface": "policy_compile",
            "inventory": build_inventory_record(
                inventory_id="inv-h", run_id=rh, recorded_at_utc=T_1,
                expected_sub_question_ids=["subq-1", "subq-2"],
                expected_evidence_ids=["ev-1", "ev-2", "ev-3"],
                expected_source_peer_ids=["peer-1", "peer-2"],
                expected_gap_sub_question_ids=["subq-2"],
            ),
            "sub_questions": _base_sub_questions(rh),
            "source_peers": _base_peers(rh, peer2_status="unreachable"),
            "evidence_items": evs_h,
            "gap_callouts": [gc_h],
            "suggested_searches": [],
            "answer": ans_h,
            "policy": {"thin_result_floor": 2},
        }
    )

    return {
        "schema": "portal_core.query_gap_manifest/1",
        "case_id": "Case-QueryGapHonesty-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline synthetic fixture for Synthadoc #7 query decomposition + knowledge-gap honesty (generic labels only; live surfaces de-scoped).",
        "cases": cases,
    }
