"""Tests for Item 1 (kilo #1): Kilo Gateway registry/discovery + bounded executor agent loop."""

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
from _compose import model_ledger as ml  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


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


class _ScriptedProvider:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.posts: list[HttpRequest] = []
        self.gets: list[HttpRequest] = []

    def __call__(self, req: HttpRequest) -> HttpResult:
        if req.method == "GET":
            self.gets.append(req)
            if "api.kilo.ai" in req.url:
                body = {
                    "data": [
                        {"id": "kilo-auto/free", "isFree": True, "context_length": 256000, "pricing": {"prompt": "0", "completion": "0"}},
                        {"id": "reflection/beam-contributor", "isFree": True, "context_length": 131072, "pricing": {"prompt": "0", "completion": "0"}},
                        {"id": "google/lyria-4", "isFree": False, "context_length": 32000, "pricing": {"prompt": "0", "completion": "0"}},
                        {"id": "fake/suffix-only:free", "isFree": False, "context_length": 32000, "pricing": {"prompt": "0", "completion": "0"}},
                    ]
                }
                return HttpResult(status=200, body=json.dumps(body).encode("utf-8"))
            if "openrouter.ai" in req.url and req.url.endswith("/key"):
                return HttpResult(status=200, body=json.dumps({"data": {"free_model_daily_requests": {"used": 5, "limit": 50, "remaining": 45}}}).encode("utf-8"))
            return HttpResult(status=200, body=json.dumps({"data": [{"id": "qwen3-coder-30b-a3b"}]}).encode("utf-8"))
        self.posts.append(req)
        payload = self.responses.pop(0) if self.responses else {"choices": [{"message": {"content": '{"done":true,"status":"complete","summary":"ok"}'}}]}
        return HttpResult(status=200, body=json.dumps(payload).encode("utf-8"))


class _DummyRecorder:
    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []

    def record(self, run: dict[str, Any]) -> dict[str, Any]:
        self.runs.append(run)
        return {"status": "recorded"}

    def record_attempt(self, attempt_row: dict[str, Any]) -> dict[str, Any]:
        return {"status": "recorded"}


def _make_svc(tmp_path: Path, responses: list[dict[str, Any]], *, env: dict[str, str] | None = None) -> tuple[mc.ModelChatService, _ScriptedProvider, _DummyRecorder]:
    prov = _ScriptedProvider(responses)
    rec = _DummyRecorder()
    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    reg["source"] = "seed"
    svc = mc.ModelChatService(
        tmp_path,
        registry=reg,
        transport=prov,
        gateway_runner=_fake_gateway,
        recorder=rec,
        clock=lambda: NOW,
        env=env or {"OPENROUTER_API_KEY": "sk-or-test-key-1234567890"},
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
    )
    return svc, prov, rec


# ---------------------------------------------------------------- Kilo discovery & gateway binding


def test_kilo_free_discovery_uses_is_free_only_not_suffix_or_price_zero(tmp_path: Path) -> None:
    svc, prov, _ = _make_svc(tmp_path, [])
    kilo_ep = next(e for e in svc.registry["endpoints"] if e["label"] == "kilo-auto-free")
    assert mr.is_kilo_gateway(kilo_ep)
    assert kilo_ep["may_train"] is True
    disc = mr.discover_free_models(svc.store, kilo_ep, prov, now=NOW, max_age_s=3600, refresh=True)
    ids = [m["id"] for m in disc["models"]]
    assert "kilo-auto/free" in ids
    assert "reflection/beam-contributor" in ids  # no :free suffix, admitted via isFree=true
    assert "google/lyria-4" not in ids  # price=0 but isFree=false -> rejected
    assert "fake/suffix-only:free" not in ids  # :free suffix but isFree=false -> rejected

    # Kilo budget is honestly unknown-until-observed (never OpenRouter's 50/day)
    b = mr.fetch_free_budget(svc.store, kilo_ep, prov, now=NOW)
    assert b["status"] == "unknown"
    assert b["reason"] == "kilo_limits_unknown_until_observed"
    assert b["limit"] is None


def test_cross_gateway_model_mismatch_refused(tmp_path: Path) -> None:
    svc, prov, _ = _make_svc(tmp_path, [])
    r1 = svc.send({
        "request_id": "cross-1",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "openrouter-free",
        "model_id": "kilo-auto/free",
    })
    assert r1["run"]["outcome"] == "refused"
    assert r1["run"]["refusal_code"] == "model_gateway_mismatch"
    assert len(prov.posts) == 0

    r2 = svc.send({
        "request_id": "cross-2",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hi",
        "endpoint": "kilo-auto-free",
        "model_id": "openrouter/free",
    })
    assert r2["run"]["outcome"] == "refused"
    assert r2["run"]["refusal_code"] == "model_gateway_mismatch"
    assert len(prov.posts) == 0


def test_ledger_records_gateway_id_and_absent_actual_model(tmp_path: Path) -> None:
    svc, _, _ = _make_svc(tmp_path, [
        {"choices": [{"message": {"content": "hello"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}},
    ])
    res = svc.send({
        "request_id": "kilo-gw-1",
        "task_class": "execute",
        "data_class": "general",
        "prompt": "hello",
        "endpoint": "kilo-auto-free",
    })
    run = res["run"]
    assert run["outcome"] == "completed"
    assert run["gateway_id"] == "kilo"
    assert run["actual_model"] is None
    assert run["actual_model_source"] == "absent"

    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    led.record(run)
    row = led.read_all()["rows"][0]
    assert row["gateway_id"] == "kilo"
    assert row["model"] == ""
    assert row["actual_model_source"] == "absent"
    exp = led.export_checker_bundle()
    assert exp["records"][0]["gateway_id"] == "kilo"


# ---------------------------------------------------------------- Tool guards: shell, traversal, symlink, replace


@pytest.mark.parametrize("bad_suite", [
    "compose; rm -rf /",
    "compose && echo hi",
    "FOO=bar compose",
    "cd /tmp && compose",
    "compose | cat",
    "compose > out.txt",
    "$(whoami)",
    "`whoami`",
    "'compose'",
    "\"compose\"",
    "unknown_suite",
])
def test_named_suite_blocks_shell_bypasses(tmp_path: Path, bad_suite: str) -> None:
    out = el.execute_declared_tool(tmp_path, "run_named_test_suite", {"suite": bad_suite})
    assert out["ok"] is False
    assert out["outcome"] == "blocked"
    assert out["refusal_code"] in ("shell_spelling_blocked", "unknown_test_suite")


@pytest.mark.parametrize("bad_path", [
    "../outside.py",
    "/etc/passwd",
    "dir/../../outside.py",
    "-C /tmp",
    "--git-dir=/tmp",
    "a.py; ls",
])
def test_path_and_git_diff_block_traversal_and_shell_flags(tmp_path: Path, bad_path: str) -> None:
    out1 = el.execute_declared_tool(tmp_path, "read_file_excerpt", {"path": bad_path})
    assert out1["outcome"] == "blocked"
    out2 = el.execute_declared_tool(tmp_path, "git_diff_readonly", {"path": bad_path})
    assert out2["outcome"] == "blocked"


def test_replace_exact_unique_and_python_validation(tmp_path: Path) -> None:
    f = tmp_path / "sample.py"
    f.write_text("def greet():\n    return 'hi'\n\ndef again():\n    return 'hi'\n", encoding="utf-8", newline="\n")

    # 0 occurrences -> refused, tree untouched
    r0 = el.execute_declared_tool(tmp_path, "replace_exact_unique", {
        "path": "sample.py", "old_string": "MISSING_SPAN", "new_string": "x",
    })
    assert r0["refusal_code"] == "anchor_not_found"

    # 2 occurrences -> refused, tree untouched
    r2 = el.execute_declared_tool(tmp_path, "replace_exact_unique", {
        "path": "sample.py", "old_string": "return 'hi'", "new_string": "return 'yo'",
    })
    assert r2["refusal_code"] == "anchor_ambiguous"

    # Syntax error -> refused, tree untouched
    rs = el.execute_declared_tool(tmp_path, "replace_exact_unique", {
        "path": "sample.py", "old_string": "def greet():\n    return 'hi'", "new_string": "def greet(:\n    return 'hi'",
    })
    assert rs["refusal_code"] is not None and rs["refusal_code"].startswith("ast_syntax_error")

    # Forbidden new import -> refused, tree untouched
    ri = el.execute_declared_tool(tmp_path, "replace_exact_unique", {
        "path": "sample.py", "old_string": "def greet():\n    return 'hi'", "new_string": "import os\ndef greet():\n    return 'hi2'",
        "forbid_new_imports": True,
    })
    assert ri["refusal_code"] is not None and ri["refusal_code"].startswith("new_imports_forbidden")

    # Missing required name -> refused, tree untouched
    rn = el.execute_declared_tool(tmp_path, "replace_exact_unique", {
        "path": "sample.py", "old_string": "def greet():\n    return 'hi'", "new_string": "def hello():\n    return 'hi'",
        "required_names": ["greet"],
    })
    assert rn["refusal_code"] == "missing_required_names:greet"
    assert "def greet():" in f.read_text(encoding="utf-8")

    # Valid exact-unique replace succeeds
    ok = el.execute_declared_tool(tmp_path, "replace_exact_unique", {
        "path": "sample.py", "old_string": "def greet():\n    return 'hi'", "new_string": "def greet():\n    return 'hello'",
        "required_names": ["greet"], "forbid_new_imports": True,
    })
    assert ok["ok"] is True and ok["mutated"] is True
    assert "return 'hello'" in f.read_text(encoding="utf-8")


# ---------------------------------------------------------------- Loop bounds, approval, doom-loop, privacy, polarity


def test_step_limit_and_token_bound_never_overrun(tmp_path: Path) -> None:
    svc, prov, _ = _make_svc(tmp_path, [
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"git_status_readonly","args":{}}'}}], "usage": {"prompt_tokens": 100, "completion_tokens": 50}},
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"git_status_readonly","args":{}}'}}], "usage": {"prompt_tokens": 100, "completion_tokens": 50}},
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"git_status_readonly","args":{}}'}}], "usage": {"prompt_tokens": 100, "completion_tokens": 50}},
    ])
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW)
    run = mgr.start_run({
        "task": "check status", "data_class": "general", "endpoint": "kilo-auto-free", "max_steps": 2,
        "pre_approved_scope": {"tools": ["model_send", "git_status_readonly"], "paths": []},
    })
    assert run["steps_completed"] == 2
    assert run["stop_reason"] == "step_limit"
    assert run["verdict"] == "partial"
    assert len(prov.posts) == 2

    svc2, prov2, _ = _make_svc(tmp_path, [
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"git_status_readonly","args":{}}'}}], "usage": {"prompt_tokens": 80, "completion_tokens": 30}},
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"git_status_readonly","args":{}}'}}], "usage": {"prompt_tokens": 80, "completion_tokens": 30}},
    ])
    mgr2 = el.ExecutorManager(tmp_path, svc2, clock=lambda: NOW)
    run2 = mgr2.start_run({
        "task": "token cap", "data_class": "general", "endpoint": "kilo-auto-free", "max_steps": 5, "max_total_tokens": 100,
        "pre_approved_scope": {"tools": ["model_send", "git_status_readonly"], "paths": []},
    })
    assert run2["stop_reason"] == "token_bound"
    assert run2["steps_completed"] == 1
    assert len(prov2.posts) == 1


def test_doom_loop_catches_relabelled_repetition_and_pauses(tmp_path: Path) -> None:
    svc, _, _ = _make_svc(tmp_path, [
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"read_file_excerpt","args":{"path":"missing.py","note":"try 1","step_id":"a"}}'}}]},
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"read_file_excerpt","args":{"path":"missing.py","note":"different label","step_id":"b"}}'}}]},
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"read_file_excerpt","args":{"path":"missing.py","note":"third try","step_id":"c"}}'}}]},
    ])
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW)
    run = mgr.start_run({
        "task": "read missing", "data_class": "general", "endpoint": "kilo-auto-free", "doom_loop_threshold": 3,
        "pre_approved_scope": {"tools": ["model_send", "read_file_excerpt"], "paths": []},
    })
    assert run["status"] == "paused_doom_loop"
    assert run["doom_loop_triggered"] is True
    assert run["verdict"] == "unknown"


def test_approval_gate_and_frozen_scope_cannot_widen(tmp_path: Path) -> None:
    target = tmp_path / "t.py"
    target.write_text("X = 1\n", encoding="utf-8")
    svc, _, _ = _make_svc(tmp_path, [
        {"model": "pool-a", "choices": [{"message": {"content": '{"tool":"replace_exact_unique","args":{"path":"t.py","old_string":"X = 1","new_string":"X = 2"}}'}}]},
        {"model": "pool-a", "choices": [{"message": {"content": '{"done":true,"status":"complete","summary":"updated"}'}}]},
    ])
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW)
    run = mgr.start_run({
        "task": "update X", "data_class": "general", "endpoint": "kilo-auto-free",
        "pre_approved_scope": {"tools": ["model_send"], "paths": []},
    })
    assert run["status"] == "paused_approval"
    assert target.read_text(encoding="utf-8") == "X = 1\n"

    # Attempt to widen approve-always scope mid-run -> refused
    widened = mgr.attempt_widen_scope(run["run_id"], {"tools": ["replace_exact_unique"], "paths": ["t.py"]})
    assert widened["status"] == "refused"
    assert widened["refusal_code"] == "approve_scope_widening_refused"

    # Bad string-bool approve rejected
    step_id = run["pending_approval"]["step_id"]
    with pytest.raises(ComposeFailure):
        mgr.approve_step(run["run_id"], step_id, approve="true")

    # Human approves -> edit applied
    resumed = mgr.approve_step(run["run_id"], step_id, approve=True, reviewer="alice")
    assert resumed["status"] == "running"
    assert resumed["mutations_applied"] == 1
    assert target.read_text(encoding="utf-8") == "X = 2\n"


def test_investigation_history_excluded_from_kilo_loop_context(tmp_path: Path) -> None:
    svc, prov, _ = _make_svc(tmp_path, [
        {"model": "local-q", "choices": [{"message": {"content": "private answer"}}]},
        {"model": "pool-a", "choices": [{"message": {"content": '{"done":true,"status":"complete","summary":"safe"}'}}]},
    ])
    svc.send({"request_id": "inv-1", "task_class": "execute", "data_class": "investigation", "prompt": "SECRET_INVESTIGATION_TOKEN", "endpoint": "local-qwen-coder"})
    mgr = el.ExecutorManager(tmp_path, svc, clock=lambda: NOW)
    run = mgr.start_run({
        "task": "public task", "data_class": "general", "endpoint": "kilo-auto-free",
        "pre_approved_scope": {"tools": ["model_send"], "paths": []},
    })
    assert run["verdict"] == "complete"
    sent_blob = prov.posts[-1].body.decode("utf-8")
    assert "SECRET_INVESTIGATION_TOKEN" not in sent_blob
    hp = run["history_privacy"]
    assert hp["excluded_privacy"] == 2
    assert hp["included_turns"] + hp["excluded_privacy"] + hp["truncated"] == hp["total_turns"]


@pytest.mark.parametrize("hedged", [
    "appears complete",
    "seems fixed",
    "likely passed",
    "probably clean",
    "mostly done",
    "should be fine",
    "",
])
def test_closed_set_polarity_demotes_hedged_to_unknown(hedged: str) -> None:
    assert el.check_verdict_polarity(hedged) == "unknown"


def test_secret_redaction_and_verdict_fixture() -> None:
    raw = "Authorization: Bearer sk-abcdefghijklmnop123456 and key=AIzaSyD-1234567890abcdef"
    red = el.redact_secrets(raw)
    assert "sk-abcdefghijklmnop123456" not in red
    assert "AIzaSyD-1234567890abcdef" not in red
    assert "[REDACTED]" in red

    fx = el.verdict_fixture()
    assert set(fx["cases"].keys()) == {"complete", "partial", "unknown", "blocked"}
    for name, case in fx["cases"].items():
        assert case["verdict"] == name
        assert case["absence_claimable"] is False


# ---------------------------------------------------------------- Kilo #2 Item 0.1: secret-file read by name


@pytest.mark.parametrize("bad_file", [
    "credentials.txt",
    "Credentials.TXT",
    "my-credentials.json",
    "config/secret.yaml",
    "server.pem",
    "private.key",
    "id_rsa",
    "id_rsa.pub",
    ".env",
    ".env.local",
    "app.env.production",
    ".netrc",
    ".ssh/config",
    ".aws/credentials",
    ".gnupg/pubring.kbx",
    "credentials.txt ",
    "credentials.txt...",
    "credentials.md",
])
def test_secret_file_read_blocked_by_name(tmp_path: Path, bad_file: str) -> None:
    target = tmp_path / bad_file.strip(" .")
    if "/" in bad_file:
        target.parent.mkdir(parents=True, exist_ok=True)
    # Create only if Windows accepts the filename
    try:
        target.write_text("NON_SHAPED_TOKEN_VALUE_12345", encoding="utf-8")
    except OSError:
        pass
    out = el.execute_declared_tool(tmp_path, "read_file_excerpt", {"path": bad_file})
    assert out["ok"] is False
    assert out["outcome"] == "blocked"
    assert out["refusal_code"] == "secret_file_blocked"
    assert "NON_SHAPED_TOKEN_VALUE_12345" not in json.dumps(out)


def test_secret_file_benign_doc_guide_allowed(tmp_path: Path) -> None:
    # Kilo #3 Item 0.5: secret-bearing stems NEVER exempt by -guide.md / -docs.md suffix
    for bad_guide in ("credentials-guide.md", "id_rsa-guide.md", "my-secret-guide.md", "credentials.docs.md"):
        p = tmp_path / bad_guide
        p.write_text("# secret guide\n", encoding="utf-8")
        out_bad = el.execute_declared_tool(tmp_path, "read_file_excerpt", {"path": bad_guide})
        assert out_bad["ok"] is False and out_bad["refusal_code"] == "secret_file_blocked", bad_guide

    # Clean doc names remain readable
    for good_doc in ("setup-guide.md", "api-reference.md"):
        g = tmp_path / good_doc
        g.write_text("# Safe Guide\nUse env vars.\n", encoding="utf-8")
        out = el.execute_declared_tool(tmp_path, "read_file_excerpt", {"path": good_doc})
        assert out["ok"] is True and "Safe Guide" in out["output"]
