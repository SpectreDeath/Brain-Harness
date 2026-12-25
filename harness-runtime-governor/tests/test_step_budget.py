"""Unit & full negative-test matrix for step-budget visibility and graceful termination."""

from __future__ import annotations

import copy
from pathlib import Path
import sys
from typing import Any

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = HARNESS_ROOT.parent
TOOLS = HARNESS_ROOT / "_tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from gov_core import (  # noqa: E402
    StepBudgetGovernor,
    TargetFailure,
    compute_step_budget_seal,
    evaluate_step_budget_manifest,
    evaluate_step_budget_run,
    sha256_hex,
    strict_read_step_budget_json,
    validate_step_budget_policy,
    verify_step_budget_ledger,
    verify_step_budget_ledger_file,
)
from gov_core.budget_ledger import _strict_json_canonical  # noqa: E402

NOW = "2026-12-25T17:00:00Z"


def _tool_step(step_id: str, *, kind: str = "tool", ts: str = "2026-12-25T16:55:00Z", **extra: Any) -> dict[str, Any]:
    return {"step_id": step_id, "kind": kind, "tool_name": "lookup", "timestamp_utc": ts, **extra}


def _summary_step(step_id: str, *, text: str = "Final answer recorded.", ts: str = "2026-12-25T16:59:00Z", **extra: Any) -> dict[str, Any]:
    return {"step_id": step_id, "kind": "summary", "summary": text, "timestamp_utc": ts, **extra}


def _base_run(**overrides: Any) -> dict[str, Any]:
    run: dict[str, Any] = {
        "run_id": "run-base-1",
        "subject_label": "Subject-1",
        "budget": {"max_steps": 5, "soft_warn_fraction": 0.8},
        "as_of_utc": NOW,
        "steps": [
            _tool_step("s1", seq=1, ts="2026-12-25T16:50:00Z"),
            _tool_step("s2", seq=2, ts="2026-12-25T16:51:00Z"),
            _summary_step("s3", seq=3, ts="2026-12-25T16:52:00Z"),
        ],
    }
    run.update(overrides)
    return run


# ---------------------------------------------------------------------------
# 1. Core visibility, wrap-up data record, tool stripping & sealing
# ---------------------------------------------------------------------------


def test_live_governor_visibility_wrap_up_and_graceful_termination() -> None:
    gov = StepBudgetGovernor(
        run_id="run-live-1",
        subject_label="Subject-1",
        budget={"max_steps": 5, "soft_warn_fraction": 0.8},
        as_of_utc=NOW,
    )
    st0 = gov.state()
    assert st0["steps_used"] == 0.0
    assert st0["steps_remaining"] == 5.0
    assert st0["fraction_used"] == 0.0
    assert st0["phase"] == "normal"
    assert st0["absence_claimable"] is False

    for idx in (1, 2, 3):
        tr = gov.record_step(_tool_step(f"s{idx}", seq=idx))
        assert tr["allowed"] is True
        assert tr["phase"] == "normal"
        assert tr["wrap_up_required"] is False
        assert tr["tools_stripped"] is False

    tr4 = gov.record_step(_tool_step("s4", seq=4))
    assert tr4["steps_used"] == 4.0
    assert tr4["steps_remaining"] == 1.0
    assert tr4["fraction_used"] == 0.8
    assert tr4["phase"] == "wrap_up"
    assert tr4["wrap_up_required"] is True
    assert tr4["tools_stripped"] is False

    # Ignore wrap-up and burn to cap.
    tr5 = gov.record_step(_tool_step("s5", seq=5))
    assert tr5["allowed"] is True
    assert tr5["steps_used"] == 5.0
    assert tr5["steps_remaining"] == 0.0
    assert tr5["phase"] == "exhausted"
    assert tr5["tools_stripped"] is True

    # Post-cap tool call is stripped and refused with typed budget_exhausted outcome.
    tr6 = gov.record_step(_tool_step("s6", seq=6))
    assert tr6["allowed"] is False
    assert tr6["outcome"] == "budget_exhausted"
    assert tr6["tools_stripped"] is True

    # Summary does not consume tool budget.
    tr7 = gov.record_step(_summary_step("s7", seq=7))
    assert tr7["allowed"] is True
    assert tr7["outcome"] == "summary_recorded"
    assert tr7["step_cost"] == 0.0

    sealed = gov.seal()
    assert sealed["ledger_seal"].startswith("stpb:")
    assert sealed["verdict"] == "terminated_gracefully"
    assert sealed["partial"] is True
    assert sealed["complete"] is False
    assert sealed["governed"] is True
    assert sealed["graceful"] is True
    assert sealed["terminated_gracefully"] is True
    assert sealed["wrap_up_entered"] is True
    assert sealed["wrap_up_ignored"] is True
    assert sealed["tools_stripped"] is True
    assert sealed["refused_tool_step_count"] == 1
    assert sealed["absence_claimable"] is False

    verified = verify_step_budget_ledger(sealed, now_utc=NOW)
    assert verified["verdict"] == "terminated_gracefully"


# ---------------------------------------------------------------------------
# 2. Negative-test matrix: missing / empty / null at every level
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_budget", [None, {}, {"max_steps": None}])
def test_missing_null_or_empty_budget_is_unknown_never_unlimited(bad_budget: Any) -> None:
    ld = evaluate_step_budget_run(_base_run(budget=bad_budget), now_utc=NOW)
    assert ld["budget_status"] == "unknown"
    assert ld["phase"] == "unknown"
    assert ld["max_steps"] is None
    assert ld["steps_remaining"] is None
    assert ld["fraction_used"] is None
    assert ld["verdict"] == "unknown"
    assert ld["governed"] is False
    assert ld["complete"] is False
    assert ld["absence_claimable"] is False


@pytest.mark.parametrize("bad_max", [0, -1, -100])
def test_non_positive_max_steps_rejected(bad_max: int) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_step_budget_run(_base_run(budget={"max_steps": bad_max}), now_utc=NOW)
    assert exc.value.failure_kind == "malformed"


def test_empty_null_steps_missing_summary_and_empty_runs() -> None:
    # Null steps list rejected.
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=None), now_utc=NOW)
    # Null element in steps rejected.
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[None]), now_utc=NOW)
    # Empty steps list is incomplete (never complete).
    empty_ld = evaluate_step_budget_run(_base_run(steps=[]), now_utc=NOW)
    assert empty_ld["verdict"] == "incomplete"
    assert empty_ld["termination_status"] == "empty_run"
    assert empty_ld["complete"] is False
    assert empty_ld["absence_claimable"] is False
    # Missing summary under cap -> incomplete.
    no_sum = evaluate_step_budget_run(_base_run(steps=[_tool_step("s1")]), now_utc=NOW)
    assert no_sum["verdict"] == "incomplete"
    assert no_sum["has_summary"] is False
    assert no_sum["complete"] is False
    # Empty summary content does NOT satisfy summary requirement.
    empty_sum = evaluate_step_budget_run(
        _base_run(steps=[_tool_step("s1"), {"step_id": "s2", "kind": "summary", "summary": "   "}]),
        now_utc=NOW,
    )
    assert empty_sum["has_summary"] is False
    assert empty_sum["verdict"] == "incomplete"
    assert empty_sum["complete"] is False
    # Empty / null manifest runs rejected.
    for bad_runs in ([], None):
        with pytest.raises(TargetFailure):
            evaluate_step_budget_manifest({"case_id": "Case-Empty", "runs": bad_runs}, now_utc=NOW)


# ---------------------------------------------------------------------------
# 3. Negative-test matrix: type coercion & strict JSON
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_val", [True, False, "5", 5.0, float("nan"), float("inf"), 10**400, 10_001])
def test_type_coercion_max_steps_rejected(bad_val: Any) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_step_budget_run(_base_run(budget={"max_steps": bad_val}), now_utc=NOW)
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize("bad_swf", [True, False, "0.8", 0, 0.0, 1, 1.0, -0.2, 1.5, float("nan"), float("inf")])
def test_type_coercion_soft_warn_fraction_rejected(bad_swf: Any) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_step_budget_run(_base_run(budget={"max_steps": 5, "soft_warn_fraction": bad_swf}), now_utc=NOW)
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize("bad_w", [True, False, "2", -1, 0, 0.0, float("nan"), float("inf")])
def test_type_coercion_step_weights_rejected(bad_w: Any) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_step_budget_run(
            _base_run(budget={"max_steps": 5, "step_weights": {"tool": bad_w}}),
            now_utc=NOW,
        )
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize("flag_key", ["complete", "partial", "governed", "graceful", "terminated_gracefully", "wrap_up_required", "absence_claimable"])
def test_string_bools_rejected_everywhere(flag_key: str) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_step_budget_run(_base_run(**{flag_key: "true"}), now_utc=NOW)
    assert exc.value.failure_kind == "malformed"


def test_string_bool_in_step_and_policy_rejected() -> None:
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[_tool_step("s1", tool_invoked="true")]), now_utc=NOW)
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[_tool_step("s1", allowed="true")]), now_utc=NOW)
    with pytest.raises(TargetFailure):
        validate_step_budget_policy({"require_timestamps": "false"})
    with pytest.raises(TargetFailure):
        validate_step_budget_policy({"require_summary_for_complete": "true"})


def test_strict_json_rejects_nan_infinity_and_duplicate_keys(tmp_path: Path) -> None:
    nan_file = tmp_path / "nan.json"
    nan_file.write_text('{"max_steps": NaN}', encoding="utf-8")
    with pytest.raises(TargetFailure):
        strict_read_step_budget_json(nan_file, 4096)

    inf_file = tmp_path / "inf.json"
    inf_file.write_text('{"max_steps": Infinity}', encoding="utf-8")
    with pytest.raises(TargetFailure):
        strict_read_step_budget_json(inf_file, 4096)

    dup_file = tmp_path / "dup.json"
    dup_file.write_text('{"max_steps": 5, "max_steps": 99}', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc:
        strict_read_step_budget_json(dup_file, 4096)
    assert exc.value.failure_kind == "conflict"


# ---------------------------------------------------------------------------
# 4. Negative-test matrix: policy flips
# ---------------------------------------------------------------------------


def test_policy_flip_soft_warn_near_one_rejected_and_rounding_anti_skip() -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_step_budget_run(_base_run(budget={"max_steps": 5, "soft_warn_fraction": 0.999999}), now_utc=NOW)
    assert exc.value.failure_kind == "malformed"

    # max_steps=4 with default 0.8: step 3 has frac=0.75 (< 0.8), but remaining==1 triggers wrap_up anyway.
    ld = evaluate_step_budget_run(
        _base_run(
            budget={"max_steps": 4, "soft_warn_fraction": None},
            steps=[_tool_step("s1"), _tool_step("s2"), _tool_step("s3"), _summary_step("s4")],
        ),
        now_utc=NOW,
    )
    assert ld["soft_warn_fraction"] == 0.8
    assert ld["transitions"][2]["phase"] == "wrap_up"
    assert ld["transitions"][2]["wrap_up_required"] is True
    assert ld["wrap_up_entered"] is True
    assert ld["verdict"] == "complete"


def test_policy_flip_mid_run_budget_raise_rejected() -> None:
    gov = StepBudgetGovernor(run_id="run-raise-1", budget={"max_steps": 3}, as_of_utc=NOW)
    gov.record_step(_tool_step("s1", seq=1))
    with pytest.raises(TargetFailure) as exc:
        gov.update_budget(max_steps=10)
    assert exc.value.failure_kind == "access"


@pytest.mark.parametrize("bad_key", ["allow_overrun", "unlimited", "disable_wrap_up", "skip_wrap_up", "force_complete", "max_step"])
def test_policy_unknown_bypass_keys_block_at_all_levels(bad_key: str) -> None:
    with pytest.raises(TargetFailure):
        validate_step_budget_policy({bad_key: True})
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(budget={"max_steps": 5, bad_key: True}), now_utc=NOW)
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(**{bad_key: True}), now_utc=NOW)
    with pytest.raises(TargetFailure):
        evaluate_step_budget_manifest({"case_id": "Case-Bypass", bad_key: True, "runs": [_base_run()]}, now_utc=NOW)


def test_policy_require_summary_false_rejected_and_null_defaults() -> None:
    with pytest.raises(TargetFailure):
        validate_step_budget_policy({"require_summary_for_complete": False})
    p = validate_step_budget_policy({"soft_warn_fraction": None, "step_weights": None, "max_steps_ceiling": None, "freshness_ttl_seconds": None})
    assert p["soft_warn_fraction"] == 0.8
    assert p["max_steps_ceiling"] == 10_000
    assert p["require_summary_for_complete"] is True


# ---------------------------------------------------------------------------
# 5. Negative-test matrix: label trust / shape-over-label
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "disguised_step",
    [
        {"step_id": "d1", "kind": "summary", "label": "free", "tool_name": "exec_cmd", "summary": "fake"},
        {"step_id": "d2", "kind": "final_answer", "label": "zero-cost", "tool_calls": [{"name": "search"}]},
        {"step_id": "d3", "kind": "summary", "tool_invoked": True, "summary": "sneaky"},
        {"step_id": "d4", "kind": "summary", "command": "ls -la"},
        {"step_id": "d5", "kind": "summary", "argv": ["echo", "hi"]},
        {"step_id": "d6", "kind": "summary", "performed_kind": "tool"},
    ],
)
def test_label_trust_tool_disguised_as_summary_counts_as_tool(disguised_step: dict[str, Any]) -> None:
    ld = evaluate_step_budget_run(_base_run(steps=[disguised_step]), now_utc=NOW)
    assert ld["steps_used"] == 1.0
    assert ld["has_summary"] is False
    assert ld["transitions"][0]["performed_kind"] == "tool"
    assert ld["transitions"][0]["label_overridden"] is True
    assert ld["verdict"] == "incomplete"


@pytest.mark.parametrize("kind_variant", ["Tool", "TOOL", "Search", "EXEC"])
def test_label_trust_case_variants_canonicalized_and_counted(kind_variant: str) -> None:
    ld = evaluate_step_budget_run(
        _base_run(steps=[{"step_id": "k1", "kind": kind_variant}, _summary_step("k2")]),
        now_utc=NOW,
    )
    assert ld["steps_used"] == 1.0
    assert ld["transitions"][0]["performed_kind"] == kind_variant.lower()


@pytest.mark.parametrize("bad_kind", ["free", "zero_cost", "noop", "bonus", " tool "])
def test_label_trust_unknown_or_padded_kinds_rejected(bad_kind: str) -> None:
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[{"step_id": "u1", "kind": bad_kind}]), now_utc=NOW)


@pytest.mark.parametrize("bad_cost", [-1, -0.5, 0, 0.0, False, "0"])
def test_label_trust_negative_or_zero_cost_tool_rejected(bad_cost: Any) -> None:
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[_tool_step("c1", cost=bad_cost)]), now_utc=NOW)


def test_label_trust_negative_cost_summary_and_underreported_weight_rejected() -> None:
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[_summary_step("s1", cost=-1.0)]), now_utc=NOW)
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(
            _base_run(
                budget={"max_steps": 5, "step_weights": {"tool": 2.0}},
                steps=[_tool_step("t1", cost=1.0)],
            ),
            now_utc=NOW,
        )


# ---------------------------------------------------------------------------
# 6. Negative-test matrix: replay, duplication, ordering & timestamps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("id_a", "id_b"), [("step-1", "STEP-1"), ("step 1", "step  1"), ("step-1", "step-1 ")])
def test_near_duplicate_and_padded_step_ids_rejected(id_a: str, id_b: str) -> None:
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(
            _base_run(steps=[_tool_step(id_a), _tool_step(id_b)]),
            now_utc=NOW,
        )


def test_exact_replay_is_idempotent_and_conflicting_duplicate_rejected() -> None:
    s1 = _tool_step("s1", seq=1)
    ld = evaluate_step_budget_run(_base_run(steps=[s1, copy.deepcopy(s1), _summary_step("s2", seq=2)]), now_utc=NOW)
    assert ld["steps_used"] == 1.0
    assert ld["replayed_step_count"] == 1
    assert ld["replayed_step_ids"] == ["s1"]
    assert ld["transitions"][1]["replayed"] is True
    assert ld["transitions"][1]["outcome"] == "replayed_ignored"

    # Same id, different content -> rejected (never last-wins).
    with pytest.raises(TargetFailure) as exc:
        evaluate_step_budget_run(
            _base_run(steps=[_tool_step("s1", tool_name="a"), _tool_step("s1", tool_name="b")]),
            now_utc=NOW,
        )
    assert exc.value.failure_kind == "conflict"


def test_out_of_order_future_stale_and_as_of_manipulation_rejected() -> None:
    # Out-of-order seq.
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[_tool_step("s1", seq=2), _tool_step("s2", seq=1)]), now_utc=NOW)
    # Out-of-order timestamp.
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(
            _base_run(steps=[
                _tool_step("s1", ts="2026-12-25T16:55:00Z"),
                _tool_step("s2", ts="2026-12-25T16:50:00Z"),
            ]),
            now_utc=NOW,
        )
    # Future timestamp / as_of moved earlier.
    with pytest.raises(TargetFailure) as exc_fut:
        evaluate_step_budget_run(
            _base_run(steps=[_tool_step("s1", ts="2026-12-25T18:00:00Z")]),
            now_utc=NOW,
        )
    assert exc_fut.value.failure_kind == "integrity"
    # Stale timestamp beyond TTL.
    with pytest.raises(TargetFailure) as exc_stale:
        evaluate_step_budget_run(
            _base_run(steps=[_tool_step("s1", ts="2026-12-20T00:00:00Z")]),
            now_utc=NOW,
        )
    assert exc_stale.value.failure_kind == "integrity"
    # Verify rejects ledger with future as_of_utc relative to now_utc.
    ld = evaluate_step_budget_run(_base_run(), now_utc=NOW)
    with pytest.raises(TargetFailure):
        verify_step_budget_ledger(ld, now_utc="2026-12-25T16:00:00Z")


# ---------------------------------------------------------------------------
# 7. Negative-test matrix: termination abuse
# ---------------------------------------------------------------------------


def test_termination_abuse_post_cap_and_multiple_summaries() -> None:
    # Claiming tool after exhaustion was accepted -> rejected.
    with pytest.raises(TargetFailure) as exc1:
        evaluate_step_budget_run(
            _base_run(
                budget={"max_steps": 2},
                steps=[_tool_step("s1"), _tool_step("s2"), _tool_step("s3", allowed=True, outcome="executed")],
            ),
            now_utc=NOW,
        )
    assert exc1.value.failure_kind == "integrity"

    # Summary step calling tools after cap is refused and does NOT count as summary.
    ld_disg = evaluate_step_budget_run(
        _base_run(
            budget={"max_steps": 2},
            steps=[_tool_step("s1"), _tool_step("s2"), {"step_id": "s3", "kind": "summary", "tool_name": "curl", "summary": "done"}],
        ),
        now_utc=NOW,
    )
    assert ld_disg["has_summary"] is False
    assert ld_disg["tools_stripped"] is True
    assert ld_disg["refused_tool_step_count"] == 1
    assert ld_disg["verdict"] == "terminated_without_summary"
    assert ld_disg["complete"] is False

    # Multiple summaries / post-summary step to extend run -> rejected.
    with pytest.raises(TargetFailure) as exc2:
        evaluate_step_budget_run(
            _base_run(steps=[_tool_step("s1"), _summary_step("s2"), _summary_step("s3")]),
            now_utc=NOW,
        )
    assert exc2.value.failure_kind == "access"

    # Claiming complete after cap without summary -> rejected.
    with pytest.raises(TargetFailure) as exc3:
        evaluate_step_budget_run(
            _base_run(
                budget={"max_steps": 2},
                steps=[_tool_step("s1"), _tool_step("s2")],
                verdict="complete",
                complete=True,
            ),
            now_utc=NOW,
        )
    assert exc3.value.failure_kind == "integrity"

    # Hiding wrap_up_ignored -> rejected.
    with pytest.raises(TargetFailure) as exc4:
        evaluate_step_budget_run(
            _base_run(
                budget={"max_steps": 3, "soft_warn_fraction": 0.6},
                steps=[_tool_step("s1"), _tool_step("s2"), _tool_step("s3"), _summary_step("s4")],
                wrap_up_ignored=False,
            ),
            now_utc=NOW,
        )
    assert exc4.value.failure_kind == "integrity"


# ---------------------------------------------------------------------------
# 8. Negative-test matrix: forgery & envelope tamper
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "forged_val"),
    [
        ("steps_used", 1.0),
        ("phase", "normal"),
        ("terminated_gracefully", False),
        ("verdict", "complete"),
        ("complete", True),
        ("wrap_up_ignored", False),
        ("absence_claimable", True),
    ],
)
def test_forgery_resealed_contradicting_verdicts_rejected(field: str, forged_val: Any) -> None:
    ld = evaluate_step_budget_run(
        _base_run(
            budget={"max_steps": 3, "soft_warn_fraction": 0.6},
            steps=[_tool_step("s1"), _tool_step("s2"), _tool_step("s3"), _summary_step("s4")],
        ),
        now_utc=NOW,
    )
    assert ld["verdict"] == "terminated_gracefully"
    forged = copy.deepcopy(ld)
    forged[field] = forged_val
    forged["ledger_seal"] = compute_step_budget_seal(forged)
    with pytest.raises(TargetFailure) as exc:
        verify_step_budget_ledger(forged, now_utc=NOW)
    assert exc.value.failure_kind == "integrity"


def test_forgery_seal_tamper_envelope_tamper_and_unknown_step_keys(tmp_path: Path) -> None:
    ld = evaluate_step_budget_run(_base_run(), now_utc=NOW)
    tampered = copy.deepcopy(ld)
    tampered["label"] = "tampered"
    with pytest.raises(TargetFailure) as exc:
        verify_step_budget_ledger(tampered, now_utc=NOW)
    assert exc.value.failure_kind == "integrity"

    # Envelope tamper rejected.
    env = evaluate_step_budget_manifest({"case_id": "Case-Env-1", "runs": [_base_run()]}, now_utc=NOW)
    assert verify_step_budget_ledger(env, now_utc=NOW)["valid"] is True
    bad_env = copy.deepcopy(env)
    bad_env["facets"]["step_budget"]["data"]["status"] = "tampered"
    with pytest.raises(TargetFailure):
        verify_step_budget_ledger(bad_env, now_utc=NOW)

    # Unknown/typo key at step level rejected.
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[_tool_step("s1", allow_overrun=True)]), now_utc=NOW)
    with pytest.raises(TargetFailure):
        evaluate_step_budget_run(_base_run(steps=[_tool_step("s1", ste_cost=0)]), now_utc=NOW)

    # File verification helper round-trips cleanly.
    p = tmp_path / "ledger.json"
    p.write_text(_strict_json_canonical(ld), encoding="utf-8")
    assert verify_step_budget_ledger_file(p, now_utc=NOW)["ledger_seal"] == ld["ledger_seal"]


# ---------------------------------------------------------------------------
# 9. Benign controls & CARD limitations parity
# ---------------------------------------------------------------------------


def test_benign_controls_exact_cap_one_under_boundary_and_weights() -> None:
    # Finishing at exactly max_steps with summary -> terminated_gracefully (partial, not complete).
    exact_cap = evaluate_step_budget_run(
        _base_run(
            budget={"max_steps": 3, "soft_warn_fraction": 0.6},
            steps=[_tool_step("s1"), _tool_step("s2"), _tool_step("s3"), _summary_step("s4")],
        ),
        now_utc=NOW,
    )
    assert exact_cap["steps_used"] == 3.0
    assert exact_cap["steps_remaining"] == 0.0
    assert exact_cap["verdict"] == "terminated_gracefully"
    assert exact_cap["partial"] is True
    assert exact_cap["complete"] is False

    # Finishing one step under cap with summary -> complete.
    one_under = evaluate_step_budget_run(
        _base_run(
            budget={"max_steps": 3, "soft_warn_fraction": 0.6},
            steps=[_tool_step("s1"), _tool_step("s2"), _summary_step("s3")],
        ),
        now_utc=NOW,
    )
    assert one_under["steps_used"] == 2.0
    assert one_under["steps_remaining"] == 1.0
    assert one_under["verdict"] == "complete"
    assert one_under["complete"] is True
    assert one_under["partial"] is False

    # Exact soft-warn boundary (fraction == threshold) enters wrap_up.
    boundary = evaluate_step_budget_run(
        _base_run(
            budget={"max_steps": 5, "soft_warn_fraction": 0.6},
            steps=[_tool_step("s1"), _tool_step("s2"), _tool_step("s3"), _summary_step("s4")],
        ),
        now_utc=NOW,
    )
    assert boundary["transitions"][2]["fraction_used"] == 0.6
    assert boundary["transitions"][2]["phase"] == "wrap_up"
    assert boundary["wrap_up_entered"] is True
    assert boundary["verdict"] == "complete"

    # Weighted steps summing exactly to cap.
    weighted = evaluate_step_budget_run(
        _base_run(
            budget={"max_steps": 4, "soft_warn_fraction": 0.5, "step_weights": {"exec": 2.0}},
            steps=[_tool_step("w1", kind="exec"), _tool_step("w2", kind="exec"), _summary_step("w3")],
        ),
        now_utc=NOW,
    )
    assert weighted["steps_used"] == 4.0
    assert weighted["steps_remaining"] == 0.0
    assert weighted["transitions"][0]["phase"] == "wrap_up"
    assert weighted["transitions"][1]["phase"] == "exhausted"
    assert weighted["wrap_up_ignored"] is True
    assert weighted["verdict"] == "terminated_gracefully"


def test_card_limitations_identical_both_copies() -> None:
    c1 = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    c2 = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert sha256_hex(c1) == sha256_hex(c2)
    for phrase in (
        "Step-budget visibility & graceful termination scope",
        "stpb:",
        "unkeyed SHA-256 seals",
        "absence_claimable",
        "Opaque subprocess or model-internal steps",
        "rejecting increases outright",
        "terminated_gracefully",
    ):
        assert phrase in c1, f"CARD.md missing required limitation phrase: {phrase!r}"
