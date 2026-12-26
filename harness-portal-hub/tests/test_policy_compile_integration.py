"""Integration and regression tests for compiled-policy wiring on kuku-remote and model-gateway."""

from __future__ import annotations

import copy
from pathlib import Path
import sys
from typing import Any

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = HARNESS_ROOT.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
for p in (TOOLS_DIR, REPO_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _compose import policy_compile as pc  # noqa: E402
from _compose.io_guard import sha256_hex  # noqa: E402
from portal_core import (  # noqa: E402
    TargetFailure,
    bind_external_mcp,
    canonical_json,
    check_mcp_gateway_policy_status,
    check_mcp_gateway_tool_allowed,
    evaluate_model_gateway,
    export_kg_triples,
    resolve_connection_ref,
    verify_bundle,
    verify_routing_decision,
)

AS_OF = "2026-12-26T12:00:00Z"
VALID_RECEIPT = "compb:" + "a" * 64


def _policy_source(**overrides: Any) -> dict[str, Any]:
    src: dict[str, Any] = {
        "schema": pc.POLICY_SOURCE_SCHEMA,
        "policy_id": "Policy-Portal-A",
        "policy_version": "1.0.0",
        "label": "Subject-1-portal",
        "issued_at_utc": "2026-12-26T11:00:00Z",
        "surfaces": ["kuku_mcp_gateway", "model_gateway"],
        "bounds": {
            "read_only": True,
            "allowed_tools": ["kuku_screen_view", "getScreenInfo", "listDevices"],
            "denied_tool_verbs": ["delete", "exec", "write"],
            "allowed_endpoints": ["executor-a", "local-loop-a"],
            "step_limits": {"max_steps": 10, "soft_warn_fraction": 0.8},
            "budget_caps": {"max_tokens": 50000, "max_cap_pct": 50.0, "max_loops": 2},
            "network_bounds": {
                "loopback_only": False,
                "allow_remote_tls": True,
                "allowed_hosts": ["127.0.0.1", "api.executor.example"],
                "timeout_s": 5.0,
                "max_bytes": 1048576,
            },
        },
    }
    src.update(overrides)
    return src


def _model_manifest(**overrides: Any) -> dict[str, Any]:
    m: dict[str, Any] = {
        "gateway_id": "gw-policy-test",
        "as_of_utc": AS_OF,
        "probe_max_age_s": 300,
        "decision_ttl_s": 600,
        "endpoints": [
            {
                "label": "executor-a",
                "kind": "executor",
                "transport": "openai_compatible_http",
                "endpoint_url": "https://api.executor.example/v1",
                "in_place": True,
                "vendored": False,
                "cost_class": "cap_metered",
                "bounds": {"max_tokens": 4096, "max_loops": 1, "context_limit": 64000, "max_cost_pct": 10.0},
                "fallbacks": ["local-loop-a"],
            },
            {
                "label": "local-loop-a",
                "kind": "local",
                "transport": "loopback_http",
                "endpoint_url": "http://127.0.0.1:11434/v1",
                "in_place": True,
                "vendored": False,
                "runtime": "llama.cpp",
                "loop_control": "startup_bound",
                "cost_class": "local_free",
                "bounds": {"max_tokens": 4096, "loop_count": 2, "max_loops": 4, "context_limit": 32768},
                "fallbacks": [],
            },
        ],
        "health_probes": {
            "executor-a": {"status": "healthy", "probed_at_utc": "2026-12-26T11:59:00Z"},
            "local-loop-a": {"status": "healthy", "probed_at_utc": "2026-12-26T11:59:00Z"},
        },
        "budget_state": {
            "scope_type": "run",
            "scope_id": "run-a",
            "spend_coverage": "complete",
            "cap_pct_limit": 40.0,
            "cap_pct_spent": 5.0,
            "max_tokens": 40000,
            "tokens_spent": 1000,
            "max_loops": 2,
            "loops_spent": 0,
        },
        "requests": [
            {
                "decision_id": "dec-1",
                "task_class": "execute",
                "target": "Case-A",
                "requested_tokens": 1024,
                "estimated_cap_pct": 2.0,
                "receipt_digest": VALID_RECEIPT,
            }
        ],
    }
    m.update(overrides)
    return m


def _reseal_artifact(artifact: dict[str, Any]) -> dict[str, Any]:
    art = copy.deepcopy(artifact)
    c_hash = sha256_hex(pc.canonical_policy_json(art["canonical_payload"]))
    art["canonical_hash"] = c_hash
    art["policy_seal"] = pc.POLICY_SEAL_PREFIX + c_hash
    body = {k: v for k, v in art.items() if k != "record_seal"}
    art["record_seal"] = pc.POLICY_RECORD_SEAL_PREFIX + sha256_hex(pc.canonical_policy_json(body))
    return art


def test_kuku_remote_compiled_policy_match_unknown_drift_and_widening(tmp_path: Path) -> None:
    ws = tmp_path / "ws_kuku_pol"
    ws.mkdir()
    bind_external_mcp(
        ws,
        name="kuku-pol",
        endpoint="http://127.0.0.1:17581",
        bounds={
            "allowed_modes": ["view"],
            "allowed_tools": ["kuku_screen_view", "getScreenInfo", "listDevices"],
            "blocked_tools": ["kuku_secret_dump"],
        },
    )
    entry = resolve_connection_ref(ws, "conn:kuku-pol")

    # Unbound => policy_status="unknown", absence_claimable=False (never "no restrictions").
    unbound_status = check_mcp_gateway_policy_status(entry)
    assert unbound_status["policy_status"] == "unknown"
    assert unbound_status["absence_claimable"] is False
    res_unbound = check_mcp_gateway_tool_allowed(entry, "getScreenInfo", mode="view")
    assert res_unbound["allowed"] is True
    assert res_unbound["policy_status"] == "unknown"
    assert res_unbound["absence_claimable"] is False

    # Required compiled policy without artifact => fail closed.
    with pytest.raises(TargetFailure) as exc_req:
        check_mcp_gateway_tool_allowed(entry, "getScreenInfo", mode="view", require_compiled_policy=True)
    assert exc_req.value.failure_kind == "integrity"

    # Valid compiled policy verifies match and enforces canonicalized names.
    src = _policy_source()
    bundle = pc.compile_policy_bundle(src, compiled_at_utc="2026-12-26T11:05:00Z")
    art_k = bundle["kuku_mcp_gateway"]
    art_m = bundle["model_gateway"]
    st = check_mcp_gateway_policy_status(entry, compiled_policy=art_k, policy_source=src, as_of_utc=AS_OF)
    assert st["policy_status"] == "match" and st["verified"] is True and st["absence_claimable"] is False
    res_ok = check_mcp_gateway_tool_allowed(
        entry,
        "getScreenInfo",
        mode="view",
        compiled_policy=art_k,
        policy_source=src,
        as_of_utc=AS_OF,
    )
    assert res_ok["allowed"] is True and res_ok["policy_status"] == "match" and res_ok["policy_hash"] == art_k["canonical_hash"]

    # Wrong surface artifact (model_gateway presented to kuku_mcp_gateway) rejected.
    with pytest.raises(TargetFailure) as exc_xs:
        check_mcp_gateway_tool_allowed(entry, "getScreenInfo", mode="view", compiled_policy=art_m, policy_source=src)
    assert exc_xs.value.failure_kind == "integrity"
    assert check_mcp_gateway_policy_status(entry, compiled_policy=art_m, policy_source=src)["policy_status"] == "drift"

    # Source drift fails closed (never falls back to entry["bounds"]).
    src_drifted = copy.deepcopy(src)
    src_drifted["bounds"]["allowed_tools"] = ["kuku_screen_view"]
    with pytest.raises(TargetFailure) as exc_dr:
        check_mcp_gateway_tool_allowed(entry, "kuku_screen_view", mode="view", compiled_policy=art_k, policy_source=src_drifted)
    assert exc_dr.value.failure_kind == "integrity"

    # Re-sealed widened artifact rejected against unchanged source.
    forged = copy.deepcopy(art_k)
    forged["canonical_payload"]["surface_bounds"]["allowed_tools"].append("kuku_extra_read")
    forged["canonical_payload"]["effective_posture"]["effective_allowed_tools"].append("kuku_extra_read")
    forged = _reseal_artifact(forged)
    with pytest.raises(TargetFailure) as exc_fg:
        check_mcp_gateway_tool_allowed(entry, "kuku_extra_read", mode="view", compiled_policy=forged, policy_source=src)
    assert exc_fg.value.failure_kind == "integrity"

    # Empty compiled allowlist => deny-all even if read_only=False.
    src_empty = _policy_source()
    src_empty["bounds"]["read_only"] = False
    src_empty["bounds"]["allowed_tools"] = []
    art_empty = pc.compile_policy_for_surface(src_empty, "kuku_mcp_gateway")
    entry_rw = {**entry, "read_only": False, "bounds": {**entry["bounds"], "allowed_tools": [], "allowed_modes": ["view", "operate"]}}
    with pytest.raises(TargetFailure) as exc_em:
        check_mcp_gateway_tool_allowed(entry_rw, "kuku_screen_view", mode="operate", compiled_policy=art_empty, policy_source=src_empty)
    assert exc_em.value.failure_kind == "policy"

    # Mutating verbs (incl. camelCase & concatenated WRITEFILE) never bypassed by allowlist.
    src_mut = _policy_source()
    src_mut["bounds"]["allowed_tools"] = ["write_file", "kuku_screen_view"]
    src_mut["bounds"]["denied_tool_verbs"] = []
    art_mut = pc.compile_policy_for_surface(src_mut, "kuku_mcp_gateway")
    entry_mut = {**entry, "bounds": {**entry["bounds"], "allowed_tools": ["write_file", "kuku_screen_view"]}}
    for bad_tool in ("write_file", "Write_File", "writeFile", "WRITEFILE"):
        with pytest.raises(TargetFailure) as exc_mut:
            check_mcp_gateway_tool_allowed(entry_mut, bad_tool, mode="view", compiled_policy=art_mut, policy_source=src_mut)
        assert exc_mut.value.failure_kind == "policy"

    # Surface-local widening override in entry["bounds"] refused.
    entry_widen = {**entry, "bounds": {**entry["bounds"], "allowed_tools": ["kuku_screen_view", "extra_tool"]}}
    with pytest.raises(TargetFailure) as exc_w:
        check_mcp_gateway_tool_allowed(entry_widen, "kuku_screen_view", mode="view", compiled_policy=art_k, policy_source=src)
    assert exc_w.value.failure_kind == "policy"


def test_model_gateway_compiled_policy_match_unknown_drift_widening_and_kg() -> None:
    # Unbound => policy_status="unknown", absence_claimable=False, KG preserves verbatim.
    env_u = evaluate_model_gateway(_model_manifest())
    data_u = env_u["facets"]["model_gateway"]["data"]
    assert data_u["policy_status"] == "unknown"
    assert data_u["absence_claimable"] is False
    assert data_u["decisions"][0]["policy_status"] == "unknown"
    verify_routing_decision(data_u["decisions"][0])

    bundle_u = {
        "schema": "portal_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-portal-hub",
        "case_id": "gw-u",
        "envelope_count": 1,
        "envelopes": [env_u],
    }
    bundle_u["bundle_id"] = "portalb:" + sha256_hex(canonical_json(bundle_u))
    assert verify_bundle(bundle_u)["valid"] is True
    kg_u = export_kg_triples(bundle_u)
    assert any(t["predicate"] == "has_policy_status" and t["object"] == "unknown" for t in kg_u["triples"])

    # Required compiled policy without artifact => fail closed.
    with pytest.raises(TargetFailure) as exc_req:
        evaluate_model_gateway(_model_manifest(require_compiled_policy=True))
    assert exc_req.value.failure_kind == "integrity"

    # Valid compiled policy matches and sets governed_run=True (compiled step_limits applied).
    src = _policy_source()
    bundle = pc.compile_policy_bundle(src, compiled_at_utc="2026-12-26T11:05:00Z")
    art_m = bundle["model_gateway"]
    art_k = bundle["kuku_mcp_gateway"]
    env_ok = evaluate_model_gateway(_model_manifest(compiled_policy=art_m, policy_source=src))
    data_ok = env_ok["facets"]["model_gateway"]["data"]
    assert data_ok["policy_status"] == "match"
    assert data_ok["policy_hash"] == art_m["canonical_hash"]
    assert data_ok["absence_claimable"] is False
    dec = verify_routing_decision(data_ok["decisions"][0])
    assert dec["decision"] == "routed"
    assert dec["policy_status"] == "match"
    assert dec["governed_run"] is True

    # Wrong surface artifact rejected.
    with pytest.raises(TargetFailure) as exc_xs:
        evaluate_model_gateway(_model_manifest(compiled_policy=art_k, policy_source=src))
    assert exc_xs.value.failure_kind == "integrity"

    # Empty compiled allowed_endpoints => deny-all (even when manifest omits allowlist).
    src_empty = _policy_source()
    src_empty["bounds"]["allowed_endpoints"] = []
    art_empty = pc.compile_policy_for_surface(src_empty, "model_gateway", compiled_at_utc="2026-12-26T11:05:00Z")
    env_em = evaluate_model_gateway(_model_manifest(compiled_policy=art_empty, policy_source=src_empty))
    dec_em = env_em["facets"]["model_gateway"]["data"]["decisions"][0]
    assert dec_em["decision"] == "refused"
    assert "empty_allowlist_deny_all" in dec_em["reason_codes"]

    # Manifest/request allowlist widening override refused.
    with pytest.raises(TargetFailure) as exc_mw:
        evaluate_model_gateway(_model_manifest(compiled_policy=art_m, policy_source=src, allowlist=["executor-a", "rogue-ep"]))
    assert exc_mw.value.failure_kind == "policy"

    m_req_w = _model_manifest(compiled_policy=art_m, policy_source=src)
    m_req_w["requests"][0]["allowlist"] = ["executor-a", "rogue-ep"]
    with pytest.raises(TargetFailure) as exc_rw:
        evaluate_model_gateway(m_req_w)
    assert exc_rw.value.failure_kind == "policy"

    # Manifest step_budget widening refused.
    with pytest.raises(TargetFailure) as exc_sb:
        evaluate_model_gateway(_model_manifest(compiled_policy=art_m, policy_source=src, step_budget={"max_steps": 50}))
    assert exc_sb.value.failure_kind == "policy"

    # Manifest budget_state exceeding compiled budget_caps refused.
    m_bc_w = _model_manifest(compiled_policy=art_m, policy_source=src)
    m_bc_w["budget_state"]["max_tokens"] = 999999
    with pytest.raises(TargetFailure) as exc_bc:
        evaluate_model_gateway(m_bc_w)
    assert exc_bc.value.failure_kind == "policy"

    # Tampered / source-drifted artifact fails closed.
    src_dr = copy.deepcopy(src)
    src_dr["bounds"]["allowed_endpoints"] = ["local-loop-a"]
    with pytest.raises(TargetFailure) as exc_dr:
        evaluate_model_gateway(_model_manifest(compiled_policy=art_m, policy_source=src_dr))
    assert exc_dr.value.failure_kind == "integrity"


def test_portal_hub_card_parity_and_policy_compile_wiring_declared() -> None:
    local_card = (HARNESS_ROOT / "CARD.md").read_bytes()
    mirror_card = (REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert local_card == mirror_card
    txt = local_card.decode("utf-8")
    for req in (
        "Compiled policy verification (`policy_compile` wiring)",
        "kuku_mcp_gateway",
        "model_gateway",
        "portal_mcp_bridge",
        "portal_kinetic_actions",
        "portal_acp_bridge",
        "absence_claimable: false",
    ):
        assert req in txt
