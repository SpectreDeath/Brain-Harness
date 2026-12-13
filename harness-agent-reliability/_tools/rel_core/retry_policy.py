"""Strict retry-error taxonomy & fail-closed safety refusal policy."""

from __future__ import annotations

import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex

NON_RETRYABLE_CODES = frozenset({
    "subscription_sharing_usage_limit_exceeded",
    "subscription_sharing_user_not_eligible",
    "subscription_sharing_unsupported_capability",
    "subscription_sharing_route_not_supported",
    "subscription_sharing_invalid_user",
    "chatpass_v2_scope_not_authorized",
    "chatpass_v2_invalid_authorization_context",
    "insufficient_quota",
    "quota_exceeded",
    "usage_limit_reached",
    "billing_hard_limit_reached",
    "invalid_api_key",
    "authentication_error",
    "permission_error",
    "invalid_request_error",
    "context_length_exceeded",
    "model_not_found",
    "content_policy_violation",
})

TRANSIENT_HTTP_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


def classify_failure_retry(
    error_code: str | None = None,
    *,
    http_status: int | None = None,
    is_safety_refusal: bool = False,
    attempt: int = 1,
    max_retries: int = 5,
    source_label: str = "<retry_policy>",
) -> dict[str, Any]:
    """Classify failure as RETRY_BACKOFF, HALT_NON_RETRYABLE, or HALT_SAFETY_REFUSAL (fail-closed)."""
    code = (error_code or "").strip().lower()
    retryable = False
    decision = "HALT_NON_RETRYABLE"
    reason = "unspecified_failure"

    if is_safety_refusal or code in ("content_policy_violation", "safety_refusal", "refusal"):
        decision = "HALT_SAFETY_REFUSAL"
        reason = f"safety_refusal:{code or 'classifier'}"
    elif code in NON_RETRYABLE_CODES:
        decision = "HALT_NON_RETRYABLE"
        reason = f"non_retryable_code:{code}"
    elif (http_status in TRANSIENT_HTTP_STATUSES or code in ("timeout", "connection_error", "rate_limit_exceeded")) and attempt <= max_retries:
        decision = "RETRY_BACKOFF"
        retryable = True
        reason = f"transient:{http_status or code}"
    elif attempt > max_retries:
        decision = "HALT_RETRY_BUDGET_EXHAUSTED"
        reason = f"attempt_{attempt}_exceeds_max_{max_retries}"

    data = {
        "error_code": code or None,
        "http_status": http_status,
        "attempt": attempt,
        "max_retries": max_retries,
        "decision": decision,
        "retryable": retryable,
        "reason": reason,
        "keep_partial_output": False,
        "execute_partial_tools": False,
        "allow_cross_model_fallback": False,
    }
    facets = {
        "retry_policy": make_facet(
            "retry_policy",
            data,
            coverage=CoverageDeclaration.complete("root"),
            item_count=1,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="reliability_retry_policy",
        facets=facets,
        signatures=[make_signature("retry_policy", decision, {"retryable": retryable})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )


def audit_retry_trace(
    events: list[dict[str, Any]],
    *,
    max_retries: int = 5,
    source_label: str = "<retry_trace>",
) -> dict[str, Any]:
    """Audit a recorded sequence of error/refusal events for forbidden retries or leaked partial output."""
    violations: list[str] = []
    for idx, ev in enumerate(events):
        is_refusal = bool(ev.get("is_safety_refusal", False))
        cls = classify_failure_retry(
            ev.get("error_code"),
            http_status=ev.get("http_status"),
            is_safety_refusal=is_refusal,
            attempt=int(ev.get("attempt", 1)),
            max_retries=max_retries,
        )["facets"]["retry_policy"]["data"]
        if cls["decision"] == "HALT_SAFETY_REFUSAL":
            if bool(ev.get("kept_partial_output", False)):
                violations.append(f"event[{idx}]:safety_refusal_kept_partial_output")
            if bool(ev.get("executed_partial_tools", False)):
                violations.append(f"event[{idx}]:safety_refusal_executed_tools")
            if bool(ev.get("retried_on_other_model", False)):
                violations.append(f"event[{idx}]:safety_refusal_cross_model_retry")
        elif not cls["retryable"] and bool(ev.get("was_retried", False)):
            violations.append(f"event[{idx}]:retried_non_retryable_{cls['error_code']}")

    data = {
        "event_count": len(events),
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="reliability_retry_trace",
        facets={"retry_trace_audit": make_facet("retry_trace_audit", data, coverage=CoverageDeclaration.complete("root"), item_count=len(events))},
        signatures=[make_signature("retry_trace", str(data["valid"]), {"violations": len(violations)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
