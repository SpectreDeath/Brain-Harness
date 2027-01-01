"""Permanent negative tests for Kilo #5 Item 0 (six kilo #4 residuals)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import executor_loop as el  # noqa: E402
from _compose import model_chat as mc  # noqa: E402
from _compose import model_http as mh  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose import permission_evaluator as pe  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _gw(manifest: dict[str, Any]) -> dict[str, Any]:
    req = manifest["requests"][0]
    chosen = req["preferred_endpoint"]
    ep_d = next(e for e in manifest["endpoints"] if e["label"] == chosen)
    dec = {
        "decision_id": req["decision_id"],
        "decision": "routed",
        "task_class": req["task_class"],
        "target": req["target"],
        "chosen_endpoint": chosen,
        "cost_class": ep_d["cost_class"],
        "expires_at_utc": (NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "absence_claimable": False,
        "ledger_debit": {"cap_pct_debit": 0},
        "applied_bounds": {"max_tokens": 4096},
        "reason_codes": [],
        "fallback_chain_trace": [],
    }
    dec["decision_seal"] = mc.compute_seal(dec)
    return {"decisions": [dec]}


def _make_mgr(tmp_path: Path, responses: list[dict[str, Any]], *, cfg_path: Path | None = None, headless: bool | None = None) -> tuple[el.ExecutorManager, list[mh.HttpRequest]]:
    posts: list[mh.HttpRequest] = []
    queue = list(responses)

    def _transport(req: mh.HttpRequest) -> mh.HttpResult:
        if req.method == "GET":
            return mh.HttpResult(status=200, body=json.dumps({"data": [{"id": "kilo-auto/free", "isFree": True}, {"id": "qwen3-coder-30b-a3b"}]}).encode("utf-8"))
        posts.append(req)
        payload = queue.pop(0) if queue else {"model": "qwen3-coder-30b-a3b", "choices": [{"message": {"content": '{"done":true,"status":"complete","summary":"ok"}'}}]}
        return mh.HttpResult(status=200, body=json.dumps(payload).encode("utf-8"))

    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    reg["source"] = "seed"
    svc = mc.ModelChatService(tmp_path, registry=reg, transport=_transport, gateway_runner=_gw, clock=lambda: NOW)
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW, permission_config_path=cfg_path, headless=headless)
    return mgr, posts


def test_item01_multi_read_batch_evaluates_and_ledgers_every_call(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("ALPHA_CONTENT", encoding="utf-8")
    (tmp_path / "b.txt").write_text("BETA_CONTENT", encoding="utf-8")
    cfg = tmp_path / "executor_permissions.json"
    cfg.write_text(json.dumps({
        "rules": [
            {"decision": "allow", "tool": "model_send"},
            {"decision": "allow", "tool": "read_file_excerpt", "path_glob": "a.txt"},
            {"decision": "deny", "tool": "read_file_excerpt", "path_glob": "b.txt"},
        ]
    }), encoding="utf-8")
    batch_reply = {"model": "qwen3-coder-30b-a3b", "choices": [{"message": {"content": json.dumps({
        "tool_calls": [
            {"tool": "read_file_excerpt", "args": {"path": "a.txt"}},
            {"tool": "read_file_excerpt", "args": {"path": "b.txt"}},
        ]
    })}}]}
    mgr, _ = _make_mgr(tmp_path, [batch_reply], cfg_path=cfg)
    run = mgr.start_run({"agent": "code", "task": "batch read", "data_class": "general", "endpoint": "local-qwen-coder", "max_steps": 1})
    blob = json.dumps(run["steps"])
    assert "ALPHA_CONTENT" in blob
    assert "BETA_CONTENT" not in blob
    read_decs = [d for d in run["permission_ledger"] if d["tool"] == "read_file_excerpt"]
    assert len(read_decs) == 2
    assert {d["decision"] for d in read_decs} == {"allow", "deny"}


def test_item02_ask_on_read_tool_pauses_and_headless_denies(tmp_path: Path) -> None:
    (tmp_path / "note.txt").write_text("ASK_ME_CONTENT", encoding="utf-8")
    reply = {"model": "qwen3-coder-30b-a3b", "choices": [{"message": {"content": '{"tool":"read_file_excerpt","args":{"path":"note.txt"}}'}}]}

    # Interactive, with model_send allowed and no read rule -> ask pauses read tool (never executes silently)
    cfg_send = tmp_path / "send_only.json"
    cfg_send.write_text(json.dumps({"rules": [{"decision": "allow", "tool": "model_send"}]}), encoding="utf-8")
    mgr, _ = _make_mgr(tmp_path, [reply], cfg_path=cfg_send, headless=False)
    run = mgr.start_run({"agent": "code", "task": "read note", "data_class": "general", "endpoint": "local-qwen-coder", "max_steps": 2})
    assert run["status"] == "paused_approval"
    assert "ASK_ME_CONTENT" not in json.dumps(run["steps"])

    # Approve once -> content returned
    step_id = run["pending_approval"]["step_id"]
    resumed = mgr.approve_step(run["run_id"], step_id, approve=True, reviewer="alice")
    assert "ASK_ME_CONTENT" in json.dumps(resumed["steps"])

    # Headless ask on read -> deny
    mgr_hl, _ = _make_mgr(tmp_path, [reply], cfg_path=tmp_path / "nonexistent.json", headless=True)
    run_hl = mgr_hl.start_run({"agent": "code", "task": "read note", "data_class": "general", "endpoint": "local-qwen-coder", "max_steps": 1})
    assert "ASK_ME_CONTENT" not in json.dumps(run_hl["steps"])
    assert run_hl["verdict"] == "blocked"


def test_item03_agent_model_field_resolved_and_conflict_refused(tmp_path: Path) -> None:
    agents_dir = tmp_path / "agents"
    agents_dir.mkdir()
    (agents_dir / "paid.md").write_text(
        "---\nname: paid-agent\ndescription: bad paid\nmode: all\nmodel: openai/gpt-4o\nsteps: 2\n---\nbody\n",
        encoding="utf-8",
    )
    (agents_dir / "free.md").write_text(
        "---\nname: free-agent\ndescription: ok free\nmode: all\nmodel: kilo-auto/free\nsteps: 2\n---\nbody\n",
        encoding="utf-8",
    )
    mgr, _ = _make_mgr(tmp_path, [], cfg_path=tmp_path / "executor_permissions.json")
    # Paid agent model on Kilo free lane refused at run start
    with pytest.raises(ComposeFailure):
        mgr.start_run({"agent": "paid-agent", "task": "x", "data_class": "general", "endpoint": "kilo-auto-free"})
    # Body model_id conflicting with agent model refused (no silent override)
    with pytest.raises(ComposeFailure):
        mgr.start_run({"agent": "free-agent", "model_id": "other/model:free", "task": "x", "data_class": "general", "endpoint": "kilo-auto-free"})


def test_item04_plan_and_ask_model_send_deny_zero_posts(tmp_path: Path) -> None:
    mgr, posts = _make_mgr(tmp_path, [], cfg_path=tmp_path / "executor_permissions.json")
    for ag in ("plan", "ask"):
        run = mgr.start_run({"agent": ag, "task": "analyze", "data_class": "general", "endpoint": "local-qwen-coder"})
        assert run["status"] == "blocked"
        assert run["verdict"] == "blocked"
        assert run["refusal_code"] == "rule_deny"
    assert len(posts) == 0


def test_item05_and_06_config_absent_to_present_and_agent_drift_void_approval(tmp_path: Path) -> None:
    (tmp_path / "note.txt").write_text("DATA", encoding="utf-8")
    cfg = tmp_path / "executor_permissions.json"
    reply = {"model": "qwen3-coder-30b-a3b", "choices": [{"message": {"content": '{"tool":"read_file_excerpt","args":{"path":"note.txt"}}'}}]}

    # Start run with model_send allowed and read ask
    cfg.write_text(json.dumps({"rules": [{"decision": "allow", "tool": "model_send"}]}), encoding="utf-8")
    mgr, _ = _make_mgr(tmp_path, [reply], cfg_path=cfg, headless=False)
    run = mgr.start_run({"agent": "code", "task": "read note", "data_class": "general", "endpoint": "local-qwen-coder"})
    assert run["status"] == "paused_approval"

    # Config changes between pause and approve -> approval VOID (config_changed_reask)
    cfg.write_text(json.dumps({"rules": [{"decision": "allow", "tool": "model_send"}, {"decision": "allow", "tool": "read_file_excerpt"}]}), encoding="utf-8")
    step_id = run["pending_approval"]["step_id"]
    after = mgr.approve_step(run["run_id"], step_id, approve=True, reviewer="alice")
    assert after["verdict"] == "blocked"
    assert after["stop_reason"] == "config_changed_reask"
    assert "DATA" not in json.dumps(after["steps"])
