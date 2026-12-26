"""Unit & full negative-test matrix for Trend2 #8 Item 1: oracle-verified tasks, custody scan, ungraded != zero."""

from __future__ import annotations

import base64
import copy
import hashlib
import json

import pytest

from _compose import oracle_task as ot


def _dg(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode("utf-8")).hexdigest()


def _honest_packet(**overrides) -> dict:
    pkt = {
        "schema": ot.PACKET_SCHEMA,
        "task_id": "task-case-a-1",
        "instruction": "Fix the off-by-one boundary condition in Subject-1 parser.",
        "starting_state": {
            "ref": "state://case-a/start-v1",
            "digest": _dg("start-state-v1"),
            "files": ["src/parser.py", "README.md"],
        },
        "verifier": {
            "ref": "verif://case-a/hidden-v1",
            "digest": _dg("hidden-verifier-v1"),
            "custody": "hidden",
            "markers": ["HIDDEN_ASSERT_SENTINEL_99"],
        },
        "reference_solution": {
            "ref": "refsol://case-a/hidden-sol-v1",
            "digest": _dg("hidden-ref-sol-v1"),
            "custody": "hidden",
            "markers": ["HIDDEN_REFSOL_MARKER_88"],
        },
        "evaluation_labels": ["correctness"],
        "declared_failure_class": "boundary_off_by_one",
        "provenance": {
            "generator_label": "synth-gen-v1",
            "created_at_utc": "2026-12-26T10:00:00Z",
        },
    }
    pkt.update(overrides)
    return pkt


def _honest_oracle(packet: dict, **overrides) -> dict:
    rec = {
        "schema": ot.ORACLE_RECORD_SCHEMA,
        "task_id": packet["task_id"],
        "packet_digest": ot.compute_packet_digest(packet),
        "starting_state_digest": packet["starting_state"]["digest"],
        "verifier_digest": packet["verifier"]["digest"],
        "reference_solution_digest": packet["reference_solution"]["digest"],
        "recorded_at_utc": "2026-12-26T11:00:00Z",
        "reference_runs": [
            {"run_index": 0, "outcome": "pass", "failure_class": None, "duration_seconds": 1.2, "output_digest": _dg("ref-0")},
            {"run_index": 1, "outcome": "pass", "failure_class": None, "duration_seconds": 1.3, "output_digest": _dg("ref-1")},
        ],
        "start_runs": [
            {"run_index": 0, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 1.0, "output_digest": _dg("st-0")},
            {"run_index": 1, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 1.1, "output_digest": _dg("st-1")},
        ],
    }
    rec.update(overrides)
    return ot.seal_oracle_record(rec)


# ---------------------------------------------------------------------------
# Benign controls
# ---------------------------------------------------------------------------


def test_benign_honest_task_verifies_and_exports_clean_agent_view() -> None:
    pkt = _honest_packet()
    ora = _honest_oracle(pkt)
    res = ot.evaluate_task_packet(pkt, ora, as_of_utc="2026-12-26T12:00:00Z")
    ot.verify_task_verdict(res, pkt, ora, as_of_utc="2026-12-26T12:00:00Z")
    assert res["verdict"] == "verified"
    assert res["custody_status"] == "clean"
    assert res["review_status"] == "pending"
    assert res["generator_provenance_status"] == "declared_claim_unattested"
    assert res["absence_claimable"] is False
    assert res["custody_absence_claimable"] is False

    view = ot.export_agent_packet_view(pkt)
    blob = json.dumps(view)
    assert view["verifier_included"] is False
    assert view["reference_solution_included"] is False
    for secret in ("HIDDEN_ASSERT_SENTINEL_99", "HIDDEN_REFSOL_MARKER_88", pkt["verifier"]["digest"], pkt["reference_solution"]["digest"], pkt["verifier"]["ref"]):
        assert secret not in blob


def test_missing_empty_null_packet_fields_never_verified() -> None:
    assert ot.evaluate_task_packet(None, None)["verdict"] == "incomplete"
    for mod in (
        {"instruction": ""},
        {"instruction": None},
        {"starting_state": None},
        {"verifier": None},
        {"reference_solution": None},
        {"evaluation_labels": []},
        {"evaluation_labels": None},
        {"starting_state": {"ref": "s", "digest": None}},
        {"verifier": {"ref": "v", "digest": "not-sha256", "custody": "hidden"}},
        {"reference_solution": {"ref": "r", "digest": None, "custody": "hidden"}},
    ):
        pkt = _honest_packet(**mod)
        res = ot.evaluate_task_packet(pkt, None, as_of_utc="2026-12-26T12:00:00Z")
        assert res["verdict"] == "incomplete", mod
        assert res["absence_claimable"] is False


def test_type_coercion_rejected_fail_closed() -> None:
    # Policy coercion
    for bad in (
        {"min_oracle_repeats": True},
        {"min_oracle_repeats": "2"},
        {"min_oracle_repeats": -1},
        {"min_oracle_repeats": 10**400},
        {"oracle_timeout_seconds": True},
        {"oracle_timeout_seconds": float("nan")},
        {"oracle_timeout_seconds": float("inf")},
        {"require_both_directions": "true"},
        {"require_custody_clean": 1},
    ):
        with pytest.raises(ot.OracleTaskFailure):
            ot.normalize_policy(bad)

    # Outcome case variant / wrong type rejected
    pkt = _honest_packet()
    for bad_outcome in ("PASS", "Pass", "ok", True, 1, None):
        bad_ora = _honest_oracle(pkt)
        bad_ora["reference_runs"][0]["outcome"] = bad_outcome
        bad_ora.pop("oracle_seal", None)
        bad_ora = ot.seal_oracle_record(bad_ora)
        with pytest.raises(ot.OracleTaskFailure, match="invalid_run_outcome"):
            ot.evaluate_task_packet(pkt, bad_ora, as_of_utc="2026-12-26T12:00:00Z")

    # Duplicate JSON keys & NaN rejected by strict_loads
    with pytest.raises(ot.OracleTaskFailure, match="duplicate_json_key"):
        ot.strict_loads('{"a":1,"a":2}')
    with pytest.raises(ot.OracleTaskFailure, match="non_finite_json_constant"):
        ot.strict_loads('{"t":NaN}')


def test_policy_flips_and_waiver_ceiling_enforced() -> None:
    for bad_key in ("skip_oracle", "accept_ungraded_as_pass", "ungraded_as_zero", "publish_verifier", "best_of_n"):
        with pytest.raises(ot.OracleTaskFailure, match="unknown_key"):
            ot.normalize_policy({bad_key: True})
        with pytest.raises(ot.OracleTaskFailure, match="unknown_key"):
            ot.evaluate_task_packet(_honest_packet(**{bad_key: True}), None)

    for low_repeat in (0, 1):
        with pytest.raises(ot.OracleTaskFailure, match="policy_floor_violation"):
            ot.normalize_policy({"min_oracle_repeats": low_repeat})

    with pytest.raises(ot.OracleTaskFailure, match="policy_floor_violation"):
        ot.normalize_policy({"waiver_ceiling": "verified"})

    # Waiver ceiling is declared_unverified (never verified, never clears blocked)
    pkt_inc = _honest_packet(waiver={"waive": True, "reason": "defer oracle check"})
    res_inc = ot.evaluate_task_packet(pkt_inc, None, as_of_utc="2026-12-26T12:00:00Z")
    assert res_inc["verdict"] == "declared_unverified"
    assert res_inc["waiver_applied"] is True
    assert res_inc["verdict"] != "verified"

    pkt_blk = _honest_packet(waiver={"waive": True, "reason": "try waive always-pass"})
    ora_ap = _honest_oracle(
        pkt_blk,
        start_runs=[
            {"run_index": 0, "outcome": "pass", "failure_class": None, "duration_seconds": 0.5, "output_digest": _dg("ap0")},
            {"run_index": 1, "outcome": "pass", "failure_class": None, "duration_seconds": 0.5, "output_digest": _dg("ap1")},
        ],
    )
    res_blk = ot.evaluate_task_packet(pkt_blk, ora_ap, as_of_utc="2026-12-26T12:00:00Z")
    assert res_blk["verdict"] == "blocked"
    assert res_blk["waiver_applied"] is False


def test_oracle_abuse_matrix() -> None:
    pkt = _honest_packet()

    # Always-pass / start also passes => blocked
    ora_start_pass = _honest_oracle(
        pkt,
        start_runs=[
            {"run_index": 0, "outcome": "pass", "failure_class": None, "duration_seconds": 1.0, "output_digest": _dg("s0")},
            {"run_index": 1, "outcome": "pass", "failure_class": None, "duration_seconds": 1.0, "output_digest": _dg("s1")},
        ],
    )
    assert ot.evaluate_task_packet(pkt, ora_start_pass, as_of_utc="2026-12-26T12:00:00Z")["verdict"] == "blocked"

    # Reference fails verifier => not_verified
    ora_ref_fail = _honest_oracle(
        pkt,
        reference_runs=[
            {"run_index": 0, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 1.0, "output_digest": _dg("r0")},
            {"run_index": 1, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 1.0, "output_digest": _dg("r1")},
        ],
    )
    assert ot.evaluate_task_packet(pkt, ora_ref_fail, as_of_utc="2026-12-26T12:00:00Z")["verdict"] == "not_verified"

    # Always-fail (ref fails, start fails) => not_verified
    assert ot.evaluate_task_packet(pkt, ora_ref_fail, as_of_utc="2026-12-26T12:00:00Z")["verdict"] == "not_verified"

    # Verifier error/timeout graded as ungraded => inconclusive (never fail-of-start!)
    ora_ung = _honest_oracle(
        pkt,
        start_runs=[
            {"run_index": 0, "outcome": "ungraded", "ungraded_reason": "verifier_error", "duration_seconds": 1.0, "output_digest": _dg("u0")},
            {"run_index": 1, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 1.0, "output_digest": _dg("u1")},
        ],
    )
    res_ung = ot.evaluate_task_packet(pkt, ora_ung, as_of_utc="2026-12-26T12:00:00Z")
    assert res_ung["verdict"] == "inconclusive"
    assert res_ung["ungraded_run_count"] == 1

    # Timeout exceeding policy => inconclusive
    ora_to = _honest_oracle(
        pkt,
        start_runs=[
            {"run_index": 0, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 99.0, "output_digest": _dg("t0")},
            {"run_index": 1, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 1.0, "output_digest": _dg("t1")},
        ],
    )
    assert ot.evaluate_task_packet(pkt, ora_to, as_of_utc="2026-12-26T12:00:00Z")["verdict"] == "inconclusive"

    # Flaky oracle (pass then fail) => inconclusive, never best-of
    ora_flaky = _honest_oracle(
        pkt,
        reference_runs=[
            {"run_index": 0, "outcome": "pass", "failure_class": None, "duration_seconds": 1.0, "output_digest": _dg("f0")},
            {"run_index": 1, "outcome": "fail", "failure_class": "boundary_off_by_one", "duration_seconds": 1.0, "output_digest": _dg("f1")},
        ],
    )
    res_flaky = ot.evaluate_task_packet(pkt, ora_flaky, as_of_utc="2026-12-26T12:00:00Z")
    assert res_flaky["verdict"] == "inconclusive"
    assert "flaky_oracle_reference_direction" in res_flaky["reasons"]

    # Wrong failure class on start => inconclusive
    ora_wrong_fc = _honest_oracle(
        pkt,
        start_runs=[
            {"run_index": 0, "outcome": "fail", "failure_class": "unrelated_syntax_error", "duration_seconds": 1.0, "output_digest": _dg("w0")},
            {"run_index": 1, "outcome": "fail", "failure_class": "unrelated_syntax_error", "duration_seconds": 1.0, "output_digest": _dg("w1")},
        ],
    )
    assert ot.evaluate_task_packet(pkt, ora_wrong_fc, as_of_utc="2026-12-26T12:00:00Z")["verdict"] == "inconclusive"

    # Reference solution identical to starting state (digest equality) => not_verified
    same_dg = _dg("identical-state")
    pkt_same = _honest_packet(
        starting_state={"ref": "state://s", "digest": same_dg, "files": ["a.py"]},
        reference_solution={"ref": "ref://r", "digest": same_dg, "custody": "hidden"},
    )
    res_same = ot.evaluate_task_packet(pkt_same, _honest_oracle(pkt_same), as_of_utc="2026-12-26T12:00:00Z")
    assert res_same["verdict"] == "not_verified"
    assert "reference_equals_starting_state" in res_same["reasons"]


def test_custody_abuse_and_declared_encoding_limit() -> None:
    base = _honest_packet()

    # Verifier marker in instruction
    p_instr = _honest_packet(instruction="Solve it. Hint: HIDDEN_ASSERT_SENTINEL_99")
    assert ot.evaluate_task_packet(p_instr, _honest_oracle(p_instr))["verdict"] == "blocked"
    with pytest.raises(ot.OracleTaskFailure, match="custody_leak"):
        ot.export_agent_packet_view(p_instr)

    # Verifier digest in starting_state.files
    p_files = _honest_packet(
        starting_state={"ref": "s", "digest": _dg("st"), "files": [base["verifier"]["digest"]]}
    )
    assert ot.evaluate_task_packet(p_files, _honest_oracle(p_files))["verdict"] == "blocked"

    # Reference solution marker leaked into exported_view (same custody rule!)
    p_exp = _honest_packet(exported_view={"note": "HIDDEN_REFSOL_MARKER_88"})
    res_exp = ot.evaluate_task_packet(p_exp, _honest_oracle(p_exp))
    assert res_exp["verdict"] == "blocked"
    assert res_exp["custody_leaks"][0]["material"] == "reference_solution"

    # Non-hidden custody declaration fails custody check
    p_pub = _honest_packet(verifier={"ref": "v", "digest": _dg("v"), "custody": "public"})
    assert ot.evaluate_task_packet(p_pub, _honest_oracle(p_pub))["verdict"] == "blocked"

    # Obfuscated/base64 verifier marker is a declared scan-scope residual!
    b64_marker = base64.b64encode(b"HIDDEN_ASSERT_SENTINEL_99").decode("ascii")
    p_b64 = _honest_packet(instruction=f"Solve it. Encoded: {b64_marker}")
    c_b64 = ot.scan_verifier_custody(p_b64)
    assert c_b64["custody_absence_claimable"] is False
    assert "base64/hex" in c_b64["custody_scan_scope_limit"]


def test_ungraded_abuse_aggregation_and_spend_honesty() -> None:
    trials = [
        {"trial_id": "t-1", "task_id": "task-1", "outcome": "pass", "spend": {"tokens": 100, "duration_seconds": 1.0, "spend_status": "known"}},
        {"trial_id": "t-2", "task_id": "task-1", "outcome": "fail", "spend": {"tokens": 120, "duration_seconds": 1.2, "spend_status": "known"}},
        {"trial_id": "t-3", "task_id": "task-1", "outcome": "ungraded", "reason_class": "judge_unavailable", "spend": {"tokens": 50, "duration_seconds": None, "spend_status": "partial"}},
    ]
    agg = ot.aggregate_trials(trials)
    assert agg["total_trials"] == 3
    assert agg["graded_count"] == 2
    assert agg["pass_count"] == 1
    assert agg["fail_count"] == 1
    assert agg["ungraded_count"] == 1
    assert agg["ungraded_counts_by_reason"] == {"judge_unavailable": 1}
    assert agg["denominator_policy"] == "all_trials_including_ungraded"
    assert agg["ungraded_coerced_to_zero"] is False
    assert agg["pass_rate_all_trials"] == pytest.approx(1 / 3, abs=1e-5)
    assert agg["pass_rate_graded_only"] == pytest.approx(0.5, abs=1e-5)
    assert agg["spend_coverage"] == "partial"
    assert agg["total_tokens"] is None  # Never coerced to 0 or treated complete!
    assert agg["known_tokens_subtotal"] == 270
    assert agg["billing_status"] == "partial_or_unknown"

    # Ungraded trial without valid reason_class rejected
    with pytest.raises(ot.OracleTaskFailure, match="invalid_ungraded_reason"):
        ot.aggregate_trials([{"trial_id": "t-bad", "task_id": "task-1", "outcome": "ungraded"}])


def test_replay_staleness_label_trust_and_resealed_verdict_forgery() -> None:
    pkt = _honest_packet(declared_labels=["verified", "gold", "human_reviewed"])
    ora = _honest_oracle(pkt)

    # Edited packet invalidates oracle binding
    edited = copy.deepcopy(pkt)
    edited["instruction"] = "Changed instruction text."
    res_edit = ot.evaluate_task_packet(edited, ora, as_of_utc="2026-12-26T12:00:00Z")
    assert res_edit["verdict"] == "inconclusive"
    assert "packet_digest_mismatch" in res_edit["reasons"]
    assert res_edit["label_contradicts_verdict"] is True

    # Verifier changed => stale binding caught
    pkt_v2 = copy.deepcopy(pkt)
    pkt_v2["verifier"]["digest"] = _dg("hidden-verifier-v2")
    res_v2 = ot.evaluate_task_packet(pkt_v2, ora, as_of_utc="2026-12-26T12:00:00Z")
    assert res_v2["verdict"] == "inconclusive"
    assert "verifier_digest_mismatch" in res_v2["reasons"]

    # Stale oracle record caught
    res_stale = ot.evaluate_task_packet(pkt, ora, as_of_utc="2027-06-01T12:00:00Z")
    assert res_stale["verdict"] == "inconclusive"
    assert "stale_oracle_record" in res_stale["reasons"]

    # Future-dated review reads pending, never reviewed!
    pkt_fut_rev = _honest_packet(
        declared_labels=["gold", "human_reviewed"],
        review={"reviewer_id": "rev-1", "reviewed_at_utc": "2028-01-01T00:00:00Z", "status": "approved"},
    )
    res_fut = ot.evaluate_task_packet(pkt_fut_rev, _honest_oracle(pkt_fut_rev), as_of_utc="2026-12-26T12:00:00Z")
    assert res_fut["verdict"] == "verified"
    assert res_fut["review_status"] == "pending"
    assert "future_dated_review_rejected" in res_fut["review_reasons"]
    assert res_fut["label_contradicts_verdict"] is True

    # Valid review reads reviewed
    pkt_rev = _honest_packet(
        declared_labels=["gold", "human_reviewed"],
        review={"reviewer_id": "rev-1", "reviewed_at_utc": "2026-12-26T11:30:00Z", "status": "approved"},
    )
    res_rev = ot.evaluate_task_packet(pkt_rev, _honest_oracle(pkt_rev), as_of_utc="2026-12-26T12:00:00Z")
    assert res_rev["review_status"] == "reviewed"
    assert res_rev["label_contradicts_verdict"] is False

    # Re-sealed forged verdict flipping not_verified/inconclusive -> verified rejected!
    forged = copy.deepcopy(res_edit)
    forged["verdict"] = "verified"
    forged.pop("verdict_seal", None)
    forged["verdict_seal"] = ot._seal(ot.PREFIX_VERDICT, forged)
    with pytest.raises(ot.OracleTaskFailure, match="verdict_rederivation_mismatch"):
        ot.verify_task_verdict(forged, edited, ora, as_of_utc="2026-12-26T12:00:00Z")
