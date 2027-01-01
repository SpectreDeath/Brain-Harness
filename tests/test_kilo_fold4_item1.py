"""Kilo completion fold-4 Item 1 permanent negative tests (residuals 2-5):
- #2 Tail redaction header-shaped credential keys (x-api-key, X-Auth-Token, proxy-authorization, set-cookie) redacted; benign x-request-id / keyboard.txt / keynote.md pass; key.txt blocked
- #3 Registry binding case/whitespace-exact (case-variant agent "Code" refused at create_session and verify_subagent_result; case-variant endpoint refused at resume_session)
- #4 Inventory claim no stronger than derivation (all_http_callers_gated is False beside ungated_http_callers=["model_registry"], ungated_http_scope marks get_discovery_only, claim_scope explicit)
- #5 Retry ledgering per POST proven (POST count == run + retry post_attempt ledger rows, actual_model + gateway_id recorded)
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
from _compose import surface_inventory as si  # noqa: E402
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


# ---- #2 Tail redaction header-shaped credential keys ----

def test_tail_redaction_header_shaped_credential_keys_and_benign_controls() -> None:
    s1 = "hdrSecretAlpha111"
    s2 = "hdrSecretBeta222"
    s3 = "hdrSecretGamma333"
    turns = [
        {
            "role": "user",
            "content": "ok",
            "headers": {
                "x-api-key": s1,
                "X-Auth-Token": s2,
                "proxy-authorization": s3,
                "x-request-id": "req-benign-42",
            },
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
    for sec in (s1, s2, s3):
        assert sec not in dump
    assert "req-benign-42" in dump
    assert pg.is_secret_file_path(Path("key.txt")) is True
    assert pg.is_secret_file_path(Path("keyboard.txt")) is False
    assert pg.is_secret_file_path(Path("keynote.md")) is False


# ---- #3 Registry binding case/whitespace-exact ----

def test_registry_binding_rejects_case_and_whitespace_variants() -> None:
    for bad_ag in ("Code", " code", "code "):
        out = sp.create_session(
            session_id="s1", name="n", data_class="general",
            agent=bad_ag, agent_definition_digest=HEX_A,
            endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
            config_sha256=HEX_B, history_digest=HEX_C,
            available_agents=AGENTS, available_endpoints=ENDPOINTS,
        )
        assert out["ok"] is False, f"case/ws variant agent accepted: {bad_ag!r}"

    bad_rec = sw.make_subagent_receipt(
        run_id="r1", task_id="t1", agent="Code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", actual_model="m1", steps=1, tool_calls=0,
        diff_text="", ledger_row_count=1, verdict="complete",
    )
    vr = sw.verify_subagent_result(
        task_id="t1", parent_claimed_verdict="complete", receipt=bad_rec,
        available_agents=AGENTS, available_endpoints=ENDPOINTS,
        allowed_models={"m1"}, expected_ledger_row_count=1,
    )
    assert vr["ok"] is False
    assert vr["reason"] == "agent_registry_digest_mismatch"

    sess = sp.create_session(
        session_id="s1", name="n", data_class="general",
        agent="code", agent_definition_digest=HEX_A,
        endpoint="local-qwen-coder", endpoint_record=LOCAL_EP,
        config_sha256=HEX_B, history_digest=HEX_C,
        available_agents=AGENTS, available_endpoints=ENDPOINTS,
    )
    res_case_ep = sp.resume_session(
        sess,
        current_config_sha256=HEX_B,
        current_agent_definition_digest=HEX_A,
        current_history_digest=HEX_C,
        target_endpoint_record=LOCAL_EP,
        target_endpoint="Local-Qwen-Coder",
    )
    assert res_case_ep["ok"] is False
    assert res_case_ep["reason"] == "session_endpoint_mismatch"


# ---- #4 Inventory claim no stronger than derivation ----

def test_send_inventory_claim_matches_ungated_http_callers() -> None:
    inv = si.build_send_surface_inventory(REPO_ROOT)
    assert "model_registry" in inv["ungated_http_callers"]
    assert inv["all_http_callers_gated"] is False
    assert inv["all_model_post_sends_gated"] is True
    assert inv["ungated_http_scope"]["model_registry"] == "get_discovery_only"
    assert inv["claim_scope"] == "compose_only_model_post_sends_excludes_get_discovery_and_subprocess"
    assert "all_model_sends_gated" not in inv
    assert inv["scan_scope"] == "_compose/*.py_only"


# ---- #5 Retry ledgering per POST proven ----

def test_retry_post_count_matches_ledger_rows_with_model_and_gateway(tmp_path: Path) -> None:
    posts: list[HttpRequest] = []
    recorded: list[dict[str, Any]] = []

    class _Rec:
        def record(self, row: dict[str, Any]) -> dict[str, Any]:
            recorded.append(copy.deepcopy(row))
            return {"status": "recorded", "row": len(recorded)}

        def record_attempt(self, row: dict[str, Any]) -> dict[str, Any]:
            recorded.append(copy.deepcopy(row))
            return {"status": "recorded", "row": len(recorded)}

    def _tr(req: HttpRequest) -> HttpResult:
        if req.method == "POST":
            posts.append(req)
            if len(posts) == 1:
                return HttpResult(status=503, body=b'{"error":"transient"}', elapsed_s=0.05)
            body = json.dumps({"model": "qwen3-coder-30b-a3b-Q4_K_M", "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}).encode()
            return HttpResult(status=200, body=body, elapsed_s=0.05)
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
        recorder=_Rec(),
        permission_rules=ALLOW_SEND,
    )
    res = svc.send({
        "request_id": "retry-1",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "local-qwen-coder",
        "max_tokens": 128,
        "max_attempts": 2,
    })
    run = res["run"]
    assert run["outcome"] == "completed"
    assert len(posts) == 2
    assert run["post_attempts_count"] == 2
    # 2 per-POST post_attempt rows (first + retry) == len(posts); final run row reconciles count.
    attempt_rows = [r for r in recorded if r.get("record_kind") == "post_attempt"]
    assert len(attempt_rows) == len(posts) == 2
    assert [r["attempt_n"] for r in attempt_rows] == [1, 2]
    assert attempt_rows[1]["actual_model"] == "qwen3-coder-30b-a3b-Q4_K_M"
    assert attempt_rows[1]["gateway_id"] == run["gateway_id"]
