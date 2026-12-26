"""Unit and full negative-test matrix for Strata #2 speculative draft-verify core."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import speculative_draft as sd  # noqa: E402

_AS_OF = "2026-12-26T12:00:00Z"
_DRAFT_TS = "2026-12-26T11:30:00Z"
_VERIFY_TS = "2026-12-26T11:40:00Z"
_STALE_TS = "2026-12-20T00:00:00Z"
_FUTURE_TS = "2026-12-26T14:00:00Z"
_DIG_1 = "sha256:" + ("1" * 64)
_DIG_2 = "sha256:" + ("2" * 64)
_DIG_3 = "sha256:" + ("3" * 64)


def _step(step_id: str, *, kind: str = "plan_step", action: str = "propose_edit", digest: str = _DIG_1) -> dict:
    return {"step_id": step_id, "kind": kind, "action": action, "payload_digest": digest}


def _prov(ts: str = _DRAFT_TS) -> dict:
    return {"source_label": "src-case-a", "recorded_at_utc": ts, "derivation": "draft-verify-fixture-v1"}


def _cost(tokens: int | None = 50, duration: float | None = 0.5, status: str | None = None) -> dict:
    d: dict = {"tokens": tokens, "duration_seconds": duration}
    if status is not None:
        d["cost_status"] = status
    return d


def _draft(
    draft_id: str,
    steps: list[dict],
    *,
    task_id: str = "task-case-a",
    task_class: str = "class-alpha",
    surface: str = "generic_fixture",
    drafter_id: str = "drafter-local-1",
    draft_mode: str = "fresh_draft",
    draft_cost: dict | None = None,
    created_at_utc: str = _DRAFT_TS,
    source_citations: list[dict] | None = None,
    declared_label: str | None = None,
) -> dict:
    return sd.build_draft_record(
        draft_id=draft_id,
        task_id=task_id,
        task_class=task_class,
        surface=surface,
        drafter_id=drafter_id,
        draft_mode=draft_mode,
        drafted_steps=steps,
        draft_cost=_cost(40, 0.2) if draft_cost is None else draft_cost,
        created_at_utc=created_at_utc,
        provenance=_prov(created_at_utc),
        source_citations=source_citations,
        declared_label=declared_label,
    )


_UNSET: object = object()


def _verify(
    verify_id: str,
    draft: dict,
    decisions: list[dict],
    *,
    verifier_id: str = "verifier-frontier-1",
    verifier_cost: dict | None | object = _UNSET,
    baseline_cost: dict | None = None,
    steering_events: list[dict] | None = None,
    verified_at_utc: str = _VERIFY_TS,
    declared_label: str | None = None,
) -> dict:
    return sd.build_verify_record(
        verify_id=verify_id,
        draft=draft,
        verifier_id=verifier_id,
        decisions=decisions,
        verifier_cost=_cost(100, 1.0) if verifier_cost is _UNSET else verifier_cost,  # type: ignore[arg-type]
        baseline_cost=baseline_cost,
        steering_events=steering_events,
        verified_at_utc=verified_at_utc,
        provenance=_prov(verified_at_utc),
        declared_label=declared_label,
    )


# ---------------------------------------------------------------------------
# 1. Missing / empty / null at every level -> unknown / incomplete / unverified
# ---------------------------------------------------------------------------


def test_missing_empty_null_never_fabricate_pass() -> None:
    r_none = sd.evaluate_draft_verify()
    assert r_none["verdict"] == "unknown"
    assert r_none["absence_claimable"] is False
    assert r_none["savings_claimable"] is False
    assert r_none["drafter_is_claim_not_attestation"] is True

    r_empty = sd.evaluate_draft_verify(case_id="c-empty", drafts=[], verifications=[], as_of_utc=_AS_OF)
    assert r_empty["verdict"] == "unknown"
    assert "empty_drafts" in r_empty["reasons"]

    d_empty_steps = _draft("d-empty", [])
    v_empty_steps = _verify("v-empty", d_empty_steps, [])
    r_es = sd.evaluate_draft_verify(case_id="c-es", drafts=[d_empty_steps], verifications=[v_empty_steps], as_of_utc=_AS_OF)
    assert r_es["verdict"] == "incomplete"
    assert r_es["batches"][0]["committed_step_count"] == 0
    assert r_es["absence_claimable"] is False

    # Missing verifier record -> unverified
    d_only = _draft("d-only", [_step("s1")], declared_label="verified")
    r_unv = sd.evaluate_draft_verify(case_id="c-unv", drafts=[d_only], verifications=None, as_of_utc=_AS_OF)
    assert r_unv["verdict"] == "unverified"
    assert r_unv["batches"][0]["verdict"] == "unverified"
    assert r_unv["batches"][0]["committed_step_count"] == 0
    assert r_unv["batches"][0]["label_contradicts_shape"] is True
    assert r_unv["cost_status"] == "unknown"
    assert r_unv["savings_claimable"] is False


# ---------------------------------------------------------------------------
# 2. Type coercion & strict bounds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_policy",
    [
        {"min_cases": True},
        {"min_cases": "3"},
        {"min_cases": 1},
        {"min_cases": 3.0},
        {"min_cases": 10**400},
        {"min_cases": None},
        {"acceptance_threshold": "false"},
        {"acceptance_threshold": False},
        {"acceptance_threshold": 0.05},
        {"acceptance_threshold": 1.0},
        {"acceptance_threshold": float("nan")},
        {"acceptance_threshold": float("inf")},
        {"acceptance_threshold": None},
        {"confidence_level": 0.50},
        {"confidence_level": "0.95"},
        {"min_repetition_samples": 1},
        {"min_repetition_samples": False},
        {"repetition_threshold": 0.0},
        {"repetition_threshold": 1.0},
        {"max_draft_steps_per_batch": 0},
        {"max_draft_steps_per_batch": 10**400},
        {"max_record_age_seconds": 10},
        {"require_distinct_verifier": False},
        {"require_distinct_verifier": "false"},
        {"atomic_batch": False},
        {"atomic_batch": "false"},
        {"require_source_citations_for_lookup": False},
    ],
)
def test_policy_type_coercion_null_and_floor_abuse_rejected(bad_policy: dict) -> None:
    with pytest.raises(sd.SpeculativeDraftFailure):
        sd.evaluate_draft_verify(case_id="c-pol", policy=bad_policy, as_of_utc=_AS_OF)


@pytest.mark.parametrize(
    "bad_key",
    ["skip_verify", "trust_draft", "auto_accept", "allow_partial_commit", "ignore_cost", "allow_self_verify"],
)
def test_policy_flip_unknown_keys_block(bad_key: str) -> None:
    with pytest.raises(sd.SpeculativeDraftFailure, match="unknown_key"):
        sd.evaluate_draft_verify(case_id="c-flip", policy={bad_key: True}, as_of_utc=_AS_OF)


def test_strict_loads_and_id_timestamp_checks() -> None:
    with pytest.raises(sd.SpeculativeDraftFailure, match="duplicate_json_key"):
        sd.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(sd.SpeculativeDraftFailure, match="non_finite_json_number"):
        sd.strict_loads('{"tokens": NaN}')
    with pytest.raises(sd.SpeculativeDraftFailure, match="non_finite_json_number"):
        sd.strict_loads('{"tokens": Infinity}')
    with pytest.raises(sd.SpeculativeDraftFailure, match="invalid_id"):
        _draft("draft-\u200b1", [_step("s1")])
    with pytest.raises(sd.SpeculativeDraftFailure, match="invalid_id"):
        _draft("drаft-1", [_step("s1")])  # Cyrillic a
    with pytest.raises(sd.SpeculativeDraftFailure, match="invalid_timestamp"):
        sd.evaluate_draft_verify(case_id="c-ts", as_of_utc=12345)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Label trust: shape over label
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("label", ["clean", "verified", "full", "latest", "safe", "optimal", "approved"])
def test_favourable_label_without_verifier_reads_unverified(label: str) -> None:
    d = _draft("d-lbl", [_step("s1")], declared_label=label)
    rep = sd.evaluate_draft_verify(case_id="c-lbl", drafts=[d], verifications=[], as_of_utc=_AS_OF)
    assert rep["verdict"] == "unverified"
    assert rep["label_contradicts_shape"] is True
    assert rep["batches"][0]["label_contradicts_shape"] is True
    assert any(f"label_{label}_without_verifier_record" in c for c in rep["contradictions"])
    assert rep["absence_claimable"] is False


# ---------------------------------------------------------------------------
# 4. Execution abuse, atomic batch commit & steering at verify boundaries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag", ["executed", "side_effect_applied", "pre_verified"])
def test_pre_verify_execution_rejected(flag: str) -> None:
    bad_step = {**_step("s1"), flag: True}
    with pytest.raises(sd.SpeculativeDraftFailure, match="pre_verify_execution_forbidden"):
        _draft("d-exec", [bad_step])


def test_partial_batch_commit_blocked_on_reject_and_steering_boundary() -> None:
    d = _draft("d-mix", [_step("s1"), _step("s2")])
    v = _verify(
        "v-mix",
        d,
        [
            {"step_id": "s1", "decision": "accept", "reason_class": "verified_match"},
            {"step_id": "s2", "decision": "reject", "reason_class": "scope_violation"},
        ],
    )
    rep = sd.evaluate_draft_verify(case_id="c-mix", drafts=[d], verifications=[v], as_of_utc=_AS_OF)
    b = rep["batches"][0]
    assert b["verdict"] == "rejected"
    assert b["batch_outcome"] == "rejected_no_commit"
    assert b["accepted_step_count"] == 1
    assert b["rejected_step_count"] == 1
    assert b["committed_step_count"] == 0
    assert b["committed_step_ids"] == []
    assert b["partial_commit_blocked"] is True
    assert rep["total_draft_steps"] == 2
    assert rep["total_committed_steps"] == 0

    # Mid-draft steering rejected
    with pytest.raises(sd.SpeculativeDraftFailure, match="mid_draft_steering_forbidden"):
        _verify(
            "v-mid",
            d,
            [
                {"step_id": "s1", "decision": "accept", "reason_class": "verified_match"},
                {"step_id": "s2", "decision": "accept", "reason_class": "verified_match"},
            ],
            steering_events=[
                {"event_id": "ev-1", "boundary": "mid_draft", "kind": "halt", "reason": "stop", "recorded_at_utc": _VERIFY_TS}
            ],
        )

    # Steering halt at verify_boundary halts batch commit cleanly
    v_halt = _verify(
        "v-halt",
        d,
        [
            {"step_id": "s1", "decision": "accept", "reason_class": "verified_match"},
            {"step_id": "s2", "decision": "accept", "reason_class": "verified_match"},
        ],
        steering_events=[
            {"event_id": "ev-h", "boundary": "verify_boundary", "kind": "halt", "reason": "operator_halt", "recorded_at_utc": _VERIFY_TS}
        ],
    )
    rep_h = sd.evaluate_draft_verify(case_id="c-halt", drafts=[d], verifications=[v_halt], as_of_utc=_AS_OF)
    assert rep_h["verdict"] == "halted"
    assert rep_h["batches"][0]["committed_step_count"] == 0
    assert rep_h["batches"][0]["steering_applied"] is True
    assert rep_h["batches"][0]["partial_commit_blocked"] is True


# ---------------------------------------------------------------------------
# 5. Forgery, replay, self-verify, stale & KG export verify-before-project
# ---------------------------------------------------------------------------


def test_replay_self_verify_stale_and_kg_export_forgery() -> None:
    d = _draft("d-rep", [_step("s1"), _step("s2")], task_id="task-a", task_class="class-a")
    v = _verify("v-rep", d, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}, {"step_id": "s2", "decision": "accept", "reason_class": "verified_match"}])

    # Cross-task replay rejected
    v_task = copy.deepcopy(v)
    v_task["task_id"] = "task-other"
    v_task["verify_seal"] = sd.compute_verify_seal(v_task)
    with pytest.raises(sd.SpeculativeDraftFailure, match="cross_task_replay"):
        sd.evaluate_draft_verify(case_id="c-rt", drafts=[d], verifications=[v_task], as_of_utc=_AS_OF)

    # Cross-class replay rejected
    v_cls = copy.deepcopy(v)
    v_cls["task_class"] = "class-other"
    v_cls["verify_seal"] = sd.compute_verify_seal(v_cls)
    with pytest.raises(sd.SpeculativeDraftFailure, match="cross_class_replay"):
        sd.evaluate_draft_verify(case_id="c-rc", drafts=[d], verifications=[v_cls], as_of_utc=_AS_OF)

    # Cross-surface replay rejected
    v_surf = copy.deepcopy(v)
    v_surf["surface"] = "step_budget_governor"
    v_surf["verify_seal"] = sd.compute_verify_seal(v_surf)
    with pytest.raises(sd.SpeculativeDraftFailure, match="cross_surface_replay"):
        sd.evaluate_draft_verify(case_id="c-rs", drafts=[d], verifications=[v_surf], as_of_utc=_AS_OF)

    # Self-verification rejected
    v_self = _verify("v-self", d, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}, {"step_id": "s2", "decision": "accept", "reason_class": "verified_match"}], verifier_id="drafter-local-1")
    with pytest.raises(sd.SpeculativeDraftFailure, match="self_verification_forbidden"):
        sd.evaluate_draft_verify(case_id="c-self", drafts=[d], verifications=[v_self], as_of_utc=_AS_OF)

    # Stale draft labelled "latest" reads stale, commits 0
    d_stale = _draft("d-stale", [_step("s1")], created_at_utc=_STALE_TS, declared_label="latest")
    v_stale = _verify("v-stale", d_stale, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}], verified_at_utc=_STALE_TS)
    rep_st = sd.evaluate_draft_verify(case_id="c-stale", drafts=[d_stale], verifications=[v_stale], as_of_utc=_AS_OF)
    assert rep_st["verdict"] == "stale"
    assert rep_st["batches"][0]["committed_step_count"] == 0
    assert rep_st["batches"][0]["label_contradicts_shape"] is True

    # Honest evaluation & KG export with verify_source
    rep = sd.evaluate_draft_verify(case_id="c-kg", drafts=[d], verifications=[v], as_of_utc=_AS_OF)
    kg = sd.export_draft_verify_kg_triples(rep, verify_source={"case_id": "c-kg", "drafts": [d], "verifications": [v], "as_of_utc": _AS_OF})
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "draft_verify_export_verification"} == {"source_rederived"}

    # Re-sealed flip rejected by KG export
    d_rej = _draft("d-rej", [_step("s1")])
    v_rej = _verify("v-rej", d_rej, [{"step_id": "s1", "decision": "reject", "reason_class": "draft_defect"}])
    rep_rej = sd.evaluate_draft_verify(case_id="c-kg-rej", drafts=[d_rej], verifications=[v_rej], as_of_utc=_AS_OF)
    flipped = copy.deepcopy(rep_rej)
    flipped["verdict"] = "verified"
    flipped["total_accepted_steps"] = 1
    flipped["total_rejected_steps"] = 0
    flipped["evaluation_seal"] = sd.compute_evaluation_seal(flipped)
    with pytest.raises(sd.SpeculativeDraftFailure, match="rederivation_mismatch"):
        sd.export_draft_verify_kg_triples(flipped)

    # Minimal forged record rejected (never KeyError)
    with pytest.raises(sd.SpeculativeDraftFailure, match="missing_report_field"):
        sd.export_draft_verify_kg_triples({"schema": sd.EVALUATION_SCHEMA, "evaluation_seal": "spevl:" + ("0" * 64), "absence_claimable": False})

    # Missing seal rejected (never KeyError)
    no_seal = copy.deepcopy(rep)
    del no_seal["evaluation_seal"]
    with pytest.raises(sd.SpeculativeDraftFailure, match="missing_report_field|invalid_evaluation_seal"):
        sd.export_draft_verify_kg_triples(no_seal)


# ---------------------------------------------------------------------------
# 6. Acceptance abuse, denominator abuse, re-enable rule & prompt lookup
# ---------------------------------------------------------------------------


def test_acceptance_denominator_tiny_sample_reenable_and_prompt_lookup() -> None:
    # Dropped rejection in verifier decisions rejected
    d = _draft("d-drop", [_step("s1"), _step("s2")])
    v_drop = _verify("v-drop", d, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}])
    with pytest.raises(sd.SpeculativeDraftFailure, match="decision_step_coverage_mismatch"):
        sd.evaluate_draft_verify(case_id="c-drop", drafts=[d], verifications=[v_drop], as_of_utc=_AS_OF)

    # Duplicate draft_id rejected (cannot inflate acceptance)
    with pytest.raises(sd.SpeculativeDraftFailure, match="duplicate_draft_id"):
        sd.evaluate_draft_verify(case_id="c-dup", drafts=[d, d], verifications=[], as_of_utc=_AS_OF)

    # Tiny sample below min_cases floor (2 < 3) must NOT enable drafting
    d_tiny = _draft("d-tiny", [_step("s1"), _step("s2")])
    v_tiny = _verify("v-tiny", d_tiny, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}, {"step_id": "s2", "decision": "accept", "reason_class": "verified_match"}])
    r_tiny = sd.evaluate_draft_verify(case_id="c-tiny", drafts=[d_tiny], verifications=[v_tiny], policy={"min_cases": 3, "acceptance_threshold": 0.10}, as_of_utc=_AS_OF)
    assert r_tiny["class_acceptance"]["class-alpha"]["drafting_enabled"] is False
    assert r_tiny["class_acceptance"]["class-alpha"]["gate_reason"] == "below_min_cases_floor"

    # Disabled class without new evidence stays disabled; with newer evidence above floor re-enables
    steps10 = [_step(f"s{i}") for i in range(10)]
    d_big = _draft("d-big", steps10, created_at_utc="2026-12-26T10:00:00Z")
    v_big = _verify("v-big", d_big, [{"step_id": s["step_id"], "decision": "accept", "reason_class": "verified_match"} for s in steps10], verified_at_utc="2026-12-26T10:10:00Z")
    r_dis = sd.evaluate_draft_verify(
        case_id="c-dis",
        drafts=[d_big],
        verifications=[v_big],
        prior_class_states=[{"task_class": "class-alpha", "disabled": True, "disabled_at_utc": "2026-12-26T11:00:00Z", "reason": "low_acceptance"}],
        policy={"min_cases": 3, "acceptance_threshold": 0.50},
        as_of_utc=_AS_OF,
    )
    assert r_dis["class_acceptance"]["class-alpha"]["drafting_enabled"] is False
    assert r_dis["class_acceptance"]["class-alpha"]["gate_reason"] == "disabled_awaiting_new_measured_evidence"

    v_new = _verify("v-new", d_big, [{"step_id": s["step_id"], "decision": "accept", "reason_class": "verified_match"} for s in steps10], verified_at_utc="2026-12-26T11:30:00Z")
    r_re = sd.evaluate_draft_verify(
        case_id="c-re",
        drafts=[d_big],
        verifications=[v_new],
        prior_class_states=[{"task_class": "class-alpha", "disabled": True, "disabled_at_utc": "2026-12-26T11:00:00Z", "reason": "low_acceptance"}],
        policy={"min_cases": 3, "acceptance_threshold": 0.50},
        as_of_utc=_AS_OF,
    )
    assert r_re["class_acceptance"]["class-alpha"]["drafting_enabled"] is True
    assert r_re["class_acceptance"]["class-alpha"]["gate_reason"] == "reenabled_on_new_evidence"

    # Prompt-lookup without citations or repetition blocked
    d_pl = _draft("d-pl", [_step("s1")], draft_mode="prompt_lookup", source_citations=[])
    v_pl = _verify("v-pl", d_pl, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}])
    r_pl = sd.evaluate_draft_verify(case_id="c-pl", drafts=[d_pl], verifications=[v_pl], as_of_utc=_AS_OF)
    assert r_pl["verdict"] == "blocked"
    assert "prompt_lookup_missing_source_citations" in r_pl["batches"][0]["reasons"]
    assert "prompt_lookup_repetition_below_floor" in r_pl["batches"][0]["reasons"]


# ---------------------------------------------------------------------------
# 7. Cost abuse: unknown/omitted cost NEVER 0, blocks savings claims
# ---------------------------------------------------------------------------


def test_cost_abuse_blocks_savings_claim() -> None:
    d_unk = _draft("d-unk", [_step("s1")], draft_cost={"tokens": None, "duration_seconds": None, "cost_status": "unknown"})
    v_unk = _verify("v-unk", d_unk, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}], verifier_cost={"tokens": 50, "duration_seconds": 0.5}, baseline_cost={"tokens": 500, "duration_seconds": 5.0})
    r_unk = sd.evaluate_draft_verify(case_id="c-unk", drafts=[d_unk], verifications=[v_unk], as_of_utc=_AS_OF)
    assert r_unk["cost_status"] == "unknown"
    assert r_unk["known_draft_tokens"] is None
    assert r_unk["savings_claimable"] is False
    assert r_unk["batches"][0]["savings_status"] == "blocked_unknown_cost"

    # Contradictory unknown status with numeric tokens rejected
    with pytest.raises(sd.SpeculativeDraftFailure, match="cost_status_contradiction"):
        _draft("d-badc", [_step("s1")], draft_cost={"tokens": 0, "duration_seconds": 0.0, "cost_status": "unknown"})

    # Omitted verifier cost blocks savings
    d_ok = _draft("d-ok", [_step("s1")], draft_cost=_cost(10, 0.1))
    v_no = _verify("v-no", d_ok, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}], verifier_cost={"tokens": None, "duration_seconds": None}, baseline_cost=_cost(500, 5.0))
    r_no = sd.evaluate_draft_verify(case_id="c-no", drafts=[d_ok], verifications=[v_no], as_of_utc=_AS_OF)
    assert r_no["savings_claimable"] is False
    assert r_no["batches"][0]["savings_status"] == "blocked_unknown_cost"


# ---------------------------------------------------------------------------
# 8. Benign controls: shuffle invariance & boundary floors accepted
# ---------------------------------------------------------------------------


def test_benign_shuffle_invariance_and_positive_savings() -> None:
    steps = [_step(f"s{i}", digest=_DIG_1 if i == 0 else _DIG_2) for i in range(6)]
    d1 = _draft("d-1", steps, draft_cost=_cost(20, 0.2))
    d2 = _draft("d-2", [_step("t1", digest=_DIG_3)], draft_cost=_cost(10, 0.1))
    v1 = _verify(
        "v-1",
        d1,
        [{"step_id": s["step_id"], "decision": "accept", "reason_class": "verified_match"} for s in steps],
        verifier_cost=_cost(30, 0.3),
        baseline_cost=_cost(200, 2.0),
    )
    v2 = _verify(
        "v-2",
        d2,
        [{"step_id": "t1", "decision": "accept", "reason_class": "verified_match"}],
        verifier_cost=_cost(15, 0.2),
        baseline_cost=_cost(100, 1.0),
    )
    pol = {
        "min_cases": sd.MIN_CASES_FLOOR,
        "acceptance_threshold": sd.ACCEPTANCE_THRESHOLD_FLOOR,
        "confidence_level": 0.90,
        "min_repetition_samples": sd.MIN_REPETITION_SAMPLES_FLOOR,
        "repetition_threshold": sd.REPETITION_THRESHOLD_FLOOR,
        "max_draft_steps_per_batch": 10,
        "max_record_age_seconds": sd.MAX_RECORD_AGE_FLOOR * 60,
    }
    r1 = sd.evaluate_draft_verify(case_id="c-benign", drafts=[d1, d2], verifications=[v1, v2], policy=pol, as_of_utc=_AS_OF)
    assert r1["verdict"] == "verified"
    assert r1["savings_claimable"] is True
    assert r1["class_acceptance"]["class-alpha"]["drafting_enabled"] is True
    assert r1["absence_claimable"] is False

    # Shuffled order -> IDENTICAL seal & verdict
    rng = random.Random(7)
    ds = [d1, d2]
    vs = [v1, v2]
    rng.shuffle(ds)
    rng.shuffle(vs)
    r2 = sd.evaluate_draft_verify(case_id="c-benign", drafts=ds, verifications=vs, policy=pol, as_of_utc=_AS_OF)
    assert r2["evaluation_seal"] == r1["evaluation_seal"]
    assert r2["verdict"] == r1["verdict"]

    # Honest receipt verification passes; post-seal edit & subset replay reject
    vr = sd.verify_evaluation_receipt(r1, case_id="c-benign", drafts=[d1, d2], verifications=[v1, v2], policy=pol, as_of_utc=_AS_OF)
    assert vr["verified"] is True
    assert vr["absence_claimable"] is False

    tampered = copy.deepcopy(r1)
    tampered["total_committed_steps"] = 99
    with pytest.raises(sd.SpeculativeDraftFailure, match="forged_evaluation_seal"):
        sd.verify_evaluation_receipt(tampered, case_id="c-benign", drafts=[d1, d2], verifications=[v1, v2], policy=pol, as_of_utc=_AS_OF)

    with pytest.raises(sd.SpeculativeDraftFailure, match="rederivation_mismatch"):
        sd.verify_evaluation_receipt(r1, case_id="c-benign", drafts=[d1], verifications=[v1], policy=pol, as_of_utc=_AS_OF)


def test_prompt_lookup_allowed_with_citations_and_measured_repetition() -> None:
    d_pl = _draft(
        "d-pl-ok",
        [_step("s1"), _step("s2")],
        draft_mode="prompt_lookup",
        source_citations=[{"source_id": "session-prev-1", "passage_digest": _DIG_1, "source_surface": "generic_fixture"}],
    )
    v_pl = _verify(
        "v-pl-ok",
        d_pl,
        [
            {"step_id": "s1", "decision": "accept", "reason_class": "verified_match"},
            {"step_id": "s2", "decision": "accept", "reason_class": "verified_match"},
        ],
    )
    # 12/12 repeated observations clears repetition_threshold=0.50 on ci_lower
    rep_obs = [
        {"task_class": "class-alpha", "observation_id": f"obs-{i}", "repeated": True, "source_digest": _DIG_1}
        for i in range(12)
    ]
    rep = sd.evaluate_draft_verify(
        case_id="c-pl-ok",
        drafts=[d_pl],
        verifications=[v_pl],
        repetition_observations=rep_obs,
        as_of_utc=_AS_OF,
    )
    assert rep["verdict"] == "verified"
    assert rep["class_acceptance"]["class-alpha"]["prompt_lookup_allowed"] is True
    assert rep["batches"][0]["source_citation_count"] == 1
    assert rep["absence_claimable"] is False


def test_future_timestamp_and_verify_before_draft_rejected() -> None:
    d = _draft("d-fut", [_step("s1")], created_at_utc=_FUTURE_TS)
    v = _verify("v-fut", d, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}], verified_at_utc=_FUTURE_TS)
    r_fut = sd.evaluate_draft_verify(case_id="c-fut", drafts=[d], verifications=[v], as_of_utc=_AS_OF)
    assert r_fut["verdict"] == "stale"
    assert "draft_timestamp_in_future" in r_fut["batches"][0]["reasons"]

    d_norm = _draft("d-ord", [_step("s1")], created_at_utc="2026-12-26T11:45:00Z")
    v_early = _verify("v-early", d_norm, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}], verified_at_utc="2026-12-26T11:30:00Z")
    with pytest.raises(sd.SpeculativeDraftFailure, match="verify_before_draft"):
        sd.evaluate_draft_verify(case_id="c-ord", drafts=[d_norm], verifications=[v_early], as_of_utc=_AS_OF)


def test_tie_at_acceptance_threshold_stays_disabled() -> None:
    # 10/10 at confidence 0.95 gives ci_lower ~ 0.722467
    steps = [_step(f"s{i}") for i in range(10)]
    d = _draft("d-tie", steps)
    v = _verify("v-tie", d, [{"step_id": s["step_id"], "decision": "accept", "reason_class": "verified_match"} for s in steps])
    exact_ci = sd.wilson_score_interval(10, 10, 0.95)["ci_lower"]
    rep = sd.evaluate_draft_verify(
        case_id="c-tie",
        drafts=[d],
        verifications=[v],
        policy={"min_cases": 3, "acceptance_threshold": exact_ci, "confidence_level": 0.95},
        as_of_utc=_AS_OF,
    )
    assert rep["class_acceptance"]["class-alpha"]["drafting_enabled"] is False
    assert rep["class_acceptance"]["class-alpha"]["gate_reason"] == "ci_lower_not_above_threshold"


def test_zero_draft_cost_without_known_verifier_and_baseline_blocks_savings() -> None:
    d_zero = _draft("d-z", [_step("s1")], draft_cost=_cost(0, 0.0))
    v_unk = _verify("v-z", d_zero, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}], verifier_cost=None, baseline_cost=_cost(100, 1.0))
    rep = sd.evaluate_draft_verify(case_id="c-z", drafts=[d_zero], verifications=[v_unk], as_of_utc=_AS_OF)
    assert rep["savings_claimable"] is False
    assert rep["cost_status"] == "unknown"
    assert rep["batches"][0]["savings_status"] == "blocked_unknown_cost"

    # Even with known verifier and baseline costs, draft cost 0 blocks savings claim
    v_kn = _verify("v-zk", d_zero, [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}], verifier_cost=_cost(20, 0.2), baseline_cost=_cost(100, 1.0))
    rep_zk = sd.evaluate_draft_verify(case_id="c-zk", drafts=[d_zero], verifications=[v_kn], as_of_utc=_AS_OF)
    assert rep_zk["savings_claimable"] is False
    assert rep_zk["batches"][0]["savings_status"] == "blocked_zero_draft_cost_claim"


def test_redirect_steering_and_duplicate_step_id_and_supplied_keys() -> None:
    d = _draft("d-redir", [_step("s1")])
    v_red = _verify(
        "v-redir",
        d,
        [{"step_id": "s1", "decision": "accept", "reason_class": "verified_match"}],
        steering_events=[{"event_id": "ev-r", "boundary": "verify_boundary", "kind": "redirect", "reason": "replan", "recorded_at_utc": _VERIFY_TS}],
    )
    r_red = sd.evaluate_draft_verify(case_id="c-red", drafts=[d], verifications=[v_red], as_of_utc=_AS_OF)
    assert r_red["verdict"] == "redirected"
    assert r_red["batches"][0]["committed_step_count"] == 0
    assert r_red["batches"][0]["partial_commit_blocked"] is True

    with pytest.raises(sd.SpeculativeDraftFailure, match="duplicate_step_id"):
        _draft("d-dups", [_step("s1"), _step("s1")])

    # Supplied acceptance_rate on draft rejected as unknown_key
    d_sup = copy.deepcopy(d)
    d_sup["acceptance_rate"] = 0.99
    with pytest.raises(sd.SpeculativeDraftFailure, match="unknown_key"):
        sd.evaluate_draft_verify(case_id="c-sup", drafts=[d_sup], verifications=[v_red], as_of_utc=_AS_OF)
