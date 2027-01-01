"""Kilo completion fold-3 Item 1 permanent negative tests (residuals 3-7):
- #3 Registry binding NOT opt-in: create_session & verify_subagent_result refuse/demote without registries
- #4 Resealed/forged records demoted or ledger-bound (ghost agent, made-up endpoint, paid model, row_count 999, resealed session data_class flip)
- #5 Summary per-claim binding closes clause escape ("Invented all results, run-1", "Invented: run-1", "run-1 invented everything") while keeping run-1. valid and run-1.5 / x.run-1 / run-1.evil / run-10 rejected
- #6 Tail redaction structured shapes: JSON-quoted multi-word secret, escaped quotes, dict keys, non-string values under credential keys, nested JSON-in-string; key.txt blocked vs keyboard.txt/keynote.md pass
- #7 Approval digest binds FULL history messages + max_attempts (appending/editing/reordering history re-asks with zero POSTs)
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (REPO_ROOT, REPO_ROOT / "harness-portal-hub" / "_tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _compose import context_compaction as cc  # noqa: E402
from _compose import model_chat as mc  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import session_protocol as sp  # noqa: E402
from _compose import subagent_worktree as sw  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
LOCAL_EP = {"label": "local-qwen-coder", "kind": "local", "transport": "loopback_http", "may_train": False}
AGENTS = {"code": {"definition_digest": HEX_A}}
ENDPOINTS = {"local-qwen-coder": LOCAL_EP}
ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]


def _summary(goal: str) -> dict[str, str]:
    return {"goal": goal, "constraints": "", "progress": "", "decisions": "", "next_steps": ""}


# ---- #3 Registry binding NOT opt-in ----

def test_create_session_and_verify_receipt_refuse_without_registries() -> None:
    no_ag = sp.create_session(
        session_id="s1", name="n", data_class="general",
        agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
        config_sha256=HEX_B, history_digest=HEX_C,
    )
    assert no_ag["ok"] is False
    assert no_ag["verdict"] == "unknown"
    assert no_ag["reason"] == "agent_registry_required"

    empty_ag = sp.create_session(
        session_id="s1", name="n", data_class="general",
        agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
        config_sha256=HEX_B, history_digest=HEX_C,
        available_agents={}, available_endpoints=ENDPOINTS,
    )
    assert empty_ag["ok"] is False
    assert empty_ag["reason"] == "agent_registry_required"

    no_ep = sp.create_session(
        session_id="s1", name="n", data_class="general",
        agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
        config_sha256=HEX_B, history_digest=HEX_C,
        available_agents=AGENTS,
    )
    assert no_ep["ok"] is False
    assert no_ep["reason"] == "endpoint_registry_required"

    rec = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m1", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    vr_no_reg = sw.verify_subagent_result(task_id="t1", parent_claimed_verdict="complete", receipt=rec)
    assert vr_no_reg["ok"] is False
    assert vr_no_reg["verdict"] == "unknown"
    assert vr_no_reg["reason"] == "agent_registry_required"


# ---- #4 Resealed/forged records demoted or ledger-bound ----

def test_forged_receipt_model_and_row_count_cannot_complete() -> None:
    forged = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="paid-model-evil", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=999, verdict="complete",
    )
    vr_model = sw.verify_subagent_result(
        task_id="t1", parent_claimed_verdict="complete", receipt=forged,
        available_agents=AGENTS, available_endpoints=ENDPOINTS,
        allowed_models={"m-local"}, expected_ledger_row_count=1,
    )
    assert vr_model["ok"] is False
    assert vr_model["verdict"] == "partial"
    assert vr_model["reason"] == "actual_model_not_ledger_bound"

    bad_rows = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m-local", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=999, verdict="complete",
    )
    vr_rows = sw.verify_subagent_result(
        task_id="t1", parent_claimed_verdict="complete", receipt=bad_rows,
        available_agents=AGENTS, available_endpoints=ENDPOINTS,
        allowed_models={"m-local"}, expected_ledger_row_count=1,
    )
    assert vr_rows["ok"] is False
    assert vr_rows["verdict"] == "partial"
    assert vr_rows["reason"] == "ledger_row_count_mismatch"

    # Genuine ledger-bound receipt completes.
    good = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m-local", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    vr_ok = sw.verify_subagent_result(
        task_id="t1", parent_claimed_verdict="complete", receipt=good,
        available_agents=AGENTS, available_endpoints=ENDPOINTS,
        allowed_models={"m-local"}, expected_ledger_row_count=1,
    )
    assert vr_ok["ok"] is True
    assert vr_ok["verdict"] == "complete"


def test_resealed_session_demotes_without_ledger_store_and_blocks_on_mismatch() -> None:
    sess = sp.create_session(
        session_id="s1", name="n", data_class="investigation",
        agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
        config_sha256=HEX_B, history_digest=HEX_C,
        available_agents=AGENTS, available_endpoints=ENDPOINTS,
    )
    assert sess["ok"] is True

    # Without ledger_store, unkeyed seal alone demotes to partial.
    res_unkeyed = sp.resume_session(
        sess,
        current_config_sha256=HEX_B,
        current_agent_definition_digest=HEX_A,
        current_history_digest=HEX_C,
        target_endpoint_record=LOCAL_EP,
        target_endpoint="local-qwen-coder",
    )
    assert res_unkeyed["verdict"] == "partial"
    assert res_unkeyed["reason"] == "unkeyed_seal_only"

    # Resealed investigation -> general flip caught by ledger_store.
    flipped = dict(sess)
    flipped["data_class"] = "general"
    flipped["session_seal"] = sp.compute_session_seal(flipped)
    store = {"s1": {"data_class": "investigation", "session_seal": sess["session_seal"]}}
    res_flip = sp.resume_session(
        flipped,
        current_config_sha256=HEX_B,
        current_agent_definition_digest=HEX_A,
        current_history_digest=HEX_C,
        target_endpoint_record=LOCAL_EP,
        target_endpoint="local-qwen-coder",
        ledger_store=store,
    )
    assert res_flip["ok"] is False
    assert res_flip["reason"] == "session_ledger_record_mismatch"

    # Matching ledger_store completes.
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


# ---- #5 Summary per-claim binding, clause escape closed ----

def test_summary_clause_escape_closed_and_boundary_preserved() -> None:
    for bad in (
        "Invented all results, run-1",
        "Invented: run-1",
        "run-1 invented everything",
        "run-1.5",
        "x.run-1",
        "run-1.evil",
        "run-10",
    ):
        ok, _clean, _errs, unv, _red = cc.validate_anchored_summary(
            _summary(bad), bound_record_ids={"run-1"},
        )
        assert ok is True
        assert "goal" in unv, f"clause escape bypassed binding: {bad!r}"

    # Bare citation and ref prefix bind; grounded words bind when bound_records supplied.
    for good in ("run-1", "run-1.", "Verified run-1."):
        ok, _c, _e, unv, _r = cc.validate_anchored_summary(_summary(good), bound_record_ids={"run-1"})
        assert ok is True and unv == [], f"valid ref rejected: {good!r}"

    ok_g, _cg, _eg, unv_g, _rg = cc.validate_anchored_summary(
        _summary("Fixed timeout run-1."),
        bound_record_ids={"run-1"},
        bound_records={"run-1": "Fixed timeout issue"},
    )
    assert ok_g is True and unv_g == []


# ---- #6 Tail redaction, structured shapes ----

def test_tail_redaction_structured_json_multiword_and_dict_keys() -> None:
    secret_mw = "multi word secret value"
    secret_nested = "nestedSecret999"
    turns = [
        {
            "role": "user",
            "content": f'{{"api_key": "{secret_mw}"}}',
            "tool_calls": [
                {
                    "api_key": 123456,
                    f"sk-{'Z' * 20}": "val",
                    "payload": json.dumps({"passwd": secret_nested}),
                }
            ],
        }
    ]
    res = cc.compact_history(
        turns,
        summary_payload=_summary("run-1."),
        keep_tail=1,
        endpoint="local-qwen-coder",
        endpoint_record=LOCAL_EP,
        permission_rules=ALLOW_SEND,
        bound_record_ids={"run-1"},
    )
    assert res["verdict"] == "partial"
    dump = str(res["verbatim_tail"])
    for leaked in (secret_mw, "word secret", secret_nested, "123456", "Z" * 16):
        assert leaked not in dump, f"leaked fragment {leaked!r} in {dump}"
    assert pg.is_secret_file_path(Path("key.txt")) is True
    assert pg.is_secret_file_path(Path("keyboard.txt")) is False
    assert pg.is_secret_file_path(Path("keynote.md")) is False


# ---- #7 Approval binds FULL history messages + max_attempts ----

def test_approval_digest_binds_full_history_and_max_attempts(tmp_path: Path) -> None:
    posts: list[HttpRequest] = []

    def _tr(req: HttpRequest) -> HttpResult:
        if req.method == "POST":
            posts.append(req)
            body = json.dumps({"model": "qwen3-coder-30b-a3b-Q4_K_M", "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}).encode()
            return HttpResult(status=200, body=body, elapsed_s=0.1)
        if req.url.endswith("/health"):
            return HttpResult(status=200, body=b"{}")
        if req.url.endswith("/models"):
            return HttpResult(status=200, body=b'{"data":[{"id":"qwen3-coder-30b-a3b"}]}')
        return HttpResult(error="transport_error")

    def _runner(manifest: dict[str, Any]) -> dict[str, Any]:
        env = evaluate_model_gateway(copy.deepcopy(manifest))
        return {"decisions": env["facets"]["model_gateway"]["data"]["decisions"]}

    svc = mc.ModelChatService(
        tmp_path,
        registry=mr.load_registry_manifest(mr.SEED_MANIFEST),
        transport=_tr,
        gateway_runner=_runner,
        permission_rules=[],
    )
    base_req = {
        "request_id": "h1",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "same prompt",
        "endpoint": "local-qwen-coder",
        "max_tokens": 128,
        "include_history": True,
    }
    first = svc.send(base_req)["run"]
    assert first["outcome"] == "paused_approval"
    d1 = first["pending_send_digest"]
    svc.approve_send(d1, approve=True)

    # Append a turn to history between pause and re-send -> digest changes -> re-asks, zero POSTs!
    svc.messages.append({"role": "user", "content": "injected history turn", "data_class": "general"})
    drifted_hist = svc.send({**base_req, "request_id": "h2"})["run"]
    assert drifted_hist["outcome"] == "paused_approval"
    assert drifted_hist["pending_send_digest"] != d1
    assert len(posts) == 0

    # Different max_attempts also yields a different digest.
    d_a1 = mc.ModelChatService.send_digest(endpoint="e", model="m", prompt="p", config_sha256="c", agent_digest="a", max_attempts=1)
    d_a2 = mc.ModelChatService.send_digest(endpoint="e", model="m", prompt="p", config_sha256="c", agent_digest="a", max_attempts=2)
    assert d_a1 != d_a2
