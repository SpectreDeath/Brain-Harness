"""Tests for Item 1 (kilo #6): _compose/context_compaction.py negative-test matrix."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import context_compaction as cc  # noqa: E402


_ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]


def _good_summary(progress: str = "Completed step run-1") -> dict[str, Any]:
    return {
        "goal": "Fix residual run-1",
        "constraints": ["stdlib only run-1", "no secrets run-1"],
        "progress": progress,
        "decisions": ["use exact replace run-1"],
        "next_steps": ["run tests run-1"],
    }


def test_threshold_undeclared_window_unknown() -> None:
    assert cc.check_compaction_threshold(1000, None)["status"] == "unknown"
    assert cc.check_compaction_threshold(1000, 0)["should_compact"] is False
    assert cc.check_compaction_threshold(1000, "1000")["status"] == "unknown"
    assert cc.check_compaction_threshold(800, 1000, threshold_pct=0.75)["should_compact"] is True
    assert cc.check_compaction_threshold(500, 1000, threshold_pct=0.75)["should_compact"] is False


def test_compaction_investigation_external_blocked_and_missing_sections() -> None:
    turns = [{"role": "user", "content": "private"}]
    blk = cc.compact_history(turns, summary_payload=_good_summary(), endpoint="kilo-auto-free", may_train=True, data_class="investigation")
    assert blk["ok"] is False and blk["verdict"] == "blocked"
    assert blk["reason"] == "investigation_external_absolute_deny"
    assert blk["loss_ledger"]["kept_verbatim"] == 1

    # Missing summary keeps history uncompacted
    miss = cc.compact_history(turns, summary_payload=None, permission_rules=_ALLOW_SEND)
    assert miss["ok"] is False and miss["verdict"] == "unknown" and miss["kept_uncompacted"] is True

    # Missing required section keeps history uncompacted
    bad_sum = _good_summary()
    del bad_sum["constraints"]
    inc = cc.compact_history(turns, summary_payload=bad_sum, permission_rules=_ALLOW_SEND)
    assert inc["ok"] is False and inc["reason"] == "missing_section:constraints"


def test_compaction_reconciles_pairs_pruning_unverified_progress_and_tokens() -> None:
    turns = [
        {"role": "user", "content": "turn 1"},
        {"role": "tool_result", "tool": "read_file_excerpt", "content": "file body " * 20},
        {"role": "user", "content": "turn 3"},
        {"role": "tool_call", "content": "call git_status"},
        {"role": "tool_result", "tool": "git_status_readonly", "content": "clean"},
        {"role": "assistant", "content": "done"},
    ]
    # keep_tail=2 would land on tool_result -> must pull back to keep tool_call/tool_result pair together!
    res = cc.compact_history(
        turns,
        summary_payload=_good_summary(progress="Claimed done without ledger ref"),
        keep_tail=2,
        model_claimed_tokens_after=1,
        permission_rules=_ALLOW_SEND,
    )
    assert res["ok"] is True
    assert res["verdict"] == "partial"  # unbound progress claim -> partial, never complete
    assert res["progress_unverified"] is True
    assert res["verbatim_tail"][0]["role"] == "tool_call"
    assert len(res["pruned_placeholders"]) == 1
    assert res["pruned_placeholders"][0]["pruned"] is True
    ll = res["loss_ledger"]
    assert ll["kept_verbatim"] + ll["summarized"] + ll["pruned"] == ll["total_turns"] == 6
    assert ll["reconciled"] is True
    assert ll["token_count_mismatch"] is True

    # Bound progress claim with grounded record content -> complete, seal verifies
    res_ok = cc.compact_history(
        turns,
        summary_payload=_good_summary(progress="Verified run-1"),
        keep_tail=2,
        bound_record_ids={"run-1"},
        bound_records={"run-1": "Fix residual stdlib only no secrets use exact replace run tests"},
        permission_rules=_ALLOW_SEND,
    )
    assert res_ok["verdict"] == "complete"
    assert res_ok["progress_unverified"] is False
    assert cc.verify_compaction(res_ok) == (True, None)

    # Tampered seal rejected
    tampered = {**res_ok, "verdict": "blocked"}
    assert cc.verify_compaction(tampered) == (False, "compaction_seal_mismatch")


def test_compaction_bounds_recompaction_and_fixture() -> None:
    huge = [{"role": "user", "content": "x"}] * (cc.MAX_HISTORY_TURNS + 1)
    r_huge = cc.compact_history(huge, summary_payload=_good_summary())
    assert r_huge["ok"] is False and r_huge["reason"] == "history_turn_bound_exceeded"

    r_re = cc.compact_history([{"role": "user", "content": "s"}], summary_payload=_good_summary("Verified run-1"), prior_original_total=12, bound_record_ids={"run-1"}, permission_rules=_ALLOW_SEND)
    assert r_re["loss_ledger"]["original_total_turns"] == 12

    fx = cc.context_compaction_fixture()
    assert set(fx["cases"].keys()) == {"complete", "partial", "unknown", "blocked"}
    for name, case in fx["cases"].items():
        assert case["verdict"] == name
        assert case["absence_claimable"] is False
