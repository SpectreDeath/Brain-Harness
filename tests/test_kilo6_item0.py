"""Permanent negative tests for Kilo #6 Item 0 (five head-watch residuals)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import edit_protocol as ep  # noqa: E402
from _compose import executor_loop as el  # noqa: E402
from _compose import model_chat as mc  # noqa: E402
from _compose import model_http as mh  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import permission_evaluator as pe  # noqa: E402
from _compose import turn_snapshot as ts  # noqa: E402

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


def test_item01_diff_strips_secret_hunks_and_new_secret_stems() -> None:
    for s in ("auth.json", ".npmrc", ".pypirc", "service-account.json", "session.json", "cookies.txt", "oauth.json"):
        assert pg.is_secret_file_path(Path(s)) is True, s
    sample_diff = (
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n+++ b/app.py\n"
        "@@ -1 +1 @@\n-x = 1\n+x = 2\n"
        "diff --git a/config/auth.json b/config/auth.json\n"
        "--- a/config/auth.json\n+++ b/config/auth.json\n"
        "@@ -1 +1 @@\n-{\"k\":\"OLD\"}\n+{\"k\":\"SUPER_SECRET_BODY\"}\n"
    )
    filtered = pg.filter_secret_diff_hunks(sample_diff)
    assert "x = 2" in filtered
    assert "SUPER_SECRET_BODY" not in filtered
    assert "EXCLUDED: secret-named file" in filtered


def test_item02_model_send_ask_pauses_zero_posts_until_approved(tmp_path: Path) -> None:
    posts: list[mh.HttpRequest] = []

    def _transport(req: mh.HttpRequest) -> mh.HttpResult:
        if req.method == "GET":
            return mh.HttpResult(status=200, body=json.dumps({"data": [{"id": "qwen3-coder-30b-a3b"}]}).encode("utf-8"))
        posts.append(req)
        return mh.HttpResult(status=200, body=json.dumps({"model": "qwen3-coder-30b-a3b", "choices": [{"message": {"content": '{"done":true,"status":"complete","summary":"ok"}'}}]}).encode("utf-8"))

    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    reg["source"] = "seed"
    svc = mc.ModelChatService(tmp_path, registry=reg, transport=_transport, gateway_runner=_gw, clock=lambda: NOW)
    # Empty config -> ask-all pauses model_send with ZERO POSTs!
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW, permission_config_path=tmp_path / "missing.json", headless=False)
    run = mgr.start_run({"agent": "code", "task": "hello", "data_class": "general", "endpoint": "local-qwen-coder", "max_steps": 1})
    assert run["status"] == "paused_approval"
    assert run["pending_approval"]["tool"] == "model_send"
    assert len(posts) == 0

    # Approve once -> exactly 1 POST runs!
    resumed = mgr.approve_step(run["run_id"], run["pending_approval"]["step_id"], approve=True, reviewer="alice")
    assert resumed["verdict"] == "complete"
    assert len(posts) == 1

    # Headless ask -> deny, zero POSTs
    mgr_hl = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW, permission_config_path=tmp_path / "missing.json", headless=True)
    run_hl = mgr_hl.start_run({"agent": "code", "task": "hello", "data_class": "general", "endpoint": "local-qwen-coder", "max_steps": 1})
    assert run_hl["verdict"] == "blocked"
    assert len(posts) == 1


def test_item03_batch_read_ask_approval_succeeds_under_unchanged_config(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("ALPHA_BATCH", encoding="utf-8")
    (tmp_path / "b.txt").write_text("BETA_BATCH", encoding="utf-8")
    cfg = tmp_path / "executor_permissions.json"
    cfg.write_text(json.dumps({
        "rules": [
            {"decision": "allow", "tool": "model_send"},
            {"decision": "ask", "tool": "read_file_excerpt"},
        ]
    }), encoding="utf-8")
    batch_reply = {"model": "qwen3-coder-30b-a3b", "choices": [{"message": {"content": json.dumps({
        "tool_calls": [
            {"tool": "read_file_excerpt", "args": {"path": "a.txt"}},
            {"tool": "read_file_excerpt", "args": {"path": "b.txt"}},
        ]
    })}}]}

    def _transport(req: mh.HttpRequest) -> mh.HttpResult:
        if req.method == "GET":
            return mh.HttpResult(status=200, body=json.dumps({"data": [{"id": "qwen3-coder-30b-a3b"}]}).encode("utf-8"))
        return mh.HttpResult(status=200, body=json.dumps(batch_reply).encode("utf-8"))

    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    reg["source"] = "seed"
    svc = mc.ModelChatService(tmp_path, registry=reg, transport=_transport, gateway_runner=_gw, clock=lambda: NOW)
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW, permission_config_path=cfg, headless=False)
    run = mgr.start_run({"agent": "code", "task": "batch ask", "data_class": "general", "endpoint": "local-qwen-coder", "max_steps": 1})
    assert run["status"] == "paused_approval"
    # Approving under unchanged config MUST succeed (no infinite config_changed_reask loop!)
    after = mgr.approve_step(run["run_id"], run["pending_approval"]["step_id"], approve=True, reviewer="alice")
    assert after["stop_reason"] != "config_changed_reask"
    assert "ALPHA_BATCH" in json.dumps(after["steps"])


def test_item04_snapshot_content_seal_and_id_traversal_guard(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    store = tmp_path / "store"
    repo.mkdir()
    (repo / "a.py").write_text("X = 1\n", encoding="utf-8", newline="\n")

    # Traversal / separator run_id & turn_id refused
    for bad_id in ("../escape", "a/b", "a\\b", "", ".."):
        s = ts.capture_snapshot(repo, run_id=bad_id, turn_id="t0", store_dir=store)
        assert s["ok"] is False and s["reason"] == "invalid_snapshot_id", bad_id

    # Tampering _contents inside snapshot breaks verify_snapshot
    snap = ts.capture_snapshot(repo, run_id="r1", turn_id="t0", store_dir=store)
    tampered = {**snap, "_contents": {"a.py": "EVIL = 666\n"}}
    assert ts.verify_snapshot(tampered) == (False, "snapshot_content_digest_mismatch")


def test_item05_full_config_digest_and_distinct_patch_unlock(tmp_path: Path) -> None:
    # (a) Flipping auto_mode / headless / sandbox changes config_sha256
    base_sha = pe.compute_config_sha256([], auto_mode=False, headless=False, sandbox=None)
    assert pe.compute_config_sha256([], auto_mode=True, headless=False, sandbox=None) != base_sha
    assert pe.compute_config_sha256([], auto_mode=False, headless=True, sandbox=None) != base_sha
    assert pe.compute_config_sha256([], auto_mode=False, headless=False, sandbox={"confined": True}) != base_sha

    # (c) Duplicate rows from ONE run_id cannot pad patch-envelope unlock
    dup_rows = [
        {"run_id": "same-run", "called_endpoint": "kilo-auto-free", "task_class": "diff-edit", "outcome": "completed", "pass": "true"}
        for _ in range(15)
    ]
    assert ep.is_patch_envelope_unlocked(dup_rows, "kilo-auto-free")["unlocked"] is False
    distinct_rows = [
        {"run_id": f"run-{i}", "called_endpoint": "kilo-auto-free", "task_class": "diff-edit", "outcome": "completed", "pass": "true"}
        for i in range(10)
    ]
    assert ep.is_patch_envelope_unlocked(distinct_rows, "kilo-auto-free")["unlocked"] is True
