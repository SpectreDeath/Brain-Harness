"""Tests for Item 1 (kilo #8): _compose/session_protocol.py negative-test matrix."""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import agents_registry as ar  # noqa: E402
from _compose import edit_protocol as ep  # noqa: E402
from _compose import permission_evaluator as pe  # noqa: E402
from _compose import session_protocol as sp  # noqa: E402

_LOCAL_EP = {"kind": "local", "transport": "loopback_http", "may_train": False}
_EXT_EP = {"kind": "external_free", "transport": "openai_compatible_http", "may_train": True, "host": "api.kilo.ai", "endpoint_url": "https://api.kilo.ai/api/gateway", "label": "kilo-auto-free"}


def test_envelope_version_unknown_and_policy_flip_fail_closed() -> None:
    assert sp.validate_envelope({"version": "1.0", "op": "create", "session_id": "s1", "payload": {}}) == (True, None)
    assert sp.validate_envelope({"version": "0.9", "op": "create", "session_id": "s1"})[1] == "protocol_version_mismatch"
    assert sp.validate_envelope({"version": "1.0", "op": "create", "session_id": "../bad"})[1] == "invalid_session_id"
    assert sp.validate_envelope({"version": "1.0", "op": "create", "session_id": "s1", "extra": 1})[1] == "unknown_envelope_key:extra"
    assert sp.validate_envelope({"version": "1.0", "op": "create", "session_id": "s1", "bypass_engine": True})[1] == "policy_flip_key:bypass_engine"


def test_session_create_resume_drift_fork_and_investigation_guards() -> None:
    agents = {"code": {"definition_digest": "a" * 64}}
    endpoints = {"local-qwen-coder": _LOCAL_EP, "local-evil-external": _EXT_EP}
    # Investigation cannot start on external or undeclared ("local-evil-external") endpoint
    blk = sp.create_session(
        session_id="s-inv", name="inv", data_class="investigation", agent="code",
        agent_definition_digest="a" * 64, endpoint="local-evil-external", endpoint_record=None,
        config_sha256="c" * 64, history_digest="b" * 64,
        available_agents=agents, available_endpoints=endpoints,
    )
    assert blk["ok"] is False and blk["reason"] in ("investigation_external_absolute_deny", "endpoint_label_contradicts_locality", "endpoint_record_label_mismatch")

    # Create valid local session
    sess = sp.create_session(
        session_id="s-1", name="Main", data_class="investigation", agent="code",
        agent_definition_digest="a" * 64, endpoint="local-qwen-coder", endpoint_record=_LOCAL_EP,
        config_sha256="c" * 64, history_digest="b" * 64,
        available_agents=agents, available_endpoints=endpoints,
    )
    assert sess["ok"] is True and sess["verdict"] == "complete"
    assert sess["seal_kind"] == "unkeyed_sha256_tamper_evident"

    # Resume unchanged local with matching ledger_store succeeds
    store = {"s-1": {"data_class": "investigation", "session_seal": sess["session_seal"]}}
    assert sp.resume_session(
        sess, current_config_sha256="c" * 64, current_agent_definition_digest="a" * 64,
        current_history_digest="b" * 64, target_endpoint_record=_LOCAL_EP,
        target_endpoint="local-qwen-coder", ledger_store=store,
    )["verdict"] == "complete"

    # Resume investigation session onto external endpoint refused (record label/locality mismatch caught first)
    assert sp.resume_session(
        sess, current_config_sha256="c" * 64, current_agent_definition_digest="a" * 64,
        current_history_digest="b" * 64, target_endpoint_record=_EXT_EP,
        target_endpoint="local-qwen-coder",
    )["reason"] == "endpoint_record_label_mismatch"

    # Config / agent / history drift re-asks
    assert sp.resume_session(
        sess, current_config_sha256="d" * 64, current_agent_definition_digest="a" * 64,
        current_history_digest="b" * 64, target_endpoint_record=_LOCAL_EP,
        target_endpoint="local-qwen-coder",
    )["reason"] == "session_config_drift_reask"
    assert sp.resume_session(
        sess, current_config_sha256="c" * 64, current_agent_definition_digest="d" * 64,
        current_history_digest="b" * 64, target_endpoint_record=_LOCAL_EP,
        target_endpoint="local-qwen-coder",
    )["reason"] == "session_agent_drift_reask"
    assert sp.resume_session(
        sess, current_config_sha256="c" * 64, current_agent_definition_digest="a" * 64,
        current_history_digest="d" * 64, target_endpoint_record=_LOCAL_EP,
        target_endpoint="local-qwen-coder",
    )["reason"] == "session_history_drift_reask"

    # Fork marks diverged and clears parent receipts
    with_rec = {**sess, "receipts": ["subr:abc"]}
    with_rec["session_seal"] = sp.compute_session_seal(with_rec)
    forked = sp.fork_session(with_rec, new_session_id="s-2")
    assert forked["ok"] is True
    assert forked["session"]["fork_diverged"] is True
    assert forked["session"]["parent_session_id"] == "s-1"
    assert forked["session"]["receipts"] == []


def test_slash_commands_declared_data_and_protected() -> None:
    agents = ar.load_agents()["agents"]
    ok_md = "---\nname: review\ndescription: review diff\nagent: plan\nsubtask: true\n---\nCheck diff."
    cmd, err = sp.parse_command_markdown(ok_md, available_agents=agents)
    assert err is None and cmd is not None and cmd["agent"] == "plan" and cmd["subtask"] is True

    # Unknown agent, policy-flip, non-bool subtask, paid model on Kilo all fail closed
    assert sp.parse_command_markdown("---\nname: x\ndescription: d\nagent: ghost\n---\np", available_agents=agents)[0] is None
    assert sp.parse_command_markdown("---\nname: x\ndescription: d\nagent: plan\nbypass_engine: true\n---\np", available_agents=agents)[0] is None
    assert sp.parse_command_markdown("---\nname: x\ndescription: d\nagent: plan\nsubtask: \"true\"\n---\np", available_agents=agents)[0] is None
    paid_md = "---\nname: x\ndescription: d\nagent: code\nmodel: openai/gpt-4o\n---\np"
    assert sp.parse_command_markdown(paid_md, available_agents=agents, endpoint_record=_EXT_EP, discovered_ids=set())[0] is None

    # Command definition files are human-writable only
    assert ep.confine_edit_path(Path("."), "commands/review.md")[1] == "command_definition_write_blocked"
    assert pe.evaluate_permission(tool="replace_exact_unique", path=".commands/review.md")["decision"] == "deny"


def test_session_protocol_fixture_honest() -> None:
    fx = sp.session_protocol_fixture()
    assert set(fx["cases"].keys()) == {"complete", "partial", "unknown", "blocked"}
    for name, case in fx["cases"].items():
        assert case["verdict"] == name and case["absence_claimable"] is False
