"""Kilo completion fold-5 Item 0 permanent regression tests:
- Live Kilo Auto Free shape: request kilo-auto/free, response actual = upstage/solar-mini-4-5-free (in fresh isFree=true roster) -> free_lane_verified=True, outcome=completed
- Paid model, suffix-only lookalike not in roster, cross-gateway id, case/whitespace actual variant, absent actual -> demoted/unverified
- Duplicate Kilo catalog rows disagreeing on isFree fail closed (excluded from roster)
- OpenRouter :free member continues to verify
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (REPO_ROOT, REPO_ROOT / "harness-portal-hub" / "_tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _compose import model_chat as mc  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402

NOW = datetime(2027, 1, 1, 15, 0, 0, tzinfo=timezone.utc)
ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]

KILO_ROSTER = {
    "data": [
        {"id": "upstage/solar-mini-4-5-free", "isFree": True, "context_length": 128000},
        {"id": "vendor/price-zero-not-free", "isFree": False, "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "vendor/paid-model", "isFree": False, "pricing": {"prompt": "0.001", "completion": "0.002"}},
        {"id": "vendor/conflict-model", "isFree": True},
        {"id": "vendor/conflict-model", "isFree": False},
    ]
}
OR_ROSTER = {
    "data": [
        {"id": "google/gemma-4-31b-it:free", "context_length": 262144},
    ]
}


def _runner(manifest: dict[str, Any]) -> dict[str, Any]:
    env = evaluate_model_gateway(copy.deepcopy(manifest))
    return {"decisions": env["facets"]["model_gateway"]["data"]["decisions"]}


def _make_svc(tmp_path: Path, actual_model: str | None) -> mc.ModelChatService:
    def _tr(req: HttpRequest) -> HttpResult:
        if req.method == "POST":
            body: dict[str, Any] = {
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
            if actual_model is not None:
                body["model"] = actual_model
            return HttpResult(status=200, body=json.dumps(body).encode("utf-8"), elapsed_s=0.1)
        if req.url.endswith("/health"):
            return HttpResult(status=200, body=b"{}")
        if req.url.endswith("/models"):
            payload = KILO_ROSTER if "kilo" in req.url else OR_ROSTER
            return HttpResult(status=200, body=json.dumps(payload).encode("utf-8"))
        if req.url.endswith("/key"):
            return HttpResult(status=200, body=json.dumps({"data": {"free_model_daily_requests": {"used": 0, "limit": 50, "remaining": 50}}}).encode("utf-8"))
        return HttpResult(error="transport_error")

    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    svc = mc.ModelChatService(
        tmp_path,
        registry=reg,
        transport=_tr,
        gateway_runner=_runner,
        clock=lambda: NOW,
        env={"OPENROUTER_API_KEY": "sk-or-v1-" + "e" * 48},
        permission_rules=ALLOW_SEND,
    )
    for ep in reg["endpoints"]:
        if ep["kind"] == "external_free":
            mr.discover_free_models(svc.store, ep, _tr, now=NOW, max_age_s=reg["settings"]["models_cache_max_age_s"], refresh=True)
    return svc


def _send_kilo(svc: mc.ModelChatService, rid: str) -> dict[str, Any]:
    return svc.send({
        "request_id": rid,
        "task_class": "execute",
        "data_class": "general",
        "prompt": "say hi",
        "endpoint": "kilo-auto-free",
        "model": "kilo-auto/free",
        "allow_may_train": True,
        "max_tokens": 128,
    })["run"]


def test_kilo_auto_free_rotation_member_verifies(tmp_path: Path) -> None:
    svc = _make_svc(tmp_path, "upstage/solar-mini-4-5-free")
    run = _send_kilo(svc, "k-ok")
    assert run["outcome"] == "completed"
    assert run["free_lane_verified"] is True
    assert run["free_lane_mismatch"] is None
    assert run["actual_model"] == "upstage/solar-mini-4-5-free"


def test_kilo_auto_free_demotes_paid_lookalike_cross_gateway_case_conflict_and_absent(tmp_path: Path) -> None:
    for bad_actual in (
        "vendor/paid-model",
        "vendor/price-zero-not-free",
        "vendor/lookalike-free",
        "openrouter/free",
        "Upstage/Solar-Mini-4-5-Free",
        " upstage/solar-mini-4-5-free ",
        "vendor/conflict-model",
    ):
        svc = _make_svc(tmp_path, bad_actual)
        run = _send_kilo(svc, f"k-bad-{abs(hash(bad_actual))}")
        assert run["free_lane_verified"] is False, f"unexpectedly verified: {bad_actual!r}"
        assert run["outcome"] == "demoted_paid_model", f"expected demoted for {bad_actual!r}, got {run['outcome']}"

    # Absent actual_model never verifies free lane.
    svc_none = _make_svc(tmp_path, None)
    run_none = _send_kilo(svc_none, "k-absent")
    assert run_none["free_lane_verified"] is False


def test_openrouter_free_member_still_verifies(tmp_path: Path) -> None:
    svc = _make_svc(tmp_path, "google/gemma-4-31b-it:free")
    run = svc.send({
        "request_id": "or-ok",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "say hi",
        "endpoint": "openrouter-free",
        "model": "google/gemma-4-31b-it:free",
        "allow_may_train": True,
        "max_tokens": 128,
    })["run"]
    assert run["outcome"] == "completed"
    assert run["free_lane_verified"] is True
