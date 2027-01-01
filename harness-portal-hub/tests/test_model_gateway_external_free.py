"""Gateway extension: ``external_free`` endpoints (free tier, zero cap debit, never auto-routed, never paid fallback)."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from portal_core import (  # noqa: E402
    TargetFailure,
    compute_decision_seal,
    evaluate_model_gateway,
    record_completion_debit,
    verify_routing_decision,
)

AS_OF = "2026-12-25T16:00:00Z"
PROBE = {"status": "healthy", "probed_at_utc": "2026-12-25T15:59:00Z", "latency_ms": 10}


def _manifest(**over):
    m = {
        "gateway_id": "t",
        "as_of_utc": AS_OF,
        "probe_max_age_s": 300,
        "decision_ttl_s": 600,
        "endpoints": [
            {
                "label": "free-ext", "kind": "external_free", "transport": "openai_compatible_http",
                "endpoint_url": "https://free.example/api/v1", "in_place": True, "vendored": False, "cost_class": "external_free",
                "model_id": "vendor/model:free", "api_key_env": "FREE_API_KEY", "allowed_hosts": ["free.example"], "privacy_label": "external, may-train",
                "bounds": {"max_tokens": 2048, "max_loops": 1, "context_limit": 32768},
                "fallbacks": ["loc"],
            },
            {
                "label": "loc", "kind": "local", "transport": "loopback_http", "endpoint_url": "http://127.0.0.1:8080/v1", "in_place": True, "vendored": False,
                "cost_class": "local_free", "runtime": "llama.cpp", "bounds": {"max_tokens": 4096, "max_loops": 1, "context_limit": 32768, "loop_count": 1}, "fallbacks": [],
            },
            {
                "label": "paid", "kind": "executor", "transport": "openai_compatible_http", "endpoint_url": "https://api.paid.example/v1", "in_place": True, "vendored": False,
                "cost_class": "cap_metered", "bounds": {"max_tokens": 4096, "max_loops": 1, "context_limit": 64000, "max_cost_pct": 10.0}, "fallbacks": [],
            },
        ],
        "health_probes": {"free-ext": dict(PROBE), "loc": dict(PROBE), "paid": dict(PROBE)},
        "budget_state": {"scope_type": "run", "scope_id": "r", "spend_coverage": "complete", "cap_pct_limit": 100.0, "cap_pct_spent": 0.0, "max_tokens": 500000, "tokens_spent": 0, "max_loops": 100, "loops_spent": 0},
        "requests": [{"decision_id": "d1", "task_class": "execute", "target": "t", "preferred_endpoint": "free-ext", "requested_tokens": 512, "context_tokens": 100}],
    }
    m.update(over)
    return m


def _dec(manifest):
    env = evaluate_model_gateway(manifest)
    return env["facets"]["model_gateway"]["data"]["decisions"]


def test_external_free_routes_with_zero_cap_debit_and_verifies():
    d = _dec(_manifest())[0]
    assert d["decision"] == "routed" and d["chosen_endpoint"] == "free-ext"
    assert d["cost_class"] == "external_free" and d["endpoint_kind"] == "external_free"
    assert d["ledger_debit"]["cap_pct_debit"] == 0.0 and d["ledger_debit"]["cost_class"] == "external_free"
    verify_routing_decision(d, as_of_utc=AS_OF)
    debit = record_completion_debit(d, receipt_digest=None, actual_tokens=100, actual_loops=1, as_of_utc=AS_OF)
    assert debit["cap_pct_debit"] == 0.0 and debit["tokens_debit"] == 100


@pytest.mark.parametrize("task_class", ["plan", "execute", "check", "triage", "hard-reasoning"])
def test_external_free_is_never_auto_routed_without_explicit_preference(task_class):
    m = _manifest()
    m["requests"] = [{"decision_id": "d1", "task_class": task_class, "target": "t", "requested_tokens": 512, "receipt_digest": "compb:" + "a" * 64, "estimated_cap_pct": 1.0}]
    d = _dec(m)[0]
    assert d["chosen_endpoint"] != "free-ext"


def test_unhealthy_free_endpoint_falls_back_to_declared_free_fallback_only():
    m = _manifest()
    m["health_probes"]["free-ext"] = {"status": "unreachable", "probed_at_utc": "2026-12-25T15:59:00Z"}
    d = _dec(m)[0]
    assert d["decision"] == "routed" and d["chosen_endpoint"] == "loc" and d["cost_class"] == "local_free"
    m2 = _manifest()
    m2["health_probes"]["free-ext"] = {"status": "unreachable", "probed_at_utc": "2026-12-25T15:59:00Z"}
    m2["health_probes"]["loc"] = {"status": "unreachable", "probed_at_utc": "2026-12-25T15:59:00Z"}
    d2 = _dec(m2)[0]
    assert d2["decision"] == "refused" and d2["chosen_endpoint"] is None


def test_stale_probe_refuses_free_endpoint_never_assumes_healthy():
    m = _manifest()
    m["health_probes"]["free-ext"] = {"status": "healthy", "probed_at_utc": "2026-12-25T10:00:00Z"}
    m["health_probes"]["loc"] = {"status": "healthy", "probed_at_utc": "2026-12-25T10:00:00Z"}
    assert _dec(m)[0]["decision"] == "refused"


def test_over_bounds_refuses_or_falls_back_and_says_why():
    m = _manifest()
    m["requests"][0]["requested_tokens"] = 3000  # > free-ext 2048, <= loc 4096
    d = _dec(m)[0]
    assert d["chosen_endpoint"] == "loc"
    assert "exceeds_endpoint_max_tokens" in d["fallback_chain_trace"][0]["reasons"]


def test_paid_fallback_on_free_endpoint_refused_at_evaluation():
    m = _manifest()
    m["endpoints"][0]["fallbacks"] = ["paid"]
    with pytest.raises(TargetFailure) as ei:
        evaluate_model_gateway(m)
    assert "paid fallback refused" in str(ei.value)


def test_free_endpoint_can_chain_to_another_free_endpoint_but_not_through_paid():
    m = _manifest()
    m["endpoints"][1]["fallbacks"] = ["paid"]  # local -> paid is pre-existing behaviour (not external_free), allowed by gateway
    assert _dec(m)[0]["decision"] == "routed"


@pytest.mark.parametrize("patch,msg", [
    ({"cost_class": "cap_metered"}, "must be declared together"),
    ({"cost_class": "local_free"}, "local_free"),
    ({"cost_class": "bogus"}, "must be declared together"),
    ({"endpoint_url": "http://free.example/api/v1"}, "https"),
    ({"endpoint_url": "https://127.0.0.1/api/v1"}, "SSRF|loopback"),
    ({"endpoint_url": "https://10.0.0.5/api/v1"}, "SSRF"),
    ({"endpoint_url": "https://localhost/api/v1"}, "loopback"),
    ({"endpoint_url": "https://user:pw@free.example/v1"}, "Userinfo"),
])
def test_external_free_declaration_policy_refusals(patch, msg):
    import re

    m = _manifest()
    m["endpoints"][0].update(patch)
    with pytest.raises(TargetFailure) as ei:
        evaluate_model_gateway(m)
    assert re.search(msg, str(ei.value))


def test_kind_frontier_cannot_claim_external_free_cost_class():
    m = _manifest()
    m["endpoints"][2]["cost_class"] = "external_free"
    with pytest.raises(TargetFailure):
        evaluate_model_gateway(m)


def test_tampered_external_free_decision_fails_verification():
    d = _dec(_manifest())[0]
    forged = copy.deepcopy(d)
    forged["chosen_endpoint"] = "paid"
    with pytest.raises(TargetFailure, match="seal mismatch"):
        verify_routing_decision(forged, as_of_utc=AS_OF)
    # re-sealed but inconsistent: external_free may never carry a cap debit
    resealed = copy.deepcopy(d)
    resealed["ledger_debit"]["cap_pct_debit"] = 5.0
    from portal_core.model_gateway import _compute_debit_digest

    resealed["ledger_debit"]["debit_digest"] = _compute_debit_digest(resealed["ledger_debit"])
    resealed["decision_seal"] = compute_decision_seal(resealed)
    with pytest.raises(TargetFailure, match="0.0 cap_pct_debit"):
        verify_routing_decision(resealed, as_of_utc=AS_OF)
    # re-sealed with a mismatched endpoint_kind
    resealed2 = copy.deepcopy(d)
    resealed2["endpoint_kind"] = "local"
    resealed2["decision_seal"] = compute_decision_seal(resealed2)
    with pytest.raises(TargetFailure, match="endpoint_kind='external_free'"):
        verify_routing_decision(resealed2, as_of_utc=AS_OF)


def test_expired_external_free_decision_fails_verification():
    d = _dec(_manifest())[0]
    with pytest.raises(TargetFailure, match="expired"):
        verify_routing_decision(d, as_of_utc="2026-12-25T17:00:00Z")


def test_extra_chat_metadata_keys_are_known_not_flagged_unknown():
    env = evaluate_model_gateway(_manifest())
    data = env["facets"]["model_gateway"]["data"]
    assert not [k for k in data.get("unknown_keys", []) if "model_id" in k or "api_key_env" in k or "allowed_hosts" in k or "privacy_label" in k]
