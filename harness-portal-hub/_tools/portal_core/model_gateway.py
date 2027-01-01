"""Pure-stdlib, quota-aware model gateway router & receipt-bound ledger debit seam.

Declares multiple model endpoints (frontier planner, fast executor, local looped model)
behind one typed port (`portal_core.model_gateway/1`) with quota-aware routing bound
to the fleet budget ledger (`gov_core.budget_ledger` shape).

Design invariants:
- No live network inference calls in this module; endpoints are declared inert data.
- Local looped models (`llama.cpp`-style) declare startup-bound loop counts (1..4,
  default 2); changing loop count requires restart or a second instance.
- Unknown budget, unknown spend, and unknown/stale health remain `unknown` / `null`
  and are never assumed available, free, or zero.
- Empty/missing/null endpoint lists default-deny all routing.
- Every routing decision and completion debit is sealed with an unkeyed SHA-256
  checksum (`mgrd:<sha256>`) and cross-checked on re-derivation; replayed IDs,
  forged/inconsistent seals, expired decisions, and wrong task/target are rejected.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import math
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import unquote, urlsplit

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex, utc_now_iso
from .pipeline import export_kg_triples

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "policy_compile.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.policy_compile import (  # noqa: E402
    PolicyCompileFailure,
    verify_compiled_policy,
)
from _compose.model_fingerprint import (  # noqa: E402
    FingerprintFailure,
    evaluate_model_fingerprint,
    gateway_fingerprint_fields,
)
from _compose.time_window import (  # noqa: E402
    TimeWindowFailure,
    create_pause_state,
    evaluate_time_window,
    parse_aware_iso_timestamp,
    verify_time_window_bound,
)

MODEL_GATEWAY_PORT_SCHEMA = "portal_core.model_gateway/1"
MODEL_ROUTING_DECISION_SCHEMA = "portal_core.model_routing_decision/1"
MODEL_GATEWAY_REPORT_SCHEMA = "portal_core.model_gateway_pipeline_report/1"
MODEL_DEBIT_SCHEMA = "portal_core.model_completion_debit/1"
ROUTING_SEAL_PREFIX = "mgrd:"

VALID_TASK_CLASSES = frozenset({"plan", "execute", "check", "triage", "hard-reasoning"})
VALID_ENDPOINT_KINDS = frozenset({"frontier", "executor", "local", "external_free"})
VALID_COST_CLASSES = frozenset({"cap_metered", "local_free", "external_free"})
# Kinds whose endpoints are remote https hosts (SSRF-checked identically).
_REMOTE_KINDS = frozenset({"frontier", "executor", "external_free"})
# Cost classes that may appear in a free endpoint's fallback chain (never paid/cap-metered).
_FREE_COST_CLASSES = frozenset({"local_free", "external_free"})
VALID_TRANSPORTS = frozenset({"openai_compatible_http", "loopback_http", "declared_api"})
VALID_HEALTH_STATUSES = frozenset({"healthy", "degraded", "unreachable", "unknown"})
VALID_SPEND_COVERAGE = frozenset({"complete", "partial", "unknown"})
VALID_LOOP_CONTROL_MODES = frozenset({"startup_bound", "fixed", "per_request"})

MIN_LOOP_COUNT = 1
MAX_LOOP_COUNT = 4
DEFAULT_LOCAL_LOOP_COUNT = 2
DEFAULT_PROBE_MAX_AGE_S = 300
DEFAULT_DECISION_TTL_S = 300
MIN_STEP_BUDGET = 1
MAX_STEP_BUDGET = 10_000
DEFAULT_STEP_SOFT_WARN = 0.8
MAX_STEP_SOFT_WARN = 0.95

_TASK_KIND_PREFERENCE: dict[str, tuple[str, ...]] = {
    "plan": ("frontier", "executor", "local"),
    "hard-reasoning": ("frontier", "executor", "local"),
    "execute": ("executor", "local", "frontier"),
    "check": ("local", "executor", "frontier"),
    "triage": ("local", "executor", "frontier"),
}

_KNOWN_MANIFEST_KEYS = frozenset({
    "gateway_id",
    "case_id",
    "as_of_utc",
    "probe_max_age_s",
    "decision_ttl_s",
    "allowlist",
    "endpoints",
    "health_probes",
    "budget_state",
    "step_budget",
    "requests",
    "prior_decision_ids",
    "compiled_policy",
    "policy_source",
    "expected_policy_hash",
    "require_compiled_policy",
    "time_window_bound",
    "require_time_window",
    "fingerprint_bank",
    "fingerprint_bank_digest",
    "fingerprint_policy",
    "fingerprint_enforcement",
    "notes",
})
_KNOWN_ENDPOINT_KEYS = frozenset({
    "label",
    "kind",
    "transport",
    "endpoint_url",
    "in_place",
    "vendored",
    "runtime",
    "loop_control",
    "cost_class",
    "bounds",
    "fallbacks",
    "description",
    "claimed_model",
    "fingerprint_record",
    "notes",
    # Declarative chat-bench metadata (inert data; the gateway never reads env or calls out).
    "model_id",
    "api_key_env",
    "allowed_hosts",
    "privacy_label",
})
_KNOWN_BOUND_KEYS = frozenset({
    "max_tokens",
    "max_loops",
    "loop_count",
    "context_limit",
    "max_cost_pct",
})
_KNOWN_HEALTH_KEYS = frozenset({"status", "probed_at_utc", "latency_ms", "error"})
_KNOWN_BUDGET_KEYS = frozenset({
    "scope_type",
    "scope_id",
    "spend_coverage",
    "cap_pct_limit",
    "cap_pct_spent",
    "max_tokens",
    "tokens_spent",
    "max_loops",
    "loops_spent",
})
_KNOWN_REQUEST_KEYS = frozenset({
    "decision_id",
    "task_class",
    "target",
    "preferred_endpoint",
    "requested_tokens",
    "requested_loops",
    "context_tokens",
    "estimated_cap_pct",
    "receipt_digest",
    "allowlist",
    "step_budget",
    "time_window_bound",
    "as_of_utc",
    "expires_at_utc",
})
_KNOWN_STEP_BUDGET_KEYS = frozenset({
    "max_steps",
    "soft_warn_fraction",
    "steps_used",
})

# Declared mismatch-routing policy. FLOOR: a fingerprint ``mismatch`` ALWAYS blocks routing to that
# endpoint (no level below ``block_mismatch`` exists; "warn"/"off"/unknown values are rejected).
FINGERPRINT_ENFORCEMENT_DEFAULT = "block_mismatch"
_FINGERPRINT_BLOCKED_STATUSES: dict[str, frozenset[str]] = {
    "block_mismatch": frozenset({"mismatch"}),
    "block_mismatch_and_uncertain": frozenset({"mismatch", "uncertain"}),
    "block_unverified": frozenset({"mismatch", "uncertain", "unknown"}),
}
_FINGERPRINT_STATUSES = frozenset({"corroborated", "mismatch", "uncertain", "unknown"})

_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")
_PREFIXED_DIGEST_RX = re.compile(r"^[a-z][a-z0-9_]{1,16}:[0-9a-f]{64}$")
_ISO_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_OBFUSCATED_IP_RX = re.compile(r"^(?:0x[0-9a-fA-F]+|\d+|0[0-7]+\.[0-9.]+)$")
_CONTROL_CHAR_RX = re.compile(r"[\x00-\x1f\x7f]")
_LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})
_STARTUP_BOUND_RUNTIMES = frozenset({"llama.cpp", "llama_cpp", "llamacpp"})

_LIMITATIONS: list[str] = [
    "No live model inference or remote HTTP call path is implemented in this item; OpenAI-compatible and loopback server endpoints are declared inert data only (connections.json conn:fleet-model-gateway performs only non-mutating loopback TCP reachability probing, honestly reporting unreachable when absent like conn:kuku-remote).",
    "Local looped model (llama.cpp-style) loop count (1-4, default 2) is startup-bound on the runtime: the gateway declares the actual runtime bound, and changing loop count requires a restart or a second instance (never pretended to be per-request).",
    "Unknown budget or unknown/stale health stays unknown and is never assumed available or free; unknown spend stays null (never 0, preserving the fleet budget ledger invariant).",
    "Model-identity fingerprint binding is evidence with an interval, never identity by nearest match: decisions carry the endpoint's fingerprint status/bank digest/interval verbatim; a fingerprint mismatch always blocks routing to that endpoint (declared floor, enforcement can only be tightened to block uncertain/unknown); absent/unknown fingerprints stay unknown (absence_claimable=false) and a matching fingerprint never proves no substitution between probes; live probing is out of scope.",
    "Declared residuals: mgrd: routing seals, ev: envelopes, portalb: bundles, and compb: receipts are unkeyed SHA-256 tamper-evident checksums (not keyed cryptographic signatures); cross-process replay persistence beyond declared prior_decision_ids / ledger state is out of scope.",
]


def _is_strict_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _is_valid_digest(raw: Any) -> bool:
    if not isinstance(raw, str):
        return False
    val = raw.strip()
    return bool(_HEX64_RX.match(val) or _PREFIXED_DIGEST_RX.match(val))


def _reject_json_constant(token: str) -> Any:
    raise TargetFailure("malformed", f"Non-finite JSON constant rejected: {token}", operation="model_gateway")


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise TargetFailure("conflict", f"Duplicate JSON key {key!r} rejected", operation="model_gateway")
        out[key] = val
    return out


def _strict_read_json(path: Path, max_bytes: int) -> Any:
    if not path.exists():
        raise TargetFailure("access", f"Missing manifest file: {path.name}", operation="model_gateway", path=str(path))
    if not path.is_file():
        raise TargetFailure("selection", f"Manifest path is not a file: {path.name}", operation="model_gateway", path=str(path))
    if path.stat().st_size > max_bytes:
        raise TargetFailure("selection", f"Manifest exceeds {max_bytes} bytes: {path.name}", operation="model_gateway", path=str(path))
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TargetFailure("malformed", f"Manifest is not valid UTF-8: {exc}", operation="model_gateway") from exc
    try:
        return json.loads(text, parse_constant=_reject_json_constant, object_pairs_hook=_reject_dup_keys)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in manifest: {exc}", operation="model_gateway", format="json") from exc


def _parse_iso_utc(raw: Any) -> tuple[datetime | None, str | None]:
    if raw is None or raw == "":
        return None, "missing_timestamp"
    if not isinstance(raw, str):
        return None, "non_string_timestamp"
    text = raw.strip()
    if _ISO_DT_Z_RX.match(text):
        try:
            return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc), None
        except ValueError:
            return None, "invalid_calendar_date"
    if _ISO_DATE_RX.match(text):
        try:
            return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc), None
        except ValueError:
            return None, "invalid_calendar_date"
    return None, "invalid_iso_format"


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_loop_count(raw: Any, field_name: str) -> int:
    if not _is_strict_int(raw):
        raise TargetFailure("malformed", f"{field_name} must be a strict integer in [{MIN_LOOP_COUNT}, {MAX_LOOP_COUNT}]", operation="model_gateway")
    if raw < MIN_LOOP_COUNT or raw > MAX_LOOP_COUNT:
        raise TargetFailure("malformed", f"{field_name} out of range [{MIN_LOOP_COUNT}, {MAX_LOOP_COUNT}]: {raw}", operation="model_gateway")
    return raw


def _validate_endpoint_url(raw_url: Any, kind: str) -> str:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise TargetFailure("malformed", "endpoint_url must be a non-empty string", operation="model_gateway")
    url = raw_url.strip()
    if _CONTROL_CHAR_RX.search(url) or any(ch.isspace() for ch in url):
        raise TargetFailure("access", "Control characters or whitespace rejected in endpoint_url", operation="model_gateway")
    decoded = unquote(url).lower()
    if ".." in decoded or "..;" in decoded or "\\" in decoded:
        raise TargetFailure("access", f"Path traversal rejected in endpoint_url: {url}", operation="model_gateway")
    try:
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        host_raw = (parsed.hostname or "").strip().lower()
        port = parsed.port
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid endpoint_url {url!r}: {exc}", operation="model_gateway") from exc

    if scheme not in ("http", "https"):
        raise TargetFailure("policy", f"Unsupported scheme {scheme!r} in endpoint_url", operation="model_gateway")
    if not host_raw:
        raise TargetFailure("malformed", f"Missing host in endpoint_url: {url!r}", operation="model_gateway")
    if port is not None and (port <= 0 or port > 65535):
        raise TargetFailure("malformed", f"Invalid port {port} in endpoint_url", operation="model_gateway")
    if parsed.username is not None or parsed.password is not None:
        raise TargetFailure("policy", "Userinfo/credentials forbidden in endpoint_url", operation="model_gateway")
    if parsed.fragment:
        raise TargetFailure("policy", "URL fragment forbidden in endpoint_url", operation="model_gateway")

    # Reject obfuscated decimal / hex / octal IP literals (SSRF guard).
    if _OBFUSCATED_IP_RX.match(host_raw) and ":" not in host_raw:
        raise TargetFailure("policy", f"Obfuscated IP literal rejected in endpoint_url: {host_raw!r}", operation="model_gateway")

    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        ip_obj = ipaddress.ip_address(host_raw)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
    except ValueError:
        ip_obj = None

    if kind == "local":
        is_local = (host_raw in _LOOPBACK_HOSTNAMES) or (ip_obj is not None and ip_obj.is_loopback)
        if not is_local:
            raise TargetFailure("policy", f"Local model endpoint must use loopback host/IP, got {host_raw!r}", operation="model_gateway")
    elif kind in _REMOTE_KINDS:
        if scheme != "https":
            raise TargetFailure("policy", f"Remote {kind} endpoint must use https, got {scheme!r}", operation="model_gateway")
        if host_raw in _LOOPBACK_HOSTNAMES:
            raise TargetFailure("policy", f"Remote {kind} endpoint cannot target loopback host {host_raw!r}", operation="model_gateway")
        if ip_obj is not None and (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise TargetFailure("policy", f"SSRF-blocked non-public IP literal {host_raw!r} for {kind} endpoint", operation="model_gateway")
    return url


def _validate_endpoint_entry(raw: Any, idx: int, unknown_keys: list[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TargetFailure("malformed", f"endpoints[{idx}] must be an object", operation="model_gateway")
    for k in raw:
        if k not in _KNOWN_ENDPOINT_KEYS:
            unknown_keys.append(f"endpoints[{idx}].{k}")

    label = raw.get("label")
    if not isinstance(label, str) or not label.strip():
        raise TargetFailure("malformed", f"endpoints[{idx}].label must be a non-empty string", operation="model_gateway")
    label = label.strip()

    # In-place / non-vendored strict boolean enforcement.
    in_place = raw.get("in_place", True)
    if not _is_strict_bool(in_place) or in_place is not True:
        raise TargetFailure("policy" if _is_strict_bool(in_place) else "malformed", f"endpoints[{idx}].in_place must be strict true", operation="model_gateway")
    vendored = raw.get("vendored", False)
    if not _is_strict_bool(vendored) or vendored is not False:
        raise TargetFailure("policy" if _is_strict_bool(vendored) else "malformed", f"endpoints[{idx}].vendored must be strict false", operation="model_gateway")

    raw_kind = raw.get("kind")
    kind = raw_kind.strip().lower() if isinstance(raw_kind, str) else "unknown"
    kind_valid = kind in VALID_ENDPOINT_KINDS
    if not kind_valid:
        kind = "unknown"

    raw_cost = raw.get("cost_class")
    cost_class = raw_cost.strip().lower() if isinstance(raw_cost, str) else "unknown"
    cost_valid = cost_class in VALID_COST_CLASSES
    if not cost_valid:
        cost_class = "unknown"

    raw_transport = raw.get("transport")
    transport = raw_transport.strip().lower() if isinstance(raw_transport, str) else "unknown"
    if transport not in VALID_TRANSPORTS:
        transport = "unknown"

    url = _validate_endpoint_url(raw.get("endpoint_url"), kind)
    if cost_class == "local_free" and kind != "local":
        raise TargetFailure("policy", "cost_class='local_free' is only permitted for loopback local endpoints", operation="model_gateway")
    if (cost_class == "external_free") != (kind == "external_free"):
        raise TargetFailure("policy", "kind='external_free' and cost_class='external_free' must be declared together", operation="model_gateway")

    runtime = str(raw.get("runtime") or "").strip().lower()
    raw_lc = str(raw.get("loop_control") or ("startup_bound" if kind == "local" else "fixed")).strip().lower()
    claimed_per_request_on_startup_bound = False
    if kind == "local" and (runtime in _STARTUP_BOUND_RUNTIMES or raw_lc == "startup_bound"):
        if raw_lc == "per_request":
            claimed_per_request_on_startup_bound = True
        loop_control = "startup_bound"
    elif raw_lc in VALID_LOOP_CONTROL_MODES:
        loop_control = raw_lc
    else:
        loop_control = "startup_bound" if kind == "local" else "fixed"

    # Bounds validation: missing/null/typo'd key => bounds_status="unknown" (NEVER unbounded!).
    raw_bounds = raw.get("bounds")
    bounds_unknown_reasons: list[str] = []
    parsed_bounds: dict[str, Any] = {
        "max_tokens": None,
        "max_loops": None,
        "loop_count": None,
        "context_limit": None,
        "max_cost_pct": None,
    }
    if raw_bounds is None or not isinstance(raw_bounds, dict) or len(raw_bounds) == 0:
        bounds_unknown_reasons.append("missing_or_empty_bounds")
    else:
        for bk in raw_bounds:
            if bk not in _KNOWN_BOUND_KEYS:
                unknown_keys.append(f"endpoints[{idx}].bounds.{bk}")
                bounds_unknown_reasons.append(f"unknown_bound_key:{bk}")
        if "max_tokens" in raw_bounds and raw_bounds["max_tokens"] is not None:
            v = raw_bounds["max_tokens"]
            if not _is_strict_int(v) or v <= 0:
                raise TargetFailure("malformed", f"endpoints[{idx}].bounds.max_tokens must be a strict positive int", operation="model_gateway")
            parsed_bounds["max_tokens"] = v
        else:
            bounds_unknown_reasons.append("missing_max_tokens")
        if "context_limit" in raw_bounds and raw_bounds["context_limit"] is not None:
            v = raw_bounds["context_limit"]
            if not _is_strict_int(v) or v <= 0:
                raise TargetFailure("malformed", f"endpoints[{idx}].bounds.context_limit must be a strict positive int", operation="model_gateway")
            parsed_bounds["context_limit"] = v
        else:
            bounds_unknown_reasons.append("missing_context_limit")
        if "max_loops" in raw_bounds and raw_bounds["max_loops"] is not None:
            parsed_bounds["max_loops"] = _validate_loop_count(raw_bounds["max_loops"], f"endpoints[{idx}].bounds.max_loops")
        if "loop_count" in raw_bounds and raw_bounds["loop_count"] is not None:
            parsed_bounds["loop_count"] = _validate_loop_count(raw_bounds["loop_count"], f"endpoints[{idx}].bounds.loop_count")
        elif kind == "local":
            parsed_bounds["loop_count"] = DEFAULT_LOCAL_LOOP_COUNT
        else:
            parsed_bounds["loop_count"] = 1
        if parsed_bounds["max_loops"] is None:
            parsed_bounds["max_loops"] = MAX_LOOP_COUNT if kind == "local" else 1
        if "max_cost_pct" in raw_bounds and raw_bounds["max_cost_pct"] is not None:
            v = raw_bounds["max_cost_pct"]
            if not _is_strict_number(v) or float(v) < 0.0 or float(v) > 100.0:
                raise TargetFailure("malformed", f"endpoints[{idx}].bounds.max_cost_pct must be finite in [0, 100]", operation="model_gateway")
            parsed_bounds["max_cost_pct"] = float(v)

    fallbacks_raw = raw.get("fallbacks")
    if fallbacks_raw is None:
        fallbacks: list[str] = []
    elif isinstance(fallbacks_raw, list) and all(isinstance(x, str) and x.strip() for x in fallbacks_raw):
        fallbacks = [x.strip() for x in fallbacks_raw]
    else:
        raise TargetFailure("malformed", f"endpoints[{idx}].fallbacks must be a list of endpoint label strings", operation="model_gateway")

    bounds_status = "unknown" if bounds_unknown_reasons else "complete"
    endpoint_status = "unknown" if (not kind_valid or not cost_valid or bounds_status != "complete") else "declared"

    return {
        "label": label,
        "kind": kind,
        "cost_class": cost_class,
        "transport": transport,
        "endpoint_url": url,
        "in_place": True,
        "vendored": False,
        "runtime": runtime or None,
        "loop_control": loop_control,
        "claimed_per_request_on_startup_bound": claimed_per_request_on_startup_bound,
        "bounds": parsed_bounds,
        "bounds_status": bounds_status,
        "bounds_unknown_reasons": bounds_unknown_reasons,
        "fallbacks": fallbacks,
        "endpoint_status": endpoint_status,
    }


def _evaluate_health(
    label: str,
    health_probes: Any,
    as_of_dt: datetime,
    probe_max_age_s: int,
    unknown_keys: list[str],
) -> dict[str, Any]:
    if not isinstance(health_probes, dict) or label not in health_probes:
        return {"status": "unknown", "reason": "missing_health_probe", "probed_at_utc": None}
    probe = health_probes[label]
    if probe is None or not isinstance(probe, dict):
        return {"status": "unknown", "reason": "malformed_health_probe", "probed_at_utc": None}
    for pk in probe:
        if pk not in _KNOWN_HEALTH_KEYS:
            unknown_keys.append(f"health_probes.{label}.{pk}")
    raw_status = probe.get("status")
    status = raw_status.strip().lower() if isinstance(raw_status, str) else "unknown"
    if status not in VALID_HEALTH_STATUSES:
        return {"status": "unknown", "reason": "unknown_health_status", "probed_at_utc": None}
    probed_dt, p_err = _parse_iso_utc(probe.get("probed_at_utc"))
    if p_err is not None or probed_dt is None:
        return {"status": "unknown", "reason": "health_stale", "probed_at_utc": None}
    age_s = (as_of_dt - probed_dt).total_seconds()
    if age_s < 0 or age_s > probe_max_age_s:
        return {"status": "unknown", "reason": "health_stale", "probed_at_utc": _fmt_utc(probed_dt)}
    if status != "healthy":
        return {"status": status, "reason": f"health_{status}", "probed_at_utc": _fmt_utc(probed_dt)}
    return {"status": "healthy", "reason": "ok", "probed_at_utc": _fmt_utc(probed_dt)}


def _evaluate_budget_state(raw_budget: Any, unknown_keys: list[str]) -> dict[str, Any]:
    if raw_budget is None or not isinstance(raw_budget, dict) or len(raw_budget) == 0:
        return {
            "budget_status": "unknown",
            "spend_coverage": "unknown",
            "cap_pct_limit": None,
            "cap_pct_spent": None,
            "cap_pct_remaining": None,
            "max_tokens": None,
            "tokens_spent": None,
            "tokens_remaining": None,
            "max_loops": None,
            "loops_spent": None,
            "loops_remaining": None,
            "over_budget": False,
        }
    for bk in raw_budget:
        if bk not in _KNOWN_BUDGET_KEYS:
            unknown_keys.append(f"budget_state.{bk}")

    raw_cov = raw_budget.get("spend_coverage")
    spend_cov = raw_cov.strip().lower() if isinstance(raw_cov, str) else "unknown"
    if spend_cov not in VALID_SPEND_COVERAGE:
        spend_cov = "unknown"

    def _opt_pct(name: str) -> float | None:
        if name not in raw_budget or raw_budget[name] is None:
            return None
        v = raw_budget[name]
        if not _is_strict_number(v) or float(v) < 0.0 or float(v) > 100.0:
            raise TargetFailure("malformed", f"budget_state.{name} must be finite in [0, 100] or null", operation="model_gateway")
        return float(v)

    def _opt_nonneg_int(name: str) -> int | None:
        if name not in raw_budget or raw_budget[name] is None:
            return None
        v = raw_budget[name]
        if not _is_strict_int(v) or v < 0:
            raise TargetFailure("malformed", f"budget_state.{name} must be a strict non-negative int or null", operation="model_gateway")
        return v

    cap_limit = _opt_pct("cap_pct_limit")
    cap_spent = _opt_pct("cap_pct_spent")
    max_tokens = _opt_nonneg_int("max_tokens")
    tokens_spent = _opt_nonneg_int("tokens_spent")
    max_loops = _opt_nonneg_int("max_loops")
    loops_spent = _opt_nonneg_int("loops_spent")

    # Unknown spend stays null (never 0), matching ledger invariant.
    if spend_cov != "complete" or cap_limit is None or cap_spent is None:
        cap_remaining: float | None = None
        budget_status = "unknown"
        over_budget = (cap_limit is not None and cap_spent is not None and cap_spent >= cap_limit)
    else:
        cap_remaining = round(cap_limit - cap_spent, 6)
        over_budget = cap_spent >= cap_limit
        budget_status = "over_budget" if over_budget else "within_budget"

    tokens_remaining = (max_tokens - tokens_spent) if (spend_cov == "complete" and max_tokens is not None and tokens_spent is not None) else None
    loops_remaining = (max_loops - loops_spent) if (spend_cov == "complete" and max_loops is not None and loops_spent is not None) else None
    if tokens_remaining is not None and tokens_remaining <= 0:
        over_budget = True
        budget_status = "over_budget"
    if loops_remaining is not None and loops_remaining <= 0:
        over_budget = True
        budget_status = "over_budget"

    return {
        "budget_status": budget_status,
        "spend_coverage": spend_cov,
        "cap_pct_limit": cap_limit,
        "cap_pct_spent": cap_spent,
        "cap_pct_remaining": cap_remaining,
        "max_tokens": max_tokens,
        "tokens_spent": tokens_spent,
        "tokens_remaining": tokens_remaining,
        "max_loops": max_loops,
        "loops_spent": loops_spent,
        "loops_remaining": loops_remaining,
        "over_budget": over_budget,
    }


def _evaluate_step_budget_bound(
    raw_sb: Any,
    *,
    manifest_sb: dict[str, Any] | None = None,
    context: str = "step_budget",
) -> dict[str, Any]:
    """Validate optional step_budget declared bound; missing/null max_steps stays unknown (never unlimited)."""
    base_unknown: dict[str, Any] = {
        "status": "unknown",
        "max_steps": None,
        "soft_warn_fraction": None,
        "steps_used": None,
        "steps_remaining": None,
        "phase": "unknown",
    }
    if raw_sb is None:
        return dict(manifest_sb) if manifest_sb is not None else base_unknown
    if not isinstance(raw_sb, dict):
        raise TargetFailure("malformed", f"{context} must be an object or null", operation="model_gateway")
    unknown_sb = sorted(set(raw_sb.keys()) - _KNOWN_STEP_BUDGET_KEYS)
    if unknown_sb:
        raise TargetFailure("malformed", f"Unknown key(s) in {context}: {unknown_sb}", operation="model_gateway")
    if len(raw_sb) == 0:
        return dict(manifest_sb) if manifest_sb is not None else base_unknown

    raw_swf = raw_sb.get("soft_warn_fraction")
    if raw_swf is None:
        swf = DEFAULT_STEP_SOFT_WARN
    else:
        if not _is_strict_number(raw_swf):
            raise TargetFailure("malformed", f"{context}.soft_warn_fraction must be a finite number in (0, {MAX_STEP_SOFT_WARN}]", operation="model_gateway")
        swf_f = float(raw_swf)
        if swf_f <= 0.0 or swf_f >= 1.0 or swf_f > MAX_STEP_SOFT_WARN:
            raise TargetFailure("malformed", f"{context}.soft_warn_fraction must be in (0, {MAX_STEP_SOFT_WARN}]", operation="model_gateway")
        swf = round(swf_f, 6)

    raw_used = raw_sb.get("steps_used")
    if raw_used is None:
        steps_used = 0.0
    else:
        if not _is_strict_number(raw_used) or float(raw_used) < 0.0:
            raise TargetFailure("malformed", f"{context}.steps_used must be a finite non-negative number", operation="model_gateway")
        steps_used = round(float(raw_used), 6)

    raw_max = raw_sb.get("max_steps")
    if raw_max is None:
        return dict(manifest_sb) if manifest_sb is not None else base_unknown
    if not _is_strict_int(raw_max) or raw_max < MIN_STEP_BUDGET or raw_max > MAX_STEP_BUDGET:
        raise TargetFailure(
            "malformed",
            f"{context}.max_steps must be a strict integer in [{MIN_STEP_BUDGET}, {MAX_STEP_BUDGET}]",
            operation="model_gateway",
        )
    max_steps = int(raw_max)

    if manifest_sb is not None and manifest_sb.get("max_steps") is not None:
        if max_steps > int(manifest_sb["max_steps"]):
            raise TargetFailure(
                "policy",
                f"Request {context}.max_steps ({max_steps}) cannot exceed manifest step_budget.max_steps ({manifest_sb['max_steps']})",
                operation="model_gateway",
            )
        if manifest_sb.get("soft_warn_fraction") is not None:
            swf = min(swf, float(manifest_sb["soft_warn_fraction"]))

    steps_remaining = round(max(0.0, max_steps - steps_used), 6)
    if steps_used + 1e-12 >= max_steps:
        phase = "exhausted"
        status = "exhausted"
    elif (steps_used / max_steps) + 1e-12 >= swf or (max_steps >= 2 and (max_steps - steps_used) <= 1.0 + 1e-12):
        phase = "wrap_up"
        status = "declared"
    else:
        phase = "normal"
        status = "declared"

    return {
        "status": status,
        "max_steps": max_steps,
        "soft_warn_fraction": swf,
        "steps_used": steps_used,
        "steps_remaining": steps_remaining,
        "phase": phase,
    }


def _resolve_endpoint_fingerprints(
    manifest: dict[str, Any],
    endpoints_by_label: dict[str, dict[str, Any]],
    as_of_dt: datetime,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], str, bool]:
    """Evaluate per-endpoint fingerprint verdicts. Returns (views, verdicts, enforcement, declared)."""
    enforcement_raw = manifest.get("fingerprint_enforcement")
    if enforcement_raw is None:
        enforcement = FINGERPRINT_ENFORCEMENT_DEFAULT
    elif isinstance(enforcement_raw, str) and enforcement_raw in _FINGERPRINT_BLOCKED_STATUSES:
        enforcement = enforcement_raw
    else:
        raise TargetFailure(
            "policy",
            f"fingerprint_enforcement must be one of {sorted(_FINGERPRINT_BLOCKED_STATUSES)} (mismatch-blocking is a floor)",
            operation="model_gateway",
        )
    views: dict[str, dict[str, Any]] = {}
    verdicts: dict[str, dict[str, Any]] = {}
    declared = False
    bank = manifest.get("fingerprint_bank")
    digest = manifest.get("fingerprint_bank_digest")
    for raw in manifest.get("endpoints") or []:
        if not isinstance(raw, dict):
            continue
        label = raw.get("label")
        label = label.strip() if isinstance(label, str) else None
        if label not in endpoints_by_label:
            continue
        rec = raw.get("fingerprint_record")
        claimed = raw.get("claimed_model")
        if claimed is not None and not isinstance(claimed, str):
            raise TargetFailure("malformed", f"endpoint {label!r} claimed_model must be a string", operation="model_gateway")
        if rec is None:
            continue
        declared = True
        try:
            verdict = evaluate_model_fingerprint(
                rec,
                bank,
                digest,
                as_of=_fmt_utc(as_of_dt),
                policy=manifest.get("fingerprint_policy"),
                expected_endpoint=label,
                expected_model=claimed,
            )
        except FingerprintFailure as exc:
            raise TargetFailure(
                "integrity" if exc.failure_kind == "integrity" else "malformed",
                f"endpoint {label!r} fingerprint rejected: {exc.reason}",
                operation="model_gateway",
            ) from exc
        verdicts[label] = verdict
        views[label] = gateway_fingerprint_fields(verdict)
    if not declared and any(manifest.get(k) is not None for k in ("fingerprint_bank", "fingerprint_bank_digest", "fingerprint_policy")):
        declared = True
    return views, verdicts, enforcement, declared


def _compute_debit_digest(debit: dict[str, Any]) -> str:
    body = {k: v for k, v in debit.items() if k != "debit_digest"}
    return sha256_hex(canonical_json(body))


def compute_decision_seal(decision_body: dict[str, Any]) -> str:
    body = {k: v for k, v in decision_body.items() if k != "decision_seal"}
    return ROUTING_SEAL_PREFIX + sha256_hex(canonical_json(body))


def _build_candidate_chain(
    task_class: str,
    endpoints_by_label: dict[str, dict[str, Any]],
    preferred_endpoint: str | None,
) -> list[tuple[str, int]]:
    """Build cycle-safe candidate chain traversing only declared fallback hops."""
    if preferred_endpoint is not None:
        roots = [preferred_endpoint]
    else:
        pref_order = _TASK_KIND_PREFERENCE[task_class]
        roots = []
        for kind in pref_order:
            matched = sorted(lbl for lbl, ep in endpoints_by_label.items() if ep["kind"] == kind)
            if matched:
                roots.append(matched[0])
                break
        if not roots and endpoints_by_label:
            roots = [sorted(endpoints_by_label.keys())[0]]

    chain: list[tuple[str, int]] = []
    seen: set[str] = set()
    q: deque[tuple[str, int]] = deque((r, 0) for r in roots)
    while q:
        lbl, hop = q.popleft()
        if lbl in seen:
            continue
        seen.add(lbl)
        chain.append((lbl, hop))
        ep = endpoints_by_label.get(lbl)
        if ep:
            for fb in ep.get("fallbacks") or []:
                if fb not in seen:
                    q.append((fb, hop + 1))
    return chain


def _route_single_request(
    req: Any,
    idx: int,
    *,
    endpoints_by_label: dict[str, dict[str, Any]],
    health_by_label: dict[str, dict[str, Any]],
    budget_state: dict[str, Any],
    manifest_step_budget: dict[str, Any],
    gateway_allowlist: list[str] | None,
    compiled_policy_meta: dict[str, Any],
    active_time_window: dict[str, Any] | None,
    require_time_window: bool,
    fingerprint_views: dict[str, dict[str, Any]],
    fingerprint_enforcement: str,
    as_of_dt: datetime,
    default_ttl_s: int,
    seen_ids: set[str],
    unknown_keys: list[str],
) -> dict[str, Any]:
    if not isinstance(req, dict):
        raise TargetFailure("malformed", f"requests[{idx}] must be an object", operation="model_gateway")
    for rk in req:
        if rk not in _KNOWN_REQUEST_KEYS:
            unknown_keys.append(f"requests[{idx}].{rk}")

    decision_id = req.get("decision_id")
    if not isinstance(decision_id, str) or not decision_id.strip():
        raise TargetFailure("malformed", f"requests[{idx}].decision_id must be a non-empty string", operation="model_gateway")
    decision_id = decision_id.strip()
    if decision_id in seen_ids:
        raise TargetFailure("conflict", f"Replayed or duplicate decision_id rejected: {decision_id!r}", operation="model_gateway")
    seen_ids.add(decision_id)

    raw_tc = req.get("task_class")
    task_class = raw_tc.strip().lower() if isinstance(raw_tc, str) else "unknown"
    target = str(req.get("target") or "unspecified").strip() or "unspecified"

    if "expires_at_utc" in req and req["expires_at_utc"] is not None:
        exp_dt, exp_err = _parse_iso_utc(req["expires_at_utc"])
        if exp_err is not None or exp_dt is None:
            raise TargetFailure("malformed", f"requests[{idx}].expires_at_utc invalid", operation="model_gateway")
    else:
        exp_dt = as_of_dt + timedelta(seconds=default_ttl_s)
    expires_at_utc = _fmt_utc(exp_dt)

    # Per-request evaluation instant (defaults to manifest as_of_utc so every call is re-checked).
    req_as_of_str = _fmt_utc(as_of_dt)
    if "as_of_utc" in req and req["as_of_utc"] is not None:
        try:
            _, req_as_of_str = parse_aware_iso_timestamp(req["as_of_utc"], field_name=f"requests[{idx}].as_of_utc", operation="model_gateway")
        except TimeWindowFailure as exc:
            raise TargetFailure("malformed", exc.reason, operation="model_gateway") from exc

    # Surface-local request time_window_bound override cannot weaken/replace active bound.
    req_tw_bound = active_time_window
    if "time_window_bound" in req and req["time_window_bound"] is not None:
        try:
            compiled_req_tw = verify_time_window_bound(req["time_window_bound"], operation="model_gateway")
        except TimeWindowFailure as exc:
            raise TargetFailure(exc.failure_kind if exc.failure_kind in ("integrity", "malformed", "conflict") else "malformed", exc.reason, operation="model_gateway") from exc
        if active_time_window is not None and compiled_req_tw["bound_hash"] != active_time_window["bound_hash"]:
            raise TargetFailure(
                "policy",
                f"requests[{idx}].time_window_bound overrides active gateway time-window bound (hash mismatch refused)",
                operation="model_gateway",
            )
        req_tw_bound = compiled_req_tw

    tw_meta: dict[str, Any] = {
        "time_window_status": "unknown",
        "time_window_verdict": "unknown",
        "time_window_bound_hash": None,
        "time_window_decision_seal": None,
        "time_window_shape_posture": "unknown",
        "time_window_unrestricted_by_shape": False,
        "resume_at": None,
        "resume_at_status": "unknown",
        "pause_state": None,
    }
    tw_dec: dict[str, Any] | None = None
    if req_tw_bound is not None:
        try:
            tw_dec = evaluate_time_window(
                "model_gateway",
                req_tw_bound,
                as_of=req_as_of_str,
                check_options={"capability_id": f"task:{task_class}"},
                operation="model_gateway",
            )
        except TimeWindowFailure as exc:
            raise TargetFailure(exc.failure_kind if exc.failure_kind in ("integrity", "malformed", "conflict") else "malformed", exc.reason, operation="model_gateway") from exc
        tw_meta = {
            "time_window_status": tw_dec["verdict"],
            "time_window_verdict": tw_dec["verdict"],
            "time_window_bound_hash": tw_dec["bound_hash"],
            "time_window_decision_seal": tw_dec["decision_seal"],
            "time_window_shape_posture": tw_dec["window_shape_posture"],
            "time_window_unrestricted_by_shape": bool(tw_dec["unrestricted_by_shape"]),
            "resume_at": tw_dec["resume_at"],
            "resume_at_status": tw_dec["resume_at_status"],
            "pause_state": None,
        }

    # Effective allowlist: explicit empty list at gateway OR request level denies ALL endpoints.
    req_al_raw = req.get("allowlist")
    if req_al_raw is not None:
        if not isinstance(req_al_raw, list) or not all(isinstance(x, str) and x.strip() for x in req_al_raw):
            raise TargetFailure("malformed", f"requests[{idx}].allowlist must be a list of strings", operation="model_gateway")
        req_allowlist: list[str] | None = sorted({x.strip() for x in req_al_raw})
    else:
        req_allowlist = None

    allowlist_active = (gateway_allowlist is not None) or (req_allowlist is not None)
    if gateway_allowlist is not None and req_allowlist is not None:
        effective_allowlist: list[str] = sorted(set(gateway_allowlist) & set(req_allowlist))
    elif gateway_allowlist is not None:
        effective_allowlist = list(gateway_allowlist)
    elif req_allowlist is not None:
        effective_allowlist = list(req_allowlist)
    else:
        effective_allowlist = []

    req_tokens = req.get("requested_tokens", 1024)
    if not _is_strict_int(req_tokens) or req_tokens <= 0:
        raise TargetFailure("malformed", f"requests[{idx}].requested_tokens must be a strict positive int", operation="model_gateway")

    req_loops = None
    if "requested_loops" in req and req["requested_loops"] is not None:
        req_loops = _validate_loop_count(req["requested_loops"], f"requests[{idx}].requested_loops")

    context_tokens = req.get("context_tokens", 0)
    if not _is_strict_int(context_tokens) or context_tokens < 0:
        raise TargetFailure("malformed", f"requests[{idx}].context_tokens must be a strict non-negative int", operation="model_gateway")

    est_cap_pct = req.get("estimated_cap_pct")
    if est_cap_pct is not None and (not _is_strict_number(est_cap_pct) or float(est_cap_pct) < 0.0 or float(est_cap_pct) > 100.0):
        raise TargetFailure("malformed", f"requests[{idx}].estimated_cap_pct must be finite in [0, 100]", operation="model_gateway")

    step_budget_bound = _evaluate_step_budget_bound(
        req.get("step_budget"),
        manifest_sb=manifest_step_budget,
        context=f"requests[{idx}].step_budget",
    )

    receipt_digest_raw = req.get("receipt_digest")
    receipt_digest = receipt_digest_raw.strip() if isinstance(receipt_digest_raw, str) and receipt_digest_raw.strip() else None

    preferred_raw = req.get("preferred_endpoint")
    preferred_ep = preferred_raw.strip() if isinstance(preferred_raw, str) and preferred_raw.strip() else None

    reason_codes: list[str] = []
    trace: list[dict[str, Any]] = []

    def _fp_fields(chosen_label: str | None, refused_codes: list[str] | None = None) -> dict[str, Any]:
        mismatch_eps = sorted(k for k, v in fingerprint_views.items() if v["fingerprint_status"] == "mismatch")
        if chosen_label:
            base = dict(fingerprint_views.get(chosen_label) or gateway_fingerprint_fields(None))
        else:
            refused_mismatch_eps = [
                t["endpoint"]
                for t in trace
                if isinstance(t, dict)
                and t.get("fingerprint_status") == "mismatch"
                and t.get("endpoint") in fingerprint_views
            ]
            if not refused_mismatch_eps and refused_codes and "fingerprint_mismatch" in refused_codes:
                refused_mismatch_eps = mismatch_eps
            if refused_mismatch_eps:
                base = dict(fingerprint_views[refused_mismatch_eps[0]])
            else:
                base = dict(gateway_fingerprint_fields(None))
        base["fingerprint_enforcement"] = fingerprint_enforcement
        base["fingerprint_mismatch_endpoints"] = mismatch_eps
        return base

    def _pause(codes: list[str], pause_state_obj: dict[str, Any] | None = None) -> dict[str, Any]:
        debit_body: dict[str, Any] = {
            "debit_allowed": False,
            "receipt_digest": receipt_digest,
            "cost_class": "none",
            "cap_pct_debit": None,
            "tokens_debit": 0,
            "loops_debit": 0,
        }
        debit_body["debit_digest"] = _compute_debit_digest(debit_body)
        body: dict[str, Any] = {
            "schema": MODEL_ROUTING_DECISION_SCHEMA,
            "decision_id": decision_id,
            "task_class": task_class,
            "target": target,
            "decision": "paused",
            "chosen_endpoint": None,
            "endpoint_kind": None,
            "cost_class": None,
            "applied_bounds": None,
            "budget_status": budget_state["budget_status"],
            "step_budget_status": step_budget_bound["status"],
            "governed_run": False,
            "policy_status": compiled_policy_meta["policy_status"],
            "policy_hash": compiled_policy_meta["policy_hash"],
            "time_window_status": tw_meta["time_window_status"],
            "time_window_verdict": tw_meta["time_window_verdict"],
            "time_window_bound_hash": tw_meta["time_window_bound_hash"],
            "time_window_decision_seal": tw_meta["time_window_decision_seal"],
            "time_window_shape_posture": tw_meta["time_window_shape_posture"],
            "time_window_unrestricted_by_shape": tw_meta["time_window_unrestricted_by_shape"],
            "resume_at": tw_meta["resume_at"],
            "resume_at_status": tw_meta["resume_at_status"],
            "pause_state": pause_state_obj,
            "allowlist_active": allowlist_active,
            "effective_allowlist": effective_allowlist,
            "reason_codes": sorted(set(codes)),
            "fallback_chain_trace": trace,
            "startup_bound_loop_limitation": None,
            "absence_claimable": False,
            "issued_at_utc": req_as_of_str,
            "expires_at_utc": expires_at_utc,
            "ledger_debit": debit_body,
        }
        body.update(_fp_fields(None, codes))
        body["decision_seal"] = compute_decision_seal(body)
        return body

    def _refuse(codes: list[str]) -> dict[str, Any]:
        debit_body: dict[str, Any] = {
            "debit_allowed": False,
            "receipt_digest": receipt_digest,
            "cost_class": "none",
            "cap_pct_debit": None,
            "tokens_debit": 0,
            "loops_debit": 0,
        }
        debit_body["debit_digest"] = _compute_debit_digest(debit_body)
        body: dict[str, Any] = {
            "schema": MODEL_ROUTING_DECISION_SCHEMA,
            "decision_id": decision_id,
            "task_class": task_class,
            "target": target,
            "decision": "refused",
            "chosen_endpoint": None,
            "endpoint_kind": None,
            "cost_class": None,
            "applied_bounds": None,
            "budget_status": budget_state["budget_status"],
            "step_budget_status": step_budget_bound["status"],
            "governed_run": False,
            "policy_status": compiled_policy_meta["policy_status"],
            "policy_hash": compiled_policy_meta["policy_hash"],
            "time_window_status": tw_meta["time_window_status"],
            "time_window_verdict": tw_meta["time_window_verdict"],
            "time_window_bound_hash": tw_meta["time_window_bound_hash"],
            "time_window_decision_seal": tw_meta["time_window_decision_seal"],
            "time_window_shape_posture": tw_meta["time_window_shape_posture"],
            "time_window_unrestricted_by_shape": tw_meta["time_window_unrestricted_by_shape"],
            "resume_at": tw_meta["resume_at"],
            "resume_at_status": tw_meta["resume_at_status"],
            "pause_state": None,
            "allowlist_active": allowlist_active,
            "effective_allowlist": effective_allowlist,
            "reason_codes": sorted(set(codes)),
            "fallback_chain_trace": trace,
            "startup_bound_loop_limitation": None,
            "absence_claimable": False,
            "issued_at_utc": _fmt_utc(as_of_dt),
            "expires_at_utc": expires_at_utc,
            "ledger_debit": debit_body,
        }
        body.update(_fp_fields(None, codes))
        body["decision_seal"] = compute_decision_seal(body)
        return body

    # Time-window check BEFORE every governed routing decision (pause, not kill).
    if req_tw_bound is None and require_time_window:
        return _pause(["time_window_unknown_required"])
    if tw_dec is not None and tw_dec["verdict"] != "inside_authorized":
        p_state = create_pause_state(
            decision_id,
            "model_gateway",
            req_tw_bound,
            tw_dec,
            capability_id=f"task:{task_class}",
            operation="model_gateway",
        )
        return _pause(list(tw_dec["reasons"]), pause_state_obj=p_state)

    # Refuse route if declared step budget is already exhausted.
    if step_budget_bound["status"] == "exhausted":
        return _refuse(["step_budget_exhausted"])

    # Default-deny when endpoint list is empty.
    if not endpoints_by_label:
        return _refuse(["empty_endpoint_list"])

    # Refuse unknown task class (never default to frontier).
    if task_class not in VALID_TASK_CLASSES:
        return _refuse(["unknown_task_class"])

    chain = _build_candidate_chain(task_class, endpoints_by_label, preferred_ep)
    allow_set = set(effective_allowlist) if allowlist_active else None
    if allowlist_active and not effective_allowlist:
        return _refuse(["blocked_by_allowlist", "empty_allowlist_deny_all"])

    chosen_ep: dict[str, Any] | None = None
    chosen_applied_bounds: dict[str, Any] | None = None
    chosen_reasons: list[str] = []
    chosen_startup_note: str | None = None
    all_rejection_codes: list[str] = []

    for lbl, hop in chain:
        ep = endpoints_by_label.get(lbl)
        hop_reasons: list[str] = []
        if ep is None:
            hop_reasons.append("undeclared_endpoint")
            trace.append({"endpoint": lbl, "hop": hop, "eligible": False, "reasons": hop_reasons})
            all_rejection_codes.extend(hop_reasons)
            continue

        # Allowlist checked on EVERY hop (never first-token-only!).
        if allow_set is not None and lbl not in allow_set:
            hop_reasons.append("blocked_by_allowlist")

        if ep["endpoint_status"] != "declared":
            if ep["kind"] == "unknown":
                hop_reasons.append("unknown_endpoint_kind")
            if ep["cost_class"] == "unknown":
                hop_reasons.append("unknown_cost_class")
            if ep["bounds_status"] != "complete":
                hop_reasons.append("unknown_bounds")

        health = health_by_label.get(lbl) or {"status": "unknown", "reason": "missing_health_probe"}
        if health["status"] != "healthy":
            hop_reasons.append(str(health["reason"]))

        bounds = ep["bounds"]
        if bounds["max_tokens"] is not None and req_tokens > bounds["max_tokens"]:
            hop_reasons.append("exceeds_endpoint_max_tokens")
        if bounds["context_limit"] is not None and context_tokens > bounds["context_limit"]:
            hop_reasons.append("exceeds_endpoint_context_limit")

        startup_note: str | None = None
        if ep["kind"] == "local":
            applied_loops = int(bounds["loop_count"] or DEFAULT_LOCAL_LOOP_COUNT)
            if ep.get("claimed_per_request_on_startup_bound") or (req_loops is not None and req_loops != applied_loops):
                startup_note = f"local endpoint {lbl} loop_count={applied_loops} is startup_bound; restart or second instance required to change"
        else:
            applied_loops = req_loops if req_loops is not None else int(bounds["loop_count"] or 1)
            if bounds["max_loops"] is not None and applied_loops > bounds["max_loops"]:
                hop_reasons.append("exceeds_endpoint_max_loops")

        if budget_state["tokens_remaining"] is not None and req_tokens > budget_state["tokens_remaining"]:
            hop_reasons.append("over_budget_tokens")
        if budget_state["loops_remaining"] is not None and applied_loops > budget_state["loops_remaining"]:
            hop_reasons.append("over_budget_loops")

        if ep["cost_class"] == "cap_metered":
            if budget_state["budget_status"] == "unknown":
                hop_reasons.append("budget_unknown")
            elif budget_state["over_budget"]:
                hop_reasons.append("over_budget")
            else:
                if est_cap_pct is None:
                    hop_reasons.append("missing_estimated_cap_pct")
                elif budget_state["cap_pct_remaining"] is not None and float(est_cap_pct) > float(budget_state["cap_pct_remaining"]):
                    hop_reasons.append("over_budget")
                elif bounds["max_cost_pct"] is not None and est_cap_pct is not None and float(est_cap_pct) > float(bounds["max_cost_pct"]):
                    hop_reasons.append("exceeds_endpoint_max_cost_pct")
            if not _is_valid_digest(receipt_digest):
                hop_reasons.append("missing_receipt_digest_for_cap_debit")

        fp_status = (fingerprint_views.get(lbl) or {}).get("fingerprint_status", "unknown")
        if fp_status in _FINGERPRINT_BLOCKED_STATUSES[fingerprint_enforcement]:
            hop_reasons.append(f"fingerprint_{fp_status}")

        eligible = len(hop_reasons) == 0
        trace.append({"endpoint": lbl, "hop": hop, "eligible": eligible, "reasons": hop_reasons, "fingerprint_status": fp_status})
        if eligible and chosen_ep is None:
            chosen_ep = ep
            chosen_applied_bounds = {
                "max_tokens": req_tokens,
                "context_limit": bounds["context_limit"],
                "loop_count": applied_loops,
                "loop_control": ep["loop_control"],
                "step_budget": step_budget_bound,
            }
            chosen_reasons = ["routed_primary" if hop == 0 else f"routed_fallback_hop_{hop}"]
            if startup_note:
                chosen_reasons.append("startup_bound_loop_control_enforced")
                chosen_startup_note = startup_note
            break
        all_rejection_codes.extend(hop_reasons)

    if chosen_ep is None or chosen_applied_bounds is None:
        return _refuse(all_rejection_codes or ["no_eligible_endpoint"])

    if chosen_ep["cost_class"] in _FREE_COST_CLASSES:
        debit_body = {
            "debit_allowed": True,
            "receipt_digest": receipt_digest,
            "cost_class": chosen_ep["cost_class"],
            "cap_pct_debit": 0.0,
            "tokens_debit": req_tokens,
            "loops_debit": int(chosen_applied_bounds["loop_count"]),
        }
    else:
        debit_body = {
            "debit_allowed": True,
            "receipt_digest": receipt_digest,
            "cost_class": "cap_metered",
            "cap_pct_debit": float(est_cap_pct or 0.0),
            "tokens_debit": req_tokens,
            "loops_debit": int(chosen_applied_bounds["loop_count"]),
        }
    debit_body["debit_digest"] = _compute_debit_digest(debit_body)

    reason_codes.extend(chosen_reasons)
    decision_body: dict[str, Any] = {
        "schema": MODEL_ROUTING_DECISION_SCHEMA,
        "decision_id": decision_id,
        "task_class": task_class,
        "target": target,
        "decision": "routed",
        "chosen_endpoint": chosen_ep["label"],
        "endpoint_kind": chosen_ep["kind"],
        "cost_class": chosen_ep["cost_class"],
        "applied_bounds": chosen_applied_bounds,
        "budget_status": budget_state["budget_status"],
        "step_budget_status": step_budget_bound["status"],
        "governed_run": bool(budget_state["budget_status"] == "within_budget" and step_budget_bound["status"] == "declared"),
        "policy_status": compiled_policy_meta["policy_status"],
        "policy_hash": compiled_policy_meta["policy_hash"],
        "time_window_status": tw_meta["time_window_status"],
        "time_window_verdict": tw_meta["time_window_verdict"],
        "time_window_bound_hash": tw_meta["time_window_bound_hash"],
        "time_window_decision_seal": tw_meta["time_window_decision_seal"],
        "time_window_shape_posture": tw_meta["time_window_shape_posture"],
        "time_window_unrestricted_by_shape": tw_meta["time_window_unrestricted_by_shape"],
        "resume_at": tw_meta["resume_at"],
        "resume_at_status": tw_meta["resume_at_status"],
        "effective_allowlist": effective_allowlist,
        "reason_codes": sorted(set(reason_codes)),
        "fallback_chain_trace": trace,
        "startup_bound_loop_limitation": chosen_startup_note,
        "absence_claimable": False,
        "issued_at_utc": _fmt_utc(as_of_dt),
        "expires_at_utc": expires_at_utc,
        "ledger_debit": debit_body,
    }
    decision_body.update(_fp_fields(chosen_ep["label"]))
    decision_body["decision_seal"] = compute_decision_seal(decision_body)
    return decision_body


def _reserve_budget(running_budget: dict[str, Any], decision: dict[str, Any]) -> None:
    """Reserve authorized cap/token/loop budget across batch requests."""
    if decision.get("decision") != "routed":
        return
    debit = decision.get("ledger_debit") or {}
    if (
        debit.get("cost_class") == "cap_metered"
        and running_budget.get("cap_pct_spent") is not None
        and debit.get("cap_pct_debit") is not None
    ):
        running_budget["cap_pct_spent"] = round(float(running_budget["cap_pct_spent"]) + float(debit["cap_pct_debit"]), 6)
        if running_budget.get("cap_pct_limit") is not None and running_budget.get("spend_coverage") == "complete":
            running_budget["cap_pct_remaining"] = round(float(running_budget["cap_pct_limit"]) - float(running_budget["cap_pct_spent"]), 6)
    if running_budget.get("tokens_spent") is not None:
        running_budget["tokens_spent"] = int(running_budget["tokens_spent"]) + int(debit.get("tokens_debit") or 0)
        if running_budget.get("max_tokens") is not None and running_budget.get("spend_coverage") == "complete":
            running_budget["tokens_remaining"] = int(running_budget["max_tokens"]) - int(running_budget["tokens_spent"])
    if running_budget.get("loops_spent") is not None:
        running_budget["loops_spent"] = int(running_budget["loops_spent"]) + int(debit.get("loops_debit") or 0)
        if running_budget.get("max_loops") is not None and running_budget.get("spend_coverage") == "complete":
            running_budget["loops_remaining"] = int(running_budget["max_loops"]) - int(running_budget["loops_spent"])

    cap_exhausted = (
        running_budget.get("cap_pct_limit") is not None
        and running_budget.get("cap_pct_spent") is not None
        and float(running_budget["cap_pct_spent"]) >= float(running_budget["cap_pct_limit"])
    )
    tok_exhausted = running_budget.get("tokens_remaining") is not None and int(running_budget["tokens_remaining"]) <= 0
    loop_exhausted = running_budget.get("loops_remaining") is not None and int(running_budget["loops_remaining"]) <= 0
    if cap_exhausted or tok_exhausted or loop_exhausted:
        running_budget["over_budget"] = True
        running_budget["budget_status"] = "over_budget"


def evaluate_model_gateway(
    manifest_or_path: str | Path | dict[str, Any],
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Evaluate a declared model gateway manifest and emit sealed routing decisions."""
    b = budgets or Budgets()
    if isinstance(manifest_or_path, (str, Path)):
        mpath = Path(manifest_or_path)
        manifest = _strict_read_json(mpath, b.max_bytes)
        target_label = mpath.name
    elif isinstance(manifest_or_path, dict):
        manifest = manifest_or_path
        target_label = "<inline_model_gateway_manifest>"
    else:
        raise TargetFailure("malformed", "Model gateway manifest must be a file path or dict", operation="model_gateway")

    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Model gateway manifest root must be a JSON object", operation="model_gateway")

    unknown_keys: list[str] = [f"manifest.{k}" for k in manifest if k not in _KNOWN_MANIFEST_KEYS]
    gateway_id = str(manifest.get("gateway_id") or "fleet-model-gateway").strip() or "fleet-model-gateway"

    if "as_of_utc" in manifest and manifest["as_of_utc"] is not None:
        as_of_dt, as_of_err = _parse_iso_utc(manifest["as_of_utc"])
        if as_of_err is not None or as_of_dt is None:
            raise TargetFailure("malformed", "as_of_utc must be a valid ISO-8601 UTC timestamp", operation="model_gateway")
    else:
        as_of_dt = datetime.now(timezone.utc)

    probe_max_age_s = DEFAULT_PROBE_MAX_AGE_S
    if "probe_max_age_s" in manifest and manifest["probe_max_age_s"] is not None:
        v = manifest["probe_max_age_s"]
        if not _is_strict_int(v) or v <= 0:
            raise TargetFailure("malformed", "probe_max_age_s must be a strict positive int", operation="model_gateway")
        probe_max_age_s = v

    decision_ttl_s = DEFAULT_DECISION_TTL_S
    if "decision_ttl_s" in manifest and manifest["decision_ttl_s"] is not None:
        v = manifest["decision_ttl_s"]
        if not _is_strict_int(v) or v <= 0:
            raise TargetFailure("malformed", "decision_ttl_s must be a strict positive int", operation="model_gateway")
        decision_ttl_s = v

    gw_allow_raw = manifest.get("allowlist")
    if gw_allow_raw is not None:
        if not isinstance(gw_allow_raw, list) or not all(isinstance(x, str) and x.strip() for x in gw_allow_raw):
            raise TargetFailure("malformed", "allowlist must be a list of endpoint label strings", operation="model_gateway")
        gateway_allowlist: list[str] | None = sorted({x.strip() for x in gw_allow_raw})
    else:
        gateway_allowlist = None

    # Compiled policy binding (optional unless requested/attached; when unbound => policy_status="unknown").
    require_cp_raw = manifest.get("require_compiled_policy", False)
    if not _is_strict_bool(require_cp_raw):
        raise TargetFailure("malformed", "require_compiled_policy must be a strict boolean", operation="model_gateway")
    policy_requested = (
        require_cp_raw is True
        or "compiled_policy" in manifest
        or "policy_source" in manifest
        or "expected_policy_hash" in manifest
    )
    compiled_policy_meta: dict[str, Any] = {
        "policy_status": "unknown",
        "policy_hash": None,
        "policy_seal": None,
        "policy_surface_id": "model_gateway",
    }
    compiled_bounds: dict[str, Any] | None = None
    if policy_requested:
        cp_art = manifest.get("compiled_policy")
        if cp_art is None:
            raise TargetFailure(
                "integrity",
                "Missing compiled_policy artifact for surface 'model_gateway' (fail closed; never falling back to defaults)",
                operation="model_gateway",
            )
        try:
            verified_cp = verify_compiled_policy(
                cp_art,
                expected_surface_id="model_gateway",
                policy_source=manifest.get("policy_source"),
                expected_policy_hash=manifest.get("expected_policy_hash"),
                as_of_utc=_fmt_utc(as_of_dt),
                operation="model_gateway",
            )
        except PolicyCompileFailure as exc:
            fk = "integrity" if exc.failure_kind in ("integrity", "malformed", "conflict") else "policy"
            raise TargetFailure(fk, exc.reason, operation="model_gateway") from exc
        compiled_bounds = verified_cp["surface_bounds"]
        compiled_policy_meta = {
            "policy_status": "match",
            "policy_hash": verified_cp["canonical_hash"],
            "policy_seal": verified_cp["policy_seal"],
            "policy_surface_id": "model_gateway",
        }
        # Compiled allowed_endpoints is authoritative; empty list = deny-all; widening manifest allowlist is refused.
        cp_eps = list(compiled_bounds["allowed_endpoints"])
        cp_eps_set = set(cp_eps)
        if gateway_allowlist is not None:
            widening = sorted(set(gateway_allowlist) - cp_eps_set)
            if widening:
                raise TargetFailure(
                    "policy",
                    f"Manifest allowlist widens compiled model_gateway allowed_endpoints with: {widening}",
                    operation="model_gateway",
                )
        else:
            gateway_allowlist = list(cp_eps)

    prior_raw = manifest.get("prior_decision_ids") or []
    if not isinstance(prior_raw, list) or not all(isinstance(x, str) for x in prior_raw):
        raise TargetFailure("malformed", "prior_decision_ids must be a list of strings", operation="model_gateway")
    seen_ids: set[str] = {x.strip() for x in prior_raw if x.strip()}

    raw_endpoints = manifest.get("endpoints")
    if raw_endpoints is not None and not isinstance(raw_endpoints, list):
        raise TargetFailure("malformed", "endpoints must be a list when provided", operation="model_gateway")

    endpoints: list[dict[str, Any]] = []
    endpoints_by_label: dict[str, dict[str, Any]] = {}
    for idx, raw_ep in enumerate(raw_endpoints or []):
        ep = _validate_endpoint_entry(raw_ep, idx, unknown_keys)
        if ep["label"] in endpoints_by_label:
            raise TargetFailure("conflict", f"Duplicate endpoint label rejected: {ep['label']!r}", operation="model_gateway")
        endpoints.append(ep)
        endpoints_by_label[ep["label"]] = ep

    # A free endpoint may never fall back to a paid (cap_metered/unknown) endpoint: silent billing is refused.
    for ep in endpoints:
        if ep["kind"] != "external_free":
            continue
        for fb_label in ep["fallbacks"]:
            fb_ep = endpoints_by_label.get(fb_label)
            if fb_ep is not None and fb_ep["cost_class"] not in _FREE_COST_CLASSES:
                raise TargetFailure(
                    "policy",
                    f"external_free endpoint {ep['label']!r} names non-free fallback {fb_label!r} (paid fallback refused)",
                    operation="model_gateway",
                )

    fingerprint_views, fingerprint_verdicts, fingerprint_enforcement, fingerprint_declared = _resolve_endpoint_fingerprints(
        manifest, endpoints_by_label, as_of_dt
    )

    raw_health = manifest.get("health_probes")
    health_by_label: dict[str, dict[str, Any]] = {}
    for ep in endpoints:
        h = _evaluate_health(ep["label"], raw_health, as_of_dt, probe_max_age_s, unknown_keys)
        health_by_label[ep["label"]] = h
        ep["health"] = h

    budget_state = _evaluate_budget_state(manifest.get("budget_state"), unknown_keys)
    manifest_step_budget = _evaluate_step_budget_bound(manifest.get("step_budget"), context="manifest.step_budget")

    if compiled_bounds is not None:
        # Enforce compiled step_limits (never allow manifest step_budget to widen compiled max_steps).
        cp_sl = compiled_bounds.get("step_limits")
        if isinstance(cp_sl, dict):
            cp_max_steps = int(cp_sl["max_steps"])
            cp_swf = float(cp_sl.get("soft_warn_fraction", DEFAULT_STEP_SOFT_WARN))
            if manifest_step_budget["max_steps"] is not None:
                if int(manifest_step_budget["max_steps"]) > cp_max_steps:
                    raise TargetFailure(
                        "policy",
                        f"Manifest step_budget.max_steps ({manifest_step_budget['max_steps']}) widens compiled policy max_steps ({cp_max_steps})",
                        operation="model_gateway",
                    )
            else:
                manifest_step_budget = _evaluate_step_budget_bound(
                    {"max_steps": cp_max_steps, "soft_warn_fraction": cp_swf},
                    context="compiled_policy.step_limits",
                )
        # Enforce compiled budget_caps (never allow manifest budget_state to exceed compiled caps).
        cp_bc = compiled_bounds.get("budget_caps")
        if isinstance(cp_bc, dict):
            if "max_tokens" in cp_bc and budget_state["max_tokens"] is not None and int(budget_state["max_tokens"]) > int(cp_bc["max_tokens"]):
                raise TargetFailure("policy", "Manifest budget_state.max_tokens widens compiled budget_caps.max_tokens", operation="model_gateway")
            if "max_cap_pct" in cp_bc and budget_state["cap_pct_limit"] is not None and float(budget_state["cap_pct_limit"]) > float(cp_bc["max_cap_pct"]):
                raise TargetFailure("policy", "Manifest budget_state.cap_pct_limit widens compiled budget_caps.max_cap_pct", operation="model_gateway")
            if "max_loops" in cp_bc and budget_state["max_loops"] is not None and int(budget_state["max_loops"]) > int(cp_bc["max_loops"]):
                raise TargetFailure("policy", "Manifest budget_state.max_loops widens compiled budget_caps.max_loops", operation="model_gateway")
        # Enforce compiled network_bounds on declared endpoint hosts.
        cp_nb = compiled_bounds.get("network_bounds")
        if isinstance(cp_nb, dict):
            allowed_hosts = set(cp_nb.get("allowed_hosts") or []) if "allowed_hosts" in cp_nb else None
            for ep in endpoints:
                ep_host = (urlsplit(ep["endpoint_url"]).hostname or "").strip().lower()
                if cp_nb.get("loopback_only") is True and ep_host not in _LOOPBACK_HOSTNAMES:
                    raise TargetFailure("policy", f"Endpoint {ep['label']!r} host {ep_host!r} violates compiled loopback_only=true", operation="model_gateway")
                if allowed_hosts is not None and ep_host not in allowed_hosts:
                    raise TargetFailure("policy", f"Endpoint {ep['label']!r} host {ep_host!r} is not in compiled network_bounds.allowed_hosts", operation="model_gateway")

    # Resolve active time-window bound (manifest and/or compiled policy; widening/override refused).
    require_tw_raw = manifest.get("require_time_window", False)
    if not _is_strict_bool(require_tw_raw):
        raise TargetFailure("malformed", "require_time_window must be a strict boolean", operation="model_gateway")
    require_time_window = bool(require_tw_raw)

    manifest_tw_bound: dict[str, Any] | None = None
    if "time_window_bound" in manifest and manifest["time_window_bound"] is not None:
        try:
            manifest_tw_bound = verify_time_window_bound(manifest["time_window_bound"], operation="model_gateway")
        except TimeWindowFailure as exc:
            raise TargetFailure(
                exc.failure_kind if exc.failure_kind in ("integrity", "malformed", "conflict") else "malformed",
                exc.reason,
                operation="model_gateway",
            ) from exc

    cp_tw_bound: dict[str, Any] | None = None
    if compiled_bounds is not None and isinstance(compiled_bounds.get("time_window"), dict):
        try:
            cp_tw_bound = verify_time_window_bound(compiled_bounds["time_window"], operation="model_gateway")
        except TimeWindowFailure as exc:
            raise TargetFailure("integrity", f"Compiled policy time_window invalid: {exc.reason}", operation="model_gateway") from exc

    if cp_tw_bound is not None and manifest_tw_bound is not None:
        if manifest_tw_bound["bound_hash"] != cp_tw_bound["bound_hash"]:
            raise TargetFailure(
                "policy",
                "Manifest time_window_bound overrides compiled policy time_window (bound_hash mismatch refused)",
                operation="model_gateway",
            )
    active_time_window = cp_tw_bound if cp_tw_bound is not None else manifest_tw_bound
    start_tw_decision: dict[str, Any] | None = None
    if active_time_window is not None:
        try:
            start_tw_decision = evaluate_time_window(
                "model_gateway",
                active_time_window,
                as_of=_fmt_utc(as_of_dt),
                operation="model_gateway",
            )
        except TimeWindowFailure as exc:
            raise TargetFailure(exc.failure_kind if exc.failure_kind in ("integrity", "malformed", "conflict") else "malformed", exc.reason, operation="model_gateway") from exc

    initial_budget = dict(budget_state)
    running_budget = dict(budget_state)

    raw_requests = manifest.get("requests")
    if raw_requests is not None and not isinstance(raw_requests, list):
        raise TargetFailure("malformed", "requests must be a list when provided", operation="model_gateway")

    decisions: list[dict[str, Any]] = []
    for idx, req in enumerate(raw_requests or []):
        if compiled_bounds is not None and isinstance(req, dict) and req.get("allowlist") is not None:
            r_al = req["allowlist"]
            if isinstance(r_al, list):
                cp_eps_set = set(compiled_bounds["allowed_endpoints"])
                widening_r = sorted({str(x).strip() for x in r_al if isinstance(x, str)} - cp_eps_set)
                if widening_r:
                    raise TargetFailure(
                        "policy",
                        f"requests[{idx}].allowlist widens compiled model_gateway allowed_endpoints with: {widening_r}",
                        operation="model_gateway",
                    )
        dec = _route_single_request(
            req,
            idx,
            endpoints_by_label=endpoints_by_label,
            health_by_label=health_by_label,
            budget_state=running_budget,
            manifest_step_budget=manifest_step_budget,
            gateway_allowlist=gateway_allowlist,
            compiled_policy_meta=compiled_policy_meta,
            active_time_window=active_time_window,
            require_time_window=require_time_window,
            fingerprint_views=fingerprint_views,
            fingerprint_enforcement=fingerprint_enforcement,
            as_of_dt=as_of_dt,
            default_ttl_s=decision_ttl_s,
            seen_ids=seen_ids,
            unknown_keys=unknown_keys,
        )
        decisions.append(dec)
        _reserve_budget(running_budget, dec)

    routed_count = sum(1 for d in decisions if d["decision"] == "routed")
    refused_count = sum(1 for d in decisions if d["decision"] == "refused")
    paused_count = sum(1 for d in decisions if d["decision"] == "paused")
    counts = {
        "endpoint_count": len(endpoints),
        "request_count": len(decisions),
        "routed_count": routed_count,
        "refused_count": refused_count,
        "paused_count": paused_count,
        "unknown_field_count": len(unknown_keys),
        "fingerprint_corroborated_count": sum(1 for v in fingerprint_views.values() if v["fingerprint_status"] == "corroborated"),
        "fingerprint_mismatch_count": sum(1 for v in fingerprint_views.values() if v["fingerprint_status"] == "mismatch"),
        "fingerprint_uncertain_count": sum(1 for v in fingerprint_views.values() if v["fingerprint_status"] == "uncertain"),
        "fingerprint_unknown_count": sum(1 for ep in endpoints if fingerprint_views.get(ep["label"], {}).get("fingerprint_status", "unknown") == "unknown"),
        "unknown_endpoint_count": sum(1 for ep in endpoints if ep["endpoint_status"] != "declared"),
        "healthy_endpoint_count": sum(1 for ep in endpoints if ep["health"]["status"] == "healthy"),
    }

    data: dict[str, Any] = {
        "schema": MODEL_GATEWAY_PORT_SCHEMA,
        "gateway_id": gateway_id,
        "as_of_utc": _fmt_utc(as_of_dt),
        "in_place": True,
        "vendored": False,
        "live_inference_path": False,
        "absence_claimable": False,
        "policy_surface_id": compiled_policy_meta["policy_surface_id"],
        "policy_status": compiled_policy_meta["policy_status"],
        "policy_hash": compiled_policy_meta["policy_hash"],
        "policy_seal": compiled_policy_meta["policy_seal"],
        "time_window_status": start_tw_decision["verdict"] if start_tw_decision is not None else "unknown",
        "time_window_bound_hash": active_time_window["bound_hash"] if active_time_window is not None else None,
        "time_window_shape_posture": start_tw_decision["window_shape_posture"] if start_tw_decision is not None else "unknown",
        "time_window_unrestricted_by_shape": bool(start_tw_decision["unrestricted_by_shape"]) if start_tw_decision is not None else False,
        "require_time_window": require_time_window,
        "budget_state": initial_budget,
        "post_batch_budget_state": running_budget,
        "allowlist_active": gateway_allowlist is not None,
        "allowlist": gateway_allowlist or [],
        "fingerprint_declared": fingerprint_declared,
        "fingerprint_enforcement": fingerprint_enforcement,
        "fingerprint_verdicts": fingerprint_verdicts,
        "endpoints": endpoints,
        "decisions": decisions,
        "unknown_keys": sorted(unknown_keys),
        "counts": counts,
        "limitations": list(_LIMITATIONS),
    }
    return make_envelope(
        target_path=target_label,
        detected_kind="model_gateway",
        facets={"model_gateway": {"state": "available", "data": data}},
    )


def verify_routing_decision(
    decision_or_env: dict[str, Any],
    *,
    expected_task_class: str | None = None,
    expected_target: str | None = None,
    seen_decision_ids: set[str] | None = None,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Verify seal, re-derived debit digest, consistency invariants, replay, expiry, and target."""
    if not isinstance(decision_or_env, dict):
        raise TargetFailure("integrity", "Routing decision must be a JSON object", operation="verify_routing_decision")

    if decision_or_env.get("schema") == "portal_core.envelope/1":
        exp_ev = "ev:" + sha256_hex(canonical_json({k: v for k, v in decision_or_env.items() if k != "evidence_id"}))
        if decision_or_env.get("evidence_id") != exp_ev:
            raise TargetFailure("integrity", "Envelope evidence_id mismatch", operation="verify_routing_decision")
        raise TargetFailure("selection", "Pass an individual decision dict from facets.model_gateway.data.decisions", operation="verify_routing_decision")

    dec = decision_or_env
    if dec.get("schema") != MODEL_ROUTING_DECISION_SCHEMA:
        raise TargetFailure("integrity", f"Unexpected routing decision schema {dec.get('schema')!r}", operation="verify_routing_decision")

    seal = dec.get("decision_seal")
    if not isinstance(seal, str) or not seal.startswith(ROUTING_SEAL_PREFIX):
        raise TargetFailure("integrity", "Missing or malformed decision_seal", operation="verify_routing_decision")
    if seal != compute_decision_seal(dec):
        raise TargetFailure("integrity", "decision_seal mismatch — decision forged or tampered", operation="verify_routing_decision")

    dec_id = dec.get("decision_id")
    if not isinstance(dec_id, str) or not dec_id.strip():
        raise TargetFailure("integrity", "Missing decision_id", operation="verify_routing_decision")
    if seen_decision_ids is not None and dec_id in seen_decision_ids:
        raise TargetFailure("conflict", f"Replayed decision_id rejected: {dec_id!r}", operation="verify_routing_decision")

    if dec.get("absence_claimable") is not False:
        raise TargetFailure("integrity", "absence_claimable must be strict false", operation="verify_routing_decision")

    if "policy_status" in dec:
        ps = dec.get("policy_status")
        if ps not in ("match", "drift", "unknown"):
            raise TargetFailure("integrity", f"Invalid policy_status {ps!r} on routing decision", operation="verify_routing_decision")
        if ps == "match":
            ph = dec.get("policy_hash")
            if not isinstance(ph, str) or not _HEX64_RX.match(ph):
                raise TargetFailure("integrity", "policy_status='match' requires a valid 64-lowercase-hex policy_hash", operation="verify_routing_decision")
        if ps == "drift" and dec.get("decision") == "routed":
            raise TargetFailure("integrity", "Routed decision cannot carry policy_status='drift'", operation="verify_routing_decision")

    if "fingerprint_status" in dec:
        fps = dec.get("fingerprint_status")
        if fps not in _FINGERPRINT_STATUSES:
            raise TargetFailure("integrity", f"Invalid fingerprint_status {fps!r} on routing decision", operation="verify_routing_decision")
        if dec.get("fingerprint_absence_claimable") is not False:
            raise TargetFailure("integrity", "fingerprint_absence_claimable must be strict false", operation="verify_routing_decision")
        enf = dec.get("fingerprint_enforcement")
        if enf not in _FINGERPRINT_BLOCKED_STATUSES:
            raise TargetFailure("integrity", f"Invalid fingerprint_enforcement {enf!r} on routing decision", operation="verify_routing_decision")
        if dec.get("decision") == "routed" and fps in _FINGERPRINT_BLOCKED_STATUSES[enf]:
            raise TargetFailure("integrity", f"Routed decision cannot carry blocked fingerprint_status={fps!r} under {enf}", operation="verify_routing_decision")
        if fps == "corroborated" and not dec.get("fingerprint_bank_digest"):
            raise TargetFailure("integrity", "fingerprint_status='corroborated' requires a pinned fingerprint_bank_digest", operation="verify_routing_decision")
        chosen_ep = dec.get("chosen_endpoint")
        mismatch_eps = dec.get("fingerprint_mismatch_endpoints")
        if mismatch_eps is not None:
            if not isinstance(mismatch_eps, list) or not all(isinstance(x, str) and x for x in mismatch_eps):
                raise TargetFailure("integrity", "fingerprint_mismatch_endpoints must be a list of non-empty strings", operation="verify_routing_decision")
            if chosen_ep is not None and chosen_ep in mismatch_eps:
                raise TargetFailure("integrity", f"Chosen endpoint {chosen_ep!r} cannot appear in fingerprint_mismatch_endpoints", operation="verify_routing_decision")
        if fps == "mismatch":
            if not dec.get("fingerprint_bank_digest"):
                raise TargetFailure("integrity", "fingerprint_status='mismatch' requires a pinned fingerprint_bank_digest", operation="verify_routing_decision")
            fiv = dec.get("fingerprint_interval")
            if not isinstance(fiv, dict) or fiv.get("lower") is None or fiv.get("upper") is None:
                raise TargetFailure("integrity", "fingerprint_status='mismatch' requires a bound fingerprint_interval", operation="verify_routing_decision")
            if not mismatch_eps:
                raise TargetFailure("integrity", "fingerprint_status='mismatch' requires non-empty fingerprint_mismatch_endpoints", operation="verify_routing_decision")
        trace_list = dec.get("fallback_chain_trace")
        reason_codes_list = dec.get("reason_codes") if isinstance(dec.get("reason_codes"), list) else []
        if isinstance(trace_list, list):
            if dec.get("decision") == "routed" and chosen_ep is not None:
                for hop in trace_list:
                    if isinstance(hop, dict) and hop.get("endpoint") == chosen_ep and hop.get("fingerprint_status") is not None:
                        if hop.get("fingerprint_status") != fps:
                            raise TargetFailure("integrity", f"Chosen endpoint {chosen_ep!r} trace fingerprint_status={hop.get('fingerprint_status')!r} disagrees with decision fingerprint_status={fps!r}", operation="verify_routing_decision")
            elif dec.get("decision") == "refused":
                has_mismatch_hop = any(isinstance(hop, dict) and hop.get("fingerprint_status") == "mismatch" for hop in trace_list)
                has_mismatch_reason = "fingerprint_mismatch" in reason_codes_list
                if (has_mismatch_hop or has_mismatch_reason) and fps != "mismatch":
                    raise TargetFailure("integrity", f"Refused decision with fingerprint mismatch must carry fingerprint_status='mismatch', got {fps!r}", operation="verify_routing_decision")
                if fps == "mismatch" and not (has_mismatch_hop or has_mismatch_reason):
                    raise TargetFailure("integrity", "Refused decision carrying fingerprint_status='mismatch' must reference mismatch in trace or reason_codes", operation="verify_routing_decision")

    if "governed_run" in dec:
        if not _is_strict_bool(dec["governed_run"]):
            raise TargetFailure("integrity", "governed_run must be a strict boolean", operation="verify_routing_decision")
        if dec["governed_run"] is True:
            if dec.get("decision") != "routed":
                raise TargetFailure("integrity", "Refused decision cannot claim governed_run=true", operation="verify_routing_decision")
            if dec.get("budget_status") != "within_budget":
                raise TargetFailure("integrity", "Decision with non-within_budget status cannot claim governed_run=true", operation="verify_routing_decision")
            if dec.get("step_budget_status") != "declared":
                raise TargetFailure("integrity", "Decision with unknown/exhausted step budget cannot claim governed_run=true", operation="verify_routing_decision")
            sb_bound = (dec.get("applied_bounds") or {}).get("step_budget")
            if not isinstance(sb_bound, dict) or not _is_strict_int(sb_bound.get("max_steps")):
                raise TargetFailure("integrity", "governed_run=true requires declared applied_bounds.step_budget.max_steps", operation="verify_routing_decision")
            if int(sb_bound["max_steps"]) < MIN_STEP_BUDGET or int(sb_bound["max_steps"]) > MAX_STEP_BUDGET:
                raise TargetFailure("integrity", "governed_run=true step_budget.max_steps out of bounds", operation="verify_routing_decision")
            if sb_bound.get("phase") == "exhausted" or sb_bound.get("status") != "declared":
                raise TargetFailure("integrity", "governed_run=true cannot use exhausted/unknown step budget", operation="verify_routing_decision")

    if expected_task_class is not None and dec.get("task_class") != expected_task_class:
        raise TargetFailure("conflict", f"Decision task_class mismatch: {dec.get('task_class')!r} != {expected_task_class!r}", operation="verify_routing_decision")
    if expected_target is not None and dec.get("target") != expected_target:
        raise TargetFailure("conflict", f"Decision target mismatch: {dec.get('target')!r} != {expected_target!r}", operation="verify_routing_decision")

    if as_of_utc is not None:
        ref_dt, ref_err = _parse_iso_utc(as_of_utc)
        exp_dt, exp_err = _parse_iso_utc(dec.get("expires_at_utc"))
        if ref_err is not None or ref_dt is None or exp_err is not None or exp_dt is None:
            raise TargetFailure("integrity", "Invalid decision expiry timestamp", operation="verify_routing_decision")
        if exp_dt <= ref_dt:
            raise TargetFailure("integrity", f"Routing decision {dec_id!r} expired at {dec.get('expires_at_utc')}", operation="verify_routing_decision")

    debit = dec.get("ledger_debit")
    if not isinstance(debit, dict):
        raise TargetFailure("integrity", "Missing ledger_debit object", operation="verify_routing_decision")
    if debit.get("debit_digest") != _compute_debit_digest(debit):
        raise TargetFailure("integrity", "ledger_debit.debit_digest mismatch", operation="verify_routing_decision")

    if dec.get("decision") == "routed":
        chosen = dec.get("chosen_endpoint")
        allowlist = dec.get("effective_allowlist") or []
        allowlist_active = dec.get("allowlist_active") is True
        if (allowlist_active or allowlist) and chosen not in allowlist:
            raise TargetFailure("integrity", "Inconsistent decision: chosen_endpoint violates effective_allowlist", operation="verify_routing_decision")
        bounds = dec.get("applied_bounds")
        if not isinstance(bounds, dict):
            raise TargetFailure("integrity", "Routed decision missing applied_bounds", operation="verify_routing_decision")
        _validate_loop_count(bounds.get("loop_count"), "applied_bounds.loop_count")
        if dec.get("cost_class") == "cap_metered":
            if dec.get("budget_status") != "within_budget":
                raise TargetFailure("integrity", "Inconsistent decision: cap_metered route without within_budget status", operation="verify_routing_decision")
            if not _is_valid_digest(debit.get("receipt_digest")):
                raise TargetFailure("integrity", "Inconsistent decision: cap_metered route missing valid receipt_digest", operation="verify_routing_decision")
        elif dec.get("cost_class") == "local_free":
            if dec.get("endpoint_kind") != "local":
                raise TargetFailure("integrity", "Inconsistent decision: local_free cost_class requires endpoint_kind='local'", operation="verify_routing_decision")
            cap_d = debit.get("cap_pct_debit")
            if not _is_strict_number(cap_d) or float(cap_d) != 0.0:
                raise TargetFailure("integrity", "Inconsistent decision: local_free route must have 0.0 cap_pct_debit", operation="verify_routing_decision")
        elif dec.get("cost_class") == "external_free":
            if dec.get("endpoint_kind") != "external_free":
                raise TargetFailure("integrity", "Inconsistent decision: external_free cost_class requires endpoint_kind='external_free'", operation="verify_routing_decision")
            cap_d = debit.get("cap_pct_debit")
            if not _is_strict_number(cap_d) or float(cap_d) != 0.0:
                raise TargetFailure("integrity", "Inconsistent decision: external_free route must have 0.0 cap_pct_debit", operation="verify_routing_decision")
        else:
            raise TargetFailure("integrity", f"Invalid cost_class on routed decision: {dec.get('cost_class')!r}", operation="verify_routing_decision")
    elif dec.get("decision") == "refused":
        if debit.get("debit_allowed") is not False:
            raise TargetFailure("integrity", "Refused decision cannot allow debit", operation="verify_routing_decision")
    elif dec.get("decision") == "paused":
        if debit.get("debit_allowed") is not False:
            raise TargetFailure("integrity", "Paused decision cannot allow debit", operation="verify_routing_decision")
        if dec.get("chosen_endpoint") is not None:
            raise TargetFailure("integrity", "Paused decision cannot name a chosen_endpoint", operation="verify_routing_decision")
        if dec.get("governed_run") is not False:
            raise TargetFailure("integrity", "Paused decision cannot claim governed_run=true", operation="verify_routing_decision")
    else:
        raise TargetFailure("integrity", f"Unexpected decision state {dec.get('decision')!r}", operation="verify_routing_decision")

    return dec


def record_completion_debit(
    decision: dict[str, Any],
    *,
    receipt_digest: str | None,
    actual_tokens: int,
    actual_loops: int,
    actual_cap_pct: float | None = None,
    seen_decision_ids: set[str] | None = None,
    expected_task_class: str | None = None,
    expected_target: str | None = None,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Bind a completion debit to a verified routing decision and receipt digest (rejecting replays)."""
    dec = verify_routing_decision(
        decision,
        expected_task_class=expected_task_class,
        expected_target=expected_target,
        seen_decision_ids=seen_decision_ids,
        as_of_utc=as_of_utc,
    )
    if dec["decision"] != "routed":
        raise TargetFailure("integrity", "Cannot debit a refused routing decision", operation="record_completion_debit")
    if not _is_strict_int(actual_tokens) or actual_tokens <= 0:
        raise TargetFailure("malformed", "actual_tokens must be a strict positive integer", operation="record_completion_debit")
    _validate_loop_count(actual_loops, "actual_loops")

    auth_tokens = int(dec["applied_bounds"]["max_tokens"])
    auth_loops = int(dec["applied_bounds"]["loop_count"])
    debit_tokens = int(dec["ledger_debit"]["tokens_debit"])
    debit_loops = int(dec["ledger_debit"]["loops_debit"])
    if actual_tokens > auth_tokens or actual_tokens > debit_tokens:
        raise TargetFailure("policy", f"actual_tokens ({actual_tokens}) exceeds decision authorized bound ({auth_tokens})", operation="record_completion_debit")
    if actual_loops > auth_loops or actual_loops > debit_loops:
        raise TargetFailure("policy", f"actual_loops ({actual_loops}) exceeds decision authorized bound ({auth_loops})", operation="record_completion_debit")

    cost_class = dec["cost_class"]
    if cost_class == "cap_metered":
        if not _is_valid_digest(receipt_digest):
            raise TargetFailure("integrity", "cap_metered debit requires a valid receipt_digest", operation="record_completion_debit")
        if actual_cap_pct is None or not _is_strict_number(actual_cap_pct) or float(actual_cap_pct) < 0.0:
            raise TargetFailure("malformed", "cap_metered debit requires finite non-negative actual_cap_pct", operation="record_completion_debit")
        est_cap = dec["ledger_debit"].get("cap_pct_debit")
        if not _is_strict_number(est_cap) or float(actual_cap_pct) > float(est_cap):
            raise TargetFailure("policy", f"actual_cap_pct ({actual_cap_pct}) exceeds decision estimate ({est_cap})", operation="record_completion_debit")
        cap_debit = float(actual_cap_pct)
    else:
        if actual_cap_pct is not None and (not _is_strict_number(actual_cap_pct) or float(actual_cap_pct) != 0.0):
            raise TargetFailure("integrity", "local_free route must debit 0.0 cap_pct", operation="record_completion_debit")
        cap_debit = 0.0

    if seen_decision_ids is not None:
        seen_decision_ids.add(dec["decision_id"])

    debit_record: dict[str, Any] = {
        "schema": MODEL_DEBIT_SCHEMA,
        "decision_id": dec["decision_id"],
        "decision_seal": dec["decision_seal"],
        "chosen_endpoint": dec["chosen_endpoint"],
        "cost_class": cost_class,
        "receipt_digest": receipt_digest.strip() if isinstance(receipt_digest, str) and receipt_digest.strip() else None,
        "cap_pct_debit": cap_debit,
        "tokens_debit": actual_tokens,
        "loops_debit": actual_loops,
        "recorded_at_utc": as_of_utc or utc_now_iso(),
    }
    debit_record["debit_digest"] = _compute_debit_digest(debit_record)
    return debit_record


def run_model_gateway_manifest(manifest_path: str | Path) -> dict[str, Any]:
    """Run model gateway routing on a manifest and pack portalb bundle + kg_triples."""
    env = evaluate_model_gateway(manifest_path)
    data = env["facets"]["model_gateway"]["data"]
    core_bundle: dict[str, Any] = {
        "schema": "portal_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-portal-hub",
        "case_id": data["gateway_id"],
        "envelope_count": 1,
        "envelopes": [env],
    }
    core_bundle["bundle_id"] = "portalb:" + sha256_hex(canonical_json(core_bundle))
    kg_triples = export_kg_triples(core_bundle)
    return {
        "schema": MODEL_GATEWAY_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "gateway_id": data["gateway_id"],
        "in_place": True,
        "vendored": False,
        "live_inference_path": False,
        "absence_claimable": False,
        "counts": data["counts"],
        "budget_state": data["budget_state"],
        "decisions": data["decisions"],
        "limitations": data["limitations"],
        "bundle": core_bundle,
        "kg_triples": kg_triples,
    }
