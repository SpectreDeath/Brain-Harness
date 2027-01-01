"""Kilo completion fold-8 Item 1 permanent negative tests:
- #3 Inventory derivation covers from importlib import import_module (bare/aliased), import os.path then os.system, __import__('os').system(...), getattr(os,'system'), os.spawnlp, os.posix_spawn, and dynamic_import_unknown feeds all_egress_mechanisms_gated
- #4 Recorder missing record_attempt demotes run outcome to partial_unledgered_attempt (fail-closed, not flag-only)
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
from _compose import surface_inventory as si  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402


def test_inventory_detects_remaining_import_and_egress_forms(tmp_path: Path) -> None:
    comp = tmp_path / "_compose"
    comp.mkdir()
    (comp / "p_from_imp.py").write_text("from importlib import import_module as im\nim('subprocess')\n", encoding="utf-8")
    (comp / "p_from_imp_dyn.py").write_text("from importlib import import_module\ndef f(x): import_module(x)\n", encoding="utf-8")
    (comp / "p_os_path.py").write_text("import os.path\nos.system('x')\n", encoding="utf-8")
    (comp / "p_chain.py").write_text("__import__('os').system('x')\n", encoding="utf-8")
    (comp / "p_getattr.py").write_text("import os\ngetattr(os, 'system')('x')\n", encoding="utf-8")
    (comp / "p_spawnlp.py").write_text("import os\nos.spawnlp(0, 'x')\n", encoding="utf-8")
    (comp / "p_posix_spawn.py").write_text("import os\nos.posix_spawn('x', [], {})\n", encoding="utf-8")

    inv = si.build_send_surface_inventory(tmp_path)
    assert inv["schema"] == "compose_core.send_surface_inventory/7"
    assert inv["all_egress_mechanisms_gated"] is False
    for name in ("p_from_imp", "p_os_path", "p_chain", "p_getattr", "p_spawnlp", "p_posix_spawn"):
        assert name in inv["process_egress_callers"], f"missed process egress form: {name}"
    assert "p_from_imp_dyn" in inv["dynamic_import_unknown"]

    # dynamic_import_unknown alone blocks all_egress_mechanisms_gated.
    only_dyn = tmp_path / "dyn_only"
    (only_dyn / "_compose").mkdir(parents=True)
    (only_dyn / "_compose" / "dyn.py").write_text("from importlib import import_module\ndef f(x): import_module(x)\n", encoding="utf-8")
    inv_dyn = si.build_send_surface_inventory(only_dyn)
    assert inv_dyn["all_egress_mechanisms_gated"] is False
    assert "dyn" in inv_dyn["dynamic_import_unknown"]


def test_recorder_missing_record_attempt_demotes_outcome(tmp_path: Path) -> None:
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
        "request_id": "demote-no-att",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "local-qwen-coder",
        "max_tokens": 128,
    })["run"]
    assert run["outcome"] == "partial_unledgered_attempt"
    assert run["attempt_ledger_status"] == "missing_record_attempt_method"
    assert run["attempts"][0]["ledger_attempt_missing"] is True
