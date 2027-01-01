"""Kilo completion fold-7 Item 0 permanent regression tests:
- Alias admission wired through single shared helper mr.discovered_allowed_ids() for pre-call & post-call
- Response returning a safe declared catalog alias verifies (free_lane_verified=True, outcome=completed)
- Alias colliding with a paid model's real id, a router id (kilo-auto/free / openrouter/free), or another model's alias is excluded fail-closed
- Duplicate aliases within one row are deduped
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

NOW = datetime(2027, 1, 1, 16, 0, 0, tzinfo=timezone.utc)
ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]

CATALOG = {
    "data": [
        {
            "id": "vendor/real-free-model",
            "isFree": True,
            "aliases": [
                "vendor/safe-alias",
                "vendor/safe-alias",
                "vendor/paid-real",
                "vendor/shared-alias",
                "kilo-auto/free",
                "openrouter/free",
            ],
        },
        {
            "id": "vendor/other-free",
            "isFree": True,
            "aliases": ["vendor/shared-alias"],
        },
        {
            "id": "vendor/paid-real",
            "isFree": False,
            "pricing": {"prompt": "0.001", "completion": "0.002"},
        },
    ]
}


def _runner(manifest: dict[str, Any]) -> dict[str, Any]:
    env = evaluate_model_gateway(copy.deepcopy(manifest))
    return {"decisions": env["facets"]["model_gateway"]["data"]["decisions"]}


def _make_svc(tmp_path: Path, actual_model: str) -> mc.ModelChatService:
    def _tr(req: HttpRequest) -> HttpResult:
        if req.method == "POST":
            body = {
                "model": actual_model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            }
            return HttpResult(status=200, body=json.dumps(body).encode("utf-8"), elapsed_s=0.1)
        if req.url.endswith("/health"):
            return HttpResult(status=200, body=b"{}")
        if req.url.endswith("/models"):
            return HttpResult(status=200, body=json.dumps(CATALOG).encode("utf-8"))
        return HttpResult(error="transport_error")

    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    svc = mc.ModelChatService(
        tmp_path,
        registry=reg,
        transport=_tr,
        gateway_runner=_runner,
        clock=lambda: NOW,
        permission_rules=ALLOW_SEND,
    )
    for ep in reg["endpoints"]:
        if ep["kind"] == "external_free":
            mr.discover_free_models(svc.store, ep, _tr, now=NOW, max_age_s=reg["settings"]["models_cache_max_age_s"], refresh=True)
    return svc


def test_alias_filter_dedupes_and_excludes_paid_router_and_shared_collisions() -> None:
    models = mr.filter_free_models(CATALOG, gateway="kilo")
    by_id = {m["id"]: m for m in models}
    assert by_id["vendor/real-free-model"]["aliases"] == ["vendor/safe-alias"]
    assert "aliases" not in by_id["vendor/other-free"]
    allowed = mr.discovered_allowed_ids({"models": models})
    assert "vendor/safe-alias" in allowed
    assert "vendor/paid-real" not in allowed
    assert "vendor/shared-alias" not in allowed


def test_post_call_verifies_declared_alias_and_demotes_colliding_alias(tmp_path: Path) -> None:
    svc_ok = _make_svc(tmp_path, "vendor/safe-alias")
    run_ok = svc_ok.send({
        "request_id": "al-ok",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "kilo-auto-free",
        "model": "kilo-auto/free",
        "allow_may_train": True,
        "max_tokens": 128,
    })["run"]
    assert run_ok["outcome"] == "completed"
    assert run_ok["free_lane_verified"] is True

    svc_bad = _make_svc(tmp_path, "vendor/shared-alias")
    run_bad = svc_bad.send({
        "request_id": "al-bad",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "kilo-auto-free",
        "model": "kilo-auto/free",
        "allow_may_train": True,
        "max_tokens": 128,
    })["run"]
    assert run_bad["free_lane_verified"] is False
    assert run_bad["outcome"] == "demoted_paid_model"
