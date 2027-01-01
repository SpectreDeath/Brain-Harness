"""Item 3 tests: dashboard Model Chat tab, offline/CSP/loopback invariants, UI/UX a11y gates, and HTTP routes."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import threading
import urllib.error
import urllib.request

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
for p in (REPO_ROOT, REPO_ROOT / "harness-ui-ux" / "_tools", REPO_ROOT / "harness-portal-hub" / "_tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _compose import model_chat as mc, model_registry as mr  # noqa: E402
from _compose._dashboard_ui import render_dashboard_html  # noqa: E402
from _compose.dashboard import create_dashboard_server  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402
from uiux_core.a11y_gates import run_a11y_gates  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _inproc_runner(manifest: dict) -> dict:
    env = evaluate_model_gateway(copy.deepcopy(manifest))
    return {"decisions": env["facets"]["model_gateway"]["data"]["decisions"]}


class _FakeProvider:
    def __init__(self, chat_result: HttpResult | None = None) -> None:
        self.chat_result = chat_result
        self.posts = 0

    def __call__(self, req: HttpRequest) -> HttpResult:
        if req.url.endswith("/health"):
            return HttpResult(status=200, body=b"{}")
        if req.url.endswith("/models"):
            return HttpResult(
                status=200,
                body=json.dumps({"data": [{"id": "z-ai/glm-5.3:free", "context_length": 1000000}]}).encode("utf-8"),
            )
        if req.url.endswith("/key"):
            return HttpResult(
                status=200,
                body=json.dumps({"data": {"free_model_daily_requests": {"used": 2, "limit": 50, "remaining": 48}}}).encode("utf-8"),
            )
        if req.url.endswith("/chat/completions"):
            self.posts += 1
            if self.chat_result is not None:
                return self.chat_result
            return HttpResult(
                status=200,
                body=json.dumps({
                    "model": "qwen3-coder-30b-a3b-Q4_K_M",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2},
                }).encode("utf-8"),
                elapsed_s=0.4,
            )
        return HttpResult(error="transport_error")


class _Rec:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def record(self, run: dict) -> dict:
        self.rows.append(copy.deepcopy(run))
        return {"status": "recorded", "row": len(self.rows)}


MODEL_CHAT_A11Y_SPEC: dict = {
    "name": "dashboard-model-chat-panel",
    "touch_targets": {
        "targets": [
            {"id": "tab-btn-modelchat", "width_px": 110, "height_px": 36, "spacing_px": 8},
            {"id": "mc-refresh-btn", "width_px": 120, "height_px": 36, "spacing_px": 8},
            {"id": "mc-send-btn", "width_px": 72, "height_px": 36, "spacing_px": 8},
            {"id": "mc-stop-btn", "width_px": 64, "height_px": 36, "spacing_px": 8},
            {"id": "mc-reset-btn", "width_px": 110, "height_px": 36, "spacing_px": 8},
            {"id": "mc-export-transcript-btn", "width_px": 130, "height_px": 36, "spacing_px": 8},
            {"id": "mc-export-checker-btn", "width_px": 150, "height_px": 36, "spacing_px": 8},
            {"id": "mc-ledger-refresh-btn", "width_px": 120, "height_px": 36, "spacing_px": 8},
        ]
    },
    "keyboard": {
        "controls": [
            {"id": "tabs", "tag": "div", "role": "tablist", "tabindex": 0, "focus_visible": True, "keys": ["ArrowLeft", "ArrowRight", "Home", "End", "Enter", "Space"]},
            {"id": "tab-btn-modelchat", "tag": "button", "role": "tab", "focus_visible": True, "keys": ["Enter", "Space"]},
            {"id": "mc-endpoint-select", "tag": "select", "focus_visible": True, "keys": ["ArrowUp", "ArrowDown", "Enter"]},
            {"id": "mc-model-select", "tag": "select", "focus_visible": True, "keys": ["ArrowUp", "ArrowDown", "Enter"]},
            {"id": "mc-task-class", "tag": "select", "focus_visible": True, "keys": ["ArrowUp", "ArrowDown", "Enter"]},
            {"id": "mc-data-class", "tag": "select", "focus_visible": True, "keys": ["ArrowUp", "ArrowDown", "Enter"]},
            {"id": "mc-prompt", "tag": "textarea", "focus_visible": True, "keys": ["Enter", "Tab"]},
            {"id": "mc-send-btn", "tag": "button", "role": "button", "focus_visible": True, "keys": ["Enter", "Space"]},
            {"id": "mc-stop-btn", "tag": "button", "role": "button", "focus_visible": True, "keys": ["Enter", "Space"]},
            {"id": "mc-reset-btn", "tag": "button", "role": "button", "focus_visible": True, "keys": ["Enter", "Space"]},
        ]
    },
    "reduced_motion": {
        "prefers_reduced_motion_media_query": True,
        "animations": [
            {"id": "tab-hover-transition", "duration_ms": 150, "respects_reduced_motion": True, "flash_hz": 0},
        ],
    },
}


def _http_req(url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, dict, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), json.loads(err.read().decode("utf-8"))


# ---------------------------------------------------------------- HTML / offline / a11y gates


def test_dashboard_html_is_offline_and_contains_model_chat_panel() -> None:
    html = render_dashboard_html()
    assert not re.search(r"https?://", html), "Dashboard HTML must make zero external URL references"
    for marker in (
        'id="tab-btn-modelchat"',
        'id="tab-modelchat"',
        'role="tablist"',
        'role="tabpanel"',
        'aria-live="polite"',
        'for="mc-endpoint-select"',
        'for="mc-model-select"',
        'for="mc-task-class"',
        'for="mc-data-class"',
        'for="mc-prompt"',
        "prefers-reduced-motion: reduce",
        ":focus-visible",
        "external, may-train",
        "NOT executed",
        "/api/model-chat/picker",
        "/api/model-chat/send",
        "/api/model-chat/transcript",
        "/api/model-chat/reset",
        "/api/model-chat/export-transcript",
        "/api/model-chat/ledger",
        "/api/model-chat/verdict",
        "/api/model-chat/export-checker",
    ):
        assert marker in html, marker


def test_model_chat_panel_passes_uiux_a11y_gates() -> None:
    env = run_a11y_gates(MODEL_CHAT_A11Y_SPEC, strict=False, target_path="model_chat_panel")
    data = env["facets"]["a11y_gates"]["data"]
    assert data["gate_passed"] is True, data
    assert data["total_violations"] == 0
    assert env["evidence_id"].startswith("ev:")


@pytest.mark.parametrize("mut", [
    lambda s: s.pop("touch_targets"),
    lambda s: s.update(keyboard=None),
    lambda s: s.update(reduced_motion={}),
    lambda s: s["touch_targets"].update(targets=[]),
    lambda s: s["keyboard"].update(controls=[]),
    lambda s: s["reduced_motion"].update(prefers_reduced_motion_media_query="false"),
    lambda s: s["keyboard"]["controls"][0].update(focus_visible="false"),
])
def test_a11y_gates_fail_closed_on_missing_empty_null_or_string_false(mut) -> None:
    spec = copy.deepcopy(MODEL_CHAT_A11Y_SPEC)
    mut(spec)
    env = run_a11y_gates(spec, strict=False)
    assert env["facets"]["a11y_gates"]["data"]["gate_passed"] is False


# ---------------------------------------------------------------- live loopback HTTP routes


def test_dashboard_model_chat_routes_csp_and_loopback_enforcement(tmp_path: Path) -> None:
    prov = _FakeProvider()
    rec = _Rec()
    svc = mc.ModelChatService(
        tmp_path,
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
        registry=mr.load_registry_manifest(mr.SEED_MANIFEST),
        transport=prov,
        gateway_runner=_inproc_runner,
        recorder=rec,
        clock=lambda: NOW,
        env={"OPENROUTER_API_KEY": "sk-or-v1-" + "x" * 32},
    )
    srv = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0, model_chat_service=svc)
    host, port = srv.server_address[:2]
    base = f"http://{host}:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # CSP and security headers unchanged
        with urllib.request.urlopen(base + "/", timeout=10) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Security-Policy") == "default-src 'self' 'unsafe-inline'"
            assert resp.headers.get("X-Frame-Options") == "DENY"
            assert resp.headers.get("X-Content-Type-Options") == "nosniff"
            assert resp.headers.get("Cache-Control") == "no-store"

        # Non-loopback Host refused
        code, _, _ = _http_req(base + "/api/model-chat/picker", headers={"Host": "evil.example"})
        assert code == 403

        # Picker reports live fake probe, daily budget, may-train, cap_metered manual
        code, _, picker = _http_req(base + "/api/model-chat/picker")
        assert code == 200 and picker["deny_all"] is False
        by = {e["label"]: e for e in picker["endpoints"]}
        assert by["local-qwen-coder"]["probe"]["status"] == "healthy"
        assert by["openrouter-free"]["may_train"] is True
        assert by["openrouter-free"]["daily_budget"]["remaining"] == 48
        assert by["executor-escalation"]["callable"] is False and by["executor-escalation"]["mode"] == "manual_escalation"

        # Send local -> routed, completed, double-send idempotent
        req_body = {"request_id": "ui-1", "task_class": "execute", "data_class": "general", "prompt": "hi", "endpoint": "local-qwen-coder", "max_tokens": 128}
        code, _, out = _http_req(base + "/api/model-chat/send", method="POST", body=req_body)
        assert code == 200 and out["run"]["outcome"] == "completed" and out["duplicate"] is False
        code, _, dup = _http_req(base + "/api/model-chat/send", method="POST", body=req_body)
        assert code == 200 and dup["duplicate"] is True and prov.posts == 1

        # Transcript + export + reset
        code, _, tr = _http_req(base + "/api/model-chat/transcript")
        assert code == 200 and len(tr["messages"]) == 2
        code, _, exp = _http_req(base + "/api/model-chat/export-transcript", method="POST", body={})
        assert code == 200 and exp["schema"] == "compose_core.model_chat_transcript/1"
        code, _, rst = _http_req(base + "/api/model-chat/reset", method="POST", body={})
        assert code == 200 and rst["status"] == "ok"
        code, _, tr2 = _http_req(base + "/api/model-chat/transcript")
        assert code == 200 and tr2["messages"] == []

        # 429 rate-limit reported cleanly, not retried
        prov.chat_result = HttpResult(status=429, headers={"retry-after": "12"})
        code, _, rl = _http_req(
            base + "/api/model-chat/send",
            method="POST",
            body={"request_id": "ui-2", "task_class": "execute", "data_class": "general", "prompt": "hi", "endpoint": "local-qwen-coder", "max_attempts": 3},
        )
        assert code == 200 and rl["run"]["outcome"] == "rate_limited" and rl["run"]["retry_after_s"] == 12 and prov.posts == 2
    finally:
        srv.shutdown()
        srv.server_close()


def test_empty_allowlist_picker_shows_deny_all_over_http(tmp_path: Path) -> None:
    svc = mc.ModelChatService(
        tmp_path,
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
        registry=mr.load_registry_manifest({**mr.SEED_MANIFEST, "endpoints": []}),
        transport=_FakeProvider(),
        gateway_runner=_inproc_runner,
        recorder=_Rec(),
        clock=lambda: NOW,
        env={},
    )
    srv = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0, model_chat_service=svc)
    host, port = srv.server_address[:2]
    base = f"http://{host}:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        code, _, picker = _http_req(base + "/api/model-chat/picker")
        assert code == 200 and picker["deny_all"] is True and picker["endpoints"] == []
        code, _, out = _http_req(
            base + "/api/model-chat/send",
            method="POST",
            body={"request_id": "deny-1", "task_class": "execute", "data_class": "general", "prompt": "hi", "endpoint": "local-qwen-coder"},
        )
        assert code == 200 and out["run"]["refusal_code"] == "no_endpoints_declared"
    finally:
        srv.shutdown()
        srv.server_close()
