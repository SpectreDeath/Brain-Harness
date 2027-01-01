"""Tests for Item 2 (kilo #1): Dashboard Executor tab, a11y gates, escaping, and loopback API routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sys
import threading
from typing import Any
import urllib.error
import urllib.request

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import _dashboard_ui as ui  # noqa: E402
from _compose import dashboard as db  # noqa: E402
from _compose import executor_loop as el  # noqa: E402
from _compose import model_chat as mc  # noqa: E402
from _compose import model_ledger as ml  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _http_req(url: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _fake_gateway(manifest: dict[str, Any]) -> dict[str, Any]:
    req = manifest["requests"][0]
    chosen = req["preferred_endpoint"]
    ep = next(e for e in manifest["endpoints"] if e["label"] == chosen)
    dec = {
        "decision_id": req["decision_id"],
        "decision": "routed",
        "task_class": req["task_class"],
        "target": req["target"],
        "chosen_endpoint": chosen,
        "cost_class": ep["cost_class"],
        "expires_at_utc": (NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "absence_claimable": False,
        "ledger_debit": {"cap_pct_debit": 0},
        "applied_bounds": {"max_tokens": max(req["requested_tokens"], ep["bounds"]["max_tokens"])},
        "reason_codes": [],
        "fallback_chain_trace": [],
    }
    dec["decision_seal"] = mc.compute_seal(dec)
    return {"decisions": [dec]}


def test_executor_tab_html_offline_a11y_and_labels() -> None:
    html = ui.render_dashboard_html()
    assert 'id="tab-btn-executor"' in html
    assert 'id="tab-executor"' in html
    assert 'role="tabpanel" aria-labelledby="tab-btn-executor"' in html
    assert 'aria-controls="tab-executor"' in html
    assert 'aria-live="polite"' in html
    # Offline HTML constraint: no external script/stylesheet links
    assert "<script src=" not in html.lower()
    assert "<link rel=\"stylesheet\" href=\"http" not in html.lower()
    # Explicit labels for every executor control
    for cid in ("ex-endpoint", "ex-data-class", "ex-model-override", "ex-max-steps", "ex-max-tokens", "ex-doom", "ex-use-history", "ex-task"):
        assert f'for="{cid}"' in html, cid
        assert f'id="{cid}"' in html, cid
    # May-train privacy disclosure + Kilo vs OpenRouter distinction
    assert "kilo-auto-free (may-train, unknown limits)" in html
    assert "openrouter-free (may-train, 50/day)" in html
    assert "Keys env-only" in html
    assert "exSafe(" in html and "exRedact(" in html


@pytest.mark.parametrize("bad_val", [None, "", "false", "true", 0, 1, math.nan, False, [], {}])
def test_a11y_gates_fail_closed_on_coerced_and_missing_inputs(bad_val: Any) -> None:
    gates = {name: True for name in el.REQUIRED_A11Y_GATES}
    gates["labeled_controls"] = bad_val
    res = el.check_a11y_gates(gates)
    assert res["passed"] is False
    assert res["verdict"] == "blocked"
    assert "labeled_controls" in res["failed_gates"]
    assert res["absence_claimable"] is False

    assert el.check_a11y_gates({})["passed"] is False
    assert el.check_a11y_gates(None)["passed"] is False
    assert el.check_a11y_gates({name: True for name in el.REQUIRED_A11Y_GATES})["passed"] is True


def test_executor_dashboard_loopback_api_roundtrip(tmp_path: Path) -> None:
    def _transport(req: HttpRequest) -> HttpResult:
        if req.method == "GET":
            return HttpResult(status=200, body=json.dumps({"data": [{"id": "kilo-auto/free", "isFree": True}]}).encode("utf-8"))
        # Return an XSS payload + secret-shaped string to verify redaction
        reply = {"model": "pool-x", "choices": [{"message": {"content": '{"done":true,"status":"complete","summary":"<img src=x onerror=alert(1)> sk-secretkey123456789"}'}}]}
        return HttpResult(status=200, body=json.dumps(reply).encode("utf-8"))

    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    reg["source"] = "seed"
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    svc = mc.ModelChatService(tmp_path, registry=reg, transport=_transport, gateway_runner=_fake_gateway, recorder=led, clock=lambda: NOW)
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW)
    srv = db.create_dashboard_server(tmp_path, port=0, model_chat_service=svc, model_chat_ledger=led, executor_manager=mgr)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        code, fx = _http_req(base + "/api/executor/fixture")
        assert code == 200 and set(fx["cases"]) == {"complete", "partial", "unknown", "blocked"}

        code, started = _http_req(base + "/api/executor/start", method="POST", body={
            "task": "smoke check", "data_class": "general", "endpoint": "kilo-auto-free", "max_steps": 2,
            "pre_approved_scope": {"tools": ["model_send"], "paths": []},
        })
        assert code == 200 and started["verdict"] == "complete"
        assert "sk-secretkey123456789" not in json.dumps(started)
        assert "[REDACTED]" in started["last_summary"]
        assert started["gateway_id"] == "kilo"
        assert started["absence_claimable"] is False

        code, listed = _http_req(base + "/api/executor/runs")
        assert code == 200 and listed["count"] == 1

        code, got = _http_req(base + f"/api/executor/run?run_id={started['run_id']}")
        assert code == 200 and got["run_id"] == started["run_id"]

        # String-boolean approve rejected with 400
        code, _ = _http_req(base + "/api/executor/approve", method="POST", body={
            "run_id": started["run_id"], "step_id": "s1", "approve": "true",
        })
        assert code == 400
    finally:
        srv.shutdown()
        srv.server_close()
