"""Tests for Kilo #3: Item 0 five residuals + Item 1 single-source permission_evaluator."""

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

from _compose import edit_protocol as ep  # noqa: E402
from _compose import executor_loop as el  # noqa: E402
from _compose import model_chat as mc  # noqa: E402
from _compose import model_http as mh  # noqa: E402
from _compose import model_ledger as ml  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import permission_evaluator as pe  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- Item 0.1: declared paid model on Kilo


def test_kilo_declared_paid_model_refused_and_empty_roster_denies() -> None:
    kilo_ep = {"kind": "external_free", "host": "api.kilo.ai", "endpoint_url": "https://api.kilo.ai/api/gateway", "label": "kilo-auto-free"}
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "kilo-auto/free") == (True, "ok")
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "openai/gpt-4o")[0] is False
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "anthropic/claude-opus-4", discovered_ids=set())[0] is False
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "reflection/beam-contributor", discovered_ids=set())[0] is False
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "reflection/beam-contributor", discovered_ids={"reflection/beam-contributor"}) == (True, "ok")
    # Case/whitespace variants denied
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "Reflection/beam-contributor", discovered_ids={"reflection/beam-contributor"})[0] is False
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "reflection/beam-contributor ", discovered_ids={"reflection/beam-contributor"})[0] is False
    # Cross-gateway denied
    assert mr.is_model_allowed_on_endpoint(kilo_ep, "openrouter/free", discovered_ids={"openrouter/free"}) == (False, "model_gateway_mismatch")


# ---------------------------------------------------------------- Item 0.2: named test suite approval


def test_named_test_suite_requires_approval_and_binds_suite_name(tmp_path: Path) -> None:
    assert "run_named_test_suite" in el.APPROVAL_REQUIRED_TOOLS

    def _gw(manifest: dict[str, Any]) -> dict[str, Any]:
        req = manifest["requests"][0]
        dec = {
            "decision_id": req["decision_id"],
            "decision": "routed",
            "task_class": req["task_class"],
            "target": req["target"],
            "chosen_endpoint": "local-qwen-coder",
            "cost_class": "local_free",
            "expires_at_utc": (NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "absence_claimable": False,
            "ledger_debit": {"cap_pct_debit": 0},
            "applied_bounds": {"max_tokens": 4096},
            "reason_codes": [],
            "fallback_chain_trace": [],
        }
        dec["decision_seal"] = mc.compute_seal(dec)
        return {"decisions": [dec]}

    def _transport(req: mh.HttpRequest) -> mh.HttpResult:
        if req.method == "GET":
            return mh.HttpResult(status=200, body=json.dumps({"data": [{"id": "qwen3-coder-30b-a3b"}]}).encode("utf-8"))
        return mh.HttpResult(
            status=200,
            body=json.dumps({"model": "qwen3-coder-30b-a3b", "choices": [{"message": {"content": '{"tool":"run_named_test_suite","args":{"suite":"model_chat"}}'}}]}).encode("utf-8"),
        )

    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    reg["source"] = "seed"
    svc = mc.ModelChatService(tmp_path, registry=reg, transport=_transport, gateway_runner=_gw, clock=lambda: NOW)
    called: list[tuple[str, ...]] = []
    mgr = el.ExecutorManager(tmp_path, svc, pytest_runner=lambda _r, t: (called.append(t), {"ok": True, "output": "passed"})[1], clock=lambda: NOW)
    run = mgr.start_run({
        "task": "run suite", "data_class": "general", "endpoint": "local-qwen-coder",
        "pre_approved_scope": {"tools": ["model_send"], "paths": []},
    })
    assert run["status"] == "paused_approval"
    assert called == []  # did NOT execute ungated

    step_id = run["pending_approval"]["step_id"]
    resumed = mgr.approve_step(run["run_id"], step_id, approve=True, reviewer="alice")
    assert resumed["status"] == "running"
    assert len(called) == 1


# ---------------------------------------------------------------- Item 0.3: CGNAT 100.64.0.0/10


@pytest.mark.parametrize("ip_str", ["100.64.0.0", "100.64.0.1", "100.127.255.255", "::ffff:100.64.0.1"])
def test_cgnat_blocked_as_external(ip_str: str) -> None:
    assert mh._ip_ok(ip_str, "external") is False
    url_host = f"[{ip_str}]" if ":" in ip_str else ip_str
    host, err = mh.check_url_policy(f"https://{url_host}/v1/models", mh.HostPolicy("external", frozenset({ip_str})))
    assert err == "resolved_address_not_permitted" and host is None


@pytest.mark.parametrize("ip_str", ["100.63.255.255", "100.128.0.0", "8.8.8.8"])
def test_non_cgnat_public_ips_allowed(ip_str: str) -> None:
    assert mh._ip_ok(ip_str, "external") is True


# ---------------------------------------------------------------- Item 0.4: CSV prefixes VT/FF/NBSP/ZWSP/BOM


@pytest.mark.parametrize("payload", [
    "\x0b=1+1",
    "\x0c=1+1",
    "\u00a0=1+1",
    "\u200b=1+1",
    "\ufeff=1+1",
    "\u200c+1+1",
    "\u00ad@cmd",
    " \x0b\u00a0\u200b=CMD|calc",
    "\x0bplain",
    "\x0cplain",
])
def test_csv_sanitizer_blocks_vt_ff_nbsp_zwsp_bom_prefixes(payload: str) -> None:
    assert ml.sanitize_csv_cell(payload) == "'" + payload


# ---------------------------------------------------------------- Item 0.5: shared secret guard & narrowed guide rule


def test_shared_path_guard_single_source() -> None:
    for bad in (
        Path("credentials-guide.md"),
        Path("id_rsa-guide.md"),
        Path("my-secret-guide.md"),
        Path("credentials.docs.md"),
        Path(".ssh/setup-guide.md"),
        Path(".git/config"),
        Path("credentials.txt "),
    ):
        assert pg.is_secret_file_path(bad) is True, bad
        assert el.is_secret_file_path(bad) is True, bad
        assert ep.is_secret_or_git_write_path(bad) is True, bad

    for good in (Path("setup-guide.md"), Path("api-reference.md"), Path("docs/install-guide.md")):
        assert pg.is_secret_file_path(good) is False, good
        assert el.is_secret_file_path(good) is False, good
        assert ep.is_secret_or_git_write_path(good) is False, good

    # Permission config files cannot be edited by agent
    assert ep.confine_edit_path(Path("."), "executor_permissions.json")[1] == "permission_config_write_blocked"


# ---------------------------------------------------------------- Item 1: Permission evaluator negative matrix


def test_permission_evaluator_precedence_special_cases_and_headless() -> None:
    # Empty rules = ask (deny in headless for mutating/external)
    assert pe.evaluate_permission(tool="replace_exact_unique", path="src/a.py", rules=[])["decision"] == "ask"
    assert pe.evaluate_permission(tool="replace_exact_unique", path="src/a.py", rules=[], headless=True)["decision"] == "deny"

    # Deny beats earlier allow!
    rules = [
        {"decision": "allow", "tool": "replace_exact_unique", "path_glob": "**"},
        {"decision": "deny", "tool": "replace_exact_unique", "path_glob": "src/locked.py"},
    ]
    assert pe.evaluate_permission(tool="replace_exact_unique", path="src/ok.py", rules=rules)["decision"] == "allow"
    assert pe.evaluate_permission(tool="replace_exact_unique", path="src/locked.py", rules=rules)["decision"] == "deny"

    # Broad ** allow NEVER swallows secret files, .git/, permission config, or traversal
    broad = [{"decision": "allow", "tool": "read_file_excerpt", "path_glob": "**"}]
    for special in ("credentials.txt", ".env", ".git/config", "executor_permissions.json", "../outside.py", "/etc/passwd"):
        assert pe.evaluate_permission(tool="read_file_excerpt", path=special, rules=broad)["decision"] == "deny", special

    # Policy-flip / unknown keys refused
    bad_rules = [{"decision": "allow", "allow_all": True}]
    assert pe.evaluate_permission(tool="read_file_excerpt", path="a.py", rules=bad_rules)["decision"] == "deny"


def test_permission_auto_mode_and_investigation_absolute_deny() -> None:
    # Auto mode without explicit sandbox declaration -> ask (or deny headless)
    assert pe.evaluate_permission(tool="replace_exact_unique", path="a.py", auto_mode=True)["decision"] == "ask"
    assert pe.evaluate_permission(tool="replace_exact_unique", path="a.py", auto_mode=True, headless=True)["decision"] == "deny"
    # String-"true" coercion rejected
    assert pe.evaluate_permission(
        tool="replace_exact_unique", path="a.py", auto_mode=True,
        sandbox={"confined": "true", "bounds_declared": True, "ledger_enabled": True},
    )["decision"] == "ask"
    # Valid sandbox allows general edit
    ok = pe.evaluate_permission(
        tool="replace_exact_unique", path="a.py", auto_mode=True,
        sandbox={"confined": True, "bounds_declared": True, "ledger_enabled": True},
    )
    assert ok["decision"] == "allow" and ok["approver_surface"] == "auto_sandbox"
    # Investigation material to external may-train endpoint is ABSOLUTE DENY even with auto + broad allow
    inv = pe.evaluate_permission(
        tool="model_send",
        endpoint="kilo-auto-free",
        may_train=True,
        data_class="investigation",
        rules=[{"decision": "allow", "tool": "model_send"}],
        auto_mode=True,
        sandbox={"confined": True, "bounds_declared": True, "ledger_enabled": True},
    )
    assert inv["decision"] == "deny" and inv["reason_code"] == "investigation_external_absolute_deny"


def test_always_rule_widening_replay_config_drift_and_fixture() -> None:
    # Single schema: saved rule passes validate_rules (no repo_root unknown key inside rule dict).
    shown = {"tool": "replace_exact_unique", "path": "src/a.py", "command": None, "endpoint": "kilo-auto-free"}
    binding = {"repo_root": "/repo", "session_id": "s1", "endpoint": "kilo-auto-free"}
    valid_rule = {"decision": "allow", "tool": "replace_exact_unique", "path_glob": "src/a.py", "command_glob": None, "endpoint": "kilo-auto-free"}
    assert pe.validate_always_rule(shown, valid_rule, binding=binding, expected_repo_root="/repo", expected_session_id="s1", expected_endpoint="kilo-auto-free") == (True, "ok")
    # Single-level same-dir widening allowed when matching shown target
    widened_same_dir = {"decision": "allow", "tool": "replace_exact_unique", "path_glob": "src/*.py", "command_glob": None, "endpoint": "kilo-auto-free"}
    assert pe.validate_always_rule(shown, widened_same_dir, binding=binding, expected_repo_root="/repo") == (True, "ok")
    # ** widening refused
    assert pe.validate_always_rule(shown, {**valid_rule, "path_glob": "src/**"})[0] is False
    # Shown None refused
    assert pe.validate_always_rule({"tool": "replace_exact_unique", "path": None, "command": None}, {**valid_rule, "path_glob": "**"})[0] is False
    # Unknown key (repo_root) inside rule dict refused
    assert pe.validate_always_rule(shown, {**valid_rule, "repo_root": "/repo"})[0] is False
    # Cross-repo / cross-session / cross-endpoint binding replay refused
    assert pe.validate_always_rule(shown, valid_rule, binding=binding, expected_repo_root="/other")[0] is False
    assert pe.validate_always_rule(shown, valid_rule, binding=binding, expected_session_id="s2")[0] is False
    assert pe.validate_always_rule(shown, valid_rule, binding=binding, expected_endpoint="openrouter-free")[0] is False

    # Item 0.4: segment-aware glob * MUST NOT cross /
    assert pe._glob_match("src/*.py", "src/a.py") is True
    assert pe._glob_match("src/*.py", "src/sub/a.py") is False
    assert pe._glob_match("src/**/*.py", "src/sub/a.py") is True
    assert pe._glob_match("src/a**b.py", "src/axb.py") is False
    assert pe._glob_match("src/*.py", "src//a.py") is False
    assert pe._glob_match("src/*.py", "SRC/a.py") is False

    # Item 0.6: expanded secret stems blocked even with -guide.md
    for bad in ("token.txt", "password.txt", "api_key.txt", "private_key.txt", "id_ed25519", "token-guide.md", "password-guide.md", "api-key-guide.md", "my-token.txt", "tokens.json", "passwd", ".envrc", "key.pem.txt", "API_KEY.txt"):
        assert pg.is_secret_file_path(Path(bad)) is True, bad
    for good in ("setup-guide.md", "api-reference.md", "auth-overview.md"):
        assert pg.is_secret_file_path(Path(good)) is False, good

    # Config drift mid-session voids prior approval
    r_drift = pe.evaluate_permission(
        tool="read_file_excerpt", path="src/a.py",
        rules=[{"decision": "allow", "tool": "read_file_excerpt"}],
        expected_config_sha256="0" * 64,
    )
    assert r_drift["decision"] == "ask" and r_drift["reason_code"] == "config_changed_reask"

    # Cross-repo / cross-endpoint replay refused
    assert pe.evaluate_permission(tool="read_file_excerpt", path="a.py", approval_repo_root="/r1", current_repo_root="/r2")["decision"] == "deny"
    assert pe.evaluate_permission(tool="model_send", endpoint="kilo-auto-free", approval_endpoint="openrouter-free")["decision"] == "deny"

    # Tampered seal rejected; fixture honest
    fx = pe.permission_evaluator_fixture()
    assert set(fx["cases"].keys()) == {"complete", "partial", "unknown", "blocked"}
    for name, case in fx["cases"].items():
        assert case["verdict"] == name
        assert case["absence_claimable"] is False
    good_dec = pe.evaluate_permission(tool="read_file_excerpt", path="a.py", rules=[{"decision": "allow", "tool": "read_file_excerpt"}])
    assert pe.verify_permission_decision(good_dec) == (True, None)
    tampered = dict(good_dec)
    tampered["reason_code"] = "forged"
    assert pe.verify_permission_decision(tampered) == (False, "decision_seal_mismatch")
