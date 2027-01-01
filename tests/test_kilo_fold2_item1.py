"""Kilo completion fold-2 Item 1 permanent negative tests (residuals 3-7):
- #3 Summary per-claim binding & exact-token boundary (run-1. binds; run-1.5 / x.run-1 / run-1.evil / run-10 do not; invented clause unverified)
- #4 Resealed-record honesty (hex64 agent_definition_digest, strict int steps > 0, agent registry match, summary_digest check, unkeyed_seal_only label)
- #5 Batch denominator + verdict mismatch (invalid declared ids named, weakest verdict wins, canonical strip/lower id reconciliation)
- #6 Session identity registry-bound (unknown agent refuses, endpoint label vs locality bound, resume target_endpoint required, fork case-variant parent id refused)
- #7 Recursive tail redaction across every field, credential-assignment shapes (never echoing secret), bare key.txt blocked vs keyboard.txt/keynote.md passing, non-string worktree path safe demotion
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import context_compaction as cc  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import session_protocol as sp  # noqa: E402
from _compose import subagent_worktree as sw  # noqa: E402

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
LOCAL_EP = {"label": "local-qwen-coder", "kind": "local", "transport": "loopback_http", "may_train": False}
EXT_EP = {"label": "openrouter-free", "kind": "external_free", "transport": "https", "may_train": True}
ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]


def _valid_summary(text: str) -> dict[str, str]:
    return {"goal": text, "constraints": "", "progress": "", "decisions": "", "next_steps": ""}


# ---- #3 Summary per-claim binding & exact-token boundary ----

def test_exact_id_boundary_accepts_sentence_end_and_rejects_affixes() -> None:
    bound = {"run-1"}
    assert cc._exact_id_bound("Verified run-1.", bound) is True
    assert cc._exact_id_bound("Verified run-1. Done.", bound) is True
    assert cc._exact_id_bound("Verified run-1, ok.", bound) is True
    for bad in ("run-1.5", "x.run-1", "run-1.evil", "run-10", "foo-run-1", "run-1_extra"):
        assert cc._exact_id_bound(bad, bound) is False, f"unexpectedly bound: {bad}"


def test_invented_clause_alongside_exact_id_stays_unverified() -> None:
    ok, _clean, errs, unverified, _red = cc.validate_anchored_summary(
        _valid_summary("Verified run-1. Completely invented extra claim."),
        bound_record_ids={"run-1"},
    )
    assert ok is True
    assert errs == []
    assert "goal" in unverified

    ok2, _c2, _e2, unv2, _r2 = cc.validate_anchored_summary(
        _valid_summary("Verified run-1. Verified run-1."),
        bound_record_ids={"run-1"},
    )
    assert ok2 is True
    assert unv2 == []


# ---- #4 Resealed-record honesty ----

def test_subagent_receipt_requires_hex64_digest_and_positive_strict_int_steps() -> None:
    bad_digest = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest="x",
        endpoint="local-qwen-coder", actual_model="m1", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    vr = sw.verify_subagent_result(task_id="t1", parent_claimed_verdict="complete", receipt=bad_digest)
    assert vr["ok"] is False
    assert vr["verdict"] == "partial"
    assert vr["reason"] == "invalid_agent_definition_digest"
    assert vr["seal_trust"] == "unkeyed_seal_only"

    bool_steps = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m1", steps=True, tool_calls=0,  # type: ignore[arg-type]
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    vr_bool = sw.verify_subagent_result(task_id="t1", parent_claimed_verdict="complete", receipt=bool_steps)
    assert vr_bool["ok"] is False
    assert vr_bool["verdict"] == "blocked"

    # Registry mismatch caught even with valid hex64 + valid seal.
    good_shape = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m1", steps=2, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    vr_reg = sw.verify_subagent_result(
        task_id="t1",
        parent_claimed_verdict="complete",
        receipt=good_shape,
        available_agents={"code": {"definition_digest": HEX_B}},
    )
    assert vr_reg["ok"] is False
    assert vr_reg["reason"] == "agent_registry_digest_mismatch"


def test_compaction_verify_catches_resealed_summary_digest_mismatch() -> None:
    res = cc.compact_history(
        [{"role": "user", "content": "hi"}],
        summary_payload=_valid_summary("Verified run-1."),
        keep_tail=1,
        endpoint="local-qwen-coder",
        endpoint_record=LOCAL_EP,
        permission_rules=ALLOW_SEND,
        bound_record_ids={"run-1"},
    )
    assert cc.verify_compaction(res) == (True, None)
    tampered = dict(res)
    tampered["summary"] = _valid_summary("Tampered run-1.")
    tampered["compaction_seal"] = cc.compute_compaction_seal(tampered)
    ok, err = cc.verify_compaction(tampered)
    assert ok is False
    assert err == "summary_digest_mismatch"


# ---- #5 Batch denominator + verdict mismatch ----

def test_batch_names_invalid_declared_ids_and_weakest_verdict_wins() -> None:
    rec_complete = sw.make_subagent_receipt(
        run_id="r1", task_id="T1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m1", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    out = sw.reconcile_delegation_batch(
        ["t1", "", None],
        [{"task_id": " t1 ", "verdict": "partial", "receipt": rec_complete}],
    )
    assert out["tasks_declared"] == 3
    assert out["tasks_valid_declared"] == 1
    assert out["tasks_returned"] == 1
    assert len(out["invalid_declared_ids"]) == 2
    assert out["verdict"] == "partial"
    assert "t1:partial_vs_complete" in out["verdict_mismatches"]
    assert out["seal_trust"] == "unkeyed_seal_only"

    # Reverse mismatch: result claims complete, receipt is partial.
    rec_partial = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m1", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="partial",
    )
    out_rev = sw.reconcile_delegation_batch(
        ["T1"],
        [{"task_id": "t1", "verdict": "complete", "receipt": rec_partial}],
    )
    assert out_rev["verdict"] == "partial"
    assert "t1:complete_vs_partial" in out_rev["verdict_mismatches"]


# ---- #6 Session identity registry-bound ----

def test_session_create_resume_fork_identity_guards() -> None:
    agents = {"code": {"definition_digest": HEX_A}}
    endpoints = {"local-qwen-coder": LOCAL_EP, "local-fake": {**EXT_EP, "label": "local-fake"}}
    # Unknown agent refused.
    bad_ag = sp.create_session(
        session_id="s1", name="n", data_class="general",
        agent="ghost-agent", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
        config_sha256=HEX_B, history_digest=HEX_C,
        available_agents=agents, available_endpoints=endpoints,
    )
    assert bad_ag["ok"] is False
    assert bad_ag["reason"] == "unknown_agent"

    # Local-sounding label on external record refused.
    spoof = sp.create_session(
        session_id="s2", name="n", data_class="general",
        agent="code", agent_definition_digest=HEX_A,
        endpoint="local-fake", endpoint_record={**EXT_EP, "label": "local-fake"},
        config_sha256=HEX_B, history_digest=HEX_C,
        available_agents=agents, available_endpoints=endpoints,
    )
    assert spoof["ok"] is False
    assert spoof["reason"] == "endpoint_label_contradicts_locality"

    # Valid session creates.
    sess = sp.create_session(
        session_id="s1", name="n", data_class="general",
        agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
        config_sha256=HEX_B, history_digest=HEX_C,
        available_agents=agents, available_endpoints=endpoints,
    )
    assert sess["ok"] is True
    assert sess["seal_trust"] == "unkeyed_seal_only"

    # Omitting target_endpoint on resume is unknown/refused (never bypasses binding).
    res_no_ep = sp.resume_session(
        sess,
        current_config_sha256=HEX_B,
        current_agent_definition_digest=HEX_A,
        current_history_digest=HEX_C,
        target_endpoint_record=LOCAL_EP,
    )
    assert res_no_ep["ok"] is False
    assert res_no_ep["verdict"] == "unknown"
    assert res_no_ep["reason"] == "target_endpoint_required"

    # Resume with matching target_endpoint + ledger_store succeeds.
    store = {"s1": {"data_class": "general", "session_seal": sess["session_seal"]}}
    res_ok = sp.resume_session(
        sess,
        current_config_sha256=HEX_B,
        current_agent_definition_digest=HEX_A,
        current_history_digest=HEX_C,
        target_endpoint_record=LOCAL_EP,
        target_endpoint="local-qwen-coder",
        ledger_store=store,
    )
    assert res_ok["ok"] is True
    assert res_ok["verdict"] == "complete"
    assert res_ok["seal_trust"] == "ledger_bound"

    # Case-variant fork parent id refused.
    bad_fork = sp.fork_session(sess, new_session_id="S1")
    assert bad_fork["ok"] is False
    assert bad_fork["reason"] == "fork_same_id_refused"


# ---- #7 Recursive tail redaction, secret stems, non-string worktree path ----

def test_recursive_tail_redaction_and_never_echoes_secret() -> None:
    secret_pw = "hunter2SuperSecret"
    secret_key = "ak_9876543210_secretval"
    turns = [
        {
            "role": "user",
            "content": "clean message",
            "note": f"passwd: {secret_pw}",
            "tool_calls": [{"args": {"hdr": f"api_key={secret_key}"}}],
        }
    ]
    res = cc.compact_history(
        turns,
        summary_payload=_valid_summary("Verified run-1."),
        keep_tail=1,
        endpoint="local-qwen-coder",
        endpoint_record=LOCAL_EP,
        permission_rules=ALLOW_SEND,
        bound_record_ids={"run-1"},
    )
    assert res["verdict"] == "partial"
    assert res["secret_redactions_count"] >= 2
    dump = str(res["verbatim_tail"])
    assert secret_pw not in dump
    assert secret_key not in dump
    assert secret_pw not in str(res.get("reason") or "")
    assert secret_key not in str(res.get("reason") or "")


def test_bare_key_stem_blocked_and_benign_controls_pass() -> None:
    assert pg.is_secret_file_path(Path("key.txt")) is True
    assert pg.is_secret_file_path(Path("sub/key")) is True
    assert pg.is_secret_file_path(Path("keyboard.txt")) is False
    assert pg.is_secret_file_path(Path("keynote.md")) is False


def test_non_string_worktree_path_demotes_safely() -> None:
    res = sw.check_worktree_isolation({"sub1": 12345})
    assert res["ok"] is False
    assert res["verdict"] == "unknown"
    assert res["reason"] == "invalid_worktree_path"
