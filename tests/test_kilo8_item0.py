"""Permanent negative tests for Kilo #8 Item 0 (kilo #7 residuals)."""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import agents_registry as ar  # noqa: E402
from _compose import context_compaction as cc  # noqa: E402
from _compose import edit_protocol as ep  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import subagent_worktree as sw  # noqa: E402


def test_item03_endpoint_locality_not_label_prefix() -> None:
    # Label "local-evil-external" with NO declared registry record MUST read external!
    r = cc.compact_history(
        [{"role": "user", "content": "private"}],
        summary_payload=None,
        endpoint="local-evil-external",
        may_train=False,
        data_class="investigation",
    )
    assert r["ok"] is False and r["reason"] == "investigation_external_absolute_deny"

    agents = ar.load_agents()["agents"]
    d = sw.validate_delegation(
        agent_name="code", available_agents=agents, depth=0, active_count=0,
        endpoint="local-evil-external", may_train=False, data_class="investigation",
        session_rules=[{"decision": "allow", "tool": "subagent_delegate"}],
    )
    assert d["ok"] is False and d["reason"] == "investigation_external_absolute_deny"


def test_item04_summary_exact_token_binding_rejects_substring_and_empty() -> None:
    s = {"goal": "done run-10", "constraints": [], "progress": "", "decisions": [], "next_steps": []}
    ok, _clean, _errs, unv, _red = cc.validate_anchored_summary(s, bound_record_ids={"run-1"})
    assert ok is True and "goal" in unv  # "run-1" must NOT match "run-10"

    ok2, _c2, _e2, unv2, _r2 = cc.validate_anchored_summary(s, bound_record_ids={""})
    assert ok2 is True and "goal" in unv2  # empty id must NEVER match


def test_item05_patch_unlock_canonicalizes_run_id_and_skips_malformed() -> None:
    rows = [
        {"run_id": f"Run-{i}", "called_endpoint": "kilo-auto-free", "task_class": "diff-edit", "outcome": "completed", "pass": "true"}
        for i in range(5)
    ] + [
        {"run_id": f" run-{i} ", "called_endpoint": "kilo-auto-free", "task_class": "diff-edit", "outcome": "completed", "pass": "true"}
        for i in range(5)
    ] + [
        {"run_id": "bad", "called_endpoint": 123, "task_class": None, "outcome": True, "pass": "true"},
        "not-a-dict",  # type: ignore[list-item]
    ]
    res = ep.is_patch_envelope_unlocked(rows, "kilo-auto-free")
    assert res["unlocked"] is False
    assert res["diff_passes"] == 5  # case/whitespace variants collapsed!


def test_item06_07_08_receipt_types_nested_worktree_unfiltered_diff_and_copy_header(tmp_path: Path) -> None:
    # Bool steps rejected
    bad_rec = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest="a" * 64,
        endpoint="local-qwen-coder", actual_model="qwen", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    bad_rec["steps"] = True
    bad_rec["receipt_seal"] = sw.compute_receipt_seal(bad_rec)
    assert sw.verify_subagent_result(task_id="t1", parent_claimed_verdict="complete", receipt=bad_rec)["reason"] == "invalid_receipt_field:steps"

    # Batch duplicates & extras named
    batch = sw.reconcile_delegation_batch(
        ["t1", "t2"],
        [{"task_id": "t1", "verdict": "complete"}, {"task_id": "t1", "verdict": "complete"}, {"task_id": "extra", "verdict": "complete"}],
    )
    assert batch["duplicate_tasks"] == ["t1"]
    assert batch["extra_tasks"] == ["extra"]
    assert batch["verdict"] == "partial"

    # Nested parent/child worktree overlap refused
    parent_wt = str(tmp_path / "wt")
    child_wt = str(tmp_path / "wt" / "sub")
    assert sw.check_worktree_isolation({"s1": parent_wt, "s2": child_wt})["reason"] == "shared_tree_write_refused"

    # Backslash traversal refused
    assert sw.validate_worktree_path(tmp_path, r"..\escape")[0] is None

    # Empty head/diff demotes unknown
    assert sw.check_worktree_apply(expected_head_sha="", current_head_sha="", expected_diff_sha256="x", current_diff_text="y")["verdict"] == "unknown"

    # copy from/to secret header & auth.txt filtered
    assert pg.is_secret_file_path(Path("auth.txt")) is True
    copy_diff = "diff --git a/note.txt b/copied.txt\ncopy from note.txt\ncopy to auth.txt\n@@ -1 +1 @@\n-COPY_SECRET\n"
    assert "COPY_SECRET" not in pg.filter_secret_diff_hunks(copy_diff)
