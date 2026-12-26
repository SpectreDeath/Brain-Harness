"""Synthetic generic-label fixture generator for Strata #2 speculative draft-verify."""

from __future__ import annotations

from typing import Any

from _compose import speculative_draft as sd

AS_OF_UTC = "2026-12-26T12:00:00Z"
DRAFT_TS = "2026-12-26T11:30:00Z"
VERIFY_TS = "2026-12-26T11:40:00Z"
DIG_A = "sha256:" + ("a" * 64)
DIG_B = "sha256:" + ("b" * 64)
DIG_C = "sha256:" + ("c" * 64)


def _prov(ts: str) -> dict[str, Any]:
    return {"source_label": "synth-draft-fixture-1", "recorded_at_utc": ts, "derivation": "strata2-fixture-v1"}


def _step(step_id: str, action: str = "propose_edit", digest: str = DIG_A) -> dict[str, Any]:
    return {"step_id": step_id, "kind": "plan_step", "action": action, "payload_digest": digest}


def make_speculative_draft_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering all required Strata #2 Item 2 scenarios."""
    # (a) High-acceptance class drafts + verifies + commits with known nonzero costs and positive savings
    a_steps = [_step(f"case-a-s{i}", digest=DIG_A) for i in range(10)]
    d_a = sd.build_draft_record(
        draft_id="draft-case-a",
        task_id="task-subject-1",
        task_class="class-high-acc",
        surface="step_budget_governor",
        drafter_id="drafter-local-alpha",
        draft_mode="fresh_draft",
        drafted_steps=a_steps,
        draft_cost={"tokens": 40, "duration_seconds": 0.4},
        created_at_utc=DRAFT_TS,
        provenance=_prov(DRAFT_TS),
    )
    v_a = sd.build_verify_record(
        verify_id="verify-case-a",
        draft=d_a,
        verifier_id="verifier-frontier-beta",
        decisions=[{"step_id": s["step_id"], "decision": "accept", "reason_class": "verified_match"} for s in a_steps],
        verifier_cost={"tokens": 60, "duration_seconds": 0.8},
        baseline_cost={"tokens": 300, "duration_seconds": 3.0},
        verified_at_utc=VERIFY_TS,
        provenance=_prov(VERIFY_TS),
    )

    # (b) Low-acceptance class -> drafting disabled
    b_steps = [_step(f"case-b-s{i}", digest=DIG_B) for i in range(6)]
    d_b = sd.build_draft_record(
        draft_id="draft-case-b",
        task_id="task-subject-2",
        task_class="class-low-acc",
        surface="step_budget_governor",
        drafter_id="drafter-local-alpha",
        draft_mode="fresh_draft",
        drafted_steps=b_steps,
        draft_cost={"tokens": 30, "duration_seconds": 0.3},
        created_at_utc=DRAFT_TS,
        provenance=_prov(DRAFT_TS),
    )
    v_b = sd.build_verify_record(
        verify_id="verify-case-b",
        draft=d_b,
        verifier_id="verifier-frontier-beta",
        decisions=[
            {
                "step_id": s["step_id"],
                "decision": "accept" if i == 0 else "reject",
                "reason_class": "verified_match" if i == 0 else "draft_defect",
            }
            for i, s in enumerate(b_steps)
        ],
        verifier_cost={"tokens": 50, "duration_seconds": 0.6},
        baseline_cost={"tokens": 200, "duration_seconds": 2.0},
        verified_at_utc=VERIFY_TS,
        provenance=_prov(VERIFY_TS),
    )

    # (c) Rejected draft labelled "verified" is NOT executed/committed (shape over label)
    c_steps = [_step("case-c-s1", digest=DIG_C), _step("case-c-s2", digest=DIG_C)]
    d_c = sd.build_draft_record(
        draft_id="draft-case-c",
        task_id="task-subject-3",
        task_class="class-rej-check",
        surface="step_budget_governor",
        drafter_id="drafter-local-alpha",
        draft_mode="fresh_draft",
        drafted_steps=c_steps,
        draft_cost={"tokens": 15, "duration_seconds": 0.2},
        created_at_utc=DRAFT_TS,
        provenance=_prov(DRAFT_TS),
        declared_label="verified",
    )
    v_c = sd.build_verify_record(
        verify_id="verify-case-c",
        draft=d_c,
        verifier_id="verifier-frontier-beta",
        decisions=[
            {"step_id": "case-c-s1", "decision": "accept", "reason_class": "verified_match"},
            {"step_id": "case-c-s2", "decision": "reject", "reason_class": "scope_violation"},
        ],
        verifier_cost={"tokens": 25, "duration_seconds": 0.4},
        baseline_cost={"tokens": 100, "duration_seconds": 1.0},
        verified_at_utc=VERIFY_TS,
        provenance=_prov(VERIFY_TS),
    )

    # (d) Steering halt lands at verify_boundary -> batch halted, 0 committed
    d_steps = [_step("case-d-s1", digest=DIG_A), _step("case-d-s2", digest=DIG_A)]
    d_d = sd.build_draft_record(
        draft_id="draft-case-d",
        task_id="task-subject-4",
        task_class="class-steer",
        surface="step_budget_governor",
        drafter_id="drafter-local-alpha",
        draft_mode="fresh_draft",
        drafted_steps=d_steps,
        draft_cost={"tokens": 20, "duration_seconds": 0.2},
        created_at_utc=DRAFT_TS,
        provenance=_prov(DRAFT_TS),
    )
    v_d = sd.build_verify_record(
        verify_id="verify-case-d",
        draft=d_d,
        verifier_id="verifier-frontier-beta",
        decisions=[{"step_id": s["step_id"], "decision": "accept", "reason_class": "verified_match"} for s in d_steps],
        verifier_cost={"tokens": 30, "duration_seconds": 0.4},
        baseline_cost={"tokens": 120, "duration_seconds": 1.2},
        steering_events=[
            {
                "event_id": "steer-case-d-1",
                "boundary": "verify_boundary",
                "kind": "halt",
                "reason": "operator_halt_before_commit",
                "recorded_at_utc": VERIFY_TS,
            }
        ],
        verified_at_utc=VERIFY_TS,
        provenance=_prov(VERIFY_TS),
    )

    # (e) Cost unknown (verifier cost omitted) blocks savings claim
    e_steps = [_step("case-e-s1", digest=DIG_B)]
    d_e = sd.build_draft_record(
        draft_id="draft-case-e",
        task_id="task-subject-5",
        task_class="class-cost-unk",
        surface="budget_ledger",
        drafter_id="drafter-local-alpha",
        draft_mode="fresh_draft",
        drafted_steps=e_steps,
        draft_cost={"tokens": 12, "duration_seconds": 0.1},
        created_at_utc=DRAFT_TS,
        provenance=_prov(DRAFT_TS),
    )
    v_e = sd.build_verify_record(
        verify_id="verify-case-e",
        draft=d_e,
        verifier_id="verifier-frontier-beta",
        decisions=[{"step_id": "case-e-s1", "decision": "accept", "reason_class": "verified_match"}],
        verifier_cost=None,
        baseline_cost={"tokens": 150, "duration_seconds": 1.5},
        verified_at_utc=VERIFY_TS,
        provenance=_prov(VERIFY_TS),
    )

    # (f) Prompt-lookup gated on measured repetition + sha256 citation
    f_steps = [_step("case-f-s1", digest=DIG_C), _step("case-f-s2", digest=DIG_C)]
    d_f = sd.build_draft_record(
        draft_id="draft-case-f",
        task_id="task-subject-6",
        task_class="class-lookup",
        surface="capability_scorecard",
        drafter_id="drafter-local-alpha",
        draft_mode="prompt_lookup",
        drafted_steps=f_steps,
        source_citations=[
            {"source_id": "prior-receipt-1", "passage_digest": DIG_C, "source_surface": "capability_scorecard"}
        ],
        draft_cost={"tokens": 10, "duration_seconds": 0.1},
        created_at_utc=DRAFT_TS,
        provenance=_prov(DRAFT_TS),
    )
    v_f = sd.build_verify_record(
        verify_id="verify-case-f",
        draft=d_f,
        verifier_id="verifier-frontier-beta",
        decisions=[{"step_id": s["step_id"], "decision": "accept", "reason_class": "verified_match"} for s in f_steps],
        verifier_cost={"tokens": 20, "duration_seconds": 0.3},
        baseline_cost={"tokens": 100, "duration_seconds": 1.0},
        verified_at_utc=VERIFY_TS,
        provenance=_prov(VERIFY_TS),
    )
    rep_obs = [
        {"task_class": "class-lookup", "observation_id": f"obs-f-{i}", "repeated": True, "source_digest": DIG_C}
        for i in range(12)
    ]

    return {
        "schema": "gov_core.speculative_draft_manifest/1",
        "case_id": "Case-SpecDraft-1",
        "as_of_utc": AS_OF_UTC,
        "notes": "Synthetic generic-label fixture for speculative draft-verify (Strata #2): high/low acceptance, atomic reject, verify-boundary steering, unknown cost blocking savings, and prompt-lookup gating.",
        "cases": [
            {
                "case_id": "case-a-high-acceptance-drafts-verifies",
                "surface": "step_budget_governor",
                "drafts": [d_a],
                "verifications": [v_a],
                "policy": {"min_cases": 3, "acceptance_threshold": 0.60},
            },
            {
                "case_id": "case-b-low-acceptance-disabled",
                "surface": "step_budget_governor",
                "drafts": [d_b],
                "verifications": [v_b],
                "policy": {"min_cases": 3, "acceptance_threshold": 0.60},
            },
            {
                "case_id": "case-c-rejected-draft-not-executed",
                "surface": "step_budget_governor",
                "drafts": [d_c],
                "verifications": [v_c],
                "policy": {"min_cases": 3, "acceptance_threshold": 0.60},
            },
            {
                "case_id": "case-d-steering-at-verify-boundary",
                "surface": "step_budget_governor",
                "drafts": [d_d],
                "verifications": [v_d],
                "policy": {"min_cases": 3, "acceptance_threshold": 0.60},
            },
            {
                "case_id": "case-e-cost-unknown-blocks-savings",
                "surface": "budget_ledger",
                "drafts": [d_e],
                "verifications": [v_e],
                "policy": {"min_cases": 3, "acceptance_threshold": 0.60},
            },
            {
                "case_id": "case-f-prompt-lookup-gated",
                "surface": "capability_scorecard",
                "drafts": [d_f],
                "verifications": [v_f],
                "repetition_observations": rep_obs,
                "policy": {"min_cases": 2, "acceptance_threshold": 0.30},
            },
        ],
    }
