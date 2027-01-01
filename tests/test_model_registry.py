"""Item 1 negative-test matrix: endpoint registry, probes, SSRF/bounds, discovery, budget (no live network)."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import model_http, model_registry as mr  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.model_http import HostPolicy, HttpRequest, HttpResult  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _manifest(**over):
    m = copy.deepcopy(mr.SEED_MANIFEST)
    m.update(over)
    return m


def _ep(m, label):
    return next(e for e in m["endpoints"] if e["label"] == label)


def _labels(reg):
    return [e["label"] for e in reg["endpoints"]]


def _refusal_codes(reg):
    return {r["label"]: r["reason_code"] for r in reg["refused"]}


# ---------------------------------------------------------------- seed / declaration shape


def test_seed_manifest_loads_with_no_refusals_and_generic_labels():
    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    assert _labels(reg) == ["local-qwen-coder", "kilo-auto-free", "openrouter-free", "executor-escalation"]
    assert reg["refused"] == []
    orf = next(e for e in reg["endpoints"] if e["label"] == "openrouter-free")
    assert orf["may_train"] is True and "may-train" in orf["privacy_label"]
    assert orf["cost_class"] == "external_free"
    local = next(e for e in reg["endpoints"] if e["label"] == "local-qwen-coder")
    assert local["endpoint_url"] == "http://127.0.0.1:8080/v1" and local["model_id"] == "qwen3-coder-30b-a3b"


def test_empty_endpoint_list_is_deny_all_not_default_open():
    reg = mr.load_registry_manifest(_manifest(endpoints=[]))
    assert reg["endpoints"] == [] and reg["refused"] == []


@pytest.mark.parametrize("bad", [None, [], "x", 5, True])
def test_manifest_root_must_be_object(bad):
    with pytest.raises(ComposeFailure):
        mr.load_registry_manifest(bad)


def test_missing_or_wrong_schema_refused():
    m = _manifest()
    del m["schema"]
    with pytest.raises(ComposeFailure):
        mr.load_registry_manifest(m)
    with pytest.raises(ComposeFailure):
        mr.load_registry_manifest(_manifest(schema="other/1"))


@pytest.mark.parametrize("key", ["probe_max_age_s", "models_cache_max_age_s", "decision_ttl_s"])
@pytest.mark.parametrize("bad", [True, False, None, 0, -1, 1.5, "300", float("nan")])
def test_manifest_settings_strict_positive_int(key, bad):
    with pytest.raises(ComposeFailure):
        mr.load_registry_manifest(_manifest(**{key: bad}))


def test_unknown_manifest_key_refused():
    with pytest.raises(ComposeFailure):
        mr.load_registry_manifest(_manifest(allow_everything=True))


def test_endpoints_must_be_list_and_bounded_count():
    with pytest.raises(ComposeFailure):
        mr.load_registry_manifest(_manifest(endpoints={"label": "x"}))
    many = [dict(mr.SEED_MANIFEST["endpoints"][0], label=f"l{i}") for i in range(mr.MAX_DECLARED_ENDPOINTS + 1)]
    with pytest.raises(ComposeFailure):
        mr.load_registry_manifest(_manifest(endpoints=many))


@pytest.mark.parametrize("bad", [None, "x", 1, []])
def test_endpoint_entry_must_be_object(bad):
    reg = mr.load_registry_manifest(_manifest(endpoints=[bad]))
    assert reg["endpoints"] == [] and reg["refused"][0]["reason_code"] == "endpoint_not_object"


@pytest.mark.parametrize("field,value,code", [
    ("label", None, "invalid_label"), ("label", "", "invalid_label"), ("label", "a b", "invalid_label"),
    ("kind", None, "invalid_kind"), ("kind", "frontier", "invalid_kind"), ("kind", True, "invalid_kind"),
    ("transport", None, "invalid_transport"), ("transport", "declared_api", "invalid_transport"),
    ("cost_class", None, "cost_class_mismatch"), ("cost_class", "cap_metered", "cost_class_mismatch"),
    ("endpoint_url", None, "missing_endpoint_url"), ("endpoint_url", "", "missing_endpoint_url"), ("endpoint_url", 5, "missing_endpoint_url"),
    ("bounds", None, "missing_or_empty_bounds"), ("bounds", {}, "missing_or_empty_bounds"), ("bounds", "x", "missing_or_empty_bounds"),
    ("fallbacks", "x", "invalid_fallbacks"), ("fallbacks", [1], "invalid_fallbacks"),
    ("model_id", 5, "invalid_model_id"), ("model_id", "has space", "invalid_model_id"),
    ("api_key_env", "lowercase_name", "invalid_api_key_env"), ("api_key_env", 5, "invalid_api_key_env"),
    ("allowed_hosts", "openrouter.ai", "invalid_allowed_hosts"), ("allowed_hosts", [1], "invalid_allowed_hosts"),
])
def test_per_field_missing_null_wrong_type_refuses_endpoint(field, value, code):
    m = _manifest()
    target = _ep(m, "openrouter-free")
    target[field] = value
    reg = mr.load_registry_manifest(m)
    assert "openrouter-free" not in _labels(reg) or code == "invalid_label"
    assert code in {r["reason_code"] for r in reg["refused"]}
    # untouched endpoints stay loadable
    assert "local-qwen-coder" in _labels(reg)


@pytest.mark.parametrize("bounds,code", [
    ({"max_tokens": 0, "context_limit": 10}, "invalid_bound_value"),
    ({"max_tokens": True, "context_limit": 10}, "invalid_bound_value"),
    ({"max_tokens": 1.5, "context_limit": 10}, "invalid_bound_value"),
    ({"max_tokens": "10", "context_limit": 10}, "invalid_bound_value"),
    ({"max_tokens": None, "context_limit": 10}, "invalid_bound_value"),
    ({"max_tokens": 10}, "missing_bound"),
    ({"context_limit": 10}, "missing_bound"),
    ({"max_tokens": 10, "context_limit": 10, "max_cost": 1}, "unknown_bound_key"),
])
def test_bounds_strict_never_unbounded(bounds, code):
    m = _manifest()
    _ep(m, "local-qwen-coder")["bounds"] = bounds
    reg = mr.load_registry_manifest(m)
    assert "local-qwen-coder" not in _labels(reg)
    assert _refusal_codes(reg)["local-qwen-coder"] == code


def test_unknown_and_policy_flip_keys_refused():
    m = _manifest()
    _ep(m, "local-qwen-coder")["surprise"] = 1
    _ep(m, "openrouter-free")["allow_paid_fallback"] = True
    reg = mr.load_registry_manifest(m)
    codes = _refusal_codes(reg)
    assert codes["local-qwen-coder"] == "unknown_key_refused"
    assert codes["openrouter-free"] == "policy_flip_key_refused"
    assert _labels(reg) == ["executor-escalation"]


def test_duplicate_labels_refused():
    m = _manifest()
    m["endpoints"].append(copy.deepcopy(_ep(m, "local-qwen-coder")))
    reg = mr.load_registry_manifest(m)
    assert _refusal_codes(reg)["local-qwen-coder"] == "duplicate_label"
    assert _labels(reg).count("local-qwen-coder") == 1


# ---------------------------------------------------------------- secrets


LITERAL_KEYS = ["sk-or-v1-" + "a1b2c3d4e5f6" * 4, "sk-" + "Z" * 32, "Bearer abcdefghijklmnop", "ghp_" + "A" * 30, "f" * 40, "0123456789abcdef" * 3]


@pytest.mark.parametrize("secret", LITERAL_KEYS)
@pytest.mark.parametrize("where", ["description", "model_id_like", "api_key_env", "privacy_label", "nested"])
def test_literal_key_refused_and_never_echoed(secret, where):
    m = _manifest()
    ep = _ep(m, "openrouter-free")
    if where == "nested":
        ep["bounds"]["note"] = secret
    elif where == "model_id_like":
        ep["label"] = secret[:60] if len(secret) >= 1 else secret
    else:
        ep[where] = secret
    reg = mr.load_registry_manifest(m)
    assert "openrouter-free" not in _labels(reg)
    blob = json.dumps(reg)
    assert secret not in blob and secret[:20] not in blob


def test_secret_named_key_refused_even_with_innocuous_value():
    m = _manifest()
    _ep(m, "openrouter-free")["api_key"] = "x"
    reg = mr.load_registry_manifest(m)
    assert "openrouter-free" not in _labels(reg)
    assert _refusal_codes(reg)["openrouter-free"] == "literal_secret_refused"


def test_literal_key_at_manifest_level_refuses_whole_manifest_without_echo():
    secret = "sk-or-v1-" + "9" * 40
    with pytest.raises(ComposeFailure) as ei:
        mr.load_registry_manifest(_manifest(notes=secret))
    assert secret not in str(ei.value) and secret not in json.dumps(ei.value.to_dict())


def test_benign_max_tokens_and_model_ids_are_not_flagged_as_secrets():
    m = _manifest()
    _ep(m, "openrouter-free")["model_id"] = "nvidia/nemotron-3-ultra-550b-a55b:free"
    reg = mr.load_registry_manifest(m)
    assert "openrouter-free" in _labels(reg)


def test_api_key_read_from_env_only_and_never_in_registry_output(monkeypatch):
    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    ep = next(e for e in reg["endpoints"] if e["label"] == "openrouter-free")
    secret = "sk-or-v1-" + "7" * 40
    assert mr.key_state(ep, {}) == "missing" and mr.read_api_key(ep, {}) is None
    assert mr.key_state(ep, {"OPENROUTER_API_KEY": "   "}) == "missing"
    env = {"OPENROUTER_API_KEY": secret}
    assert mr.key_state(ep, env) == "configured" and mr.read_api_key(ep, env) == secret
    assert secret not in json.dumps(reg)
    assert secret not in json.dumps(mr.callable_state(ep, env))


def test_key_in_env_but_endpoint_unconfigured_is_not_callable():
    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    cap = next(e for e in reg["endpoints"] if e["label"] == "executor-escalation")
    env = {"OPENROUTER_API_KEY": "k" * 5, "EXECUTOR_API_KEY": "k" * 5}
    st = mr.callable_state(cap, env)
    assert st["callable"] is False and st["mode"] == "manual_escalation"
    orf = next(e for e in reg["endpoints"] if e["label"] == "openrouter-free")
    assert mr.callable_state(orf, {})["callable"] is False and mr.callable_state(orf, {})["reason_code"] == "key_missing"
    assert mr.callable_state(orf, env)["callable"] is True


def test_external_free_without_model_id_is_not_callable():
    m = _manifest()
    del _ep(m, "openrouter-free")["model_id"]
    reg = mr.load_registry_manifest(m)
    orf = next(e for e in reg["endpoints"] if e["label"] == "openrouter-free")
    assert mr.callable_state(orf, {"OPENROUTER_API_KEY": "kkkkkkkk"})["reason_code"] == "model_id_unset"


# ---------------------------------------------------------------- SSRF / URL policy


@pytest.mark.parametrize("url", ["http://example.com/v1", "http://10.0.0.5:8080/v1", "http://[::1]:8080/v1x", "https://192.168.1.1/v1", "http://localhost.evil.com/v1"])
def test_loopback_declaration_pointing_at_non_loopback_refused(url):
    m = _manifest()
    _ep(m, "local-qwen-coder")["endpoint_url"] = url
    reg = mr.load_registry_manifest(m)
    if url == "http://[::1]:8080/v1x":
        assert "local-qwen-coder" in _labels(reg)  # genuine loopback literal is fine
    else:
        assert "local-qwen-coder" not in _labels(reg)
        assert _refusal_codes(reg)["local-qwen-coder"].startswith("url_")


@pytest.mark.parametrize("url,code", [
    ("http://openrouter.ai/api/v1", "url_https_required"),
    ("https://evil.example/api/v1", "url_host_not_allowlisted"),
    ("https://openrouter.ai.evil.example/api/v1", "url_host_not_allowlisted"),
    ("https://user:pw@openrouter.ai/api/v1", "url_url_userinfo_or_fragment_forbidden"),
    ("https://openrouter.ai/api/v1#frag", "url_url_userinfo_or_fragment_forbidden"),
    ("ftp://openrouter.ai/api/v1", "url_https_required"),
    ("https:///api/v1", "url_invalid_url"),
    ("https://127.0.0.1/api/v1", "url_host_not_allowlisted"),
])
def test_external_declaration_policy(url, code):
    m = _manifest()
    _ep(m, "openrouter-free")["endpoint_url"] = url
    reg = mr.load_registry_manifest(m)
    assert "openrouter-free" not in _labels(reg)
    assert _refusal_codes(reg)["openrouter-free"] == code


def test_external_requires_non_empty_allowlist():
    for hosts in (None, []):
        m = _manifest()
        ep = _ep(m, "openrouter-free")
        if hosts is None:
            del ep["allowed_hosts"]
        else:
            ep["allowed_hosts"] = hosts
        reg = mr.load_registry_manifest(m)
        assert _refusal_codes(reg)["openrouter-free"] == "empty_host_allowlist"


def test_kind_transport_and_cost_class_must_agree():
    m = _manifest()
    _ep(m, "local-qwen-coder")["transport"] = "openai_compatible_http"
    _ep(m, "openrouter-free")["cost_class"] = "local_free"
    reg = mr.load_registry_manifest(m)
    codes = _refusal_codes(reg)
    assert codes["local-qwen-coder"] == "kind_transport_mismatch"
    assert codes["openrouter-free"] == "cost_class_mismatch"


# ---------------------------------------------------------------- free-only invariant


@pytest.mark.parametrize("model", ["openai/gpt-4o", "anthropic/claude-x", "z-ai/glm-5.3", "openrouter/auto", "x:free-ish", "free"])
def test_paid_model_on_free_endpoint_refused(model):
    m = _manifest()
    _ep(m, "openrouter-free")["model_id"] = model
    reg = mr.load_registry_manifest(m)
    assert _refusal_codes(reg)["openrouter-free"] == "paid_model_on_free_endpoint"


@pytest.mark.parametrize("model", ["z-ai/glm-5.3:free", "google/gemma-4-31b-it:free", "openrouter/free"])
def test_free_shaped_model_ids_accepted(model):
    m = _manifest()
    _ep(m, "openrouter-free")["model_id"] = model
    assert "openrouter-free" in _labels(mr.load_registry_manifest(m))


def test_paid_fallback_on_free_endpoint_refused():
    m = _manifest()
    _ep(m, "openrouter-free")["fallbacks"] = ["executor-escalation"]
    reg = mr.load_registry_manifest(m)
    assert _refusal_codes(reg)["openrouter-free"] == "paid_fallback_on_free_endpoint"
    assert "local-qwen-coder" in _labels(reg)


def test_local_fallback_to_paid_also_refused_and_undeclared_fallback_refused():
    m = _manifest()
    _ep(m, "local-qwen-coder")["fallbacks"] = ["executor-escalation"]
    _ep(m, "openrouter-free")["fallbacks"] = ["ghost"]
    reg = mr.load_registry_manifest(m)
    codes = _refusal_codes(reg)
    assert codes["local-qwen-coder"] == "paid_fallback_on_free_endpoint"
    assert codes["openrouter-free"] == "undeclared_fallback"


def test_cap_metered_is_never_callable_even_fully_configured():
    m = _manifest()
    _ep(m, "executor-escalation")["api_key_env"] = "EXECUTOR_API_KEY"
    reg = mr.load_registry_manifest(m)
    cap = next(e for e in reg["endpoints"] if e["label"] == "executor-escalation")
    st = mr.callable_state(cap, {"EXECUTOR_API_KEY": "anything-set"})
    assert st == {"callable": False, "mode": "manual_escalation", "reason_code": "cap_metered_no_live_path"}


# ---------------------------------------------------------------- probes


def _fake(responses):
    """Transport returning queued/mapped results by URL suffix; records requests."""
    calls = []

    def transport(req: HttpRequest) -> HttpResult:
        calls.append(req)
        for suffix, res in responses.items():
            if req.url.endswith(suffix):
                return res(req) if callable(res) else res
        return HttpResult(error="transport_error")

    transport.calls = calls  # type: ignore[attr-defined]
    return transport


def _json_result(obj, status=200, headers=None):
    return HttpResult(status=status, body=json.dumps(obj).encode(), headers=headers or {})


def _eps():
    reg = mr.load_registry_manifest(mr.SEED_MANIFEST)
    return {e["label"]: e for e in reg["endpoints"]}


def test_local_probe_healthy_needs_health_and_models():
    t = _fake({"/health": _json_result({"status": "ok"}), "/v1/models": _json_result({"data": [{"id": "m"}]})})
    p = mr.probe_endpoint(_eps()["local-qwen-coder"], t, now=NOW)
    assert p["status"] == "healthy" and p["probed_at_utc"] == "2027-01-01T12:00:00Z"
    assert [c.url for c in t.calls] == ["http://127.0.0.1:8080/health", "http://127.0.0.1:8080/v1/models"]


@pytest.mark.parametrize("models_result", [
    HttpResult(status=200, body=b"not json"),
    HttpResult(status=200, body=b"[]"),
    HttpResult(status=200, body=b'{"data": "x"}'),
    HttpResult(status=200, body=b'{"data": NaN}'),
    HttpResult(status=200, body=b""),
])
def test_unparseable_models_response_is_unknown_never_healthy(models_result):
    t = _fake({"/health": _json_result({}), "/v1/models": models_result})
    assert mr.probe_endpoint(_eps()["local-qwen-coder"], t, now=NOW)["status"] == "unknown"


@pytest.mark.parametrize("error,expected", [("connect_failed", "unreachable"), ("timeout", "unreachable"), ("response_too_large", "unknown"), ("redirect_off_allowlist", "unknown"), ("resolved_address_not_permitted", "unknown")])
def test_transport_errors_map_to_named_status(error, expected):
    t = _fake({"/health": HttpResult(error=error)})
    p = mr.probe_endpoint(_eps()["local-qwen-coder"], t, now=NOW)
    assert p["status"] == expected and error in p["reason"]


def test_probe_5xx_unreachable_4xx_degraded_429_rate_limited_with_retry_after():
    t = _fake({"/health": HttpResult(status=503)})
    assert mr.probe_endpoint(_eps()["local-qwen-coder"], t, now=NOW)["status"] == "unreachable"
    t = _fake({"/health": HttpResult(status=404)})
    assert mr.probe_endpoint(_eps()["local-qwen-coder"], t, now=NOW)["status"] == "degraded"
    t = _fake({"/models": HttpResult(status=429, headers={"retry-after": "42"})})
    p = mr.probe_endpoint(_eps()["openrouter-free"], t, now=NOW)
    assert p["status"] == "degraded" and p["reason"] == "rate_limited" and p["retry_after_s"] == 42
    t = _fake({"/models": HttpResult(status=429, headers={"retry-after": "soon"})})
    assert mr.probe_endpoint(_eps()["openrouter-free"], t, now=NOW)["retry_after_s"] is None


def test_external_probe_sends_no_key_and_no_completion():
    t = _fake({"/models": _json_result({"data": []})})
    p = mr.probe_endpoint(_eps()["openrouter-free"], t, now=NOW)
    assert p["status"] == "healthy"
    assert all("Authorization" not in c.headers and c.method == "GET" and "chat/completions" not in c.url for c in t.calls)


def test_cap_metered_is_never_probed_and_never_healthy():
    t = _fake({})
    p = mr.probe_endpoint(_eps()["executor-escalation"], t, now=NOW)
    assert p["status"] == "unknown" and t.calls == []


def test_evaluate_probe_stale_future_malformed_are_unknown():
    fresh = {"status": "healthy", "probed_at_utc": "2027-01-01T11:58:00Z", "reason": "ok"}
    assert mr.evaluate_probe(fresh, now=NOW, max_age_s=300)["status"] == "healthy"
    stale = dict(fresh, probed_at_utc="2027-01-01T11:00:00Z")
    assert mr.evaluate_probe(stale, now=NOW, max_age_s=300) ["reason"] == "probe_stale"
    assert mr.evaluate_probe(stale, now=NOW, max_age_s=300)["status"] == "unknown"
    future = dict(fresh, probed_at_utc="2027-01-01T13:00:00Z")
    assert mr.evaluate_probe(future, now=NOW, max_age_s=300)["status"] == "unknown"
    assert mr.evaluate_probe(future, now=NOW, max_age_s=300)["reason"] == "probe_future_dated"
    for bad in (None, {}, "healthy", [], {"status": True, "probed_at_utc": "2027-01-01T11:59:00Z"}, {"status": "healthy"}, {"status": "healthy", "probed_at_utc": None},
                {"status": "healthy", "probed_at_utc": "2027-01-01"}, {"status": "HEALTHY", "probed_at_utc": "2027-01-01T11:59:00Z"}, {"status": "healthy", "probed_at_utc": 5}):
        assert mr.evaluate_probe(bad, now=NOW, max_age_s=300)["status"] == "unknown", bad


def test_get_probe_uses_cache_until_stale_then_reprobes():
    store = mr.ProbeStore()
    t = _fake({"/health": _json_result({}), "/v1/models": _json_result({"data": []})})
    ep = _eps()["local-qwen-coder"]
    a = mr.get_probe(store, ep, t, now=NOW, max_age_s=300)
    b = mr.get_probe(store, ep, t, now=NOW + timedelta(seconds=100), max_age_s=300)
    assert a["source"] == "live" and b["source"] == "cache" and len(t.calls) == 2
    c = mr.get_probe(store, ep, t, now=NOW + timedelta(seconds=400), max_age_s=300)
    assert c["source"] == "live" and len(t.calls) == 4
    # a tampered/future probe in the store is never trusted
    store.probes[ep["label"]] = {"status": "healthy", "probed_at_utc": "2099-01-01T00:00:00Z"}
    d = mr.get_probe(store, ep, t, now=NOW + timedelta(seconds=401), max_age_s=300)
    assert d["source"] == "live"


# ---------------------------------------------------------------- discovery & budget


ROSTER = {"data": [
    {"id": "z-ai/glm-5.3:free", "context_length": 1000000, "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "openai/gpt-paid", "context_length": 128000, "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
    {"id": "vendor/zero-price", "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "vendor/half-zero", "pricing": {"prompt": "0", "completion": "0.1"}},
    {"id": "vendor/nan-price", "pricing": {"prompt": "NaN", "completion": "0"}},
    {"id": "vendor/no-pricing"},
    {"id": "has space:free"}, {"id": 5}, "junk", None,
    {"id": "openrouter/free", "context_length": True},
]}


def test_filter_free_models_only_zero_price_or_free_suffix():
    ids = [m["id"] for m in mr.filter_free_models(ROSTER)]
    assert ids == ["openrouter/free", "vendor/zero-price", "z-ai/glm-5.3:free"]
    assert next(m for m in mr.filter_free_models(ROSTER) if m["id"] == "openrouter/free")["context_length"] is None
    for bad in (None, [], {}, {"data": None}, {"data": "x"}):
        assert mr.filter_free_models(bad) == []


def test_discovery_caches_with_timestamp_and_shows_stale_never_current():
    store = mr.ProbeStore()
    ep = _eps()["openrouter-free"]
    t = _fake({"/models": _json_result(ROSTER)})
    v1 = mr.discover_free_models(store, ep, t, now=NOW, max_age_s=3600)
    assert v1["stale"] is False and v1["fetched_at_utc"] == "2027-01-01T12:00:00Z" and len(t.calls) == 1
    v2 = mr.discover_free_models(store, ep, t, now=NOW + timedelta(seconds=60), max_age_s=3600)
    assert v2["stale"] is False and len(t.calls) == 1 and v2["age_s"] == 60.0
    # provider down later: cache kept but marked stale with the error named
    dead = _fake({"/models": HttpResult(error="timeout")})
    v3 = mr.discover_free_models(store, ep, dead, now=NOW + timedelta(seconds=7200), max_age_s=3600)
    assert v3["stale"] is True and v3["error"] == "timeout" and v3["models"] and v3["fetched_at_utc"] == "2027-01-01T12:00:00Z"


@pytest.mark.parametrize("res,err", [
    (HttpResult(status=429), "rate_limited"), (HttpResult(status=500), "http_500"), (HttpResult(status=200, body=b"<html>"), "unparseable_response"),
    (HttpResult(error="response_too_large"), "response_too_large"),
])
def test_discovery_failure_without_cache_is_empty_stale_with_named_error(res, err):
    v = mr.discover_free_models(mr.ProbeStore(), _eps()["openrouter-free"], _fake({"/models": res}), now=NOW, max_age_s=3600)
    assert v["models"] == [] and v["stale"] is True and v["error"] == err


def test_discovery_future_dated_cache_is_stale():
    store = mr.ProbeStore()
    store.models["openrouter-free"] = {"fetched_at_utc": "2099-01-01T00:00:00Z", "models": [{"id": "x:free", "context_length": None, "free_by_suffix": True}]}
    v = mr.discover_free_models(store, _eps()["openrouter-free"], _fake({"/models": HttpResult(error="timeout")}), now=NOW, max_age_s=3600)
    assert v["stale"] is True


def test_discovery_not_supported_for_local_and_cap_metered():
    for label in ("local-qwen-coder", "executor-escalation"):
        assert mr.discover_free_models(mr.ProbeStore(), _eps()[label], _fake({}), now=NOW, max_age_s=10)["supported"] is False


@pytest.mark.parametrize("payload,status", [
    ({"data": {"free_model_daily_requests": {"used": 12, "limit": 50, "remaining": 38}}}, "known"),
    ({"free_model_daily_requests": {"used": 0, "limit": 1000}}, "known"),
    ({"data": {"free_model_daily_requests": {"used": 12, "limit": 50, "remaining": 99}}}, "unknown"),
    ({"data": {"free_model_daily_requests": {"used": True, "limit": 50, "remaining": 49}}}, "unknown"),
    ({"data": {"free_model_daily_requests": {"used": "12", "limit": "50", "remaining": "38"}}}, "unknown"),
    ({"data": {"free_model_daily_requests": {"used": -1, "limit": 50, "remaining": 51}}}, "unknown"),
    ({"data": {"free_model_daily_requests": {"used": 1.5, "limit": 50, "remaining": 48.5}}}, "unknown"),
    ({"data": {"free_model_daily_requests": None}}, "unknown"),
    ({"data": {}}, "unknown"), ({}, "unknown"), (None, "unknown"), ([], "unknown"),
])
def test_parse_free_budget_strict(payload, status):
    b = mr.parse_free_budget(payload)
    assert b["status"] == status
    if status == "unknown":
        assert b["used"] is None and b["limit"] is None and b["remaining"] is None


def test_fetch_budget_needs_key_sends_bearer_only_to_key_endpoint_and_caches():
    store = mr.ProbeStore()
    ep = _eps()["openrouter-free"]
    secret = "sk-or-v1-" + "5" * 40
    t = _fake({"/key": _json_result({"data": {"free_model_daily_requests": {"used": 3, "limit": 50, "remaining": 47}}})})
    assert mr.fetch_free_budget(store, ep, t, now=NOW, env={})["reason"] == "key_missing" and t.calls == []
    b = mr.fetch_free_budget(store, ep, t, now=NOW, env={"OPENROUTER_API_KEY": secret})
    assert b["status"] == "known" and b["remaining"] == 47
    assert t.calls[0].headers == {"Authorization": f"Bearer {secret}"} and t.calls[0].url.endswith("/api/v1/key")
    assert secret not in json.dumps(b) and secret not in json.dumps(store.budgets)
    assert mr.fetch_free_budget(store, ep, t, now=NOW + timedelta(seconds=10), env={"OPENROUTER_API_KEY": secret})["source"] == "cache"
    assert len(t.calls) == 1


def test_local_budget_decrement_reflects_failed_calls_and_floors_at_zero():
    store = mr.ProbeStore()
    store.budgets["openrouter-free"] = {"status": "known", "used": 48, "limit": 50, "remaining": 2, "as_of_utc": "2027-01-01T12:00:00Z"}
    for _ in range(5):
        mr.decrement_local_budget(store, "openrouter-free", now=NOW)
    b = store.budgets["openrouter-free"]
    assert b["remaining"] == 0 and b["used"] == 50 and b["local_adjusted"] is True
    mr.decrement_local_budget(store, "nope", now=NOW)  # unknown label: no-op, no crash


# ---------------------------------------------------------------- real transport against a loopback server


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        p = self.path
        if p == "/ok":
            self._send(200, b'{"data": []}')
        elif p == "/big":
            self._send(200, b"x" * 200_000)
        elif p == "/redir-off":
            self.send_response(302)
            self.send_header("Location", "http://example.com/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif p == "/redir-ok":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif p == "/redir-loop":
            self.send_response(302)
            self.send_header("Location", "/redir-loop")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif p == "/slow":
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            for _ in range(20):
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.3)
        else:
            self._send(404, b"{}")

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self.send_response(307)
        self.send_header("Location", "/ok")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, code, body):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def loopback_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_real_transport_ok_and_bounds(loopback_server):
    lb = HostPolicy("loopback")
    r = model_http.http_request(HttpRequest(loopback_server + "/ok", lb))
    assert r.ok and model_http.parse_json_body(r)[0] == {"data": []}
    big = model_http.http_request(HttpRequest(loopback_server + "/big", lb, max_bytes=1000))
    assert big.error == "response_too_large" and big.ok is False
    slow = model_http.http_request(HttpRequest(loopback_server + "/slow", lb, timeout_s=1.0))
    assert slow.error == "timeout" and slow.ok is False
    nf = model_http.http_request(HttpRequest(loopback_server + "/nope", lb))
    assert nf.status == 404 and nf.ok is False


def test_real_transport_refuses_redirect_off_allowlist_and_post_redirects_and_loops(loopback_server):
    lb = HostPolicy("loopback")
    assert model_http.http_request(HttpRequest(loopback_server + "/redir-off", lb)).error == "redirect_off_allowlist"
    assert model_http.http_request(HttpRequest(loopback_server + "/redir-ok", lb)).ok is True
    assert model_http.http_request(HttpRequest(loopback_server + "/redir-loop", lb)).error == "too_many_redirects"
    post = model_http.http_request(HttpRequest(loopback_server + "/ok", lb, method="POST", body=b"{}"))
    assert post.error == "redirect_not_followed"


def test_real_transport_policy_refusals_never_connect():
    lb = HostPolicy("loopback")
    ext = HostPolicy("external", frozenset({"openrouter.ai"}))
    assert model_http.http_request(HttpRequest("http://example.com/x", lb)).error == "loopback_host_required"
    assert model_http.http_request(HttpRequest("http://openrouter.ai/x", ext)).error == "https_required"
    assert model_http.http_request(HttpRequest("https://evil.example/x", ext)).error == "host_not_allowlisted"
    assert model_http.http_request(HttpRequest("http://127.0.0.1/x", HostPolicy("weird"))).error == "unknown_policy_mode"
    assert model_http.http_request(HttpRequest("not a url", lb)).error in ("invalid_url", "loopback_host_required")


def test_loopback_name_resolving_off_loopback_is_refused(monkeypatch, loopback_server):
    monkeypatch.setattr(model_http, "resolve_host", lambda host: ["10.1.2.3"])
    r = model_http.http_request(HttpRequest(loopback_server.replace("127.0.0.1", "localhost") + "/ok", HostPolicy("loopback")))
    assert r.error == "resolved_address_not_permitted"


def test_external_name_resolving_to_private_or_loopback_is_refused(monkeypatch):
    ext = HostPolicy("external", frozenset({"openrouter.ai"}))
    for addr in ("10.0.0.1", "127.0.0.1", "169.254.169.254", "192.168.0.9", "::1", "::ffff:10.0.0.1"):
        monkeypatch.setattr(model_http, "resolve_host", lambda host, a=addr: ["93.184.216.34", a])
        assert model_http.http_request(HttpRequest("https://openrouter.ai/x", ext)).error == "resolved_address_not_permitted", addr


def test_dns_failure_is_named(monkeypatch):
    def boom(host):
        raise OSError("nx")

    monkeypatch.setattr(model_http, "resolve_host", boom)
    assert model_http.http_request(HttpRequest("https://openrouter.ai/x", HostPolicy("external", frozenset({"openrouter.ai"})))).error == "dns_failure"


def test_unreachable_loopback_port_is_named_not_success():
    r = model_http.http_request(HttpRequest("http://127.0.0.1:1/x", HostPolicy("loopback"), timeout_s=2.0))
    assert r.ok is False and r.error in ("connect_failed", "timeout", "transport_error")


def test_parse_json_body_rejects_nan_and_propagates_errors():
    assert model_http.parse_json_body(HttpResult(status=200, body=b'{"a": NaN}'))[1] == "unparseable_response"
    assert model_http.parse_json_body(HttpResult(status=200, body=b"\xff\xfe"))[1] == "unparseable_response"
    assert model_http.parse_json_body(HttpResult(error="timeout"))[1] == "timeout"
    assert model_http.parse_json_body(HttpResult(status=200, body=b'{"a": 1}')) == ({"a": 1}, None)


# ---------------------------------------------------------------- loading from disk


def test_load_registry_from_file_env_and_default_seed(tmp_path):
    assert mr.load_registry(tmp_path, env={})["source"] == "seed"
    p = tmp_path / "eps.json"
    p.write_text(json.dumps(_manifest(endpoints=[])), encoding="utf-8")
    assert mr.load_registry(tmp_path, env={"COMPOSE_MODEL_ENDPOINTS": str(p)})["endpoints"] == []
    (tmp_path / "model_chat_endpoints.json").write_text(json.dumps(_manifest(endpoints=[])), encoding="utf-8")
    assert mr.load_registry(tmp_path, env={})["source"] == "model_chat_endpoints.json"
    with pytest.raises(ComposeFailure):
        mr.load_registry(tmp_path, env={"COMPOSE_MODEL_ENDPOINTS": str(tmp_path / "missing.json")})
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ComposeFailure):
        mr.load_registry(tmp_path, manifest_path=bad)
    nan = tmp_path / "nan.json"
    nan.write_text('{"schema": "compose_core.model_chat_endpoints/1", "probe_max_age_s": NaN}', encoding="utf-8")
    with pytest.raises(ComposeFailure):
        mr.load_registry(tmp_path, manifest_path=nan)
