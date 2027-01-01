"""Permanent negative tests for the Kilo #1-#8 completion fold."""

from __future__ import annotations

import math
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import agents_registry as ar  # noqa: E402
from _compose import context_compaction as cc  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import session_protocol as sp  # noqa: E402
from _compose import subagent_worktree as sw  # noqa: E402

_LOCAL_EP = {"kind": "local", "transport": "loopback_http", "may_train": False}


def test_fold_secret_stems_generic_key_auth_and_kubeconfig() -> None:
    for bad in ("signing_key", "access_key.txt", "auth.conf", "auth.properties", "kubeconfig", "config/kubeconfig"):
        assert pg.is_secret_file_path(Path(bad)) is True, bad
    for good in ("setup-guide.md", "api-reference.md", "auth-overview.md"):
        assert pg.is_secret_file_path(Path(good)) is False, good


def test_fold_compaction_tail_redaction_empty_extra_and_sentence_end_id() -> None:
    # Trailing punctuation after bound id binds; substring run-10 still refused
    assert cc._exact_id_bound("Verified run-1.", {"run-1"}) is True
    assert cc._exact_id_bound("Verified run-10.", {"run-1"}) is False

    # All-empty summary refused
    empty_s = {k: "" for k in cc.REQUIRED_SECTIONS}
    assert cc.validate_anchored_summary(empty_s)[0] is False

    # Extra key refused
    extra_s = {**empty_s, "goal": "ok run-1", "extra": "bad"}
    assert cc.validate_anchored_summary(extra_s, bound_record_ids={"run-1"})[2] == ["extra_summary_key:extra"]

    # Non-int keep_tail / prior_original_total demote safely
    assert cc.compact_history([], keep_tail=True)["reason"] == "invalid_keep_tail"  # type: ignore[arg-type]
    assert cc.compact_history([], keep_tail="2")["reason"] == "invalid_keep_tail"  # type: ignore[arg-type]
    assert cc.compact_history([], prior_original_total=math.nan)["reason"] == "invalid_prior_original_total"  # type: ignore[arg-type]

    # password= redacted in verbatim_tail and demotes to partial
    turns = [{"role": "user", "content": "password=mysecretpass"}]
    s = {"goal": "x run-1", "constraints": [], "progress": "", "decisions": [], "next_steps": []}
    res = cc.compact_history(
        turns, summary_payload=s, keep_tail=1, bound_record_ids={"run-1"},
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
    )
    assert res["ok"] is True
    assert "mysecretpass" not in str(res["verbatim_tail"])
    assert res["secret_redactions_count"] >= 1
    assert res["verdict"] == "partial"


def test_fold_receipt_steps_zero_and_batch_receipt_canonical_ids() -> None:
    r0 = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest="a" * 64,
        endpoint="local-qwen-coder", actual_model="qwen", steps=0, tool_calls=0,
        diff_text="", ledger_row_count=0, verdict="complete",
    )
    assert sw.verify_subagent_result(task_id="t1", parent_claimed_verdict="complete", receipt=r0)["reason"] == "zero_steps_never_complete"

    # Verdict-only without receipt is NEVER complete
    b_unv = sw.reconcile_delegation_batch(["t1"], [{"task_id": " t1 ", "verdict": "complete"}])
    assert b_unv["verdict"] == "partial"
    assert b_unv["unverified_receipts"] == ["t1"]

    # Declared duplicates & malformed results named
    b_dup = sw.reconcile_delegation_batch(["t1", "T1"], ["bad-item"])  # type: ignore[list-item]
    assert b_dup["declared_duplicates"] == ["t1"]
    assert b_dup["malformed_results"] == 1

    # Valid receipt + canonical id + registries + ledger count completes
    r_ok = sw.make_subagent_receipt(
        run_id="r2", task_id="t1", agent="code", agent_definition_digest="a" * 64,
        endpoint="local-qwen-coder", actual_model="qwen", steps=2, tool_calls=1,
        diff_text="", ledger_row_count=2, verdict="complete",
    )
    b_ok = sw.reconcile_delegation_batch(
        ["t1"],
        [{"task_id": "t1", "verdict": "complete", "receipt": r_ok}],
        available_agents={"code": {"definition_digest": "a" * 64}},
        available_endpoints={"local-qwen-coder": _LOCAL_EP},
        allowed_models={"qwen"},
        expected_ledger_counts={"t1": 2},
    )
    assert b_ok["verdict"] == "complete"


def test_fold_session_validation_nested_flip_fork_same_id_and_cmd_model() -> None:
    # Nested policy-flip key refused
    assert sp.validate_envelope({"version": "1.0", "op": "create", "session_id": "s1", "payload": {"nested": {"bypass_engine": True}}})[0] is False

    # create_session rejects bad digests / data_class
    assert sp.create_session(
        session_id="s1", name="n", data_class="weird", agent="code",
        agent_definition_digest="a" * 64, endpoint="local-qwen-coder", endpoint_record=_LOCAL_EP,
        config_sha256="c" * 64, history_digest="b" * 64,
    )["reason"] == "invalid_data_class"
    assert sp.create_session(
        session_id="s1", name="n", data_class="general", agent="code",
        agent_definition_digest="short", endpoint="local-qwen-coder", endpoint_record=_LOCAL_EP,
        config_sha256="c" * 64, history_digest="b" * 64,
    )["reason"] == "invalid_agent_definition_digest"

    sess = sp.create_session(
        session_id="s1", name="n", data_class="general", agent="code",
        agent_definition_digest="a" * 64, endpoint="local-qwen-coder", endpoint_record=_LOCAL_EP,
        config_sha256="c" * 64, history_digest="b" * 64,
        available_agents={"code": {"definition_digest": "a" * 64}},
        available_endpoints={"local-qwen-coder": _LOCAL_EP},
    )
    # resume binds target endpoint identity
    assert sp.resume_session(
        sess, current_config_sha256="c" * 64, current_agent_definition_digest="a" * 64,
        current_history_digest="b" * 64, target_endpoint_record=_LOCAL_EP, target_endpoint="other-local",
    )["reason"] == "session_endpoint_mismatch"

    # fork refuses same id and never inherits parent verdict
    assert sp.fork_session(sess, new_session_id="s1")["reason"] == "fork_same_id_refused"
    fk = sp.fork_session(sess, new_session_id="s2")
    assert fk["session"]["verdict"] == "partial" and fk["session"]["receipts"] == []

    # model-bearing slash command without endpoint_record fails closed
    agents = ar.load_agents()["agents"]
    md = "---\nname: c\ndescription: d\nagent: code\nmodel: kilo-auto/free\n---\np"
    assert sp.parse_command_markdown(md, available_agents=agents, endpoint_record=None)[1] == "command_model_requires_endpoint_record"


def test_fold_worktree_base_root_and_empty_assignments(tmp_path: Path) -> None:
    assert sw.validate_worktree_path(tmp_path, ".")[1] == "worktree_base_root_refused"
    assert sw.check_worktree_isolation({})["reason"] == "empty_assignments"
    assert sw.check_worktree_isolation({"a": str(tmp_path / "WT"), "b": str(tmp_path / "wt")})["reason"] == "shared_tree_write_refused"
