"""Tests for Item 1 (kilo #7): _compose/subagent_worktree.py negative-test matrix."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import agents_registry as ar  # noqa: E402
from _compose import subagent_worktree as sw  # noqa: E402


def test_delegation_depth_concurrency_mode_and_investigation_guards() -> None:
    agents = ar.load_agents()["agents"]
    allow = [{"decision": "allow", "tool": "subagent_delegate"}]

    # Valid delegation for mode="all" agent ("code")
    ok = sw.validate_delegation(agent_name="code", available_agents=agents, depth=0, active_count=0, endpoint="local-qwen-coder", session_rules=allow)
    assert ok["ok"] is True and ok["next_depth"] == 1

    # Depth bound blocks spawn loop
    d_blk = sw.validate_delegation(agent_name="code", available_agents=agents, depth=sw.MAX_DELEGATION_DEPTH, active_count=0, endpoint="local-qwen-coder", session_rules=allow)
    assert d_blk["ok"] is False and d_blk["reason"] == "delegation_depth_exceeded"

    # Concurrency bound blocks excess parallel subagents
    c_blk = sw.validate_delegation(agent_name="code", available_agents=agents, depth=0, active_count=sw.MAX_CONCURRENT_SUBAGENTS, endpoint="local-qwen-coder", session_rules=allow)
    assert c_blk["ok"] is False and c_blk["reason"] == "concurrency_bound_exceeded"

    # Primary-only agent ("plan") refused as subagent
    m_blk = sw.validate_delegation(agent_name="plan", available_agents=agents, depth=0, active_count=0, endpoint="local-qwen-coder", session_rules=allow)
    assert m_blk["ok"] is False and "agent_mode_mismatch" in m_blk["reason"]

    # Unknown agent refused (never defaults to code)
    u_blk = sw.validate_delegation(agent_name="ghost", available_agents=agents, depth=0, active_count=0, endpoint="local-qwen-coder", session_rules=allow)
    assert u_blk["ok"] is False and u_blk["reason"] == "agent_unavailable"

    # Investigation-class material never delegates externally (even non-may-train)
    i_blk = sw.validate_delegation(agent_name="code", available_agents=agents, depth=0, active_count=0, endpoint="custom-ext", may_train=False, data_class="investigation", session_rules=allow)
    assert i_blk["ok"] is False and i_blk["reason"] == "investigation_external_absolute_deny"


def test_receipt_binding_mismatch_missing_tamper_and_batch_denominator() -> None:
    rec = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest="a" * 64,
        endpoint="local-qwen-coder", actual_model="qwen", steps=2, tool_calls=1,
        diff_text="diff --git a/auth.json b/auth.json\n@@ -1 +1 @@\n-SECRET_BODY\n+NEW\n",
        ledger_row_count=2, verdict="complete",
    )
    assert "SECRET_BODY" not in rec["diff_preview"]
    assert sw.verify_subagent_result(
        task_id="t1", parent_claimed_verdict="complete", receipt=rec,
        available_agents={"code": {"definition_digest": "a" * 64}},
        available_endpoints={"local-qwen-coder": {"label": "local-qwen-coder", "kind": "local", "transport": "loopback_http", "may_train": False}},
        allowed_models={"qwen"},
        expected_ledger_row_count=2,
    )["verdict"] == "complete"

    # Missing receipt -> unknown
    assert sw.verify_subagent_result(task_id="t1", parent_claimed_verdict="complete", receipt=None)["reason"] == "missing_subagent_receipt"

    # Receipt for different task -> blocked
    assert sw.verify_subagent_result(task_id="t2", parent_claimed_verdict="complete", receipt=rec)["reason"] == "receipt_task_mismatch"

    # Tampered receipt -> blocked
    tampered = {**rec, "steps": 99}
    assert sw.verify_subagent_result(task_id="t1", parent_claimed_verdict="complete", receipt=tampered)["reason"] == "receipt_seal_mismatch"

    # Parent claiming complete while child partial -> demoted
    part = sw.make_subagent_receipt(
        run_id="r2", task_id="t3", agent="code", agent_definition_digest="a" * 64,
        endpoint="local-qwen-coder", actual_model="qwen", steps=2, tool_calls=1,
        diff_text="", ledger_row_count=2, verdict="partial", reason="step_limit",
    )
    res_p = sw.verify_subagent_result(task_id="t3", parent_claimed_verdict="complete", receipt=part)
    assert res_p["verdict"] == "partial" and res_p["reason"] == "child_verdict_not_complete"

    # Batch denominator reconciliation
    batch = sw.reconcile_delegation_batch(["t1", "t2"], [{"task_id": "t1", "verdict": "complete"}])
    assert batch["tasks_declared"] == 2 and batch["tasks_returned"] == 1
    assert batch["missing_tasks"] == ["t2"] and batch["verdict"] == "partial"


def test_worktree_isolation_paths_apply_drift_discard_and_fixture(tmp_path: Path) -> None:
    # Traversal / .git / secret paths refused
    for bad in ("../wt", ".git/wt", "credentials/wt"):
        assert sw.validate_worktree_path(tmp_path, bad)[0] is None, bad

    # Shared-tree writes refused
    wt_a = str(tmp_path / "wt_a")
    wt_b = str(tmp_path / "wt_b")
    assert sw.check_worktree_isolation({"s1": wt_a, "s2": wt_a})["reason"] == "shared_tree_write_refused"
    assert sw.check_worktree_isolation({"s1": wt_a, "s2": wt_b})["ok"] is True

    # Apply hash binding & drift refusal
    diff = "diff --git a/app.py b/app.py\n@@ -1 +1 @@\n-x=1\n+x=2\n"
    d_sha = hashlib.sha256(diff.encode("utf-8")).hexdigest()
    assert sw.check_worktree_apply(expected_head_sha="h1", current_head_sha="h1", expected_diff_sha256=d_sha, current_diff_text=diff)["ok"] is True
    assert sw.check_worktree_apply(expected_head_sha="h1", current_head_sha="h2", expected_diff_sha256=d_sha, current_diff_text=diff)["reason"] == "worktree_drift_refused"

    # Discard with uncommitted changes refuses naming files unless confirmed
    d1 = sw.check_worktree_discard(uncommitted_files=["app.py"], confirm_uncommitted_discard=False)
    assert d1["ok"] is False and d1["reason"] == "uncommitted_changes_named" and d1["uncommitted_files"] == ["app.py"]
    assert sw.check_worktree_discard(uncommitted_files=["app.py"], confirm_uncommitted_discard=True)["ok"] is True

    # Honest fixture
    fx = sw.subagent_worktree_fixture()
    assert set(fx["cases"].keys()) == {"complete", "partial", "unknown", "blocked"}
    for name, case in fx["cases"].items():
        assert case["verdict"] == name and case["absence_claimable"] is False
