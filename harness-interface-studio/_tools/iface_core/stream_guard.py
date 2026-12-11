"""Pure-stdlib Vercel/Gemini streaming SSE endpoint, CORS preflight & secret boundary auditor."""

from __future__ import annotations

from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure


def audit_streaming_endpoint(payload: dict[str, Any], *, target_path: str = "<stream>") -> dict[str, Any]:
    """Verify CORS allowlist, Edge/Node runtime, SSE/chunk headers, AbortController & key isolation."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Streaming spec must be a JSON object", operation="audit_streaming_endpoint")

    route = str(payload.get("route") or "/api/chat")
    runtime = str(payload.get("runtime") or "edge").lower()
    cors_origins = [str(o) for o in (payload.get("cors_origins") or [])]
    allow_credentials = bool(payload.get("allow_credentials", False))
    headers = {str(k).lower(): str(v).lower() for k, v in (payload.get("response_headers") or {}).items()}
    supports_abort = bool(payload.get("supports_abort_controller", True))
    client_exposes_key = bool(payload.get("exposes_api_key_in_client", False))

    violations: list[str] = []
    if runtime not in ("edge", "nodejs"):
        violations.append(f"Unsupported runtime {runtime!r}")
    if "*" in cors_origins and allow_credentials:
        violations.append("CORS wildcard '*' combined with allow_credentials=True is forbidden")
    if not cors_origins:
        violations.append("Explicit CORS allowlist is missing")
    cache_hdr = headers.get("cache-control", "")
    if "no-cache" not in cache_hdr and "no-transform" not in cache_hdr:
        violations.append("Streaming response requires Cache-Control no-cache / no-transform")
    if not supports_abort:
        violations.append("Stream consumer missing AbortController cleanup on unmount")
    if client_exposes_key:
        violations.append("GEMINI_API_KEY must stay server-side (never NEXT_PUBLIC_*)")

    data = {
        "route": route,
        "runtime": runtime,
        "cors_origin_count": len(cors_origins),
        "supports_abort_controller": supports_abort,
        "server_key_isolated": not client_exposes_key,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="streaming_endpoint_audit",
        facets={"streaming_guard": {"state": "available", "data": data}},
    )
