"""Declared model-chat endpoint registry, health probes, free-model discovery and free-tier budget.

Endpoint declarations are *data*: parsed, validated, never executed. API keys are never part of a
declaration -- an endpoint names an environment variable (``api_key_env``) that is read server-side at call
time by :func:`read_api_key`. A declaration containing a key-shaped literal is refused and the offending
value is never echoed. Anything unknown (stale probe, unparseable response, missing field) stays
``unknown`` and is never read as healthy/safe/complete.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Callable
from urllib.parse import urlsplit

from .io_guard import ComposeFailure
from .model_http import HostPolicy, HttpRequest, HttpResult, Transport, check_url_policy, http_request, parse_json_body

SCHEMA = "compose_core.model_chat_endpoints/1"
VALID_KINDS = frozenset({"local", "external_free", "cap_metered"})
VALID_TRANSPORTS = frozenset({"loopback_http", "openai_compatible_http"})
VALID_COST_CLASS = {"local": "local_free", "external_free": "external_free", "cap_metered": "cap_metered"}
DEFAULT_PROBE_MAX_AGE_S = 300
DEFAULT_MODELS_CACHE_MAX_AGE_S = 3600
DEFAULT_DECISION_TTL_S = 600
MAX_DECLARED_ENDPOINTS = 32
MAX_MANIFEST_BYTES = 256 * 1024
FUTURE_SKEW_S = 5.0
PROBE_TIMEOUT_S = 8.0
MODELS_MAX_BYTES = 8 * 1024 * 1024
HEALTH_STATUSES = frozenset({"healthy", "degraded", "unreachable", "unknown"})

_KNOWN_MANIFEST_KEYS = frozenset({"schema", "probe_max_age_s", "models_cache_max_age_s", "decision_ttl_s", "endpoints", "notes"})
_KNOWN_ENDPOINT_KEYS = frozenset({
    "label", "kind", "transport", "endpoint_url", "model_id", "cost_class", "api_key_env", "allowed_hosts",
    "privacy_label", "bounds", "fallbacks", "description", "runtime",
})
_KNOWN_BOUND_KEYS = frozenset({"max_tokens", "context_limit", "max_loops"})
# Keys that would flip a safety policy; named so refusals are specific, and still refused as unknown keys.
_POLICY_FLIP_KEYS = frozenset({
    "allow_paid_fallback", "paid_fallback", "skip_seal", "skip_routing", "bypass_gateway", "allow_investigation",
    "allow_external_investigation", "auto_retry_forever", "verify_tls", "follow_redirects", "allow_redirects",
    "in_place", "vendored", "unbounded", "disable_bounds", "trust_unhealthy",
})
_SECRET_KEY_NAME_RX = re.compile(r"^(api_?key|key|secret|password|passwd|token|access_token|auth_token|authorization|bearer|credentials?|private_key|client_secret)$", re.I)
_KEY_SHAPED_VALUE_RXS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b(?:gh[pousr]_|xox[abp]-|AKIA|AIza)[A-Za-z0-9_\-]{12,}"),
    re.compile(r"[Bb]earer\s+\S{8,}"),
    re.compile(r"^[A-Za-z0-9_\-]{40,}$"),
    re.compile(r"^[0-9a-fA-F]{32,}$"),
)
_ENV_NAME_RX = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_LABEL_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,63}$")
_MODEL_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,159}$")
_HOST_RX = re.compile(r"^[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?$")

SEED_MANIFEST: dict[str, Any] = {
    "schema": SCHEMA,
    "probe_max_age_s": DEFAULT_PROBE_MAX_AGE_S,
    "models_cache_max_age_s": DEFAULT_MODELS_CACHE_MAX_AGE_S,
    "decision_ttl_s": DEFAULT_DECISION_TTL_S,
    "endpoints": [
        {
            "label": "local-qwen-coder",
            "kind": "local",
            "transport": "loopback_http",
            "endpoint_url": "http://127.0.0.1:8080/v1",
            "model_id": "qwen3-coder-30b-a3b",
            "cost_class": "local_free",
            "runtime": "llama.cpp",
            "bounds": {"max_tokens": 4096, "context_limit": 32768, "max_loops": 1},
            "fallbacks": [],
            "description": "Local llama.cpp OpenAI-compatible server (loopback only).",
        },
        {
            "label": "kilo-auto-free",
            "kind": "external_free",
            "transport": "openai_compatible_http",
            "endpoint_url": "https://api.kilo.ai/api/gateway",
            "model_id": "kilo-auto/free",
            "cost_class": "external_free",
            "allowed_hosts": ["api.kilo.ai"],
            "privacy_label": "external, may-train",
            "bounds": {"max_tokens": 4096, "context_limit": 256000, "max_loops": 1},
            "fallbacks": ["local-qwen-coder"],
            "description": "Kilo Gateway Auto Free (kilo-auto/free). Rotating free pool discovered live via isFree=true; rate limits unknown-until-observed (not OpenRouter's 50/day).",
        },
        {
            "label": "openrouter-free",
            "kind": "external_free",
            "transport": "openai_compatible_http",
            "endpoint_url": "https://openrouter.ai/api/v1",
            "model_id": "openrouter/free",
            "cost_class": "external_free",
            "api_key_env": "OPENROUTER_API_KEY",
            "allowed_hosts": ["openrouter.ai"],
            "privacy_label": "external, may-train",
            "bounds": {"max_tokens": 4096, "context_limit": 131072, "max_loops": 1},
            "fallbacks": ["local-qwen-coder"],
            "description": "OpenRouter free tier (separate from Kilo Auto Free; 20/min, 50/day, key required). model_id is a router alias; free rosters churn, so discover live.",
        },
        {
            "label": "executor-escalation",
            "kind": "cap_metered",
            "transport": "openai_compatible_http",
            "endpoint_url": "https://api.executor.example/v1",
            "model_id": "unconfigured",
            "cost_class": "cap_metered",
            "allowed_hosts": ["api.executor.example"],
            "bounds": {"max_tokens": 4096, "context_limit": 64000, "max_loops": 1},
            "fallbacks": [],
            "description": "Cap-metered executor tier: manual escalation only, no live call path from this bench.",
        },
    ],
}


def utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", raw):
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_strict_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def is_strict_bool(v: Any) -> bool:
    return isinstance(v, bool)


def gateway_identity(ep: dict[str, Any]) -> str:
    """Return canonical gateway identity so Kilo and OpenRouter runs are never misattributed."""
    kind = ep.get("kind")
    if kind == "local":
        return "local"
    if kind == "cap_metered":
        return "cap_metered"
    host = str(ep.get("host") or "").lower()
    if not host and isinstance(ep.get("endpoint_url"), str):
        host = (urlsplit(ep["endpoint_url"]).hostname or "").lower()
    if host == "api.kilo.ai":
        return "kilo"
    if host == "openrouter.ai":
        return "openrouter"
    return host or str(ep.get("label") or "unknown")


def is_kilo_gateway(ep: dict[str, Any]) -> bool:
    return gateway_identity(ep) == "kilo"


def is_free_model_id(model_id: Any) -> bool:
    """A model id is free-shaped iff it ends in ``:free``, is ``openrouter/free``, or is ``kilo-auto/free``."""
    return isinstance(model_id, str) and (
        model_id.endswith(":free") or model_id in ("openrouter/free", "kilo-auto/free")
    )


def is_model_allowed_on_endpoint(
    ep: dict[str, Any],
    model_id: Any,
    *,
    discovered_ids: set[str] | frozenset[str] | None = None,
) -> tuple[bool, str]:
    """Enforce strict gateway-to-model binding and free-lane roster admission.

    On Kilo free lane: ``openrouter/free`` is refused (cross-gateway). Only ``kilo-auto/free``
    (router alias) or an **exact** member of the fresh discovered ``isFree=true`` roster is
    admitted. Unknown/undiscovered/empty rosters refuse (never default-allow).
    """
    if not isinstance(model_id, str) or not model_id.strip():
        return False, "invalid_model_id"
    if model_id != model_id.strip():
        return False, "invalid_model_id"
    gw = gateway_identity(ep)
    if gw == "kilo":
        if model_id == "openrouter/free":
            return False, "model_gateway_mismatch"
        if model_id == "kilo-auto/free":
            return True, "ok"
        if discovered_ids is None or model_id not in discovered_ids:
            return False, "model_not_in_discovered_roster"
        return True, "ok"
    if gw == "openrouter":
        if model_id == "kilo-auto/free":
            return False, "model_gateway_mismatch"
        if not is_free_model_id(model_id):
            return False, "paid_model_on_free_endpoint"
        if discovered_ids is not None and model_id != "openrouter/free" and model_id not in discovered_ids:
            return False, "model_not_in_discovered_roster"
        return True, "ok"
    if ep.get("kind") == "external_free":
        if model_id == "kilo-auto/free":
            return False, "model_gateway_mismatch"
        if not is_free_model_id(model_id):
            return False, "paid_model_on_free_endpoint"
    return True, "ok"


def looks_like_secret_value(value: str) -> bool:
    return any(rx.search(value) for rx in _KEY_SHAPED_VALUE_RXS)


def _scan_for_secrets(node: Any, path: str) -> str | None:
    """Return the *path* (never the value) of the first key-shaped literal or secret-named key."""
    if isinstance(node, dict):
        for k, v in node.items():
            kp = f"{path}.{k}"
            if isinstance(k, str) and k != "api_key_env" and _SECRET_KEY_NAME_RX.search(k):
                return kp
            hit = _scan_for_secrets(v, kp)
            if hit:
                return hit
    elif isinstance(node, list):
        for i, v in enumerate(node):
            hit = _scan_for_secrets(v, f"{path}[{i}]")
            if hit:
                return hit
    elif isinstance(node, str) and looks_like_secret_value(node):
        return path
    return None


def _refuse(label: str, code: str, detail: str = "") -> dict[str, Any]:
    return {"label": label, "reason_code": code, "detail": detail}


def _validate_endpoint(raw: Any, idx: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return (endpoint, refusal). Exactly one is non-None."""
    label_hint = f"endpoints[{idx}]"
    if not isinstance(raw, dict):
        return None, _refuse(label_hint, "endpoint_not_object")
    secret_path = _scan_for_secrets(raw, label_hint)
    raw_label = raw.get("label")
    label = raw_label if isinstance(raw_label, str) and _LABEL_RX.match(raw_label) else None
    if secret_path:  # a key in `label` itself must never be echoed as the name
        return None, _refuse(label if label and secret_path != f"{label_hint}.label" else label_hint, "literal_secret_refused", f"key-shaped value or secret-named key at {secret_path}")
    name = label or label_hint
    flip = sorted(k for k in raw if k in _POLICY_FLIP_KEYS)
    if flip:
        return None, _refuse(name, "policy_flip_key_refused", ",".join(flip))
    unknown = sorted(str(k) for k in raw if k not in _KNOWN_ENDPOINT_KEYS)
    if unknown:
        return None, _refuse(name, "unknown_key_refused", ",".join(unknown))
    if label is None:
        return None, _refuse(name, "invalid_label")
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in VALID_KINDS:
        return None, _refuse(name, "invalid_kind")
    transport = raw.get("transport")
    if not isinstance(transport, str) or transport not in VALID_TRANSPORTS:
        return None, _refuse(name, "invalid_transport")
    if (kind == "local") != (transport == "loopback_http"):
        return None, _refuse(name, "kind_transport_mismatch")
    cost = raw.get("cost_class")
    if cost != VALID_COST_CLASS[kind]:
        return None, _refuse(name, "cost_class_mismatch", f"{kind} requires {VALID_COST_CLASS[kind]}")
    url = raw.get("endpoint_url")
    if not isinstance(url, str) or not url.strip():
        return None, _refuse(name, "missing_endpoint_url")
    url = url.strip().rstrip("/")
    allowed_raw = raw.get("allowed_hosts")
    allowed: list[str] = []
    if allowed_raw is not None:
        if not isinstance(allowed_raw, list) or not all(isinstance(h, str) and _HOST_RX.match(h.lower()) for h in allowed_raw):
            return None, _refuse(name, "invalid_allowed_hosts")
        allowed = sorted({h.lower() for h in allowed_raw})
    if kind == "local":
        policy = HostPolicy("loopback")
    else:
        if not allowed:
            return None, _refuse(name, "empty_host_allowlist")
        policy = HostPolicy("external", frozenset(allowed))
    host, perr = check_url_policy(url, policy)
    if perr is not None or host is None:
        return None, _refuse(name, f"url_{perr}")
    model_id = raw.get("model_id")
    if model_id is not None and (not isinstance(model_id, str) or not _MODEL_ID_RX.match(model_id)):
        return None, _refuse(name, "invalid_model_id")
    if kind == "external_free" and model_id is not None:
        ok_m, m_err = is_model_allowed_on_endpoint(
            {"kind": kind, "host": host, "endpoint_url": url, "label": label}, model_id
        )
        if not ok_m:
            return None, _refuse(name, m_err)
    env_name = raw.get("api_key_env")
    if env_name is not None and (not isinstance(env_name, str) or not _ENV_NAME_RX.match(env_name) or looks_like_secret_value(env_name)):
        return None, _refuse(name, "invalid_api_key_env")
    raw_bounds = raw.get("bounds")
    if not isinstance(raw_bounds, dict) or not raw_bounds:
        return None, _refuse(name, "missing_or_empty_bounds")
    bounds: dict[str, int] = {}
    for bk, bv in raw_bounds.items():
        if bk not in _KNOWN_BOUND_KEYS:
            return None, _refuse(name, "unknown_bound_key", str(bk))
        if not is_strict_int(bv) or bv <= 0:
            return None, _refuse(name, "invalid_bound_value", str(bk))
        bounds[bk] = bv
    for req_key in ("max_tokens", "context_limit"):
        if req_key not in bounds:
            return None, _refuse(name, "missing_bound", req_key)
    bounds.setdefault("max_loops", 1)
    fb_raw = raw.get("fallbacks", [])
    if not isinstance(fb_raw, list) or not all(isinstance(f, str) and _LABEL_RX.match(f) for f in fb_raw):
        return None, _refuse(name, "invalid_fallbacks")
    priv = raw.get("privacy_label")
    if priv is not None and not isinstance(priv, str):
        return None, _refuse(name, "invalid_privacy_label")
    if kind == "external_free":
        priv = priv or "external, may-train"
    desc = raw.get("description")
    if desc is not None and not isinstance(desc, str):
        return None, _refuse(name, "invalid_description")
    return {
        "label": label,
        "kind": kind,
        "transport": transport,
        "endpoint_url": url,
        "host": host,
        "model_id": model_id,
        "cost_class": cost,
        "api_key_env": env_name,
        "allowed_hosts": allowed,
        "privacy_label": priv,
        "may_train": kind == "external_free",
        "bounds": bounds,
        "fallbacks": list(fb_raw),
        "description": desc or "",
        "runtime": raw.get("runtime") if isinstance(raw.get("runtime"), str) else None,
    }, None


def load_registry_manifest(raw: Any) -> dict[str, Any]:
    """Validate a declaration manifest into ``{endpoints, refused, settings}``. Per-endpoint problems refuse that endpoint."""
    if not isinstance(raw, dict):
        raise ComposeFailure("malformed", "Model endpoint manifest root must be a JSON object", operation="model_registry")
    secret_path = _scan_for_secrets({k: v for k, v in raw.items() if k != "endpoints"}, "manifest")
    if secret_path:
        raise ComposeFailure("access", f"Literal key-shaped value refused in manifest at {secret_path}", operation="model_registry")
    unknown = sorted(str(k) for k in raw if k not in _KNOWN_MANIFEST_KEYS)
    if unknown:
        raise ComposeFailure("malformed", f"Unknown manifest keys refused: {','.join(unknown)}", operation="model_registry")
    if raw.get("schema") != SCHEMA:
        raise ComposeFailure("malformed", f"Manifest schema must be {SCHEMA!r}", operation="model_registry")
    settings: dict[str, int] = {}
    for key, default in (("probe_max_age_s", DEFAULT_PROBE_MAX_AGE_S), ("models_cache_max_age_s", DEFAULT_MODELS_CACHE_MAX_AGE_S), ("decision_ttl_s", DEFAULT_DECISION_TTL_S)):
        v = raw.get(key, default)
        if not is_strict_int(v) or v <= 0:
            raise ComposeFailure("malformed", f"{key} must be a strict positive int", operation="model_registry")
        settings[key] = v
    eps_raw = raw.get("endpoints", [])
    if not isinstance(eps_raw, list):
        raise ComposeFailure("malformed", "endpoints must be a list", operation="model_registry")
    if len(eps_raw) > MAX_DECLARED_ENDPOINTS:
        raise ComposeFailure("malformed", f"At most {MAX_DECLARED_ENDPOINTS} endpoints may be declared", operation="model_registry")
    endpoints: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, e in enumerate(eps_raw):
        ep, refusal = _validate_endpoint(e, i)
        if refusal is not None:
            refused.append(refusal)
        elif ep is not None:
            if ep["label"] in seen:
                refused.append(_refuse(ep["label"], "duplicate_label"))
                continue
            seen.add(ep["label"])
            endpoints.append(ep)
    # Fallback integrity: free endpoints may only fall back to free endpoints; labels must be declared.
    by_label = {ep["label"]: ep for ep in endpoints}
    kept: list[dict[str, Any]] = []
    for ep in endpoints:
        bad: dict[str, Any] | None = None
        for fb in ep["fallbacks"]:
            fb_ep = by_label.get(fb)
            if fb_ep is None:
                bad = _refuse(ep["label"], "undeclared_fallback", fb)
            elif fb == ep["label"]:
                bad = _refuse(ep["label"], "self_fallback", fb)
            elif ep["kind"] in ("external_free", "local") and fb_ep["kind"] == "cap_metered":
                bad = _refuse(ep["label"], "paid_fallback_on_free_endpoint", fb)
            if bad:
                break
        if bad:
            refused.append(bad)
        else:
            kept.append(ep)
    return {"schema": SCHEMA, "endpoints": kept, "refused": refused, "settings": settings}


def load_registry(workspace_root: str | Path, *, manifest_path: str | Path | None = None, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Load declarations from ``manifest_path`` / ``COMPOSE_MODEL_ENDPOINTS`` / workspace file, else the generic seed."""
    environ = os.environ if env is None else env
    chosen = manifest_path or environ.get("COMPOSE_MODEL_ENDPOINTS") or None
    source = "seed"
    if chosen is None:
        candidate = Path(workspace_root) / "model_chat_endpoints.json"
        chosen = candidate if candidate.is_file() else None
    if chosen is None:
        raw: Any = json.loads(json.dumps(SEED_MANIFEST))
    else:
        p = Path(chosen)
        if not p.is_file():
            raise ComposeFailure("access", f"Model endpoint manifest not found: {p.name}", operation="model_registry")
        if p.stat().st_size > MAX_MANIFEST_BYTES:
            raise ComposeFailure("selection", "Model endpoint manifest too large", operation="model_registry")
        try:
            raw = json.loads(p.read_text(encoding="utf-8"), parse_constant=lambda t: (_ for _ in ()).throw(ValueError(t)))
        except (UnicodeDecodeError, ValueError):
            raise ComposeFailure("malformed", "Model endpoint manifest is not valid JSON", operation="model_registry") from None
        source = p.name
    reg = load_registry_manifest(raw)
    reg["source"] = source
    return reg


def read_api_key(ep: dict[str, Any], env: dict[str, str] | None = None) -> str | None:
    """Read the endpoint's key from the environment at call time. Returns None when unset/blank."""
    name = ep.get("api_key_env")
    if not name:
        return None
    val = (os.environ if env is None else env).get(name)
    if not isinstance(val, str) or not val.strip():
        return None
    return val.strip()


def key_state(ep: dict[str, Any], env: dict[str, str] | None = None) -> str:
    """``not_required`` | ``configured`` | ``missing`` (never reveals the key)."""
    if not ep.get("api_key_env"):
        return "not_required"
    return "configured" if read_api_key(ep, env) else "missing"


def endpoint_policy(ep: dict[str, Any]) -> HostPolicy:
    return HostPolicy("loopback") if ep["kind"] == "local" else HostPolicy("external", frozenset(ep["allowed_hosts"]))


def callable_state(ep: dict[str, Any], env: dict[str, str] | None = None) -> dict[str, Any]:
    """Whether the bench can call this endpoint at all (ignores health)."""
    if ep["kind"] == "cap_metered":
        return {"callable": False, "mode": "manual_escalation", "reason_code": "cap_metered_no_live_path"}
    ks = key_state(ep, env)
    if ks == "missing":
        return {"callable": False, "mode": "key_missing", "reason_code": "key_missing"}
    if ep["kind"] == "external_free" and not ep.get("model_id"):
        return {"callable": False, "mode": "model_unset", "reason_code": "model_id_unset"}
    return {"callable": True, "mode": "live", "reason_code": "ok"}


# --------------------------------------------------------------------------- probes


def _base_root(ep: dict[str, Any]) -> str:
    parts = urlsplit(ep["endpoint_url"])
    return f"{parts.scheme}://{parts.netloc}"


def probe_endpoint(ep: dict[str, Any], transport: Transport = http_request, *, now: datetime | None = None) -> dict[str, Any]:
    """Probe one endpoint. Local: ``GET /health`` + ``GET /v1/models``; external: ``GET <base>/models`` (no key, no completion)."""
    t_now = now or datetime.now(timezone.utc)
    policy = endpoint_policy(ep)
    base = {"label": ep["label"], "probed_at_utc": utc_iso(t_now)}
    if ep["kind"] == "cap_metered":
        return {**base, "status": "unknown", "reason": "cap_metered_not_probed", "latency_ms": None}
    checks: list[tuple[str, HttpResult]] = []
    if ep["kind"] == "local":
        checks.append(("health", transport(HttpRequest(f"{_base_root(ep)}/health", policy, timeout_s=PROBE_TIMEOUT_S, max_bytes=64 * 1024))))
    models = transport(HttpRequest(f"{ep['endpoint_url']}/models", policy, timeout_s=PROBE_TIMEOUT_S, max_bytes=MODELS_MAX_BYTES))
    checks.append(("models", models))
    latency_ms = int(sum(r.elapsed_s for _, r in checks) * 1000)
    for name, res in checks:
        if res.status == 429:
            return {**base, "status": "degraded", "reason": "rate_limited", "latency_ms": latency_ms, "retry_after_s": _retry_after(res)}
        if res.error is not None:
            return {**base, "status": "unreachable" if res.error in ("connect_failed", "dns_failure", "timeout", "transport_error") else "unknown",
                    "reason": f"{name}_{res.error}", "latency_ms": latency_ms}
        if res.status is None or not (200 <= res.status < 300):
            return {**base, "status": "unreachable" if (res.status or 0) >= 500 else "degraded", "reason": f"{name}_http_{res.status}", "latency_ms": latency_ms}
    body, perr = parse_json_body(models)
    if perr is not None or not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return {**base, "status": "unknown", "reason": "models_unparseable", "latency_ms": latency_ms}
    return {**base, "status": "healthy", "reason": "ok", "latency_ms": latency_ms}


def _retry_after(res: HttpResult) -> int | None:
    raw = res.headers.get("retry-after")
    if raw is None:
        return None
    try:
        v = int(raw.strip())
    except ValueError:
        return None
    return v if 0 <= v <= 86400 else None


def evaluate_probe(probe: Any, *, now: datetime, max_age_s: int) -> dict[str, Any]:
    """Age/shape-check a stored probe. Stale, future-dated, malformed or non-strict probes are ``unknown``."""
    if not isinstance(probe, dict):
        return {"status": "unknown", "reason": "no_probe", "probed_at_utc": None, "age_s": None}
    status = probe.get("status")
    at = parse_utc(probe.get("probed_at_utc"))
    if not isinstance(status, str) or status not in HEALTH_STATUSES or at is None:
        return {"status": "unknown", "reason": "malformed_probe", "probed_at_utc": None, "age_s": None}
    age = (now - at).total_seconds()
    if age < -FUTURE_SKEW_S:
        return {"status": "unknown", "reason": "probe_future_dated", "probed_at_utc": probe["probed_at_utc"], "age_s": round(age, 1)}
    if age > max_age_s:
        return {"status": "unknown", "reason": "probe_stale", "probed_at_utc": probe["probed_at_utc"], "age_s": round(age, 1)}
    return {"status": status, "reason": str(probe.get("reason") or ""), "probed_at_utc": probe["probed_at_utc"], "age_s": round(max(age, 0.0), 1),
            "latency_ms": probe.get("latency_ms"), "retry_after_s": probe.get("retry_after_s")}


class ProbeStore:
    """In-memory probe + discovered-model + budget cache (per dashboard session)."""

    def __init__(self) -> None:
        self.probes: dict[str, dict[str, Any]] = {}
        self.models: dict[str, dict[str, Any]] = {}
        self.budgets: dict[str, dict[str, Any]] = {}


def get_probe(store: ProbeStore, ep: dict[str, Any], transport: Transport, *, now: datetime, max_age_s: int, refresh: bool = False) -> dict[str, Any]:
    cached = store.probes.get(ep["label"])
    if not refresh and cached is not None:
        ev = evaluate_probe(cached, now=now, max_age_s=max_age_s)
        if ev["reason"] not in ("probe_stale", "probe_future_dated", "malformed_probe", "no_probe"):
            return {**ev, "source": "cache"}
    fresh = probe_endpoint(ep, transport, now=now)
    store.probes[ep["label"]] = fresh
    return {**evaluate_probe(fresh, now=now, max_age_s=max_age_s), "source": "live"}


# --------------------------------------------------------------------------- discovery


def _price_is_zero(v: Any) -> bool:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return math.isfinite(f) and f == 0.0


ROUTER_MODEL_IDS: frozenset[str] = frozenset({"kilo-auto/free", "openrouter/free"})


def discovered_allowed_ids(disc: dict[str, Any] | None) -> set[str]:
    """Return admitted ids + RE-VALIDATED declared aliases from a discovery cache record.

    Never trusts cached aliases verbatim: re-runs collision exclusion against all real ids
    in the cache (plus ``all_catalog_ids`` if present), ``ROUTER_MODEL_IDS``, and cross-row
    shared aliases.
    """
    if not isinstance(disc, dict):
        return set()
    rows = disc.get("models")
    if not isinstance(rows, list):
        return set()
    real_ids: set[str] = set()
    extra_catalog_ids = disc.get("all_catalog_ids")
    if isinstance(extra_catalog_ids, (list, set, frozenset)):
        real_ids.update(x for x in extra_catalog_ids if isinstance(x, str) and x)
    alias_owners: dict[str, set[str]] = {}
    for m in rows:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not _MODEL_ID_RX.match(m["id"]):
            continue
        mid = m["id"]
        real_ids.add(mid)
        aliases = m.get("aliases")
        if isinstance(aliases, list):
            for al in aliases:
                if isinstance(al, str) and _MODEL_ID_RX.match(al) and al != mid:
                    alias_owners.setdefault(al, set()).add(mid)
    blocked_aliases = {al for al, owners in alias_owners.items() if len(owners) > 1} | real_ids | set(ROUTER_MODEL_IDS)
    allowed: set[str] = set()
    for m in rows:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not _MODEL_ID_RX.match(m["id"]):
            continue
        mid = m["id"]
        allowed.add(mid)
        aliases = m.get("aliases")
        if isinstance(aliases, list):
            for al in aliases:
                if isinstance(al, str) and _MODEL_ID_RX.match(al) and al != mid and al not in blocked_aliases:
                    allowed.add(al)
    return allowed


def filter_free_models(payload: Any, *, gateway: str = "openrouter") -> list[dict[str, Any]]:
    """Discover free models for a gateway.

    For Kilo Gateway (``gateway == "kilo"``): ONLY rows with strict ``isFree is True`` are admitted.
    ``:free`` suffix matching is NEVER used (pool members exist without it) and price-0 with
    ``isFree != True`` is NEVER admitted.

    For OpenRouter / other gateways: id ends with ``:free``, is ``openrouter/free``, or both
    prompt/completion prices are exactly zero (never admitting ``kilo-auto/free``).
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return []
    # For Kilo, detect duplicate rows disagreeing on strict isFree=True and exclude them (fail closed).
    # Also derive declared catalog ``aliases`` (never suffix guessing); any alias colliding with
    # another model's real id (paid or free), a router id, or another row's alias is excluded.
    kilo_conflicts: set[str] = set()
    all_real_ids: set[str] = set()
    alias_owners: dict[str, set[str]] = {}
    if gateway == "kilo":
        kilo_flags: dict[str, set[bool]] = {}
        for m in payload["data"]:
            if isinstance(m, dict) and isinstance(m.get("id"), str) and _MODEL_ID_RX.match(m["id"]):
                mid = m["id"]
                all_real_ids.add(mid)
                kilo_flags.setdefault(mid, set()).add(m.get("isFree") is True)
                aliases = m.get("aliases")
                if isinstance(aliases, list):
                    for al in aliases:
                        if isinstance(al, str) and _MODEL_ID_RX.match(al) and al != mid:
                            alias_owners.setdefault(al, set()).add(mid)
        kilo_conflicts = {mid for mid, vals in kilo_flags.items() if len(vals) > 1}
    colliding_aliases = {al for al, owners in alias_owners.items() if len(owners) > 1} | all_real_ids | set(ROUTER_MODEL_IDS)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in payload["data"]:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not _MODEL_ID_RX.match(m["id"]):
            continue
        mid = m["id"]
        if mid in seen or mid in kilo_conflicts:
            continue
        if gateway == "kilo":
            if m.get("isFree") is not True:
                continue
            is_free_flag: bool | None = True
        else:
            if mid == "kilo-auto/free":
                continue
            pricing = m.get("pricing")
            zero = (
                isinstance(pricing, dict)
                and "prompt" in pricing
                and "completion" in pricing
                and _price_is_zero(pricing["prompt"])
                and _price_is_zero(pricing["completion"])
            )
            if not (mid.endswith(":free") or mid == "openrouter/free" or zero):
                continue
            is_free_flag = m.get("isFree") if isinstance(m.get("isFree"), bool) else None
        seen.add(mid)
        ctx = m.get("context_length")
        entry: dict[str, Any] = {
            "id": mid,
            "context_length": ctx if is_strict_int(ctx) and ctx > 0 else None,
            "free_by_suffix": mid.endswith(":free"),
            "is_free_flag": is_free_flag,
            "may_train": True,
        }
        if gateway == "kilo" and isinstance(m.get("aliases"), list):
            safe_aliases = sorted(
                {
                    al
                    for al in m["aliases"]
                    if isinstance(al, str) and _MODEL_ID_RX.match(al) and al != mid and al not in colliding_aliases
                }
            )
            if safe_aliases:
                entry["aliases"] = safe_aliases
        out.append(entry)
    return sorted(out, key=lambda r: r["id"])


def discover_free_models(store: ProbeStore, ep: dict[str, Any], transport: Transport, *, now: datetime, max_age_s: int, refresh: bool = False) -> dict[str, Any]:
    """Return the discovered-free-model cache view with timestamp, age and stale flag (never presented as current when stale)."""
    if ep["kind"] != "external_free":
        return {"label": ep["label"], "supported": False, "models": [], "stale": True, "fetched_at_utc": None, "age_s": None, "error": "not_external_free"}
    cached = store.models.get(ep["label"])
    cache_age = None
    if cached is not None:
        fetched = parse_utc(cached["fetched_at_utc"])
        cache_age = (now - fetched).total_seconds() if fetched else None
    need = refresh or cached is None or cache_age is None or cache_age > max_age_s or cache_age < -FUTURE_SKEW_S
    error: str | None = None
    if need:
        res = transport(HttpRequest(f"{ep['endpoint_url']}/models", endpoint_policy(ep), timeout_s=PROBE_TIMEOUT_S, max_bytes=MODELS_MAX_BYTES))
        body, perr = parse_json_body(res)
        if res.status == 429:
            error = "rate_limited"
        elif res.error is not None:
            error = res.error
        elif res.status is None or not (200 <= res.status < 300):
            error = f"http_{res.status}"
        elif perr is not None:
            error = perr
        else:
            models = filter_free_models(body, gateway=gateway_identity(ep))
            store.models[ep["label"]] = {"fetched_at_utc": utc_iso(now), "models": models}
            cached = store.models[ep["label"]]
    if cached is None:
        return {"label": ep["label"], "supported": True, "models": [], "stale": True, "fetched_at_utc": None, "age_s": None, "error": error or "never_fetched"}
    fetched = parse_utc(cached["fetched_at_utc"])
    age = (now - fetched).total_seconds() if fetched else None
    stale = age is None or age > max_age_s or age < -FUTURE_SKEW_S
    return {"label": ep["label"], "supported": True, "models": cached["models"], "stale": stale, "fetched_at_utc": cached["fetched_at_utc"],
            "age_s": None if age is None else round(max(age, 0.0), 1), "error": error, "max_age_s": max_age_s}


# --------------------------------------------------------------------------- daily budget


def parse_free_budget(payload: Any) -> dict[str, Any]:
    """Extract ``free_model_daily_requests`` used/limit/remaining; anything else is ``unknown`` (never invented)."""
    node = None
    if isinstance(payload, dict):
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        node = data.get("free_model_daily_requests") if isinstance(data, dict) else None
    if not isinstance(node, dict):
        return {"status": "unknown", "reason": "budget_field_absent", "used": None, "limit": None, "remaining": None}
    vals = {k: node.get(k) for k in ("used", "limit", "remaining") if k in node}
    if any(not (is_strict_int(v) and v >= 0) for v in vals.values()):
        return {"status": "unknown", "reason": "budget_fields_unusable", "used": None, "limit": None, "remaining": None}
    ints = dict(vals)
    if "limit" not in ints or len(ints) < 2:
        return {"status": "unknown", "reason": "budget_fields_unusable", "used": None, "limit": None, "remaining": None}
    limit = ints["limit"]
    used = ints.get("used", limit - ints["remaining"] if "remaining" in ints else None)
    remaining = ints.get("remaining", limit - used if used is not None else None)
    if used is None or remaining is None or used + remaining != limit:
        return {"status": "unknown", "reason": "budget_fields_inconsistent", "used": None, "limit": None, "remaining": None}
    return {"status": "known", "reason": "ok", "used": used, "limit": limit, "remaining": remaining}


def fetch_free_budget(store: ProbeStore, ep: dict[str, Any], transport: Transport, *, now: datetime, env: dict[str, str] | None = None,
                      max_age_s: int = 60, refresh: bool = False) -> dict[str, Any]:
    if ep["kind"] != "external_free":
        return {"status": "unknown", "reason": "not_external_free", "used": None, "limit": None, "remaining": None}
    if is_kilo_gateway(ep):
        # Kilo free-lane rate limits are unknown-until-observed (NOT OpenRouter's 50/day).
        return {"status": "unknown", "reason": "kilo_limits_unknown_until_observed", "used": None, "limit": None, "remaining": None, "as_of_utc": utc_iso(now)}
    cached = store.budgets.get(ep["label"])
    if cached and not refresh:
        at = parse_utc(cached.get("as_of_utc"))
        if at and 0 <= (now - at).total_seconds() <= max_age_s:
            return {**cached, "source": "cache"}
    key = read_api_key(ep, env)
    if key is None:
        return {"status": "unknown", "reason": "key_missing", "used": None, "limit": None, "remaining": None}
    res = transport(HttpRequest(f"{ep['endpoint_url']}/key", endpoint_policy(ep), headers={"Authorization": f"Bearer {key}"}, timeout_s=PROBE_TIMEOUT_S, max_bytes=256 * 1024))
    body, perr = parse_json_body(res)
    if res.status == 429:
        out = {"status": "unknown", "reason": "rate_limited", "used": None, "limit": None, "remaining": None}
    elif res.error is not None:
        out = {"status": "unknown", "reason": res.error, "used": None, "limit": None, "remaining": None}
    elif res.status is None or not (200 <= res.status < 300):
        out = {"status": "unknown", "reason": f"http_{res.status}", "used": None, "limit": None, "remaining": None}
    elif perr is not None:
        out = {"status": "unknown", "reason": perr, "used": None, "limit": None, "remaining": None}
    else:
        out = parse_free_budget(body)
    out["as_of_utc"] = utc_iso(now)
    store.budgets[ep["label"]] = out
    return {**out, "source": "live"}


def decrement_local_budget(store: ProbeStore, label: str, *, now: datetime) -> None:
    """Failed or successful calls both count against the free cap: reflect a call locally until the next live refresh."""
    b = store.budgets.get(label)
    if not b or b.get("status") != "known":
        return
    if b["remaining"] > 0:
        b["used"] += 1
        b["remaining"] -= 1
    b["as_of_utc"] = b.get("as_of_utc") or utc_iso(now)
    b["local_adjusted"] = True


def expiry_from(now: datetime, ttl_s: int) -> str:
    return utc_iso(now + timedelta(seconds=ttl_s))


Clock = Callable[[], datetime]
