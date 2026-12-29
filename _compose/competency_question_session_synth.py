"""Deterministic fixture synthesizer for Onto #4 competency-question session manifest.

Produces 6 honest generic-label cases (Case-A / Subject-1 style; zero subject
names, scores, or secrets) exercising complete 5-class session, resumed session
lineage, partial missing-class, budget-exhausted with open gap, unknown empty
no-gaps, and blocked rules-only ontology + answer-by-label.
"""

from __future__ import annotations

from typing import Any

from . import competency_question_session as cqs

T_1 = "2026-12-29T18:30:00Z"
T_2 = "2026-12-29T18:35:00Z"
T_3 = "2026-12-29T18:40:00Z"
AS_OF = "2026-12-29T19:00:00Z"


def _rebind_inventory(case: dict[str, Any], *, expected_max_budget: int | None = None) -> None:
    sid = case["session_id"]
    case["inventory"] = cqs.build_inventory_record(
        inventory_id="inv-1",
        session_id=sid,
        recorded_at_utc=T_1,
        expected_question_ids=[q["question_id"] for q in (case.get("questions") or [])],
        expected_question_classes=sorted({c["question_class"] for c in (case.get("question_classes") or [])}),
        expected_answer_ids=[a["answer_id"] for a in (case.get("answers") or [])],
        expected_element_ids=[e["element_id"] for e in (case.get("model_elements") or [])],
        expected_gap_ids=[g["gap_id"] for g in (case.get("gaps") or [])],
        expected_unknown_ids=[u["unknown_id"] for u in (case.get("unknown_questions") or [])],
        expected_budget_ids=[b["budget_id"] for b in (case.get("budgets") or [])],
        expected_session_ids=[s["session_id"] for s in (case.get("sessions") or [])],
        expected_max_budget=expected_max_budget,
    )


def _complete_case(session_id: str, surface: str, *, max_questions: int = 10) -> dict[str, Any]:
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
    case: dict[str, Any] = {
        "session_id": session_id,
        "surface": surface,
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
    _rebind_inventory(case, expected_max_budget=max_questions)
    return case


def make_competency_question_session_manifest() -> dict[str, Any]:
    # A: honest complete 5-class session.
    case_a = _complete_case("sess-a-complete", "portal_hub", max_questions=10)

    # B: honest resumed session lineage (seq 2 preserves parent questions).
    case_b = _complete_case("sess-b-1", "model_gateway", max_questions=10)
    case_b["sessions"].append(
        cqs.build_session_record(
            session_id="sess-b-2",
            parent_session_id="sess-b-1",
            session_seq=2,
            status="resumed",
            question_ids=[q["question_id"] for q in case_b["questions"]],
            started_at_utc=T_2,
            updated_at_utc=T_3,
            recorded_at_utc=T_3,
        )
    )
    case_b["session_id"] = "sess-b-2"
    _rebind_inventory(case_b, expected_max_budget=10)

    # C: honest partial — missing authorization class.
    case_c = _complete_case("sess-c-partial-missing-class", "portal_hub", max_questions=10)
    case_c["questions"] = [q for q in case_c["questions"] if q["question_class"] != "authorization"]
    case_c["question_classes"] = [c for c in case_c["question_classes"] if c["question_class"] != "authorization"]
    case_c["answers"] = [a for a in case_c["answers"] if a["question_id"] != "cq-aut-1"]
    case_c["sessions"][0]["question_ids"] = [q["question_id"] for q in case_c["questions"]]
    case_c["sessions"][0]["session_seal"] = cqs.compute_session_seal(case_c["sessions"][0])
    case_c["budgets"][0] = cqs.build_budget_record(
        budget_id="bud-1", session_id=case_c["session_id"], max_questions=10, consumed_questions=4, recorded_at_utc=T_2
    )
    _rebind_inventory(case_c, expected_max_budget=10)

    # D: honest budget exhausted with open gap.
    case_d = _complete_case("sess-d-budget-exhausted", "model_gateway", max_questions=5)
    case_d["gaps"] = [
        cqs.build_gap_record(
            gap_id="gap-1",
            session_id=case_d["session_id"],
            question_id="cq-aut-1",
            gap_kind="missing_element",
            reason_text="Declared gap recorded for missing model element binding.",
            recorded_at_utc=T_2,
        )
    ]
    case_d["answers"][4] = cqs.build_answer_record(
        answer_id="ans-aut-1",
        session_id=case_d["session_id"],
        question_id="cq-aut-1",
        answer_status="gap",
        answer_text="Explicit gap recorded in session ledger.",
        bound_element_ids=[],
        gap_id="gap-1",
        recorded_at_utc=T_2,
    )
    _rebind_inventory(case_d, expected_max_budget=5)

    # E: honest unknown — empty session with no_gaps_claimed=True and missing inventory.
    case_e: dict[str, Any] = {
        "session_id": "sess-e-unknown-empty-no-gaps",
        "surface": "portal_hub",
        "ontology_record_kind": "ontology_data",
        "rule_ids": [],
        "inventory": None,
        "sessions": [],
        "model_elements": [],
        "questions": [],
        "question_classes": [],
        "answers": [],
        "gaps": [],
        "unknown_questions": [],
        "budgets": [],
        "no_gaps_claimed": True,
    }

    # F: blocked — rules-only ontology + answer-by-label.
    case_f = _complete_case("sess-f-blocked-rules-only-label", "policy_compile", max_questions=10)
    case_f["ontology_record_kind"] = "rules_only"
    case_f["answers"][0]["answered_by_label_only"] = True
    case_f["answers"][0]["answer_seal"] = cqs.compute_answer_seal(case_f["answers"][0])

    return {
        "schema": "portal_core.cqs_manifest/1",
        "case_id": "Case-CompetencyQuestionSession-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline Onto #4 competency-question elicitation session fixture (generic labels only; zero secrets).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f],
    }
