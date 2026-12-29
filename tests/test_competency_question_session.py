"""Core tests for Onto #4: Competency-question elicitation session ledger.

Covers:
- Benign controls: complete 5-class session, resumed session lineage, shuffle determinism,
  boundary-at-floor budget (5/5 all answered cleanly), partial (missing class / explicit gap),
  budget-exhausted with remaining denominator, unknown empty/no-gaps, blocked rules-only.
- Full negative-test matrix: missing/empty/null, type coercion (string-bool, bool-as-int,
  float/NaN/Infinity, negative/zero/huge 10**400, bad timestamps/ids), label trust,
  forgery/replay (post-seal edits, re-sealed verdict flips, no-source internal cross-check,
  cross-session replay, stale audit presented current), denominator abuse, tailored abuse,
  policy flips, secret/identifier hygiene.
- 8-inventory completeness probes (questions, question_classes, answers, model_elements,
  gaps, unknown_questions, budgets, sessions), empty gap set never 'no gaps', label-only
  unverified, out-of-inventory, weakening vs reference, duplicate/ghost padding deduped.
- Metamorphic surface-form probes (meaning-preserving case/whitespace/punct/ordering/
  CURIE-IRI; meaning-inverting answered<->unanswered, bound<->gap, positive<->negative,
  temporal before<->after, authorized<->unauthorized, negation insert/remove/move,
  role swap subject<->object, scope move subset<->whole).
- Held-out closed-set polarity probes (hedged/minimized/modal/encoded/unseen modifiers
  never read clean/answered/complete).
"""

from __future__ import annotations

import base64
import copy
import random
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import competency_question_session as cqs  # noqa: E402

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
T_3 = "2026-12-29T12:10:00Z"
AS_OF = "2026-12-29T12:30:00Z"


def _rebind_inventory(bundle: dict, *, expected_max_budget: int | None = None) -> None:
    sid = bundle["session_id"]
    bundle["inventory"] = cqs.build_inventory_record(
        inventory_id="inv-1",
        session_id=sid,
        recorded_at_utc=T_1,
        expected_question_ids=[q["question_id"] for q in bundle["questions"]],
        expected_question_classes=sorted({c["question_class"] for c in bundle["question_classes"]}),
        expected_answer_ids=[a["answer_id"] for a in bundle["answers"]],
        expected_element_ids=[e["element_id"] for e in bundle["model_elements"]],
        expected_gap_ids=[g["gap_id"] for g in bundle["gaps"]],
        expected_unknown_ids=[u["unknown_id"] for u in bundle["unknown_questions"]],
        expected_budget_ids=[b["budget_id"] for b in bundle["budgets"]],
        expected_session_ids=[s["session_id"] for s in bundle["sessions"]],
        expected_max_budget=expected_max_budget,
    )


def _complete_bundle(*, session_id: str = "sess-a", max_questions: int = 10) -> dict:
    elements = [
        cqs.build_element_record(
            element_id="term-agent",
            session_id=session_id,
            element_kind="term",
            iri="https://schema.org/Thing",
            label="Agent",
            definition="An entity capable of performing bounded domain actions.",
            recorded_at_utc=T_1,
        ),
        cqs.build_element_record(
            element_id="term-person",
            session_id=session_id,
            element_kind="term",
            iri="https://schema.org/Person",
            label="Person",
            definition="A human individual represented in domain records.",
            recorded_at_utc=T_1,
        ),
        cqs.build_element_record(
            element_id="rel-acts-as",
            session_id=session_id,
            element_kind="relation",
            iri="urn:onto:acts-as",
            label="ActsAs",
            definition="Relation connecting a person entity to an agent role.",
            domain_ref="term-person",
            range_ref="term-agent",
            recorded_at_utc=T_1,
        ),
        cqs.build_element_record(
            element_id="con-unique-id",
            session_id=session_id,
            element_kind="constraint",
            iri="urn:onto:unique-id",
            label="UniqueId",
            definition="Unique identifier constraint required for valid person records.",
            domain_ref="term-person",
            recorded_at_utc=T_1,
        ),
    ]
    questions = [
        cqs.build_question_record(
            question_id="cq-pos-1",
            session_id=session_id,
            question_class="positive",
            question_text="Does Person link to Agent in declared model?",
            subject_ref="term-person",
            object_ref="term-agent",
            expected_element_ids=["term-person", "rel-acts-as"],
            recorded_at_utc=T_1,
        ),
        cqs.build_question_record(
            question_id="cq-neg-1",
            session_id=session_id,
            question_class="negative",
            question_text="Are duplicate identifier records rejected by UniqueId?",
            subject_ref="term-person",
            object_ref="con-unique-id",
            expected_element_ids=["con-unique-id"],
            recorded_at_utc=T_1,
        ),
        cqs.build_question_record(
            question_id="cq-tmp-1",
            session_id=session_id,
            question_class="temporal",
            question_text="Must provenance record precede instance validation check?",
            subject_ref="term-person",
            object_ref="con-unique-id",
            temporal_order="before",
            expected_element_ids=["con-unique-id"],
            recorded_at_utc=T_1,
        ),
        cqs.build_question_record(
            question_id="cq-prv-1",
            session_id=session_id,
            question_class="provenance",
            question_text="Is each Person record bound to primary source provenance?",
            subject_ref="term-person",
            object_ref="term-agent",
            expected_element_ids=["term-person"],
            recorded_at_utc=T_1,
        ),
        cqs.build_question_record(
            question_id="cq-aut-1",
            session_id=session_id,
            question_class="authorization",
            question_text="Is Agent authorized to perform bounded domain actions?",
            subject_ref="term-agent",
            object_ref="term-person",
            expected_auth_state="authorized",
            expected_element_ids=["term-agent"],
            recorded_at_utc=T_1,
        ),
    ]
    qclasses = [
        cqs.build_class_record(
            class_entry_id=f"qcls-{q['question_class']}",
            session_id=session_id,
            question_class=q["question_class"],
            accounted=True,
            question_ids=[q["question_id"]],
            recorded_at_utc=T_1,
        )
        for q in questions
    ]
    answers = [
        cqs.build_answer_record(
            answer_id="ans-pos-1",
            session_id=session_id,
            question_id="cq-pos-1",
            answer_status="answered",
            answer_text="Answer bound to declared model elements and verified.",
            bound_element_ids=["term-person", "rel-acts-as"],
            subject_ref="term-person",
            object_ref="term-agent",
            recorded_at_utc=T_2,
        ),
        cqs.build_answer_record(
            answer_id="ans-neg-1",
            session_id=session_id,
            question_id="cq-neg-1",
            answer_status="answered",
            answer_text="Constraint bound and verified for unique declared element records.",
            bound_element_ids=["con-unique-id"],
            subject_ref="term-person",
            object_ref="con-unique-id",
            recorded_at_utc=T_2,
        ),
        cqs.build_answer_record(
            answer_id="ans-tmp-1",
            session_id=session_id,
            question_id="cq-tmp-1",
            answer_status="answered",
            answer_text="Temporal ordering confirmed before validation check.",
            bound_element_ids=["con-unique-id"],
            subject_ref="term-person",
            object_ref="con-unique-id",
            temporal_order="before",
            recorded_at_utc=T_2,
        ),
        cqs.build_answer_record(
            answer_id="ans-prv-1",
            session_id=session_id,
            question_id="cq-prv-1",
            answer_status="answered",
            answer_text="Provenance bound to declared element and verified.",
            bound_element_ids=["term-person"],
            subject_ref="term-person",
            object_ref="term-agent",
            recorded_at_utc=T_2,
        ),
        cqs.build_answer_record(
            answer_id="ans-aut-1",
            session_id=session_id,
            question_id="cq-aut-1",
            answer_status="answered",
            answer_text="Authorization confirmed valid for declared model element.",
            bound_element_ids=["term-agent"],
            subject_ref="term-agent",
            object_ref="term-person",
            authorization_state="authorized",
            recorded_at_utc=T_2,
        ),
    ]
    sessions = [
        cqs.build_session_record(
            session_id=session_id,
            parent_session_id=None,
            session_seq=1,
            status="complete",
            question_ids=[q["question_id"] for q in questions],
            started_at_utc=T_1,
            updated_at_utc=T_2,
            recorded_at_utc=T_2,
        ),
    ]
    budgets = [
        cqs.build_budget_record(
            budget_id="bud-1",
            session_id=session_id,
            max_questions=max_questions,
            consumed_questions=len(questions),
            recorded_at_utc=T_2,
        ),
    ]
    bundle = {
        "session_id": session_id,
        "as_of_utc": AS_OF,
        "ontology_record_kind": "ontology_data",
        "rule_ids": ["rule-edge-1"],
        "sessions": sessions,
        "model_elements": elements,
        "questions": questions,
        "question_classes": qclasses,
        "answers": answers,
        "gaps": [],
        "unknown_questions": [],
        "budgets": budgets,
    }
    _rebind_inventory(bundle, expected_max_budget=max_questions)
    return bundle


def test_benign_complete_resume_shuffle_budget_floor_and_partial() -> None:
    b = _complete_bundle()
    rep = cqs.evaluate_competency_question_session(**b)
    assert rep["verdict"] == "cqs_complete_verified"
    assert rep["coverage_denominator"]["total_questions"] == 5
    assert rep["coverage_denominator"]["covered_questions"] == 5
    assert rep["coverage_denominator"]["coverage_pct"] == 100
    assert rep["coverage_denominator"]["accounted_class_count"] == 5
    assert rep["missing_question_classes"] == []
    assert rep["absence_claimable"] is False

    # Shuffled input produces identical verdict and seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(42)
    for k in ("questions", "question_classes", "model_elements", "answers"):
        rng.shuffle(b_shuf[k])
    rep_shuf = cqs.evaluate_competency_question_session(**b_shuf)
    assert rep_shuf["verdict"] == rep["verdict"]
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]

    # Boundary-at-floor budget: max_questions=5, consumed=5, all answered cleanly -> complete.
    b_floor = _complete_bundle(max_questions=5)
    rep_floor = cqs.evaluate_competency_question_session(**b_floor)
    assert rep_floor["verdict"] == "cqs_complete_verified"
    assert rep_floor["budget_exhausted"] is True
    assert cqs.verify_cqs_report(rep_floor, verify_source=b_floor)["source_binding_verified"] is True

    # Honest resumed session lineage (seq 2 preserves parent questions).
    b_res = _complete_bundle(session_id="sess-b-1")
    b_res["sessions"].append(
        cqs.build_session_record(
            session_id="sess-b-2",
            parent_session_id="sess-b-1",
            session_seq=2,
            status="resumed",
            question_ids=[q["question_id"] for q in b_res["questions"]],
            started_at_utc=T_2,
            updated_at_utc=T_3,
            recorded_at_utc=T_3,
        )
    )
    b_res["session_id"] = "sess-b-2"
    _rebind_inventory(b_res, expected_max_budget=10)
    rep_res = cqs.evaluate_competency_question_session(**b_res)
    assert rep_res["verdict"] == "cqs_complete_verified"

    # Honest partial: missing authorization class -> cqs_partial.
    b_mc = _complete_bundle()
    b_mc["questions"] = [q for q in b_mc["questions"] if q["question_class"] != "authorization"]
    b_mc["question_classes"] = [c for c in b_mc["question_classes"] if c["question_class"] != "authorization"]
    b_mc["answers"] = [a for a in b_mc["answers"] if a["question_id"] != "cq-aut-1"]
    b_mc["sessions"][0]["question_ids"] = [q["question_id"] for q in b_mc["questions"]]
    b_mc["sessions"][0]["session_seal"] = cqs.compute_session_seal(b_mc["sessions"][0])
    b_mc["budgets"][0] = cqs.build_budget_record(
        budget_id="bud-1", session_id=b_mc["session_id"], max_questions=10, consumed_questions=4, recorded_at_utc=T_2
    )
    _rebind_inventory(b_mc, expected_max_budget=10)
    rep_mc = cqs.evaluate_competency_question_session(**b_mc)
    assert rep_mc["verdict"] == "cqs_partial"
    assert rep_mc["missing_question_classes"] == ["authorization"]

    # Budget exhausted with open gap -> cqs_partial_budget_exhausted (never complete).
    b_ex = _complete_bundle(max_questions=5)
    b_ex["gaps"] = [
        cqs.build_gap_record(
            gap_id="gap-1", session_id=b_ex["session_id"], question_id="cq-aut-1",
            gap_kind="missing_element",
            reason_text="Declared gap recorded for missing model element binding.",
            recorded_at_utc=T_2,
        )
    ]
    b_ex["answers"][4] = cqs.build_answer_record(
        answer_id="ans-aut-1", session_id=b_ex["session_id"], question_id="cq-aut-1",
        answer_status="gap", answer_text="Explicit gap recorded in session ledger.",
        bound_element_ids=[], gap_id="gap-1", recorded_at_utc=T_2,
    )
    _rebind_inventory(b_ex, expected_max_budget=5)
    rep_ex = cqs.evaluate_competency_question_session(**b_ex)
    assert rep_ex["verdict"] == "cqs_partial_budget_exhausted"
    assert rep_ex["budget_exhausted"] is True
    assert rep_ex["coverage_denominator"]["covered_questions"] == 4
    assert rep_ex["coverage_denominator"]["total_questions"] == 5


def test_missing_empty_null_type_coercion_and_policy_flips() -> None:
    # No input -> unknown_empty_session (never fabricated pass).
    rep_none = cqs.evaluate_competency_question_session()
    assert rep_none["verdict"] in ("unknown_empty_session", "unknown_incomplete")
    assert rep_none["absence_claimable"] is False

    # Empty gap/unknown set on claimed complete session without inventory -> unknown_unverified_no_gaps.
    rep_ng = cqs.evaluate_competency_question_session(
        sessions=[], questions=[], question_classes=[], model_elements=[],
        answers=[], gaps=[], unknown_questions=[], budgets=[], no_gaps_claimed=True,
    )
    assert rep_ng["verdict"] == "unknown_unverified_no_gaps"

    # Label-only inventory unverified.
    b_lo = _complete_bundle()
    b_lo["questions"] = []
    b_lo["answers"] = []
    b_lo["question_classes"] = []
    b_lo["sessions"][0]["question_ids"] = []
    b_lo["sessions"][0]["session_seal"] = cqs.compute_session_seal(b_lo["sessions"][0])
    b_lo["budgets"][0] = cqs.build_budget_record(
        budget_id="bud-1", session_id=b_lo["session_id"], max_questions=5, consumed_questions=0, recorded_at_utc=T_2
    )
    b_lo["inventory"] = cqs.build_inventory_record(
        inventory_id="inv-1", session_id=b_lo["session_id"], recorded_at_utc=T_1,
        expected_question_ids=[], expected_question_classes=[],
        inventory_label="all_answered",
    )
    assert cqs.evaluate_competency_question_session(**b_lo)["verdict"] in ("unknown_unverified_no_gaps", "unknown_empty_session", "blocked_cqs_violation")

    # Strict type coercion rejections.
    for bad_pol in (
        {**cqs.DEFAULT_POLICY, "require_element_binding": "false"},
        {**cqs.DEFAULT_POLICY, "require_element_binding": None},
        {**cqs.DEFAULT_POLICY, "allow_answer_by_label": True},
        {**cqs.DEFAULT_POLICY, "allow_rules_only_ontology": True},
        {**cqs.DEFAULT_POLICY, "allow_unreconciled_no_gaps": True},
        {**cqs.DEFAULT_POLICY, "allow_budget_overrun": True},
        {**cqs.DEFAULT_POLICY, "min_questions": 0},
        {**cqs.DEFAULT_POLICY, "min_questions": True},
        {**cqs.DEFAULT_POLICY, "min_questions": 1.5},
        {**cqs.DEFAULT_POLICY, "min_questions": 10**400},
        {**cqs.DEFAULT_POLICY, "min_coverage_pct": 0},
        {**cqs.DEFAULT_POLICY, "min_coverage_pct": None},
        {**cqs.DEFAULT_POLICY, "unknown_bypass_key": True},
    ):
        with pytest.raises(cqs.CompetencySessionFailure):
            cqs.evaluate_competency_question_session(**_complete_bundle(), policy=bad_pol)

    # strict_loads rejects duplicate keys and NaN/Infinity.
    with pytest.raises(cqs.CompetencySessionFailure, match="duplicate_key"):
        cqs.strict_loads('{"a": 1, "a": 2}')
    for bad_tok in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(cqs.CompetencySessionFailure, match="type_error"):
            cqs.strict_loads(f'{{"x": {bad_tok}}}')

    # Bad timestamps and IDs raise.
    with pytest.raises(cqs.CompetencySessionFailure, match="timestamp_error"):
        cqs.parse_iso_utc("2026-12-29", "ts")
    with pytest.raises(cqs.CompetencySessionFailure, match="value_error"):
        cqs.build_gap_record(
            gap_id="bad id!", session_id="sess-a", question_id="cq-1", recorded_at_utc=T_1
        )


def test_inventory_completeness_weakening_duplicates_budget_and_rules_only() -> None:
    # Rules-only ontology malformed and refused.
    b_ro = _complete_bundle()
    b_ro["ontology_record_kind"] = "rules_only"
    assert "rules_only_ontology_malformed_refused" in cqs.evaluate_competency_question_session(**b_ro)["refusals"]

    b_ro2 = _complete_bundle()
    b_ro2["model_elements"] = [e for e in b_ro2["model_elements"] if e["element_kind"] != "term"]
    assert "rules_only_ontology_malformed_refused" in cqs.evaluate_competency_question_session(**b_ro2)["refusals"]

    # Weakening vs reference_inventory (dropped question / class / budget shrunk).
    b_wk = _complete_bundle()
    ref_inv = copy.deepcopy(b_wk["inventory"])
    b_wk["questions"] = b_wk["questions"][:-1]
    b_wk["answers"] = b_wk["answers"][:-1]
    b_wk["question_classes"] = b_wk["question_classes"][:-1]
    b_wk["budgets"][0] = cqs.build_budget_record(
        budget_id="bud-1", session_id=b_wk["session_id"], max_questions=6, consumed_questions=4, recorded_at_utc=T_2
    )
    _rebind_inventory(b_wk, expected_max_budget=6)
    rep_wk = cqs.evaluate_competency_question_session(**b_wk, reference_inventory=ref_inv)
    assert rep_wk["verdict"] == "blocked_cqs_violation"
    assert "inventory_weakened_dropped_questions_refused" in rep_wk["refusals"]
    assert "inventory_weakened_dropped_classes_refused" in rep_wk["refusals"]
    assert "budget_denominator_weakened_refused" in rep_wk["refusals"]

    # Duplicate question / answer padding deduped & refused.
    b_dq = _complete_bundle()
    b_dq["questions"].append(copy.deepcopy(b_dq["questions"][0]))
    rep_dq = cqs.evaluate_competency_question_session(**b_dq)
    assert rep_dq["verdict"] == "blocked_cqs_violation"
    assert "duplicate_question_refused" in rep_dq["refusals"]
    assert rep_dq["coverage_denominator"]["total_questions"] == 5

    # Whole-scope claim without reference_inventory -> unknown_incomplete.
    b_ws = _complete_bundle()
    rep_ws = cqs.evaluate_competency_question_session(**b_ws, declared_scope="wholefleet")
    assert rep_ws["verdict"] == "unknown_incomplete"

    # Answer-by-label refused.
    b_lbl = _complete_bundle()
    b_lbl["answers"][0]["answered_by_label_only"] = True
    b_lbl["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_lbl["answers"][0])
    assert "answer_by_label_refused" in cqs.evaluate_competency_question_session(**b_lbl)["refusals"]

    # Budget mismatch / overrun / premature exhausted refused.
    b_bm = _complete_bundle()
    b_bm["budgets"][0]["consumed_questions"] = 2
    b_bm["budgets"][0]["budget_seal"] = cqs.compute_budget_seal(b_bm["budgets"][0])
    assert "budget_consumption_mismatch_refused" in cqs.evaluate_competency_question_session(**b_bm)["refusals"]

    b_bo = _complete_bundle(max_questions=4)
    assert "budget_exceeded_refused" in cqs.evaluate_competency_question_session(**b_bo)["refusals"]

    # Resumed session dropping parent questions -> refused.
    b_rd = _complete_bundle(session_id="sess-p-1")
    b_rd["sessions"].append(
        cqs.build_session_record(
            session_id="sess-p-2", parent_session_id="sess-p-1", session_seq=2,
            status="resumed", question_ids=["cq-pos-1"],
            started_at_utc=T_2, updated_at_utc=T_3, recorded_at_utc=T_3,
        )
    )
    b_rd["session_id"] = "sess-p-2"
    _rebind_inventory(b_rd, expected_max_budget=10)
    assert "session_resume_dropped_items_refused" in cqs.evaluate_competency_question_session(**b_rd)["refusals"]


def test_metamorphic_held_out_polarity_tamper_and_secrets() -> None:
    # Meaning-preserving case/whitespace/punct/CURIE variants preserve verdict.
    b_mp = _complete_bundle()
    b_mp["model_elements"][1]["iri"] = "  schema:Person  "
    b_mp["model_elements"][1]["label"] = "  PERSON! "
    b_mp["model_elements"][1]["element_seal"] = cqs.compute_element_seal(b_mp["model_elements"][1])
    assert cqs.evaluate_competency_question_session(**b_mp)["verdict"] == "cqs_complete_verified"

    # Meaning-inverting: negated answer, role swap, temporal before<->after, auth swap, removing binding.
    b_na = _complete_bundle()
    b_na["answers"][0]["answer_text"] = "Answer is not bound to model elements."
    b_na["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_na["answers"][0])
    rep_na = cqs.evaluate_competency_question_session(**b_na)
    assert rep_na["verdict"] == "blocked_cqs_violation"
    assert "negated_answer_refused" in rep_na["refusals"]

    b_rs = _complete_bundle()
    b_rs["answers"][0]["subject_ref"], b_rs["answers"][0]["object_ref"] = (
        b_rs["answers"][0]["object_ref"],
        b_rs["answers"][0]["subject_ref"],
    )
    b_rs["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_rs["answers"][0])
    assert "role_swap_contradiction_refused" in cqs.evaluate_competency_question_session(**b_rs)["refusals"]

    b_tm = _complete_bundle()
    b_tm["answers"][2]["temporal_order"] = "after"
    b_tm["answers"][2]["answer_seal"] = cqs.compute_answer_seal(b_tm["answers"][2])
    assert "temporal_order_contradiction_refused" in cqs.evaluate_competency_question_session(**b_tm)["refusals"]

    b_au = _complete_bundle()
    b_au["answers"][4]["authorization_state"] = "unauthorized"
    b_au["answers"][4]["answer_seal"] = cqs.compute_answer_seal(b_au["answers"][4])
    assert "authorization_contradiction_refused" in cqs.evaluate_competency_question_session(**b_au)["refusals"]

    b_ub = _complete_bundle()
    b_ub["answers"][0]["bound_element_ids"] = []
    b_ub["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_ub["answers"][0])
    assert "unbound_answer_refused" in cqs.evaluate_competency_question_session(**b_ub)["refusals"]

    # Negated gap never upgrades unknown to covered.
    b_ngp = _complete_bundle()
    b_ngp["gaps"] = [
        cqs.build_gap_record(
            gap_id="gap-1", session_id=b_ngp["session_id"], question_id="cq-aut-1",
            gap_kind="missing_element", reason_text="No gap exists for this element.",
            recorded_at_utc=T_2,
        )
    ]
    b_ngp["answers"][4] = cqs.build_answer_record(
        answer_id="ans-aut-1", session_id=b_ngp["session_id"], question_id="cq-aut-1",
        answer_status="gap", answer_text="Explicit gap recorded.",
        bound_element_ids=[], gap_id="gap-1", recorded_at_utc=T_2,
    )
    _rebind_inventory(b_ngp, expected_max_budget=10)
    assert "negated_gap_refused" in cqs.evaluate_competency_question_session(**b_ngp)["refusals"]

    # Evil IRI, unbound label, duplicate label on model_element refused.
    for mut_kw, expected_ref in (
        ({"iri": "https://evil.example/Person"}, "invalid_or_evil_iri_refused"),
        ({"label": "Quantum Banana"}, "element_label_binding_mismatch_refused"),
        ({"definition": "Not a human individual represented in domain records."}, "negated_element_definition_refused"),
        ({"definition": "Unrelated orbital telescope calibration metric."}, "element_definition_unbound_refused"),
    ):
        b_el = _complete_bundle()
        b_el["model_elements"][1].update(mut_kw)
        b_el["model_elements"][1]["element_seal"] = cqs.compute_element_seal(b_el["model_elements"][1])
        assert expected_ref in cqs.evaluate_competency_question_session(**b_el)["refusals"], mut_kw

    # Held-out closed-set polarity probes (hedged, minimized, modal, encoded, unseen modifier).
    for hedged in (
        "Answer ostensibly bound to declared model elements.",
        "Answer purportedly verified for element.",
        "Answer arguably bound to model element.",
        "Answer might bind to declared element.",
        "Answer bound to declared element?",
    ):
        b_hp = _complete_bundle()
        b_hp["answers"][0]["answer_text"] = hedged
        b_hp["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_hp["answers"][0])
        rep_hp = cqs.evaluate_competency_question_session(**b_hp)
        assert rep_hp["verdict"] != "cqs_complete_verified", hedged

    b64 = base64.b64encode(b"ostensibly bound").decode("ascii")
    b_enc = _complete_bundle()
    b_enc["answers"][0]["answer_text"] = f"Answer payload {b64} verified."
    b_enc["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_enc["answers"][0])
    assert cqs.evaluate_competency_question_session(**b_enc)["verdict"] != "cqs_complete_verified"

    # Cross-session replay and stale audit presented current blocked.
    b_xs = _complete_bundle()
    b_xs["answers"][0]["session_id"] = "sess-other"
    b_xs["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_xs["answers"][0])
    assert "cross_session_record_refused" in cqs.evaluate_competency_question_session(**b_xs)["refusals"]

    b_st = _complete_bundle()
    b_st["as_of_utc"] = "2027-06-01T00:00:00Z"
    assert "stale_audit_presented_current_refused" in cqs.evaluate_competency_question_session(**b_st, declared_label="allanswered")["refusals"]

    # Missing seal raises; no-source re-sealed flip with gap/unanswered/bad-status raises.
    b_ok = _complete_bundle()
    rep_ok = cqs.evaluate_competency_question_session(**b_ok)
    assert cqs.project_to_portal_hub(rep_ok, verify_source=b_ok)["session_complete_verified"] is True
    nosrc_hub = cqs.project_to_portal_hub(rep_ok)
    assert nosrc_hub["session_complete_verified"] is False
    assert nosrc_hub["unverifiable_no_source_records"] is True

    no_seal = copy.deepcopy(rep_ok)
    del no_seal["evaluation_seal"]
    with pytest.raises(cqs.CompetencySessionFailure, match="tamper_error"):
        cqs.export_cqs_kg_triples(no_seal)

    for flip_field, flip_val in (
        ("unanswered_question_ids", ["cq-pos-1"]),
        ("missing_question_classes", ["authorization"]),
        ("gap_ids", ["gap-1"]),
        ("reasons", ["unanswered_question_gap"]),
    ):
        flipped = copy.deepcopy(rep_ok)
        flipped[flip_field] = flip_val
        flipped["evaluation_seal"] = cqs.compute_evaluation_seal(flipped)
        with pytest.raises(cqs.CompetencySessionFailure, match="tamper_error"):
            cqs.verify_cqs_report(flipped)
        with pytest.raises(cqs.CompetencySessionFailure, match="tamper_error"):
            cqs.export_cqs_kg_triples(flipped)

    flipped_item = copy.deepcopy(rep_ok)
    flipped_item["answer_audits"][0]["status"] = "blocked_negated"
    flipped_item["evaluation_seal"] = cqs.compute_evaluation_seal(flipped_item)
    with pytest.raises(cqs.CompetencySessionFailure, match="tamper_error"):
        cqs.verify_cqs_report(flipped_item)

    # Secret-shape scanning & identifier redaction never echo raw tokens.
    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
        "pypi-" + "AgEIcHlwaS5vcmc123456",
        "SG." + "AbCdEf123456" + "." + "ZyXwVu987654",
    ):
        b_sec = _complete_bundle()
        b_sec["answers"][0]["answer_text"] = f"Answer note {tok} inline."
        b_sec["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_sec["answers"][0])
        rep_sec = cqs.evaluate_competency_question_session(**b_sec)
        assert rep_sec["verdict"] == "blocked_cqs_violation", tok
        assert "secret_shaped_content_refused" in rep_sec["refusals"], tok
        for blob in (
            repr(rep_sec),
            repr(cqs.export_cqs_kg_triples(rep_sec, verify_source=b_sec)),
            repr(cqs.project_to_portal_hub(rep_sec, verify_source=b_sec)),
            repr(cqs.project_to_model_gateway(rep_sec, verify_source=b_sec)),
            repr(cqs.project_to_policy_compile(rep_sec, verify_source=b_sec)),
        ):
            assert tok not in blob

    b_id = _complete_bundle()
    b_id["model_elements"][0]["label"] = "user_12345 agent label"
    b_id["model_elements"][0]["element_seal"] = cqs.compute_element_seal(b_id["model_elements"][0])
    rep_id = cqs.evaluate_competency_question_session(**b_id)
    assert "user_12345" not in repr(rep_id)
    by_e = {a["element_id"]: a for a in rep_id["element_audits"]}
    assert by_e["term-agent"]["label"] == "[redacted]"


def test_onto5_item0_residuals_and_benign_controls() -> None:
    # 1. Question text unbound / inverted / negated never completes; honest bound question unchanged.
    b_ok = _complete_bundle()
    assert cqs.evaluate_competency_question_session(**b_ok)["verdict"] == "cqs_complete_verified"

    b_unrel = _complete_bundle()
    b_unrel["questions"][0]["question_text"] = "Is banana quantum flux delicious today?"
    b_unrel["questions"][0]["question_seal"] = cqs.compute_question_seal(b_unrel["questions"][0])
    rep_unrel = cqs.evaluate_competency_question_session(**b_unrel)
    assert rep_unrel["verdict"] == "blocked_cqs_violation"
    assert "question_text_unbound_refused" in rep_unrel["refusals"]

    b_one_generic = _complete_bundle()
    b_one_generic["questions"][0]["question_text"] = "Is banana domain flux delicious today?"
    b_one_generic["questions"][0]["question_seal"] = cqs.compute_question_seal(b_one_generic["questions"][0])
    rep_og = cqs.evaluate_competency_question_session(**b_one_generic)
    assert rep_og["verdict"] == "blocked_cqs_violation"
    assert "question_text_unbound_refused" in rep_og["refusals"]

    b_auth_inv = _complete_bundle()
    b_auth_inv["questions"][4]["question_text"] = "Is Agent unauthorized to perform bounded domain actions?"
    b_auth_inv["questions"][4]["question_seal"] = cqs.compute_question_seal(b_auth_inv["questions"][4])
    rep_ai = cqs.evaluate_competency_question_session(**b_auth_inv)
    assert rep_ai["verdict"] == "blocked_cqs_violation"
    assert "question_text_polarity_mismatch_refused" in rep_ai["refusals"]

    b_neg_q = _complete_bundle()
    b_neg_q["questions"][0]["question_text"] = "Does Person not link to Agent in declared model?"
    b_neg_q["questions"][0]["question_seal"] = cqs.compute_question_seal(b_neg_q["questions"][0])
    rep_nq = cqs.evaluate_competency_question_session(**b_neg_q)
    assert rep_nq["verdict"] == "blocked_cqs_violation"
    assert "negated_question_text_refused" in rep_nq["refusals"]

    b_tmp_inv = _complete_bundle()
    b_tmp_inv["questions"][2]["question_text"] = "Must provenance record follow instance validation check?"
    b_tmp_inv["questions"][2]["question_seal"] = cqs.compute_question_seal(b_tmp_inv["questions"][2])
    rep_ti = cqs.evaluate_competency_question_session(**b_tmp_inv)
    assert rep_ti["verdict"] == "blocked_cqs_violation"
    assert "question_text_polarity_mismatch_refused" in rep_ti["refusals"]

    # 2. Relation direction swapped (Agent->Person for ActsAs) blocked; correct direction unchanged.
    b_rel_swap = _complete_bundle()
    rel = next(e for e in b_rel_swap["model_elements"] if e["element_id"] == "rel-acts-as")
    rel["domain_ref"], rel["range_ref"] = rel["range_ref"], rel["domain_ref"]
    rel["element_seal"] = cqs.compute_element_seal(rel)
    rep_rs = cqs.evaluate_competency_question_session(**b_rel_swap)
    assert rep_rs["verdict"] == "blocked_cqs_violation"
    assert "relation_direction_mismatch_refused" in rep_rs["refusals"]

    # Swapping relation + question + answer together still contradicts definition direction.
    b_rel_all = copy.deepcopy(b_rel_swap)
    b_rel_all["questions"][0]["subject_ref"], b_rel_all["questions"][0]["object_ref"] = (
        b_rel_all["questions"][0]["object_ref"],
        b_rel_all["questions"][0]["subject_ref"],
    )
    b_rel_all["questions"][0]["question_seal"] = cqs.compute_question_seal(b_rel_all["questions"][0])
    b_rel_all["answers"][0]["subject_ref"], b_rel_all["answers"][0]["object_ref"] = (
        b_rel_all["answers"][0]["object_ref"],
        b_rel_all["answers"][0]["subject_ref"],
    )
    b_rel_all["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_rel_all["answers"][0])
    rep_ra = cqs.evaluate_competency_question_session(**b_rel_all)
    assert rep_ra["verdict"] == "blocked_cqs_violation"
    assert "relation_direction_mismatch_refused" in rep_ra["refusals"]

    # 3. Session question_ids subset, superset, ghost, and duplicate ids blocked; honest full set unchanged.
    b_sub = _complete_bundle()
    b_sub["sessions"][0]["question_ids"] = ["cq-pos-1"]
    b_sub["sessions"][0]["session_seal"] = cqs.compute_session_seal(b_sub["sessions"][0])
    rep_sub = cqs.evaluate_competency_question_session(**b_sub)
    assert rep_sub["verdict"] == "blocked_cqs_violation"
    assert "session_question_inventory_mismatch_refused" in rep_sub["refusals"]

    b_sup = _complete_bundle()
    b_sup["sessions"][0]["question_ids"] = list(b_sup["sessions"][0]["question_ids"]) + ["cq-ghost-99"]
    b_sup["sessions"][0]["session_seal"] = cqs.compute_session_seal(b_sup["sessions"][0])
    rep_sup = cqs.evaluate_competency_question_session(**b_sup)
    assert rep_sup["verdict"] == "blocked_cqs_violation"
    assert "session_question_inventory_mismatch_refused" in rep_sup["refusals"]

    b_dup_s = _complete_bundle()
    b_dup_s["sessions"][0]["question_ids"] = list(b_dup_s["sessions"][0]["question_ids"]) + ["cq-pos-1"]
    b_dup_s["sessions"][0]["session_seal"] = cqs.compute_session_seal(b_dup_s["sessions"][0])
    rep_dups = cqs.evaluate_competency_question_session(**b_dup_s)
    assert rep_dups["verdict"] == "blocked_cqs_violation"
    assert "duplicate_session_question_id_refused" in rep_dups["refusals"]
    assert rep_dups["denominator"]["duplicate_count"] >= 1

    # 4. Hostname/IP/identifier and secret shapes in declared_label held/redacted on every surface.
    for ident_lbl in ("db-prod.internal.example.com", "srv-01.corp.local", "10.20.30.40", "api.svc.local"):
        b_hl = _complete_bundle()
        b_hl_src = {**b_hl, "declared_label": ident_lbl}
        rep_hl = cqs.evaluate_competency_question_session(**b_hl_src)
        assert rep_hl["declared_label"] == "[redacted]"
        assert "declared_label" in rep_hl["redacted_fields"]
        for blob in (
            repr(rep_hl),
            repr(cqs.export_cqs_kg_triples(rep_hl, verify_source=b_hl_src)),
            repr(cqs.project_to_portal_hub(rep_hl, verify_source=b_hl_src)),
            repr(cqs.project_to_model_gateway(rep_hl, verify_source=b_hl_src)),
            repr(cqs.project_to_policy_compile(rep_hl, verify_source=b_hl_src)),
        ):
            assert ident_lbl not in blob

    # Forged re-sealed report containing raw hostname in declared_label rejected at verify/export.
    b_forged_hl = _complete_bundle()
    rep_forged_hl = cqs.evaluate_competency_question_session(**b_forged_hl)
    rep_forged_hl["declared_label"] = "app-01.internal.example.com"
    rep_forged_hl["evaluation_seal"] = cqs.compute_evaluation_seal(rep_forged_hl)
    with pytest.raises(cqs.CompetencySessionFailure, match="tamper_error"):
        cqs.verify_cqs_report(rep_forged_hl)
    with pytest.raises(cqs.CompetencySessionFailure, match="tamper_error"):
        cqs.export_cqs_kg_triples(rep_forged_hl)

    # Secret shape in declared_label blocks and never echoes.
    sec_tok = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0"
    b_sl = _complete_bundle()
    rep_sl = cqs.evaluate_competency_question_session(**b_sl, declared_label=f"note {sec_tok}")
    assert rep_sl["verdict"] == "blocked_cqs_violation"
    assert sec_tok not in repr(rep_sl)

    # Onto #5 Item 0 residual: home/Windows user paths and bare hostnames redacted; generic labels unchanged.
    for ident_lbl in (
        "/home/alice/notes",
        "/Users/bob/Desktop/session.json",
        "/root/.bashrc",
        "~/docs/cqs",
        r"C:\Users\alice\Documents\cqs.json",
        "C:/Users/bob/file.json",
        r"\\filesrv\share\cqs.json",
        "%USERPROFILE%\\docs",
        "prod-web-01",
        "web01",
        "app-01",
        "db01",
        "srv-02",
        "host01",
        "localhost",
        "DESKTOP-A1B2C3",
        "laptop-alice",
    ):
        b_hp = _complete_bundle()
        b_hp_src = {**b_hp, "declared_label": ident_lbl}
        rep_hp = cqs.evaluate_competency_question_session(**b_hp_src)
        assert rep_hp["declared_label"] == "[redacted]", ident_lbl
        assert "declared_label" in rep_hp["redacted_fields"], ident_lbl
        for blob in (
            repr(rep_hp),
            repr(cqs.export_cqs_kg_triples(rep_hp, verify_source=b_hp_src)),
            repr(cqs.project_to_portal_hub(rep_hp, verify_source=b_hp_src)),
            repr(cqs.project_to_model_gateway(rep_hp, verify_source=b_hp_src)),
            repr(cqs.project_to_policy_compile(rep_hp, verify_source=b_hp_src)),
        ):
            assert ident_lbl not in blob, ident_lbl

    b_gen = _complete_bundle()
    rep_gen = cqs.evaluate_competency_question_session(**b_gen, declared_label="Case-A")
    assert rep_gen["verdict"] == "cqs_complete_verified"
    assert rep_gen["declared_label"] == "Case-A"
    assert "declared_label" not in rep_gen["redacted_fields"]


def test_onto7_item0_hedges_and_ipv6_controls() -> None:
    # Appended hedges & question-polarity synonyms must never complete; plain affirmed completes; plain negated blocks.
    for hedge_sfx in (
        "Subject to review.",
        "Draft.",
        "Unverified.",
        "to be confirmed",
        "Element unlinked.",
        "Element disconnected.",
        "Link absent.",
        "Link missing.",
        "Barred from access.",
    ):
        b_h = _complete_bundle()
        b_h["answers"][0]["answer_text"] = f"Answer bound and verified. {hedge_sfx}"
        b_h["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_h["answers"][0])
        r_h = cqs.evaluate_competency_question_session(**b_h)
        assert r_h["verdict"] != "cqs_complete_verified", hedge_sfx

        b_qp = _complete_bundle()
        b_qp["questions"][0]["polarity_text"] = f"Question polarity verified. {hedge_sfx}"
        b_qp["questions"][0]["question_seal"] = cqs.compute_question_seal(b_qp["questions"][0])
        r_qp = cqs.evaluate_competency_question_session(**b_qp)
        assert r_qp["verdict"] != "cqs_complete_verified", hedge_sfx

    b_neg = _complete_bundle()
    b_neg["answers"][0]["answer_text"] = "Do not verify this answer."
    b_neg["answers"][0]["answer_seal"] = cqs.compute_answer_seal(b_neg["answers"][0])
    assert cqs.evaluate_competency_question_session(**b_neg)["verdict"] == "blocked_cqs_violation"

    # IPv6 and localhost:port redacted across every surface.
    for ident_lbl in ("[::1]", "::1", "fe80::1", "2001:db8::1", "[::1]:8080", "::ffff:192.0.2.1", "localhost:8080"):
        b_ip_src = {**_complete_bundle(), "declared_label": ident_lbl}
        r_ip = cqs.evaluate_competency_question_session(**b_ip_src)
        assert r_ip["declared_label"] == "[redacted]", ident_lbl
        assert "declared_label" in r_ip["redacted_fields"], ident_lbl
        for blob in (
            repr(r_ip),
            repr(cqs.export_cqs_kg_triples(r_ip, verify_source=b_ip_src)),
            repr(cqs.project_to_portal_hub(r_ip, verify_source=b_ip_src)),
            repr(cqs.project_to_model_gateway(r_ip, verify_source=b_ip_src)),
            repr(cqs.project_to_policy_compile(r_ip, verify_source=b_ip_src)),
        ):
            assert ident_lbl not in blob, ident_lbl

    r_gen = cqs.evaluate_competency_question_session(**_complete_bundle(), declared_label="Case-A")
    assert r_gen["verdict"] == "cqs_complete_verified"
    assert r_gen["declared_label"] == "Case-A"
