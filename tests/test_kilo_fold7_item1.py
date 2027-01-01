"""Kilo completion fold-7 Item 1 permanent negative tests:
- #2 Credential classifier camelCase & bare nouns (sessionToken, authToken, accessToken, sessionData, my_session_data, csrf, bearer -> True; token_count, secret_count, password_length -> False)
- #3 Inventory derivation covers from os import system, os.execv, aliased os, import requests.sessions, __import__('subprocess'), importlib.import_module('subprocess'), pty.spawn, and names non-literal dynamic imports
- #4 Recorder missing record_attempt is flagged named (never silently skipped)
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

from _compose import model_chat as mc  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import surface_inventory as si  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402


def test_credential_classifier_camelcase_and_metadata_controls() -> None:
    for bad in ("sessionToken", "authToken", "accessToken", "sessionData", "my_session_data", "csrf", "bearer"):
        assert pg.is_credential_key_name(bad) is True, f"missed credential key: {bad}"
    for good in ("token_count", "secret_count", "password_length", "x-request-id", "session_count", "session_state"):
        assert pg.is_credential_key_name(good) is False, f"false positive metadata key: {good}"


def test_send_inventory_detects_all_egress_import_forms(tmp_path: Path) -> None:
    comp = tmp_path / "_compose"
    comp.mkdir()
    (comp / "p_from_os.py").write_text("from os import system\ndef f(): system('x')\n", encoding="utf-8")
    (comp / "p_execv.py").write_text("import os as _os\ndef f(): _os.execv('/bin/sh', [])\n", encoding="utf-8")
    (comp / "p_req_sub.py").write_text("import requests.sessions\n", encoding="utf-8")
    (comp / "p_dunder.py").write_text("m = __import__('subprocess')\n", encoding="utf-8")
    (comp / "p_importlib.py").write_text("import importlib\nm = importlib.import_module('subprocess')\n", encoding="utf-8")
    (comp / "p_pty.py").write_text("import pty\ndef f(): pty.spawn('/bin/sh')\n", encoding="utf-8")
    (comp / "p_dyn.py").write_text("import importlib\ndef f(x): importlib.import_module(x)\n", encoding="utf-8")

    inv = si.build_send_surface_inventory(tmp_path)
    assert inv["all_egress_mechanisms_gated"] is False
    for name in ("p_from_os", "p_execv", "p_dunder", "p_importlib", "p_pty"):
        assert name in inv["process_egress_callers"], f"missed process egress: {name}"
    assert "p_req_sub" in inv["raw_transport_bypasses"]
    assert "p_dyn" in inv["dynamic_import_unknown"]


def test_recorder_missing_record_attempt_is_flagged_named(tmp_path: Path) -> None:
    class _BasicRec:
        def __init__(self) -> None:
            self.rows: list[dict[str, Any]] = []

        def record(self, row: dict[str, Any]) -> dict[str, Any]:
            self.rows.append(copy.deepcopy(row))
            return {"status": "recorded", "row": len(self.rows)}

    def _tr(req: HttpRequest) -> HttpResult:
        if req.method == "POST":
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
        recorder=_BasicRec(),
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
    )
    run = svc.send({
        "request_id": "no-att-rec",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "local-qwen-coder",
        "max_tokens": 128,
    })["run"]
    assert run["attempt_ledger_status"] == "missing_record_attempt_method"
    assert run["attempts"][0]["ledger_attempt_missing"] is True
