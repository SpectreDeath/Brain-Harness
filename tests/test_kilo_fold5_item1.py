"""Kilo completion fold-5 Item 1 permanent negative tests (residuals 2-4):
- #2 Session credential redaction (x-session-id header and bare session dict key never echo raw; x-request-id and non-credential session metadata pass unchanged)
- #3 Legacy inventory key all_model_sends_gated removed; scan_scope compose-only and unscanned_scope honest
- #4 First POST ledger row (every POST incl. attempt_n=1 has its own post_attempt row; no-retry = 1 POST / 1 attempt row)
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
from _compose import surface_inventory as si  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402

LOCAL_EP = {"label": "local-qwen-coder", "kind": "local", "transport": "loopback_http", "may_train": False}
ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]


def test_session_credential_redaction_and_benign_metadata() -> None:
    s_hdr = "sessHdrSecret999"
    s_bare = "bareSessionTok888"
    turns = [
        {
            "role": "user",
            "content": "ok",
            "headers": {"x-session-id": s_hdr, "x-request-id": "req-ok-77"},
            "session": s_bare,
            "session_count": 3,
            "session_state": "active",
        }
    ]
    res = cc.compact_history(
        turns,
        summary_payload={"goal": "run-1.", "constraints": "", "progress": "", "decisions": "", "next_steps": ""},
        keep_tail=1,
        endpoint="local-qwen-coder",
        endpoint_record=LOCAL_EP,
        permission_rules=ALLOW_SEND,
        bound_record_ids={"run-1"},
    )
    assert res["verdict"] == "partial"
    dump = str(res["verbatim_tail"])
    assert s_hdr not in dump
    assert s_bare not in dump
    assert "req-ok-77" in dump
    assert "active" in dump


def test_legacy_inventory_key_removed_and_compose_scope_honest() -> None:
    inv = si.build_send_surface_inventory(REPO_ROOT)
    assert "all_model_sends_gated" not in inv
    assert inv["scan_scope"] == "_compose/*.py_only"
    assert "harness-*" in inv["unscanned_scope"]
    assert inv["claim_scope"].startswith("compose_only_")
    assert inv["all_http_callers_gated"] is False
    assert inv["all_model_post_sends_gated"] is True


def test_first_post_emits_own_post_attempt_ledger_row(tmp_path: Path) -> None:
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
    run = svc.send({
        "request_id": "single-1",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "local-qwen-coder",
        "max_tokens": 128,
        "max_attempts": 1,
    })["run"]
    assert run["outcome"] == "completed"
    assert len(posts) == 1
    assert run["post_attempts_count"] == 1
    attempt_rows = [r for r in recorded if r.get("record_kind") == "post_attempt"]
    assert len(attempt_rows) == 1
    assert attempt_rows[0]["attempt_n"] == 1
    assert attempt_rows[0]["actual_model"] == "qwen3-coder-30b-a3b-Q4_K_M"
    assert attempt_rows[0]["gateway_id"] == run["gateway_id"]
