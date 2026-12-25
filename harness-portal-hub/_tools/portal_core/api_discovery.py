"""Pure-stdlib typed API surface discovery from declared OpenAPI-like JSON and HTML forms.

Original stdlib implementation (no new dependencies, no live network):
- Parses declared OpenAPI-like JSON specs and HTML forms strictly as inert data; NEVER
  executes scripts/event handlers, evaluates code, or performs network requests.
- Core invariant: **anything unparsed, unknown, or undeclared can never read complete,
  read_only_bounded, or absence_claimable.**
- Derives typed endpoint ports: endpoint_id, method, normalized path, params (with type,
  required, validated bounds), auth state/status, and bounds status.
- Empty surfaces and summary-only path items (0 operations) yield coverage ``"unknown"``,
  ``surface_complete: false``, and ``absence_claimable: false``.
- Parses top-level ``webhooks`` and operation-level ``callbacks`` as visible endpoints
  (mutating per HTTP method); empty/unresolved webhooks or runtime callback expressions
  keep the surface incomplete/unknown.
- Escalation-only ``x-mutating`` rule: unknown/non-standard methods (including ``TRACE``
  and ``CONNECT``) remain unknown-mutating regardless of ``x-mutating: false``; strict
  booleans only (never coerce ``"false"``, ``0``, or ``null``).
- Local JSON-pointer ``$ref`` resolution (depth-bounded, cycle-safe); external ``$ref``
  targets are NEVER fetched/opened and remain unresolved/unknown, as do circular and
  dangling refs across paths, operations, parameters, requestBody, responses, webhooks,
  and callbacks.
- Distinct auth states: absent ``security``, ``security: null``, and ``security: []``
  all read ``status: "unknown"`` (never bounded/complete); explicit unauthenticated
  access requires strict ``x-auth-none: true``.
- Unknown/typo'd keys at every OpenAPI level are recorded in ``unknown_keys`` /
  ``unknown_surface_reasons`` and count against completeness — never vanish silently.
- HTML forms: missing ``method`` is ``"UNKNOWN"`` (never browser-default ``GET``); HTML
  boolean ``required`` attribute is always ``True`` even when written ``required="false"``;
  ``<button>``/``<input>`` ``formaction``/``formmethod`` overrides emit derived endpoints;
  nested or unclosed ``<form>`` tags force incomplete/unknown.
- Observed vs declared cross-check uses explicit template matching (literal segments,
  segment count, path-param type/pattern checks) — never raw string equality or wildcard
  matching.
- Policy-bound ``apis:<sha256>`` seal binds ``require_surface_seal``,
  ``fail_on_undeclared_mutating``, optional declared counts, sources, full normalized
  endpoints, undeclared endpoints, and unknown surface reasons; any post-seal flip fails
  verification before gates run.
- Limitations / declared residuals: ``apis:`` seals are unkeyed SHA-256 tamper-evident
  checksums (not keyed cryptographic signatures); a fully re-sealed, self-consistent
  forgery without a secret key is out of scope unless keyed signing is introduced.
  External ``$ref`` targets are never fetched or opened. Dynamic JS routes, undocumented
  runtime handlers, live server-side auth/rate-limit enforcement, and non-OpenAPI /
  non-HTML-form specs (GraphQL SDL, gRPC ``.proto``, WSDL, HAR) are out of scope.
"""

from __future__ import annotations

import hmac
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
from typing import Any
from urllib.parse import unquote, urlsplit

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

API_SURFACE_SCHEMA = "portal_core.api_surface/1"
API_SURFACE_REPORT_SCHEMA = "portal_core.api_surface_pipeline_report/1"

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
NON_STANDARD_KNOWN_METHODS = frozenset({"TRACE", "CONNECT"})
KNOWN_METHODS = SAFE_METHODS | MUTATING_METHODS | NON_STANDARD_KNOWN_METHODS
KNOWN_PARAM_TYPES = frozenset({"string", "integer", "number", "boolean", "array", "object", "file"})
KNOWN_PARAM_LOCATIONS = frozenset({"query", "path", "header", "cookie", "body", "form"})

MAX_FILES = 200
MAX_ENDPOINTS = 2_000
MAX_PARAMS_PER_ENDPOINT = 200
MAX_LABEL_BYTES = 256
MAX_REF_DEPTH = 16

_SEAL_RX = re.compile(r"^apis:[0-9a-f]{64}$")
_CONTROL_CHAR_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LOCAL_PATH_RX = re.compile(r"(?i)(?:[A-Za-z]:\\|/Users/|/home/[^/\s]+/)[^\s\"']*")
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,159}$")
_PATH_PARAM_RX = re.compile(r"\{[^}/]+\}")
_PATH_PARAM_NAME_RX = re.compile(r"^\{([^{}/]+)\}$")
_SECRET_NAME_RX = re.compile(r"(?i)(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key|bearer|credential|cookie)")
_CSRF_NAME_RX = re.compile(r"(?i)(?:csrf|xsrf|_token|authenticity_token)")
_SUSPICIOUS_INERT_RX = re.compile(
    r"(?i)(?:<\s*script\b|javascript:|vbscript:|data:text/html|\beval\s*\(|\bexec\s*\(|ignore\s+(?:all\s+)?previous\s+instructions)"
)

_ALLOWED_MANIFEST_KEYS = frozenset({
    "surface_id",
    "label",
    "files_root",
    "openapi_files",
    "html_files",
    "openapi_specs",
    "html_forms",
    "observed_endpoints",
    "require_surface_seal",
    "fail_on_undeclared_mutating",
    "endpoint_count",
    "mutating_count",
    "surface_seal",
})
_ALLOWED_OBSERVED_KEYS = frozenset({"method", "path", "label", "source"})
_ALLOWED_BOUNDS_KEYS = frozenset({"max_bytes", "max_rows", "rate_limit", "timeout_ms", "pagination_max"})

_KNOWN_OPENAPI_TOP_KEYS = frozenset({
    "openapi",
    "swagger",
    "info",
    "servers",
    "paths",
    "webhooks",
    "components",
    "security",
    "tags",
    "externalDocs",
    "jsonSchemaDialect",
    "x-bounds",
    "x-auth-none",
})
_KNOWN_PATH_ITEM_META_KEYS = frozenset({"parameters", "summary", "description", "servers", "$ref"})
_KNOWN_PATH_ITEM_KEYS = _KNOWN_PATH_ITEM_META_KEYS | frozenset(m.lower() for m in KNOWN_METHODS)
_KNOWN_OP_KEYS = frozenset({
    "operationId",
    "summary",
    "description",
    "parameters",
    "requestBody",
    "responses",
    "security",
    "callbacks",
    "deprecated",
    "tags",
    "servers",
    "externalDocs",
    "x-bounds",
    "x-mutating",
    "x-auth-none",
    "$ref",
})
_KNOWN_PARAM_KEYS = frozenset({
    "name",
    "in",
    "required",
    "schema",
    "type",
    "description",
    "deprecated",
    "allowEmptyValue",
    "style",
    "explode",
    "example",
    "examples",
    "$ref",
})
_KNOWN_SCHEMA_KEYS = frozenset({
    "type",
    "format",
    "title",
    "description",
    "default",
    "nullable",
    "readOnly",
    "writeOnly",
    "deprecated",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
    "pattern",
    "enum",
    "properties",
    "required",
    "items",
    "additionalProperties",
    "oneOf",
    "anyOf",
    "allOf",
    "example",
    "$ref",
})
_KNOWN_REQUEST_BODY_KEYS = frozenset({"description", "content", "required", "$ref"})
_KNOWN_SERVER_KEYS = frozenset({"url", "description", "variables"})
_OPENAPI_V3_RX = re.compile(r"^3\.\d+(?:\.\d+)?$")

_LIMITATIONS: list[str] = [
    "OpenAPI specs and HTML forms are parsed strictly as inert data with no live network calls and no script execution.",
    "Anything unparsed, unknown, missing, or undeclared (auth, bounds, method, action, param type/required, webhooks, callbacks, nested forms, unknown keys, or $ref gaps) remains unknown/incomplete and never reads complete, read_only_bounded, or absence_claimable.",
    "Concrete servers URLs bind target hosts into typed ports, seals, and KG triples; templated, relative, or empty servers and missing/non-3.x openapi version or missing/incomplete info block completeness. When servers is omitted from a spec, target host binding is unspecified/relative-only.",
    "External $ref targets are never fetched or opened and always remain unresolved/unknown; circular and dangling local $ref targets also block completeness.",
    "apis: seals are unkeyed SHA-256 tamper-evident checksums (not keyed cryptographic signatures); a fully re-sealed, self-consistent forgery without a secret key is out of scope unless keyed signing is introduced.",
    "Dynamic JS routes, undocumented runtime handlers, live server-side auth/rate-limit enforcement, and non-OpenAPI/non-HTML-form specs (GraphQL SDL, gRPC .proto, WSDL, HAR) are out of scope.",
    "De-scoped OpenAPI schema edge residuals: servers: null (treated as absent/unspecified host), invalid/out-of-range port numbers in servers URLs (e.g. https://api.example.com:99999), and strict OpenAPI 3.x minor-version allowlisting (any ^3.\\d+(?:\\.\\d+)?$ such as 3.999 is accepted by the version regex).",
]


def _reject_json_constant(token: str) -> Any:
    raise TargetFailure("malformed", f"Non-finite JSON constant rejected: {token}", operation="discover_api_surface")


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise TargetFailure("conflict", f"Duplicate JSON key {k!r} rejected", operation="discover_api_surface")
        out[k] = v
    return out


def _strict_read_json(path: Path, max_bytes: int) -> Any:
    if not path.is_file():
        raise TargetFailure("access", f"Missing file: {path.name}", operation="discover_api_surface")
    if path.stat().st_size > max_bytes:
        raise TargetFailure("selection", f"File exceeds {max_bytes} bytes: {path.name}", operation="discover_api_surface")
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        return json.loads(text, parse_constant=_reject_json_constant, object_pairs_hook=_reject_dup_keys)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in {path.name}: {exc}", operation="discover_api_surface") from exc


def _strict_read_text(path: Path, max_bytes: int) -> str:
    if not path.is_file():
        raise TargetFailure("access", f"Missing file: {path.name}", operation="discover_api_surface")
    if path.stat().st_size > max_bytes:
        raise TargetFailure("selection", f"File exceeds {max_bytes} bytes: {path.name}", operation="discover_api_surface")
    return path.read_text(encoding="utf-8", errors="replace")


def _reject_unknown_keys(obj: dict[str, Any], allowed: frozenset[str], *, context: str) -> None:
    extra = sorted(set(obj.keys()) - allowed)
    if extra:
        raise TargetFailure("malformed", f"Unknown key(s) in {context}: {extra}", operation="discover_api_surface")


def _require_strict_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict boolean (true/false), got {type(value).__name__}={value!r}",
            operation="discover_api_surface",
        )
    return value


def _require_optional_strict_bool(value: Any, *, field_name: str) -> bool | None:
    if value is None:
        return None
    return _require_strict_bool(value, field_name=field_name)


def _require_nonneg_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict non-negative integer, got {type(value).__name__}={value!r}",
            operation="discover_api_surface",
        )
    return value


def _require_finite_number(value: Any, *, field_name: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a finite number, got {type(value).__name__}={value!r}",
            operation="discover_api_surface",
        )
    if not math.isfinite(float(value)):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be finite (NaN/Infinity rejected), got {value!r}",
            operation="discover_api_surface",
        )
    return value


def _require_id(raw: Any, *, field_name: str) -> str:
    if not isinstance(raw, str):
        raise TargetFailure("malformed", f"Field {field_name!r} must be a non-empty string", operation="discover_api_surface")
    val = _CONTROL_CHAR_RX.sub("", raw).strip()
    if not val or not _SAFE_ID_RX.match(val):
        raise TargetFailure("malformed", f"Invalid identifier in {field_name!r}: {raw!r}", operation="discover_api_surface")
    return val


def _sanitize_label(raw: Any, *, fallback: str, flags: list[dict[str, str]], ref: str) -> str:
    text = _CONTROL_CHAR_RX.sub("", str(raw if raw is not None else "")).strip()
    if not text:
        return fallback
    if _LOCAL_PATH_RX.search(text):
        text = _LOCAL_PATH_RX.sub("<path>", text)
    if _SUSPICIOUS_INERT_RX.search(text):
        flags.append({"ref": ref, "action": "kept_as_inert_data", "reason": "suspicious_markup_or_exec_pattern"})
    encoded = text.encode("utf-8")
    if len(encoded) > MAX_LABEL_BYTES:
        text = encoded[:MAX_LABEL_BYTES].decode("utf-8", errors="ignore").rstrip()
    return text or fallback


def _safe_relative_file(raw: Any, *, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise TargetFailure("malformed", f"Field {field_name!r} must be a non-empty relative path", operation="discover_api_surface")
    text = raw.strip()
    if "\x00" in text or "\\" in text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise TargetFailure("access", f"Absolute or non-portable path refused in {field_name!r}: {text!r}", operation="discover_api_surface")
    parts = text.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise TargetFailure("access", f"Path traversal refused in {field_name!r}: {text!r}", operation="discover_api_surface")
    return text


def _resolve_confined(root: Path, rel: str, *, field_name: str) -> Path:
    root_resolved = root.resolve()
    candidate = root / rel
    cursor = candidate
    while cursor != root and cursor.parent != cursor:
        if cursor.is_symlink():
            raise TargetFailure("access", f"Symlinked input refused in {field_name!r}: {rel!r}", operation="discover_api_surface")
        cursor = cursor.parent
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root_resolved)
    except (ValueError, OSError) as exc:
        raise TargetFailure("access", f"Path escapes confined root in {field_name!r}: {rel!r}", operation="discover_api_surface") from exc
    if not resolved.is_file():
        raise TargetFailure("access", f"Missing file in {field_name!r}: {rel!r}", operation="discover_api_surface")
    return resolved


def _unquote_fixed_point(text: str, *, max_rounds: int = 4) -> str:
    cur = text
    for _ in range(max_rounds):
        nxt = unquote(cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def _validate_endpoint_path(raw: Any, *, context: str, allow_external_url: bool = False) -> tuple[str, bool]:
    """Validate an API endpoint path or HTML form action, rejecting traversal & dangerous schemes."""
    if not isinstance(raw, str) or not raw.strip():
        raise TargetFailure("malformed", f"Empty endpoint path in {context}", operation="discover_api_surface")
    text = raw.strip()
    if "\x00" in text or _CONTROL_CHAR_RX.search(text):
        raise TargetFailure("access", f"Control character or NUL refused in {context}", operation="discover_api_surface")
    lower = text.lower()
    if lower.startswith(("javascript:", "vbscript:", "data:", "file:")):
        raise TargetFailure("access", f"Disallowed scheme in {context}: {text[:40]!r}", operation="discover_api_surface")

    decoded = _unquote_fixed_point(text)
    if "\x00" in decoded or _CONTROL_CHAR_RX.search(decoded):
        raise TargetFailure("access", f"Encoded control character or NUL refused in {context}", operation="discover_api_surface")
    external = False
    path_part = text
    if "://" in text:
        if not allow_external_url:
            raise TargetFailure("access", f"Full URL disallowed in {context}: {text[:60]!r}", operation="discover_api_surface")
        parsed = urlsplit(text)
        if parsed.scheme.lower() not in {"http", "https"}:
            raise TargetFailure("access", f"Disallowed URL scheme in {context}: {parsed.scheme!r}", operation="discover_api_surface")
        path_part = parsed.path or "/"
        external = True

    if "\\" in text or "\\" in decoded:
        raise TargetFailure("access", f"Backslash path traversal refused in {context}", operation="discover_api_surface")
    check_path = _unquote_fixed_point(path_part).split("?", 1)[0].split("#", 1)[0]
    segments = [seg for seg in check_path.split("/") if seg != ""]
    if any(seg.split(";", 1)[0] in ("..", ".") for seg in segments):
        raise TargetFailure("access", f"Path traversal segment refused in {context}: {text[:80]!r}", operation="discover_api_surface")
    if not external and not path_part.startswith("/"):
        raise TargetFailure("access", f"Endpoint path must start with '/' in {context}: {text[:80]!r}", operation="discover_api_surface")

    clean_path = path_part.split("?", 1)[0].split("#", 1)[0]
    if len(clean_path) > 1 and clean_path.endswith("/"):
        clean_path = clean_path.rstrip("/")
    return clean_path, external


def _canonical_endpoint_key(method: str, path: str) -> tuple[str, str]:
    """Normalize parameter names in paths (`{id}` vs `{itemId}`) so aliased duplicates collide."""
    norm_path = _PATH_PARAM_RX.sub("{}", path)
    if len(norm_path) > 1 and norm_path.endswith("/"):
        norm_path = norm_path.rstrip("/")
    return method.upper(), norm_path


def _classify_method(raw_method: Any) -> tuple[str, bool | None, bool]:
    """Return ``(normalized_method, mutating_or_none, method_known)``."""
    if raw_method is None or (isinstance(raw_method, str) and not raw_method.strip()):
        return "UNKNOWN", None, False
    if not isinstance(raw_method, str):
        raise TargetFailure("malformed", f"HTTP method must be a string, got {type(raw_method).__name__}", operation="discover_api_surface")
    m = raw_method.strip().upper()
    if m in SAFE_METHODS:
        return m, False, True
    if m in MUTATING_METHODS:
        return m, True, True
    if m in NON_STANDARD_KNOWN_METHODS:
        return m, None, True
    return m, None, False


def _resolve_local_ref(
    obj: Any,
    root_spec: dict[str, Any],
    visiting: frozenset[str] = frozenset(),
) -> tuple[Any, str | None]:
    """Resolve a local JSON-pointer ``$ref`` strictly inside ``root_spec`` (never fetches externally)."""
    if not (isinstance(obj, dict) and "$ref" in obj):
        return obj, None
    ref = obj["$ref"]
    if not isinstance(ref, str) or not ref.strip():
        return None, "invalid_ref"
    ref_str = ref.strip()
    if not ref_str.startswith("#/"):
        return None, "external_ref_unresolved"
    if ref_str in visiting or len(visiting) >= MAX_REF_DEPTH:
        return None, "circular_ref_unresolved"
    tokens = ref_str[2:].split("/")
    cur: Any = root_spec
    for tok in tokens:
        unesc = tok.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict) and unesc in cur:
            cur = cur[unesc]
        else:
            return None, "dangling_ref_unresolved"
    if not isinstance(cur, dict):
        return None, "dangling_ref_unresolved"
    return _resolve_local_ref(cur, root_spec, visiting | {ref_str})


def _audit_schema_refs(
    schema_obj: Any,
    root_spec: dict[str, Any],
    *,
    context: str,
    unknown_reasons: list[dict[str, str]],
    visiting: frozenset[str] = frozenset(),
) -> None:
    """Recursively inspect schema ``$ref`` targets for external, circular, or dangling refs."""
    if not isinstance(schema_obj, dict):
        return
    if "$ref" in schema_obj:
        ref_str = str(schema_obj["$ref"]).strip() if isinstance(schema_obj["$ref"], str) else ""
        resolved, err = _resolve_local_ref(schema_obj, root_spec, visiting)
        if err is not None:
            unknown_reasons.append({"ref": context, "reason": err})
            return
        if ref_str:
            visiting = visiting | {ref_str}
        schema_obj = resolved
    if not isinstance(schema_obj, dict):
        return
    if "items" in schema_obj and isinstance(schema_obj["items"], dict):
        _audit_schema_refs(schema_obj["items"], root_spec, context=f"{context}.items", unknown_reasons=unknown_reasons, visiting=visiting)
    for combo in ("oneOf", "anyOf", "allOf"):
        if combo in schema_obj and isinstance(schema_obj[combo], list):
            for idx, sub in enumerate(schema_obj[combo]):
                _audit_schema_refs(sub, root_spec, context=f"{context}.{combo}[{idx}]", unknown_reasons=unknown_reasons, visiting=visiting)
    props = schema_obj.get("properties")
    if isinstance(props, dict):
        for pname, pschema in sorted(props.items()):
            _audit_schema_refs(pschema, root_spec, context=f"{context}.properties.{pname}", unknown_reasons=unknown_reasons, visiting=visiting)


def _parse_bounds(raw: Any, *, context: str) -> dict[str, Any]:
    if raw is None:
        return {"status": "unknown", "values": {}}
    if not isinstance(raw, dict):
        raise TargetFailure("malformed", f"Bounds in {context} must be an object", operation="discover_api_surface")
    _reject_unknown_keys(raw, _ALLOWED_BOUNDS_KEYS, context=f"{context}.x-bounds")
    if not raw:
        return {"status": "unknown", "values": {}}
    values: dict[str, int] = {}
    for k, v in raw.items():
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise TargetFailure("malformed", f"Bound {context}.{k} must be a positive integer", operation="discover_api_surface")
        values[k] = v
    core_keys = {"max_bytes", "rate_limit", "timeout_ms"}
    status = "complete" if core_keys <= set(values.keys()) else "partial"
    return {"status": status, "values": values}


def _parse_auth(
    op_security: Any,
    top_security: Any,
    security_schemes: dict[str, Any],
    *,
    has_op_security: bool,
    has_top_security: bool,
    explicit_auth_none: bool,
    context: str,
) -> dict[str, Any]:
    has_sec_value = has_op_security or has_top_security
    sec = op_security if has_op_security else top_security

    if explicit_auth_none:
        if has_sec_value and isinstance(sec, list) and len(sec) > 0:
            raise TargetFailure(
                "conflict",
                f"Operation {context} sets x-auth-none=true alongside non-empty security requirements",
                operation="discover_api_surface",
            )
        return {"status": "none_explicit", "auth_state": "none_explicit", "required": False, "schemes": [], "unauthenticated": True}

    if not has_sec_value:
        return {"status": "unknown", "auth_state": "absent", "required": None, "schemes": [], "unauthenticated": None}
    if sec is None:
        return {"status": "unknown", "auth_state": "null", "required": None, "schemes": [], "unauthenticated": None}
    if not isinstance(sec, list):
        raise TargetFailure("malformed", f"Security block in {context} must be a list", operation="discover_api_surface")
    if len(sec) == 0:
        # Empty security[] is distinct from absent/null and from explicit x-auth-none=true: never bounded/complete.
        return {"status": "unknown", "auth_state": "empty_security", "required": None, "schemes": [], "unauthenticated": None}

    schemes: list[dict[str, str]] = []
    unknown_scheme = False
    optional_empty_entry = False
    for entry in sec:
        if not isinstance(entry, dict):
            unknown_scheme = True
            continue
        if not entry:
            optional_empty_entry = True
            continue
        for sname in entry:
            meta = security_schemes.get(sname)
            if isinstance(meta, dict) and isinstance(meta.get("type"), str) and meta["type"].strip():
                schemes.append({"name": sname, "type": meta["type"].strip().lower()})
            else:
                unknown_scheme = True
                schemes.append({"name": sname, "type": "unknown"})

    if optional_empty_entry:
        return {
            "status": "partial",
            "auth_state": "optional_or_unknown_scheme",
            "required": False,
            "schemes": schemes,
            "unauthenticated": None,
        }
    if unknown_scheme:
        return {
            "status": "partial",
            "auth_state": "unknown_scheme",
            "required": True,
            "schemes": schemes,
            "unauthenticated": False,
        }
    return {"status": "declared", "auth_state": "declared", "required": True, "schemes": schemes, "unauthenticated": False}


def _validate_schema_bounds(schema_obj: dict[str, Any], *, context: str) -> dict[str, Any]:
    bounds: dict[str, Any] = {}
    if "minimum" in schema_obj:
        bounds["minimum"] = _require_finite_number(schema_obj["minimum"], field_name=f"{context}.minimum")
    if "maximum" in schema_obj:
        bounds["maximum"] = _require_finite_number(schema_obj["maximum"], field_name=f"{context}.maximum")
    if "minimum" in bounds and "maximum" in bounds and float(bounds["minimum"]) > float(bounds["maximum"]):
        raise TargetFailure("malformed", f"Invalid numeric range in {context}: minimum > maximum", operation="discover_api_surface")

    if "minLength" in schema_obj:
        bounds["minLength"] = _require_nonneg_int(schema_obj["minLength"], field_name=f"{context}.minLength")
    if "maxLength" in schema_obj:
        bounds["maxLength"] = _require_nonneg_int(schema_obj["maxLength"], field_name=f"{context}.maxLength")
    if "minLength" in bounds and "maxLength" in bounds and bounds["minLength"] > bounds["maxLength"]:
        raise TargetFailure("malformed", f"Invalid length range in {context}: minLength > maxLength", operation="discover_api_surface")

    if "pattern" in schema_obj:
        pat = schema_obj["pattern"]
        if not isinstance(pat, str) or not pat:
            raise TargetFailure("malformed", f"Invalid regex pattern in {context}.pattern", operation="discover_api_surface")
        try:
            re.compile(pat)
        except re.error as exc:
            raise TargetFailure("malformed", f"Invalid regex pattern in {context}.pattern: {exc}", operation="discover_api_surface") from exc
        bounds["pattern"] = pat

    if "enum" in schema_obj:
        ev = schema_obj["enum"]
        if not isinstance(ev, list) or not ev:
            raise TargetFailure("malformed", f"Field {context}.enum must be a non-empty list", operation="discover_api_surface")
        bounds["enum"] = ev

    return bounds


def _parse_param(
    raw: Any,
    *,
    root_spec: dict[str, Any],
    context: str,
    flags: list[dict[str, str]],
    unknown_keys: list[str],
    unknown_reasons: list[dict[str, str]],
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        raise TargetFailure("malformed", f"Parameter in {context} must be an object", operation="discover_api_surface")
    resolved_param, ref_err = _resolve_local_ref(raw, root_spec)
    if ref_err is not None:
        unknown_reasons.append({"ref": f"{context}.parameter", "reason": ref_err})
        return None
    assert isinstance(resolved_param, dict)
    for k in sorted(set(resolved_param.keys()) - _KNOWN_PARAM_KEYS):
        unknown_keys.append(f"param:{k}")

    name = resolved_param.get("name")
    if not isinstance(name, str) or not name.strip():
        raise TargetFailure("malformed", f"Parameter in {context} missing non-empty 'name'", operation="discover_api_surface")
    name = _CONTROL_CHAR_RX.sub("", name).strip()
    loc_raw = resolved_param.get("in")
    loc = loc_raw.strip().lower() if isinstance(loc_raw, str) and loc_raw.strip() else "unknown"
    if loc not in KNOWN_PARAM_LOCATIONS:
        loc = "unknown"

    required: bool | None = None
    if "required" in resolved_param:
        required = _require_optional_strict_bool(resolved_param["required"], field_name=f"{context}.params[{name}].required")
    if loc == "path" and required is False:
        raise TargetFailure("conflict", f"Path parameter {name!r} in {context} cannot have required=false", operation="discover_api_surface")

    schema = resolved_param.get("schema")
    schema_obj: dict[str, Any] = {}
    if schema is not None:
        if not isinstance(schema, dict):
            raise TargetFailure("malformed", f"Parameter schema in {context}.params[{name}] must be an object", operation="discover_api_surface")
        _audit_schema_refs(schema, root_spec, context=f"{context}.params[{name}].schema", unknown_reasons=unknown_reasons)
        resolved_schema, s_err = _resolve_local_ref(schema, root_spec)
        if s_err is not None:
            schema_obj = {}
        elif isinstance(resolved_schema, dict):
            schema_obj = resolved_schema
            for k in sorted(set(schema_obj.keys()) - _KNOWN_SCHEMA_KEYS):
                unknown_keys.append(f"param[{name}].schema:{k}")

    raw_type = schema_obj.get("type", resolved_param.get("type"))
    dtype = raw_type.strip().lower() if isinstance(raw_type, str) and raw_type.strip() else "unknown"
    if dtype not in KNOWN_PARAM_TYPES:
        dtype = "unknown"

    bounds = _validate_schema_bounds(schema_obj, context=f"{context}.params[{name}]")
    if "default" in schema_obj and _SECRET_NAME_RX.search(name):
        flags.append({"ref": f"{context}:{name}", "action": "redacted", "reason": "secret_shaped_param_default"})

    return {
        "name": name,
        "location": loc,
        "data_type": dtype,
        "required": required,
        "bounds_status": "declared" if bounds else "unknown",
        "bounds": bounds,
    }


def _extract_body_params(
    raw_body: Any,
    *,
    root_spec: dict[str, Any],
    context: str,
    flags: list[dict[str, str]],
    unknown_keys: list[str],
    unknown_reasons: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if raw_body is None:
        return []
    if not isinstance(raw_body, dict):
        raise TargetFailure("malformed", f"requestBody in {context} must be an object", operation="discover_api_surface")
    resolved_body, ref_err = _resolve_local_ref(raw_body, root_spec)
    if ref_err is not None:
        unknown_reasons.append({"ref": f"{context}.requestBody", "reason": ref_err})
        return []
    assert isinstance(resolved_body, dict)
    for k in sorted(set(resolved_body.keys()) - _KNOWN_REQUEST_BODY_KEYS):
        unknown_keys.append(f"requestBody:{k}")

    body_required = (
        _require_optional_strict_bool(resolved_body.get("required"), field_name=f"{context}.requestBody.required")
        if "required" in resolved_body
        else None
    )
    content = resolved_body.get("content")
    if not isinstance(content, dict) or not content:
        unknown_reasons.append({"ref": f"{context}.requestBody", "reason": "request_body_empty_or_missing_content"})
        return []

    out: list[dict[str, Any]] = []
    for media_type, media_obj in sorted(content.items()):
        mctx = f"{context}[{media_type}]"
        if not isinstance(media_obj, dict):
            unknown_reasons.append({"ref": mctx, "reason": "request_body_media_unparseable"})
            continue
        schema = media_obj.get("schema")
        if not isinstance(schema, dict) or not schema:
            unknown_reasons.append({"ref": mctx, "reason": "request_body_schema_missing_or_empty"})
            continue
        resolved_schema, s_err = _resolve_local_ref(schema, root_spec)
        if s_err is not None:
            unknown_reasons.append({"ref": mctx, "reason": s_err})
            continue
        if not isinstance(resolved_schema, dict) or not resolved_schema:
            unknown_reasons.append({"ref": mctx, "reason": "request_body_schema_missing_or_empty"})
            continue
        for k in sorted(set(resolved_schema.keys()) - _KNOWN_SCHEMA_KEYS):
            unknown_keys.append(f"requestBody[{media_type}].schema:{k}")

        # Audit nested/combinator refs without duplicating a top-level ref error already recorded above.
        if "items" in resolved_schema and isinstance(resolved_schema["items"], dict):
            _audit_schema_refs(resolved_schema["items"], root_spec, context=f"{mctx}.items", unknown_reasons=unknown_reasons)
        for combo in ("oneOf", "anyOf", "allOf"):
            if combo in resolved_schema and isinstance(resolved_schema[combo], list):
                for idx, sub in enumerate(resolved_schema[combo]):
                    _audit_schema_refs(sub, root_spec, context=f"{mctx}.{combo}[{idx}]", unknown_reasons=unknown_reasons)

        req_fields = resolved_schema.get("required") if isinstance(resolved_schema.get("required"), list) else None
        props = resolved_schema.get("properties")
        if isinstance(props, dict) and props:
            for pname, pschema in sorted(props.items()):
                if not isinstance(pschema, dict):
                    unknown_reasons.append({"ref": f"{mctx}.properties.{pname}", "reason": "request_body_property_unparseable"})
                    continue
                p_req = (pname in req_fields) if req_fields is not None else body_required
                parsed_p = _parse_param(
                    {"name": pname, "in": "body", "required": p_req, "schema": pschema},
                    root_spec=root_spec,
                    context=mctx,
                    flags=flags,
                    unknown_keys=unknown_keys,
                    unknown_reasons=unknown_reasons,
                )
                if parsed_p is not None:
                    out.append(parsed_p)
        else:
            raw_type = resolved_schema.get("type")
            if isinstance(raw_type, str) and raw_type.strip().lower() in KNOWN_PARAM_TYPES and raw_type.strip().lower() != "object":
                parsed_p = _parse_param(
                    {"name": "body", "in": "body", "required": body_required, "schema": resolved_schema},
                    root_spec=root_spec,
                    context=mctx,
                    flags=flags,
                    unknown_keys=unknown_keys,
                    unknown_reasons=unknown_reasons,
                )
                if parsed_p is not None:
                    out.append(parsed_p)
            else:
                unknown_reasons.append({"ref": mctx, "reason": "request_body_schema_unparseable"})
    return out


def _audit_responses_refs(
    raw_responses: Any,
    *,
    root_spec: dict[str, Any],
    context: str,
    unknown_reasons: list[dict[str, str]],
) -> None:
    if raw_responses is None:
        return
    if not isinstance(raw_responses, dict):
        unknown_reasons.append({"ref": f"{context}.responses", "reason": "responses_not_object"})
        return
    for code, resp_obj in sorted(raw_responses.items()):
        rctx = f"{context}.responses.{code}"
        if not isinstance(resp_obj, dict):
            continue
        resolved_resp, err = _resolve_local_ref(resp_obj, root_spec)
        if err is not None:
            unknown_reasons.append({"ref": rctx, "reason": err})
            continue
        content = resolved_resp.get("content") if isinstance(resolved_resp, dict) else None
        if isinstance(content, dict):
            for mt, mobj in sorted(content.items()):
                if isinstance(mobj, dict) and "schema" in mobj:
                    _audit_schema_refs(mobj["schema"], root_spec, context=f"{rctx}[{mt}].schema", unknown_reasons=unknown_reasons)


def _unknown_field_count(ep: dict[str, Any]) -> int:
    count = 0
    if ep["mutating"] is None:
        count += 1
    if ep["path"] is None:
        count += 1
    if ep["auth"]["status"] in {"unknown", "partial"}:
        count += 1
    if ep["bounds"]["status"] != "complete":
        count += 1
    for p in ep["params"]:
        if p["data_type"] == "unknown":
            count += 1
        if p["required"] is None:
            count += 1
        if p["location"] == "unknown":
            count += 1
        if p["bounds_status"] == "unknown":
            count += 1
    count += len(ep.get("unknown_keys") or ())
    count += len(ep.get("unknown_reasons") or ())
    return count


def _safety_status(ep: dict[str, Any]) -> str:
    if not ep["declared"]:
        return "unknown"
    if ep["mutating"] is None:
        return "unknown"
    if ep["mutating"] is True:
        return "mutating"
    if ep["unknown_field_count"] > 0 or ep["auth"]["status"] in {"unknown", "partial"} or ep["bounds"]["status"] != "complete" or ep["path"] is None:
        return "unknown"
    return "read_only_bounded"


def _parse_servers(
    raw_servers: Any,
    *,
    context: str,
    unknown_keys: list[str],
    unknown_reasons: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Parse OpenAPI ``servers`` entries strictly as inert URLs; reject unsafe/malformed values."""
    if raw_servers is None:
        return []
    if not isinstance(raw_servers, list):
        raise TargetFailure("malformed", f"Field 'servers' in {context} must be a list", operation="discover_api_surface")
    if len(raw_servers) == 0:
        unknown_reasons.append({"ref": context, "reason": "empty_servers"})
        return []

    parsed_servers: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_servers):
        sctx = f"{context}[{idx}]"
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"Server entry {sctx} must be an object", operation="discover_api_surface")
        for k in sorted(set(item.keys()) - _KNOWN_SERVER_KEYS):
            unknown_keys.append(f"server[{idx}]:{k}")

        raw_url = item.get("url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise TargetFailure("malformed", f"Server entry {sctx}.url must be a non-empty string", operation="discover_api_surface")
        text = raw_url.strip()
        if "\x00" in text or _CONTROL_CHAR_RX.search(text):
            raise TargetFailure("access", f"Control character or NUL refused in server URL at {sctx}", operation="discover_api_surface")
        lower = text.lower()
        if lower.startswith(("javascript:", "vbscript:", "data:", "file:")):
            raise TargetFailure("access", f"Disallowed scheme in server URL at {sctx}: {text[:40]!r}", operation="discover_api_surface")

        decoded = _unquote_fixed_point(text)
        if "\x00" in decoded or _CONTROL_CHAR_RX.search(decoded):
            raise TargetFailure("access", f"Encoded control character or NUL refused in server URL at {sctx}", operation="discover_api_surface")
        if "\\" in text or "\\" in decoded:
            raise TargetFailure("access", f"Backslash path traversal refused in server URL at {sctx}", operation="discover_api_surface")

        path_to_check = urlsplit(text).path if "://" in text else text
        check_path = _unquote_fixed_point(path_to_check).split("?", 1)[0].split("#", 1)[0]
        segments = [seg for seg in check_path.split("/") if seg != ""]
        if any(seg.split(";", 1)[0] in ("..", ".") for seg in segments):
            raise TargetFailure("access", f"Path traversal segment refused in server URL at {sctx}: {text[:80]!r}", operation="discover_api_surface")

        if "{" in text or "}" in text:
            if "://" in text:
                scheme_raw = text.split("://", 1)[0].lower()
                if scheme_raw not in {"http", "https"}:
                    raise TargetFailure("access", f"Disallowed scheme in templated server URL at {sctx}: {scheme_raw!r}", operation="discover_api_surface")
                if "@" in urlsplit(text).netloc:
                    raise TargetFailure("access", f"Embedded credentials refused in server URL at {sctx}", operation="discover_api_surface")
            unknown_reasons.append({"ref": sctx, "reason": "templated_server_url"})
            parsed_servers.append({
                "url": text,
                "scheme": text.split("://", 1)[0].lower() if "://" in text else None,
                "host": None,
                "port": None,
                "base_path": None,
                "templated": True,
                "relative": "://" not in text,
            })
        elif "://" in text:
            parsed = urlsplit(text)
            scheme = parsed.scheme.lower()
            if scheme not in {"http", "https"} or not parsed.hostname:
                raise TargetFailure("access", f"Disallowed or invalid server URL at {sctx}: {text[:60]!r}", operation="discover_api_surface")
            if parsed.username is not None or parsed.password is not None:
                raise TargetFailure("access", f"Embedded credentials refused in server URL at {sctx}", operation="discover_api_surface")
            parsed_servers.append({
                "url": text,
                "scheme": scheme,
                "host": parsed.hostname.lower(),
                "port": parsed.port,
                "base_path": parsed.path or "/",
                "templated": False,
                "relative": False,
            })
        else:
            if not text.startswith("/"):
                raise TargetFailure("access", f"Relative server URL must start with '/' at {sctx}: {text[:80]!r}", operation="discover_api_surface")
            unknown_reasons.append({"ref": sctx, "reason": "relative_server_url_unbound_host"})
            parsed_servers.append({
                "url": text,
                "scheme": None,
                "host": None,
                "port": None,
                "base_path": text,
                "templated": False,
                "relative": True,
            })
    return parsed_servers


def _parse_single_operation(
    raw_method: str,
    raw_op_obj: Any,
    *,
    root_spec: dict[str, Any],
    source_name: str,
    source_kind: str,
    clean_path: str | None,
    shared_params: list[Any],
    has_top_sec: bool,
    top_sec: Any,
    top_auth_none: bool,
    sec_schemes: dict[str, Any],
    top_bounds: Any,
    top_servers: list[dict[str, Any]],
    path_servers: list[dict[str, Any]] | None,
    path_server_unknown_keys: list[str] | None,
    path_server_unknown_reasons: list[dict[str, str]] | None,
    flags: list[dict[str, str]],
    surface_unknown_reasons: list[dict[str, str]],
    extra_unknown_reasons: list[dict[str, str]] | None = None,
    callback_expression: str | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    op_ctx = f"{source_name}:{raw_method} {clean_path if clean_path is not None else callback_expression or '<callback>'}"
    if not isinstance(raw_op_obj, dict):
        raise TargetFailure("malformed", f"Operation {op_ctx} must be an object", operation="discover_api_surface")
    op_obj, op_ref_err = _resolve_local_ref(raw_op_obj, root_spec)
    if op_ref_err is not None:
        surface_unknown_reasons.append({"ref": op_ctx, "reason": op_ref_err})
        return None, []
    assert isinstance(op_obj, dict)

    unknown_keys: list[str] = [f"op:{k}" for k in sorted(set(op_obj.keys()) - _KNOWN_OP_KEYS)]
    unknown_reasons: list[dict[str, str]] = list(extra_unknown_reasons or ())

    method, mutating, method_known = _classify_method(raw_method)
    if "x-mutating" in op_obj:
        explicit_mut = _require_strict_bool(op_obj["x-mutating"], field_name=f"{op_ctx}.x-mutating")
        if mutating is None:
            if explicit_mut is True:
                mutating = True
            else:
                # Escalation-only: extension flag cannot de-escalate unknown/TRACE/CONNECT methods.
                unknown_reasons.append({"ref": op_ctx, "reason": "x_mutating_cannot_deescalate_unknown_method"})
        elif mutating is False and explicit_mut is True:
            mutating = True
        elif mutating is True and explicit_mut is False:
            raise TargetFailure("conflict", f"Operation {method} {clean_path} x-mutating=false conflicts with mutating HTTP method", operation="discover_api_surface")

    if "deprecated" in op_obj:
        _require_strict_bool(op_obj["deprecated"], field_name=f"{op_ctx}.deprecated")

    explicit_auth_none = top_auth_none
    if "x-auth-none" in op_obj:
        explicit_auth_none = _require_strict_bool(op_obj["x-auth-none"], field_name=f"{op_ctx}.x-auth-none")

    declared_op_id: str | None = None
    if "operationId" in op_obj and op_obj["operationId"] is not None:
        if not isinstance(op_obj["operationId"], str) or not op_obj["operationId"].strip():
            raise TargetFailure("malformed", f"Operation {op_ctx} operationId must be a non-empty string", operation="discover_api_surface")
        declared_op_id = _CONTROL_CHAR_RX.sub("", op_obj["operationId"]).strip()

    op_label = _sanitize_label(
        declared_op_id or op_obj.get("summary") or f"{method.lower()}_{clean_path or callback_expression or 'op'}",
        fallback=f"{method.lower()}_{clean_path or 'op'}",
        flags=flags,
        ref=op_ctx,
    )

    op_params_raw: Any = []
    if "parameters" in op_obj:
        if not isinstance(op_obj["parameters"], list):
            raise TargetFailure("malformed", f"Operation parameters for {op_ctx} must be a list", operation="discover_api_surface")
        op_params_raw = op_obj["parameters"]

    params: list[dict[str, Any]] = []
    for p in [*shared_params, *op_params_raw]:
        parsed_p = _parse_param(
            p,
            root_spec=root_spec,
            context=op_ctx,
            flags=flags,
            unknown_keys=unknown_keys,
            unknown_reasons=unknown_reasons,
        )
        if parsed_p is not None:
            params.append(parsed_p)
    params.extend(
        _extract_body_params(
            op_obj.get("requestBody"),
            root_spec=root_spec,
            context=op_ctx,
            flags=flags,
            unknown_keys=unknown_keys,
            unknown_reasons=unknown_reasons,
        )
    )
    if len(params) > MAX_PARAMS_PER_ENDPOINT:
        raise TargetFailure("selection", f"Parameter count exceeds MAX_PARAMS_PER_ENDPOINT={MAX_PARAMS_PER_ENDPOINT}", operation="discover_api_surface")

    # Reject duplicate (name, location) parameters within the same endpoint.
    seen_params: set[tuple[str, str]] = set()
    for p in params:
        pkey = (p["name"], p["location"])
        if pkey in seen_params:
            raise TargetFailure(
                "conflict",
                f"Duplicate parameter {p['name']!r} in location {p['location']!r} on {op_ctx}",
                operation="discover_api_surface",
            )
        seen_params.add(pkey)

    _audit_responses_refs(op_obj.get("responses"), root_spec=root_spec, context=op_ctx, unknown_reasons=unknown_reasons)

    auth = _parse_auth(
        op_obj.get("security"),
        top_sec,
        sec_schemes,
        has_op_security="security" in op_obj,
        has_top_security=has_top_sec,
        explicit_auth_none=explicit_auth_none,
        context=op_ctx,
    )
    bounds = _parse_bounds(op_obj.get("x-bounds") if "x-bounds" in op_obj else top_bounds, context=op_ctx)

    if "servers" in op_obj:
        ep_servers = _parse_servers(
            op_obj["servers"],
            context=f"{op_ctx}.servers",
            unknown_keys=unknown_keys,
            unknown_reasons=unknown_reasons,
        )
    elif path_servers is not None:
        ep_servers = list(path_servers)
        if path_server_unknown_keys:
            unknown_keys.extend(path_server_unknown_keys)
        if path_server_unknown_reasons:
            unknown_reasons.extend(path_server_unknown_reasons)
    else:
        ep_servers = list(top_servers)
    server_hosts = sorted({s["host"] for s in ep_servers if s.get("host")})

    id_seed = f"{source_kind}:{source_name}:{method}:{clean_path}:{callback_expression or ''}"
    ep: dict[str, Any] = {
        "endpoint_id": f"ep:{sha256_hex(id_seed)[:16]}",
        "operation_id": declared_op_id,
        "label": op_label,
        "source": source_name,
        "source_kind": source_kind,
        "method": method,
        "method_known": method_known,
        "path": clean_path,
        "external_action": False,
        "mutating": mutating,
        "declared": True,
        "params": params,
        "auth": auth,
        "bounds": bounds,
        "servers": ep_servers,
        "server_hosts": server_hosts,
        "unknown_keys": sorted(set(unknown_keys)),
        "unknown_reasons": unknown_reasons,
    }
    if callback_expression is not None:
        ep["callback_expression"] = callback_expression

    callback_endpoints: list[dict[str, Any]] = []
    if "callbacks" in op_obj:
        raw_cbs = op_obj["callbacks"]
        if not isinstance(raw_cbs, dict):
            raise TargetFailure("malformed", f"Callbacks in {op_ctx} must be an object", operation="discover_api_surface")
        if not raw_cbs:
            ep["unknown_reasons"].append({"ref": f"{op_ctx}.callbacks", "reason": "empty_callbacks"})
        else:
            for cb_name, cb_obj in sorted(raw_cbs.items()):
                cb_ctx = f"{op_ctx}:callback:{cb_name}"
                resolved_cb, cb_err = _resolve_local_ref(cb_obj, root_spec)
                if cb_err is not None or not isinstance(resolved_cb, dict) or not resolved_cb:
                    reason = cb_err or "unresolved_callback"
                    ep["unknown_reasons"].append({"ref": cb_ctx, "reason": reason})
                    surface_unknown_reasons.append({"ref": cb_ctx, "reason": reason})
                    continue
                for expr, cb_path_item in sorted(resolved_cb.items()):
                    expr_ctx = f"{cb_ctx}:{expr}"
                    resolved_item, item_err = _resolve_local_ref(cb_path_item, root_spec)
                    if item_err is not None or not isinstance(resolved_item, dict) or not resolved_item:
                        reason = item_err or "unresolved_callback_path"
                        surface_unknown_reasons.append({"ref": expr_ctx, "reason": reason})
                        continue
                    cb_shared: Any = []
                    if "parameters" in resolved_item:
                        if not isinstance(resolved_item["parameters"], list):
                            raise TargetFailure("malformed", f"Callback parameters for {expr_ctx} must be a list", operation="discover_api_surface")
                        cb_shared = resolved_item["parameters"]
                    cb_servers: list[dict[str, Any]] | None = None
                    cb_srv_keys: list[str] = []
                    cb_srv_reasons: list[dict[str, str]] = []
                    if "servers" in resolved_item:
                        cb_servers = _parse_servers(
                            resolved_item["servers"],
                            context=f"{expr_ctx}.servers",
                            unknown_keys=cb_srv_keys,
                            unknown_reasons=cb_srv_reasons,
                        )
                    cb_ops_found = 0
                    for cb_method, cb_op in resolved_item.items():
                        if cb_method in _KNOWN_PATH_ITEM_META_KEYS:
                            continue
                        if not isinstance(cb_op, dict):
                            surface_unknown_reasons.append({"ref": f"{expr_ctx}.{cb_method}", "reason": f"unknown_key:{cb_method}"})
                            continue
                        cb_ops_found += 1
                        safe_expr = _sanitize_label(expr, fallback="callback", flags=flags, ref=expr_ctx)
                        cb_ep, nested_cbs = _parse_single_operation(
                            cb_method,
                            cb_op,
                            root_spec=root_spec,
                            source_name=source_name,
                            source_kind="openapi_callback",
                            clean_path=None,
                            shared_params=cb_shared,
                            has_top_sec=has_top_sec,
                            top_sec=top_sec,
                            top_auth_none=top_auth_none,
                            sec_schemes=sec_schemes,
                            top_bounds=top_bounds,
                            top_servers=top_servers,
                            path_servers=cb_servers,
                            path_server_unknown_keys=cb_srv_keys,
                            path_server_unknown_reasons=cb_srv_reasons,
                            flags=flags,
                            surface_unknown_reasons=surface_unknown_reasons,
                            extra_unknown_reasons=[{"ref": cb_ctx, "reason": "runtime_callback_url"}],
                            callback_expression=safe_expr,
                        )
                        if cb_ep is not None:
                            callback_endpoints.append(cb_ep)
                        callback_endpoints.extend(nested_cbs)
                    if cb_ops_found == 0:
                        surface_unknown_reasons.append({"ref": expr_ctx, "reason": "callback_no_operations"})

    ep["unknown_field_count"] = _unknown_field_count(ep)
    ep["safety_status"] = _safety_status(ep)
    return ep, callback_endpoints


def _parse_openapi_spec(
    spec: Any,
    *,
    source_name: str,
    flags: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if not isinstance(spec, dict) or not spec:
        raise TargetFailure("malformed", f"OpenAPI spec {source_name!r} must be a non-empty JSON object", operation="discover_api_surface")

    has_paths = "paths" in spec
    if has_paths and not isinstance(spec["paths"], dict):
        raise TargetFailure("malformed", f"OpenAPI spec {source_name!r} field 'paths' must be an object", operation="discover_api_surface")
    paths = spec.get("paths") or {}

    has_webhooks = "webhooks" in spec
    raw_webhooks = spec.get("webhooks")
    if has_webhooks and not isinstance(raw_webhooks, dict):
        raise TargetFailure("malformed", f"Field 'webhooks' in {source_name!r} must be an object", operation="discover_api_surface")
    has_nonempty_webhooks = isinstance(raw_webhooks, dict) and len(raw_webhooks) > 0
    if not paths and not has_nonempty_webhooks:
        raise TargetFailure(
            "malformed",
            f"OpenAPI spec {source_name!r} missing non-empty 'paths' or 'webhooks' object",
            operation="discover_api_surface",
        )

    surface_unknown_reasons: list[dict[str, str]] = [
        {"ref": f"{source_name}.{k}", "reason": f"unknown_key:{k}"}
        for k in sorted(set(spec.keys()) - _KNOWN_OPENAPI_TOP_KEYS)
    ]

    raw_ver = spec.get("openapi")
    if not isinstance(raw_ver, str) or not _OPENAPI_V3_RX.match(raw_ver.strip()):
        surface_unknown_reasons.append({"ref": f"{source_name}.openapi", "reason": "missing_or_unsupported_openapi_version"})

    raw_info = spec.get("info")
    if (
        not isinstance(raw_info, dict)
        or not isinstance(raw_info.get("title"), str)
        or not raw_info["title"].strip()
        or not isinstance(raw_info.get("version"), str)
        or not raw_info["version"].strip()
    ):
        surface_unknown_reasons.append({"ref": f"{source_name}.info", "reason": "missing_or_incomplete_info"})

    top_servers: list[dict[str, Any]] = []
    if "servers" in spec:
        top_server_unknown_keys: list[str] = []
        top_servers = _parse_servers(
            spec["servers"],
            context=f"{source_name}.servers",
            unknown_keys=top_server_unknown_keys,
            unknown_reasons=surface_unknown_reasons,
        )
        for uk in top_server_unknown_keys:
            surface_unknown_reasons.append({"ref": f"{source_name}.servers", "reason": f"unknown_key:{uk}"})

    has_top_sec = "security" in spec
    top_sec = spec.get("security")
    top_auth_none = False
    if "x-auth-none" in spec:
        top_auth_none = _require_strict_bool(spec["x-auth-none"], field_name=f"{source_name}.x-auth-none")
    components = spec.get("components") if isinstance(spec.get("components"), dict) else {}
    sec_schemes = components.get("securitySchemes") if isinstance(components.get("securitySchemes"), dict) else {}
    top_bounds = spec.get("x-bounds")

    endpoints: list[dict[str, Any]] = []
    for raw_path, raw_path_item in paths.items():
        clean_path, _ = _validate_endpoint_path(raw_path, context=f"{source_name}:{raw_path}", allow_external_url=False)
        if not isinstance(raw_path_item, dict) or not raw_path_item:
            raise TargetFailure("malformed", f"Path item {raw_path!r} in {source_name!r} must be a non-empty object", operation="discover_api_surface")
        path_item, p_ref_err = _resolve_local_ref(raw_path_item, spec)
        if p_ref_err is not None:
            surface_unknown_reasons.append({"ref": f"{source_name}:{clean_path}", "reason": p_ref_err})
            continue
        assert isinstance(path_item, dict)

        shared_params: list[Any] = []
        if "parameters" in path_item:
            if not isinstance(path_item["parameters"], list):
                raise TargetFailure("malformed", f"Path parameters for {raw_path!r} must be a list", operation="discover_api_surface")
            shared_params = path_item["parameters"]

        path_servers: list[dict[str, Any]] | None = None
        path_srv_keys: list[str] = []
        path_srv_reasons: list[dict[str, str]] = []
        if "servers" in path_item:
            path_servers = _parse_servers(
                path_item["servers"],
                context=f"{source_name}:{clean_path}.servers",
                unknown_keys=path_srv_keys,
                unknown_reasons=path_srv_reasons,
            )

        ops_in_path = 0
        for raw_method, op_obj in path_item.items():
            if raw_method in _KNOWN_PATH_ITEM_META_KEYS:
                continue
            if not isinstance(op_obj, dict):
                if raw_method not in _KNOWN_PATH_ITEM_KEYS:
                    surface_unknown_reasons.append({"ref": f"{source_name}:{clean_path}.{raw_method}", "reason": f"unknown_key:{raw_method}"})
                    continue
                raise TargetFailure("malformed", f"Operation {raw_method} {raw_path} must be an object", operation="discover_api_surface")
            ops_in_path += 1
            ep, cb_eps = _parse_single_operation(
                raw_method,
                op_obj,
                root_spec=spec,
                source_name=source_name,
                source_kind="openapi_json",
                clean_path=clean_path,
                shared_params=shared_params,
                has_top_sec=has_top_sec,
                top_sec=top_sec,
                top_auth_none=top_auth_none,
                sec_schemes=sec_schemes,
                top_bounds=top_bounds,
                top_servers=top_servers,
                path_servers=path_servers,
                path_server_unknown_keys=path_srv_keys,
                path_server_unknown_reasons=path_srv_reasons,
                flags=flags,
                surface_unknown_reasons=surface_unknown_reasons,
            )
            if ep is not None:
                endpoints.append(ep)
            endpoints.extend(cb_eps)
        if ops_in_path == 0:
            surface_unknown_reasons.append({"ref": f"{source_name}:{clean_path}", "reason": "path_item_no_operations"})
            for uk in path_srv_keys:
                surface_unknown_reasons.append({"ref": f"{source_name}:{clean_path}.servers", "reason": f"unknown_key:{uk}"})
            surface_unknown_reasons.extend(path_srv_reasons)

    if has_webhooks:
        assert isinstance(raw_webhooks, dict)
        if not raw_webhooks:
            surface_unknown_reasons.append({"ref": f"{source_name}:webhooks", "reason": "empty_webhooks"})
        else:
            for wname, raw_witem in sorted(raw_webhooks.items()):
                if not isinstance(wname, str) or not wname.strip():
                    raise TargetFailure("malformed", f"Empty webhook name in {source_name!r}", operation="discover_api_surface")
                if "\x00" in wname or _CONTROL_CHAR_RX.search(wname) or "/" in wname or "\\" in wname or ".." in wname:
                    raise TargetFailure("access", f"Invalid or traversal webhook name in {source_name!r}: {wname!r}", operation="discover_api_surface")
                wctx = f"{source_name}:webhooks.{wname}"
                witem, w_ref_err = _resolve_local_ref(raw_witem, spec)
                if w_ref_err is not None or not isinstance(witem, dict):
                    surface_unknown_reasons.append({"ref": wctx, "reason": w_ref_err or "webhook_unparseable"})
                    continue
                w_shared: list[Any] = []
                if "parameters" in witem:
                    if not isinstance(witem["parameters"], list):
                        raise TargetFailure("malformed", f"Webhook parameters for {wctx} must be a list", operation="discover_api_surface")
                    w_shared = witem["parameters"]
                w_servers: list[dict[str, Any]] | None = None
                w_srv_keys: list[str] = []
                w_srv_reasons: list[dict[str, str]] = []
                if "servers" in witem:
                    w_servers = _parse_servers(
                        witem["servers"],
                        context=f"{wctx}.servers",
                        unknown_keys=w_srv_keys,
                        unknown_reasons=w_srv_reasons,
                    )
                w_ops = 0
                for raw_method, op_obj in witem.items():
                    if raw_method in _KNOWN_PATH_ITEM_META_KEYS:
                        continue
                    if not isinstance(op_obj, dict):
                        surface_unknown_reasons.append({"ref": f"{wctx}.{raw_method}", "reason": f"unknown_key:{raw_method}"})
                        continue
                    w_ops += 1
                    ep, cb_eps = _parse_single_operation(
                        raw_method,
                        op_obj,
                        root_spec=spec,
                        source_name=source_name,
                        source_kind="openapi_webhook",
                        clean_path=f"/webhooks/{wname}",
                        shared_params=w_shared,
                        has_top_sec=has_top_sec,
                        top_sec=top_sec,
                        top_auth_none=top_auth_none,
                        sec_schemes=sec_schemes,
                        top_bounds=top_bounds,
                        top_servers=top_servers,
                        path_servers=w_servers,
                        path_server_unknown_keys=w_srv_keys,
                        path_server_unknown_reasons=w_srv_reasons,
                        flags=flags,
                        surface_unknown_reasons=surface_unknown_reasons,
                    )
                    if ep is not None:
                        endpoints.append(ep)
                    endpoints.extend(cb_eps)
                if w_ops == 0:
                    surface_unknown_reasons.append({"ref": wctx, "reason": "webhook_no_operations"})
                    for uk in w_srv_keys:
                        surface_unknown_reasons.append({"ref": f"{wctx}.servers", "reason": f"unknown_key:{uk}"})
                    surface_unknown_reasons.extend(w_srv_reasons)

    return endpoints, surface_unknown_reasons


class _InertFormParser(HTMLParser):
    """Pure-stdlib HTML form extractor that never executes scripts or fetches URLs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict[str, Any]] = []
        self._form_stack: list[dict[str, Any]] = []
        self._skip_depth = 0
        self.suspicious_hits: list[str] = []
        self.nested_forms = False
        self.unclosed_forms = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs}
        for k, v in attr_map.items():
            if k.startswith("on"):
                self.suspicious_hits.append(f"event_handler:{k}")
            if v and _SUSPICIOUS_INERT_RX.search(v):
                self.suspicious_hits.append(f"suspicious_attr:{k}")
        if t in {"script", "style"}:
            self._skip_depth += 1
            if t == "script":
                self.suspicious_hits.append("script_tag_ignored")
            return
        if self._skip_depth > 0:
            return
        if t == "form":
            if self._form_stack:
                self.nested_forms = True
            self._form_stack.append({"attrs": attr_map, "fields": [], "overrides": []})
        elif self._form_stack:
            active = self._form_stack[-1]
            if t in {"input", "select", "textarea"}:
                active["fields"].append({"tag": t, "attrs": attr_map})
            if t in {"button", "input"} and ("formaction" in attr_map or "formmethod" in attr_map):
                active["overrides"].append(attr_map)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth == 0 and t == "form" and self._form_stack:
            self.forms.append(self._form_stack.pop())

    def close(self) -> None:
        super().close()
        if self._form_stack:
            self.unclosed_forms = True
            while self._form_stack:
                self.forms.append(self._form_stack.pop())


def _parse_html_bound_int(raw: str, *, context: str) -> int:
    text = raw.strip()
    if not re.fullmatch(r"[0-9]+", text):
        raise TargetFailure("malformed", f"HTML length bound {context}={raw!r} must be a non-negative integer", operation="discover_api_surface")
    return int(text)


def _parse_html_bound_float(raw: str, *, context: str) -> float:
    text = raw.strip()
    try:
        val = float(text)
    except ValueError as exc:
        raise TargetFailure("malformed", f"HTML numeric bound {context}={raw!r} must be a finite number", operation="discover_api_surface") from exc
    if not math.isfinite(val):
        raise TargetFailure("malformed", f"HTML numeric bound {context}={raw!r} must be finite", operation="discover_api_surface")
    return val


def _parse_html_forms(
    html_text: str,
    *,
    source_name: str,
    flags: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if not isinstance(html_text, str) or not html_text.strip():
        raise TargetFailure("malformed", f"HTML form source {source_name!r} is empty", operation="discover_api_surface")
    parser = _InertFormParser()
    parser.feed(html_text)
    parser.close()
    surface_unknown_reasons: list[dict[str, str]] = []
    if parser.suspicious_hits:
        flags.append({
            "ref": source_name,
            "action": "kept_as_inert_data",
            "reason": ",".join(sorted(set(parser.suspicious_hits))),
        })
    if parser.nested_forms:
        surface_unknown_reasons.append({"ref": source_name, "reason": "nested_form_detected"})
    if parser.unclosed_forms:
        surface_unknown_reasons.append({"ref": source_name, "reason": "unclosed_form_tag"})
    if not parser.forms:
        raise TargetFailure("malformed", f"HTML source {source_name!r} contains zero <form> elements", operation="discover_api_surface")

    dtype_map = {
        "number": "number",
        "range": "number",
        "checkbox": "boolean",
        "file": "file",
        "text": "string",
        "email": "string",
        "password": "string",
        "hidden": "string",
        "textarea": "string",
        "select": "string",
        "search": "string",
        "url": "string",
    }

    endpoints: list[dict[str, Any]] = []
    for idx, form in enumerate(parser.forms):
        fattrs = form["attrs"]
        raw_method = fattrs.get("method")
        if raw_method is None or not raw_method.strip():
            # Missing method is explicitly unknown — NEVER silently defaulted to browser-default GET/safe.
            method, mutating, method_known = "UNKNOWN", None, False
        else:
            method, mutating, method_known = _classify_method(raw_method)

        raw_action = fattrs.get("action")
        if raw_action is None or not raw_action.strip():
            clean_path: str | None = None
            external = False
        else:
            clean_path, external = _validate_endpoint_path(
                raw_action,
                context=f"{source_name}:form[{idx}].action",
                allow_external_url=True,
            )

        csrf_hint = False
        params: list[dict[str, Any]] = []
        for field in form["fields"]:
            a = field["attrs"]
            fname = a.get("name", "").strip()
            if not fname:
                continue
            if _CSRF_NAME_RX.search(fname):
                csrf_hint = True
            ftype = a.get("type", "text" if field["tag"] == "input" else field["tag"]).strip().lower()
            dtype = dtype_map.get(ftype, "unknown")
            if _SECRET_NAME_RX.search(fname) and a.get("value"):
                flags.append({"ref": f"{source_name}:form[{idx}]:{fname}", "action": "redacted", "reason": "secret_shaped_form_value"})

            # HTML5 boolean attribute: presence of `required` ALWAYS means required=True (even required="false").
            req_val: bool | None = None
            if "required" in a:
                req_val = True
                raw_req_attr = a["required"].strip()
                if raw_req_attr and raw_req_attr.lower() != "required":
                    flags.append({
                        "ref": f"{source_name}:form[{idx}]:{fname}",
                        "action": "treated_as_required_html_bool",
                        "reason": "html_boolean_attr_value",
                    })

            bounds: dict[str, Any] = {}
            fctx = f"{source_name}:form[{idx}]:{fname}"
            if "maxlength" in a and a["maxlength"].strip() != "":
                bounds["maxlength"] = _parse_html_bound_int(a["maxlength"], context=f"{fctx}.maxlength")
            if "minlength" in a and a["minlength"].strip() != "":
                bounds["minlength"] = _parse_html_bound_int(a["minlength"], context=f"{fctx}.minlength")
            if "minlength" in bounds and "maxlength" in bounds and bounds["minlength"] > bounds["maxlength"]:
                raise TargetFailure("malformed", f"Invalid HTML length range in {fctx}: minlength > maxlength", operation="discover_api_surface")
            if "min" in a and a["min"].strip() != "":
                bounds["min"] = _parse_html_bound_float(a["min"], context=f"{fctx}.min")
            if "max" in a and a["max"].strip() != "":
                bounds["max"] = _parse_html_bound_float(a["max"], context=f"{fctx}.max")
            if "min" in bounds and "max" in bounds and bounds["min"] > bounds["max"]:
                raise TargetFailure("malformed", f"Invalid HTML numeric range in {fctx}: min > max", operation="discover_api_surface")
            if "pattern" in a and a["pattern"] != "":
                try:
                    re.compile(a["pattern"])
                except re.error as exc:
                    raise TargetFailure("malformed", f"Invalid HTML pattern regex in {fctx}: {exc}", operation="discover_api_surface") from exc
                bounds["pattern"] = a["pattern"]

            params.append({
                "name": _CONTROL_CHAR_RX.sub("", fname),
                "location": "form",
                "data_type": dtype,
                "required": req_val,
                "bounds_status": "declared" if bounds else "unknown",
                "bounds": bounds,
            })

        label = _sanitize_label(
            fattrs.get("id") or fattrs.get("name") or f"form_{idx}",
            fallback=f"form_{idx}",
            flags=flags,
            ref=f"{source_name}:form[{idx}]",
        )
        ep: dict[str, Any] = {
            "endpoint_id": f"ep:{sha256_hex(f'{source_name}:form:{idx}:{method}:{clean_path}')[:16]}",
            "operation_id": None,
            "label": label,
            "source": source_name,
            "source_kind": "html_form",
            "method": method,
            "method_known": method_known,
            "path": clean_path,
            "external_action": external,
            "mutating": mutating,
            "declared": True,
            "params": params,
            # HTML forms cannot prove server-side auth or rate-limit bounds.
            "auth": {"status": "unknown", "auth_state": "unknown", "required": None, "schemes": [], "unauthenticated": None, "csrf_hint": csrf_hint},
            "bounds": {"status": "unknown", "values": {}},
            "servers": [],
            "server_hosts": [],
            "unknown_keys": [],
            "unknown_reasons": [],
        }
        ep["unknown_field_count"] = _unknown_field_count(ep)
        ep["safety_status"] = _safety_status(ep)
        endpoints.append(ep)

        for ov_idx, ov_attrs in enumerate(form["overrides"]):
            ov_raw_method = ov_attrs["formmethod"] if "formmethod" in ov_attrs else raw_method
            if ov_raw_method is None or not ov_raw_method.strip():
                ov_method, ov_mut, ov_known = "UNKNOWN", None, False
            else:
                ov_method, ov_mut, ov_known = _classify_method(ov_raw_method)

            ov_raw_action = ov_attrs["formaction"] if "formaction" in ov_attrs else raw_action
            if ov_raw_action is None or not ov_raw_action.strip():
                ov_path: str | None = None
                ov_ext = False
            else:
                ov_path, ov_ext = _validate_endpoint_path(
                    ov_raw_action,
                    context=f"{source_name}:form[{idx}].override[{ov_idx}].formaction",
                    allow_external_url=True,
                )

            if ov_method == method and ov_path == clean_path:
                continue

            ov_label = _sanitize_label(
                f"{label}_override_{ov_idx}",
                fallback=f"form_{idx}_override_{ov_idx}",
                flags=flags,
                ref=f"{source_name}:form[{idx}].override[{ov_idx}]",
            )
            ov_ep: dict[str, Any] = {
                "endpoint_id": f"ep:{sha256_hex(f'{source_name}:form:{idx}:ov:{ov_idx}:{ov_method}:{ov_path}')[:16]}",
                "operation_id": None,
                "label": ov_label,
                "source": source_name,
                "source_kind": "html_form_override",
                "method": ov_method,
                "method_known": ov_known,
                "path": ov_path,
                "external_action": ov_ext,
                "mutating": ov_mut,
                "declared": True,
                "params": list(params),
                "auth": {"status": "unknown", "auth_state": "unknown", "required": None, "schemes": [], "unauthenticated": None, "csrf_hint": csrf_hint},
                "bounds": {"status": "unknown", "values": {}},
                "servers": [],
                "server_hosts": [],
                "unknown_keys": [],
                "unknown_reasons": [{"ref": f"{source_name}:form[{idx}].override[{ov_idx}]", "reason": "form_button_override"}],
            }
            ov_ep["unknown_field_count"] = _unknown_field_count(ov_ep)
            ov_ep["safety_status"] = _safety_status(ov_ep)
            endpoints.append(ov_ep)

    return endpoints, surface_unknown_reasons


def _match_observed_endpoint(
    omethod: str,
    opath: str,
    declared_endpoints: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Explicit template matcher for observed path vs declared OpenAPI template (no wildcards)."""
    if omethod == "UNKNOWN":
        return None
    obs_segs = [s for s in opath.split("/") if s]
    candidates: list[tuple[int, dict[str, Any]]] = []
    for ep in declared_endpoints:
        if ep["method"] != omethod or ep["path"] is None:
            continue
        decl_segs = [s for s in ep["path"].split("/") if s]
        if len(decl_segs) != len(obs_segs):
            continue
        path_params = {p["name"]: p for p in ep["params"] if p["location"] == "path"}
        matched = True
        literal_count = 0
        for dseg, oseg in zip(decl_segs, obs_segs):
            pm = _PATH_PARAM_NAME_RX.fullmatch(dseg)
            if pm:
                pname = pm.group(1)
                pdef = path_params.get(pname)
                if pdef is not None:
                    dtype = pdef.get("data_type")
                    if dtype == "integer" and not re.fullmatch(r"-?[0-9]+", oseg):
                        matched = False
                        break
                    if dtype == "number" and not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", oseg):
                        matched = False
                        break
                    pat = (pdef.get("bounds") or {}).get("pattern")
                    if isinstance(pat, str) and not re.search(pat, oseg):
                        matched = False
                        break
            else:
                if dseg != oseg:
                    matched = False
                    break
                literal_count += 1
        if matched:
            candidates.append((literal_count, ep))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _seal_body(
    *,
    surface_id: str,
    label: str,
    require_surface_seal: bool,
    fail_on_undeclared_mutating: bool,
    declared_counts: dict[str, int],
    source_digests: list[dict[str, str]],
    endpoints: list[dict[str, Any]],
    undeclared_endpoints: list[dict[str, Any]],
    unknown_surface_reasons: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "schema": API_SURFACE_SCHEMA,
        "surface_id": surface_id,
        "label": label,
        "policy": {
            "require_surface_seal": require_surface_seal,
            "fail_on_undeclared_mutating": fail_on_undeclared_mutating,
        },
        "declared_counts": declared_counts,
        "sources": source_digests,
        "endpoints": [
            {
                "endpoint_id": e["endpoint_id"],
                "label": e["label"],
                "method": e["method"],
                "path": e["path"],
                "source_kind": e["source_kind"],
                "mutating": e["mutating"],
                "safety_status": e["safety_status"],
                "auth": e["auth"],
                "bounds": e["bounds"],
                "servers": e.get("servers") or [],
                "server_hosts": e.get("server_hosts") or [],
                "params": e["params"],
                "unknown_field_count": e["unknown_field_count"],
                "unknown_keys": e["unknown_keys"],
                "unknown_reasons": e["unknown_reasons"],
            }
            for e in endpoints
        ],
        "undeclared_endpoints": [
            {"method": u["method"], "path": u["path"], "mutating": u["mutating"], "safety_status": u["safety_status"]}
            for u in undeclared_endpoints
        ],
        "unknown_surface_reasons": unknown_surface_reasons,
    }


def _evaluate(
    spec: dict[str, Any],
    *,
    base_dir: Path | None,
    source_label: str,
    budgets: Budgets,
    enforce_gates: bool = True,
) -> tuple[dict[str, Any], str]:
    op = "discover_api_surface"
    if not isinstance(spec, dict) or not spec:
        raise TargetFailure("malformed", "API surface manifest must be a non-empty JSON object", operation=op)
    _reject_unknown_keys(spec, _ALLOWED_MANIFEST_KEYS, context="api_surface_manifest")

    require_seal = _require_strict_bool(spec.get("require_surface_seal", True), field_name="require_surface_seal")
    fail_on_undeclared_mutating = _require_strict_bool(
        spec.get("fail_on_undeclared_mutating", False),
        field_name="fail_on_undeclared_mutating",
    )

    declared_counts: dict[str, int] = {}
    for ckey in ("endpoint_count", "mutating_count"):
        if ckey in spec:
            declared_counts[ckey] = _require_nonneg_int(spec[ckey], field_name=ckey)

    flags: list[dict[str, str]] = []
    surface_id = _require_id(spec.get("surface_id") or "api-surface-001", field_name="surface_id")
    label = _sanitize_label(spec.get("label") or surface_id, fallback=surface_id, flags=flags, ref=surface_id)

    files_root: Path | None = None
    raw_root = spec.get("files_root")
    if raw_root is not None:
        if not isinstance(raw_root, str) or not raw_root.strip():
            raise TargetFailure("malformed", "Field 'files_root' must be a non-empty relative path", operation=op)
        if base_dir is None:
            raise TargetFailure("access", "Cannot resolve 'files_root' without base_dir", operation=op)
        files_root = base_dir if raw_root == "." else base_dir / _safe_relative_file(raw_root, field_name="files_root")
        try:
            files_root.resolve().relative_to(base_dir.resolve())
        except ValueError as exc:
            raise TargetFailure("access", f"files_root escapes manifest directory: {raw_root!r}", operation=op) from exc
        if not files_root.is_dir():
            raise TargetFailure("access", f"files_root directory missing: {raw_root!r}", operation=op)
    elif base_dir is not None:
        files_root = base_dir

    source_digests: list[dict[str, str]] = []
    endpoints: list[dict[str, Any]] = []
    unknown_surface_reasons: list[dict[str, str]] = []

    raw_openapi_files = spec.get("openapi_files") or []
    raw_html_files = spec.get("html_files") or []
    raw_openapi_specs = spec.get("openapi_specs") or []
    raw_html_forms = spec.get("html_forms") or []
    for fname, val in (
        ("openapi_files", raw_openapi_files),
        ("html_files", raw_html_files),
        ("openapi_specs", raw_openapi_specs),
        ("html_forms", raw_html_forms),
    ):
        if not isinstance(val, list):
            raise TargetFailure("malformed", f"Field {fname!r} must be a list", operation=op)
        if len(val) > MAX_FILES:
            raise TargetFailure("selection", f"Field {fname!r} exceeds MAX_FILES={MAX_FILES}", operation=op)

    if not raw_openapi_files and not raw_html_files and not raw_openapi_specs and not raw_html_forms:
        raise TargetFailure(
            "malformed",
            "API surface manifest must declare at least one OpenAPI spec or HTML form source",
            operation=op,
        )

    for rel in raw_openapi_files:
        safe_rel = _safe_relative_file(rel, field_name="openapi_files")
        if files_root is None:
            raise TargetFailure("access", "Cannot resolve openapi_files without base_dir", operation=op)
        resolved = _resolve_confined(files_root, safe_rel, field_name="openapi_files")
        raw_obj = _strict_read_json(resolved, budgets.max_bytes)
        source_digests.append({"source": safe_rel, "kind": "openapi_json", "sha256": sha256_hex(resolved.read_bytes())})
        eps, ureasons = _parse_openapi_spec(raw_obj, source_name=safe_rel, flags=flags)
        endpoints.extend(eps)
        unknown_surface_reasons.extend(ureasons)

    for idx, inline in enumerate(raw_openapi_specs):
        sname = f"inline_openapi[{idx}]"
        source_digests.append({"source": sname, "kind": "openapi_json", "sha256": sha256_hex(canonical_json(inline))})
        eps, ureasons = _parse_openapi_spec(inline, source_name=sname, flags=flags)
        endpoints.extend(eps)
        unknown_surface_reasons.extend(ureasons)

    for rel in raw_html_files:
        safe_rel = _safe_relative_file(rel, field_name="html_files")
        if files_root is None:
            raise TargetFailure("access", "Cannot resolve html_files without base_dir", operation=op)
        resolved = _resolve_confined(files_root, safe_rel, field_name="html_files")
        html_text = _strict_read_text(resolved, budgets.max_bytes)
        source_digests.append({"source": safe_rel, "kind": "html_form", "sha256": sha256_hex(resolved.read_bytes())})
        eps, ureasons = _parse_html_forms(html_text, source_name=safe_rel, flags=flags)
        endpoints.extend(eps)
        unknown_surface_reasons.extend(ureasons)

    for idx, html_text in enumerate(raw_html_forms):
        sname = f"inline_html[{idx}]"
        if not isinstance(html_text, str):
            raise TargetFailure("malformed", f"{sname} must be an HTML string", operation=op)
        source_digests.append({"source": sname, "kind": "html_form", "sha256": sha256_hex(html_text)})
        eps, ureasons = _parse_html_forms(html_text, source_name=sname, flags=flags)
        endpoints.extend(eps)
        unknown_surface_reasons.extend(ureasons)

    if len(endpoints) > MAX_ENDPOINTS:
        raise TargetFailure("selection", f"Endpoint count exceeds MAX_ENDPOINTS={MAX_ENDPOINTS}", operation=op)

    # Reject duplicate declared endpoints (exact, trailing-slash, case-method, param-alias) & duplicate operationIds.
    declared_keys: set[tuple[str, str]] = set()
    seen_op_ids: set[str] = set()
    for ep in endpoints:
        op_id = ep.get("operation_id")
        if op_id:
            if op_id in seen_op_ids:
                raise TargetFailure("conflict", f"Duplicate operationId detected: {op_id!r}", operation=op)
            seen_op_ids.add(op_id)
        if ep["path"] is None:
            continue
        key = _canonical_endpoint_key(ep["method"], ep["path"])
        if key in declared_keys:
            raise TargetFailure("conflict", f"Duplicate endpoint detected: {ep['method']} {ep['path']}", operation=op)
        declared_keys.add(key)

    # Cross-check optional observed endpoints with explicit template matching.
    raw_observed = spec.get("observed_endpoints") or []
    if not isinstance(raw_observed, list):
        raise TargetFailure("malformed", "Field 'observed_endpoints' must be a list", operation=op)
    undeclared_endpoints: list[dict[str, Any]] = []
    matched_observed_endpoints: list[dict[str, Any]] = []
    undeclared_mutating_count = 0
    seen_obs: set[tuple[str, str]] = set()
    for idx, obs in enumerate(raw_observed):
        if not isinstance(obs, dict):
            raise TargetFailure("malformed", f"observed_endpoints[{idx}] must be an object", operation=op)
        _reject_unknown_keys(obs, _ALLOWED_OBSERVED_KEYS, context=f"observed_endpoints[{idx}]")
        omethod, omut, omethod_known = _classify_method(obs.get("method"))
        opath, _ = _validate_endpoint_path(obs.get("path"), context=f"observed_endpoints[{idx}].path", allow_external_url=False)
        okey = _canonical_endpoint_key(omethod, opath)
        if okey in seen_obs:
            continue
        seen_obs.add(okey)
        matched_ep = _match_observed_endpoint(omethod, opath, endpoints)
        if matched_ep is not None:
            matched_observed_endpoints.append({
                "method": omethod,
                "path": opath,
                "matched_endpoint_id": matched_ep["endpoint_id"],
                "matched_template": matched_ep["path"],
                "source": _sanitize_label(obs.get("source") or "observed", fallback="observed", flags=flags, ref=f"obs[{idx}]"),
            })
        else:
            if omut is True or omut is None:
                undeclared_mutating_count += 1
            undeclared_endpoints.append({
                "endpoint_id": f"ep:obs:{sha256_hex(f'{omethod}:{opath}')[:12]}",
                "label": _sanitize_label(obs.get("label") or f"{omethod} {opath}", fallback=f"{omethod} {opath}", flags=flags, ref=f"obs[{idx}]"),
                "source": _sanitize_label(obs.get("source") or "observed", fallback="observed", flags=flags, ref=f"obs[{idx}]"),
                "method": omethod,
                "method_known": omethod_known,
                "path": opath,
                "mutating": omut,
                "declared": False,
                "safety_status": "unknown",
                "auth_status": "unknown",
                "bounds_status": "unknown",
            })

    mutating_count = sum(1 for e in endpoints if e["mutating"] is True)
    actual_counts = {"endpoint_count": len(endpoints), "mutating_count": mutating_count}
    for ckey, declared_val in declared_counts.items():
        if declared_val != actual_counts[ckey]:
            raise TargetFailure(
                "integrity",
                f"Declared {ckey}={declared_val} does not match actual count {actual_counts[ckey]}",
                operation=op,
            )

    if enforce_gates and undeclared_mutating_count > 0 and fail_on_undeclared_mutating:
        raise TargetFailure(
            "integrity",
            f"Undeclared mutating/unknown endpoint(s) observed (fail closed): {undeclared_mutating_count}",
            operation=op,
        )

    unknown_endpoint_count = sum(1 for e in endpoints if e["safety_status"] == "unknown")
    total_unknown_fields = (
        sum(e["unknown_field_count"] for e in endpoints)
        + len(undeclared_endpoints)
        + len(unknown_surface_reasons)
    )
    surface_complete = (
        len(endpoints) > 0
        and unknown_endpoint_count == 0
        and len(undeclared_endpoints) == 0
        and total_unknown_fields == 0
    )

    if len(endpoints) == 0:
        cov_status = "unknown"
    elif undeclared_endpoints or unknown_endpoint_count == len(endpoints):
        cov_status = "unknown" if undeclared_mutating_count > 0 or unknown_endpoint_count == len(endpoints) else "partial"
    elif surface_complete:
        cov_status = "complete"
    else:
        cov_status = "partial"

    typed_ports = [
        {
            "port_id": e["endpoint_id"],
            "label": e["label"],
            "method": e["method"],
            "path": e["path"],
            "mutating": e["mutating"],
            "safety_status": e["safety_status"],
            "auth_status": e["auth"]["status"],
            "auth_state": e["auth"].get("auth_state", e["auth"]["status"]),
            "bounds_status": e["bounds"]["status"],
            "servers": e.get("servers") or [],
            "server_hosts": e.get("server_hosts") or [],
            "param_count": len(e["params"]),
            "unknown_field_count": e["unknown_field_count"],
            "declared": True,
            "source_kind": e["source_kind"],
        }
        for e in endpoints
    ]
    seal = "apis:" + sha256_hex(
        canonical_json(
            _seal_body(
                surface_id=surface_id,
                label=label,
                require_surface_seal=require_seal,
                fail_on_undeclared_mutating=fail_on_undeclared_mutating,
                declared_counts=declared_counts,
                source_digests=sorted(source_digests, key=lambda x: x["source"]),
                endpoints=endpoints,
                undeclared_endpoints=undeclared_endpoints,
                unknown_surface_reasons=unknown_surface_reasons,
            )
        )
    )
    data: dict[str, Any] = {
        "schema": API_SURFACE_SCHEMA,
        "surface_id": surface_id,
        "label": label,
        "policy": {
            "require_surface_seal": require_seal,
            "fail_on_undeclared_mutating": fail_on_undeclared_mutating,
        },
        "surface_complete": surface_complete,
        "absence_claimable": surface_complete,
        "coverage_status": cov_status,
        "data_only": True,
        "executable": False,
        "live_network": False,
        "source_count": len(source_digests),
        "sources": sorted(source_digests, key=lambda x: x["source"]),
        "endpoint_count": len(endpoints),
        "mutating_count": mutating_count,
        "unknown_endpoint_count": unknown_endpoint_count,
        "unknown_field_count": total_unknown_fields,
        "unknown_surface_reasons": unknown_surface_reasons,
        "undeclared_endpoint_count": len(undeclared_endpoints),
        "undeclared_mutating_count": undeclared_mutating_count,
        "matched_observed_endpoints": matched_observed_endpoints,
        "typed_ports": typed_ports,
        "endpoints": endpoints,
        "undeclared_endpoints": undeclared_endpoints,
        "surface_seal": seal,
        "flagged_inert_patterns": flags,
    }
    return data, seal


def compute_surface_seal(spec: dict[str, Any], *, base_dir: Path | None = None, budgets: Budgets | None = None) -> str:
    """Compute the policy-bound ``apis:<sha256>`` seal for an API surface manifest."""
    _, seal = _evaluate(
        spec,
        base_dir=base_dir,
        source_label="<seal>",
        budgets=budgets or Budgets(),
        enforce_gates=False,
    )
    return seal


def discover_api_surface(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    source_label: str = "<api_surface>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Discover typed API surface ports from declared specs/HTML, verify policy-bound ``apis:`` seal, then enforce gates."""
    op = "discover_api_surface"
    if not isinstance(spec, dict) or not spec:
        raise TargetFailure("malformed", "API surface manifest must be a non-empty JSON object", operation=op)
    require_seal = _require_strict_bool(spec.get("require_surface_seal", True), field_name="require_surface_seal")
    data, seal = _evaluate(spec, base_dir=base_dir, source_label=source_label, budgets=budgets or Budgets(), enforce_gates=False)

    declared_seal = spec.get("surface_seal")
    if declared_seal is None:
        if require_seal:
            raise TargetFailure("integrity", "Unsealed API surface manifest rejected (surface_seal required)", operation=op)
        seal_verified = False
    else:
        if not isinstance(declared_seal, str) or not _SEAL_RX.match(declared_seal.strip().lower()):
            raise TargetFailure("malformed", "Field 'surface_seal' must be 'apis:<64 hex>'", operation=op)
        if not hmac.compare_digest(declared_seal.strip().lower(), seal):
            raise TargetFailure("integrity", "API surface seal mismatch (forged or edited manifest/policy)", operation=op)
        seal_verified = True

    data["seal_verified"] = seal_verified
    if not seal_verified:
        data["surface_complete"] = False
        data["absence_claimable"] = False
        data["coverage_status"] = "unknown"

    if data["policy"]["fail_on_undeclared_mutating"] and data["undeclared_mutating_count"] > 0:
        raise TargetFailure(
            "integrity",
            f"Undeclared mutating/unknown endpoint(s) observed (fail closed): {data['undeclared_mutating_count']}",
            operation=op,
        )

    return make_envelope(
        target_path=source_label,
        detected_kind="api_surface",
        facets={
            "api_surface": {
                "data": data,
                "coverage": {
                    "status": data["coverage_status"],
                    "absence_claimable": data["absence_claimable"],
                },
            }
        },
    )


def run_api_surface_manifest(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load an API surface manifest strictly, discover typed ports, seal bundle, and export KG triples."""
    from .pipeline import export_kg_triples
    from _compose.contracts import bundle_checksum
    from .io_guard import utc_now_iso

    b = budgets or Budgets()
    mp = Path(manifest_path).resolve()
    spec = _strict_read_json(mp, b.max_bytes)
    env = discover_api_surface(spec, base_dir=mp.parent, source_label=mp.name, budgets=b)
    data = env["facets"]["api_surface"]["data"]
    bundle_body = {
        "schema": "portal_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-portal-hub",
        "case_id": data["surface_id"],
        "created_at_utc": utc_now_iso(),
        "envelope_count": 1,
        "envelopes": [env],
    }
    bundle_id = bundle_checksum("portalb", bundle_body)
    bundle = {**bundle_body, "bundle_id": bundle_id}
    kg_triples = export_kg_triples(bundle)
    return {
        "schema": API_SURFACE_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": data["surface_id"],
        "surface_id": data["surface_id"],
        "label": data["label"],
        "bundle_id": bundle_id,
        "envelope_count": 1,
        "surface_seal": data["surface_seal"],
        "seal_verified": data["seal_verified"],
        "surface_complete": data["surface_complete"],
        "absence_claimable": data["absence_claimable"],
        "coverage_status": data["coverage_status"],
        "data_only": True,
        "executable": False,
        "live_network": False,
        "source_count": data["source_count"],
        "endpoint_count": data["endpoint_count"],
        "mutating_count": data["mutating_count"],
        "unknown_endpoint_count": data["unknown_endpoint_count"],
        "unknown_field_count": data["unknown_field_count"],
        "unknown_surface_reasons": data["unknown_surface_reasons"],
        "undeclared_endpoint_count": data["undeclared_endpoint_count"],
        "undeclared_mutating_count": data["undeclared_mutating_count"],
        "matched_observed_endpoints": data["matched_observed_endpoints"],
        "typed_ports": data["typed_ports"],
        "flagged_inert_patterns": data["flagged_inert_patterns"],
        "limitations": list(_LIMITATIONS),
        "triple_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


__all__ = [
    "API_SURFACE_REPORT_SCHEMA",
    "API_SURFACE_SCHEMA",
    "compute_surface_seal",
    "discover_api_surface",
    "run_api_surface_manifest",
]
