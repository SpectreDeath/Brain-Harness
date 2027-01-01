"""Kilo completion fold-2 Item 0 permanent negative tests:
- model_chat ask gate (no hardcoded allow; absent/empty rules = ask; headless = deny)
- single-use approve_send bound to endpoint + model + prompt + config + agent digest
- drift re-ask, replay refusal, retry after failure re-asks
- investigation material to external/may-train absolute deny under any allow
- HTTP /api/model-chat/send ignores body permission_rules
- derived routing & send-surface inventories (AST-generated from code, both directions)
- fixture-only route labelling (compaction, subagent, session explicitly de_scoped_fixture_only)
"""

from __future__ import annotations

import copy
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (REPO_ROOT, REPO_ROOT / "harness-portal-hub" / "_tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _compose import model_chat as mc  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose import surface_inventory as si  # noqa: E402
from _compose.dashboard import create_dashboard_server  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402

ROSTER = {"data": [{"id": "z-ai/glm-5.3:free", "context_length": 1000000}, {"id": "google/gemma-4-31b-it:free", "context_length": 262144}]}
ENV = {"OPENROUTER_API_KEY": "sk-or-v1-" + "f" * 48}


def _inproc_runner(manifest: dict[str, Any]) -> dict[str, Any]:
    env = evaluate_model_gateway(copy.deepcopy(manifest))
    return {"decisions": env["facets"]["model_gateway"]["data"]["decisions"]}


class _FakeProvider:
    def __init__(self, *, fail_post: bool = False) -> None:
        self.posts: list[HttpRequest] = []
        self.fail_post = fail_post

    def __call__(self, req: HttpRequest) -> HttpResult:
        if req.method == "POST":
            self.posts.append(req)
            if self.fail_post:
                return HttpResult(status=502, body=b'{"error":"bad_gateway"}', elapsed_s=0.1)
            body = json.dumps(
                {
                    "model": "qwen3-coder-30b-a3b-Q4_K_M",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2},
                }
            ).encode("utf-8")
            return HttpResult(status=200, body=body, elapsed_s=0.1)
        if req.url.endswith("/health"):
            return HttpResult(status=200, body=b"{}")
        if req.url.endswith("/models"):
            return HttpResult(status=200, body=json.dumps(ROSTER if "openrouter" in req.url else {"data": [{"id": "qwen3-coder-30b-a3b"}]}).encode())
        if req.url.endswith("/key"):
            return HttpResult(status=200, body=json.dumps({"data": {"free_model_daily_requests": {"used": 0, "limit": 50, "remaining": 50}}}).encode())
        return HttpResult(error="transport_error")


def _make_service(
    tmp_path: Path,
    *,
    permission_rules: list[dict[str, Any]] | None = None,
    headless: bool | None = None,
    fail_post: bool = False,
) -> tuple[mc.ModelChatService, _FakeProvider]:
    prov = _FakeProvider(fail_post=fail_post)
    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    svc = mc.ModelChatService(
        tmp_path,
        registry=reg,
        transport=prov,
        gateway_runner=_inproc_runner,
        env=ENV,
        permission_rules=permission_rules,
        headless=headless,
    )
    return svc, prov


def _req(rid: str, *, endpoint: str = "local-qwen-coder", prompt: str = "hello", data_class: str = "general", **extra: Any) -> dict[str, Any]:
    b: dict[str, Any] = {
        "request_id": rid,
        "task_class": "execute",
        "data_class": data_class,
        "prompt": prompt,
        "endpoint": endpoint,
        "max_tokens": 128,
    }
    b.update(extra)
    return b


def _http_json(url: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_absent_and_empty_rules_ask_zero_posts(tmp_path: Path) -> None:
    svc, prov = _make_service(tmp_path, permission_rules=[])
    run = svc.send(_req("r1"))["run"]
    assert run["outcome"] == "paused_approval"
    assert run["refusal_code"] == "human_approval_required"
    assert run["called_endpoint"] is None
    assert len(prov.posts) == 0
    assert isinstance(run.get("pending_send_digest"), str) and len(run["pending_send_digest"]) == 64

    # Absent permission_rules (no config file in tmp_path) also asks with zero POSTs.
    svc_none, prov_none = _make_service(tmp_path, permission_rules=None)
    run_none = svc_none.send(_req("r2"))["run"]
    assert run_none["outcome"] == "paused_approval"
    assert run_none["called_endpoint"] is None
    assert len(prov_none.posts) == 0


def test_headless_ask_is_deny_zero_posts(tmp_path: Path) -> None:
    svc, prov = _make_service(tmp_path, permission_rules=[], headless=True)
    run = svc.send(_req("r-headless"))["run"]
    assert run["outcome"] == "refused"
    assert run["called_endpoint"] is None
    assert len(prov.posts) == 0


def test_approve_send_single_use_and_strict_validation(tmp_path: Path) -> None:
    svc, prov = _make_service(tmp_path, permission_rules=[])
    digest = svc.send(_req("r1"))["run"]["pending_send_digest"]
    assert len(prov.posts) == 0

    with pytest.raises(ComposeFailure):
        svc.approve_send(digest, approve="yes")
    with pytest.raises(ComposeFailure):
        svc.approve_send("not-hex", approve=True)

    approved = svc.approve_send(digest, approve=True)
    assert approved["approved"] is True

    # Approved send posts once.
    second = svc.send(_req("r2"))["run"]
    assert second["outcome"] == "completed"
    assert len(prov.posts) == 1

    # Replay with a new request_id re-asks (single-use approval consumed).
    third = svc.send(_req("r3"))["run"]
    assert third["outcome"] == "paused_approval"
    assert len(prov.posts) == 1


def test_approve_send_drift_reasks_for_prompt_and_agent_digest(tmp_path: Path) -> None:
    svc, prov = _make_service(tmp_path, permission_rules=[])
    d1 = svc.send(_req("r1", prompt="original"))["run"]["pending_send_digest"]
    svc.approve_send(d1, approve=True)

    # Prompt changed -> different digest -> re-asks, zero POSTs.
    drifted = svc.send(_req("r2", prompt="modified"))["run"]
    assert drifted["outcome"] == "paused_approval"
    assert drifted["pending_send_digest"] != d1
    assert len(prov.posts) == 0

    # Agent digest drift also re-asks.
    drifted_agent = svc.send(_req("r3", prompt="original"), gate_agent_digest="a" * 64)["run"]
    assert drifted_agent["outcome"] == "paused_approval"
    assert drifted_agent["pending_send_digest"] != d1
    assert len(prov.posts) == 0


def test_retry_after_failure_reasks_without_reposting(tmp_path: Path) -> None:
    svc, prov = _make_service(tmp_path, permission_rules=[], fail_post=True)
    d1 = svc.send(_req("r1"))["run"]["pending_send_digest"]
    svc.approve_send(d1, approve=True)

    failed = svc.send(_req("r2"))["run"]
    assert failed["outcome"] != "completed"
    assert len(prov.posts) == 1

    retry = svc.send(_req("r3"))["run"]
    assert retry["outcome"] == "paused_approval"
    assert len(prov.posts) == 1


def test_investigation_to_external_absolute_deny_under_allow(tmp_path: Path) -> None:
    svc, prov = _make_service(tmp_path, permission_rules=[{"decision": "allow", "tool": "model_send"}])
    res = svc.send(_req("r-inv", endpoint="openrouter-free", data_class="investigation", allow_may_train=False))
    assert res["run"]["outcome"] == "refused"
    assert res["run"]["called_endpoint"] is None
    assert len(prov.posts) == 0


def test_derived_routing_and_send_surface_inventories() -> None:
    routing = si.build_routing_inventory(REPO_ROOT)
    assert routing["absence_claimable"] is False
    for surf in ("context_compaction", "subagent_worktree", "session_protocol"):
        info = routing["surfaces"][surf]
        assert info["status"] == "de_scoped_fixture_only"
        assert info["fixture_only"] is True
        assert info["live_callers"] == []

    # Every *-fixture route is explicitly discovered.
    assert "/api/executor/compaction-fixture" in routing["fixture_routes"]
    assert "/api/executor/subagent-fixture" in routing["fixture_routes"]
    assert "/api/executor/session-fixture" in routing["fixture_routes"]

    send_inv = si.build_send_surface_inventory(REPO_ROOT)
    assert send_inv["absence_claimable"] is False
    assert "all_model_sends_gated" not in send_inv
    assert send_inv["raw_transport_bypasses"] == []
    assert send_inv["gate_defined_in"] == ["model_chat"]
    assert send_inv["all_model_post_sends_gated"] is True


def test_dashboard_fixture_routes_labelled_and_http_send_ignores_body_rules(tmp_path: Path) -> None:
    svc, prov = _make_service(tmp_path, permission_rules=[])
    server = create_dashboard_server(tmp_path, port=0, model_chat_service=svc)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        for path in (
            "/api/executor/compaction-fixture",
            "/api/executor/subagent-fixture",
            "/api/executor/session-fixture",
        ):
            code, payload = _http_json(base + path)
            assert code == 200
            assert payload["fixture_only"] is True
            assert payload["surface_status"] == "de_scoped_fixture_only"

        # Attacker attempts to self-allow via body.permission_rules over HTTP.
        body = _req("r-http-bypass")
        body["permission_rules"] = [{"decision": "allow", "tool": "model_send"}]
        code, res = _http_json(base + "/api/model-chat/send", method="POST", body=body)
        assert code == 200
        assert res["run"]["outcome"] == "paused_approval"
        assert len(prov.posts) == 0

        code, pend = _http_json(base + "/api/model-chat/pending-sends")
        assert code == 200
        assert len(pend["pending"]) == 1
    finally:
        server.shutdown()
        server.server_close()
