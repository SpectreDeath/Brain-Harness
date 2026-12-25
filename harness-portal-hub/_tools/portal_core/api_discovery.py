"""Pure-stdlib typed API surface discovery from declared OpenAPI-like JSON and HTML forms.

Original stdlib implementation (no new dependencies, no live network):
- Parses declared OpenAPI-like JSON specs and HTML forms strictly as inert data; NEVER
  executes scripts/event handlers, evaluates code, or performs network requests.
- Derives typed endpoint ports: endpoint_id, method, normalized path, params (with type,
  required, bounds), auth status, and bounds status.
- Unknown/missing fields (missing security/auth, missing bounds, missing HTML form method
  or action, unknown HTTP method, missing param type) are reported as ``"unknown"`` (or
  ``None``) — NEVER defaulted or assumed safe.
- Mutating HTTP methods (``POST``, ``PUT``, ``PATCH``, ``DELETE``) are explicitly flagged
  ``mutating: true``; unknown methods report ``mutating: null`` (unknown, never safe).
- Cross-checks optional ``observed_endpoints`` against the declared spec: any undeclared
  mutating (or unknown-method) endpoint is flagged and reads ``unknown`` with
  ``absence_claimable: false`` and ``surface_complete: false``.
- Rejects missing/empty specs, string-bool flags, non-finite JSON constants, duplicate
  JSON keys, duplicate endpoints (within or across specs), path traversal (including
  encoded ``%2e%2e`` and backslashes), symlink escapes, unknown/typo'd manifest keys,
  and missing/forged ``apis:<sha256>`` seals.
- Sanitizes generic labels (strips control chars, redacts local paths and secret-shaped
  param examples) and records suspicious script/exec patterns as inert data.
- Limitations: ``apis:`` seals are unkeyed SHA-256 tamper-evident checksums (not keyed
  signatures); static spec/HTML parsing cannot discover undocumented runtime handlers or
  verify live server-side auth/rate-limit enforcement.
"""

from __future__ import annotations

import hmac
from html.parser import HTMLParser
import json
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

_SEAL_RX = re.compile(r"^apis:[0-9a-f]{64}$")
_CONTROL_CHAR_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LOCAL_PATH_RX = re.compile(r"(?i)(?:[A-Za-z]:\\|/Users/|/home/[^/\s]+/)[^\s\"']*")
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,159}$")
_PATH_PARAM_RX = re.compile(r"\{[^}/]+\}")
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
    "surface_seal",
})
_ALLOWED_OBSERVED_KEYS = frozenset({"method", "path", "label", "source"})
_ALLOWED_BOUNDS_KEYS = frozenset({"max_bytes", "max_rows", "rate_limit", "timeout_ms", "pagination_max"})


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

    decoded = unquote(unquote(text))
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
    check_path = unquote(unquote(path_part)).split("?", 1)[0].split("#", 1)[0]
    segments = [seg for seg in check_path.split("/") if seg != ""]
    if any(seg in ("..", ".") for seg in segments):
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
    context: str,
) -> dict[str, Any]:
    if has_op_security:
        sec = op_security
    elif has_top_security:
        sec = top_security
    else:
        return {"status": "unknown", "required": None, "schemes": [], "unauthenticated": None}
    if sec is None:
        return {"status": "unknown", "required": None, "schemes": [], "unauthenticated": None}
    if not isinstance(sec, list):
        raise TargetFailure("malformed", f"Security block in {context} must be a list", operation="discover_api_surface")
    if len(sec) == 0:
        return {"status": "none_explicit", "required": False, "schemes": [], "unauthenticated": True}
    schemes: list[dict[str, str]] = []
    unknown_scheme = False
    for entry in sec:
        if not isinstance(entry, dict) or not entry:
            unknown_scheme = True
            continue
        for sname in entry:
            meta = security_schemes.get(sname)
            if isinstance(meta, dict) and isinstance(meta.get("type"), str) and meta["type"].strip():
                schemes.append({"name": sname, "type": meta["type"].strip().lower()})
            else:
                unknown_scheme = True
                schemes.append({"name": sname, "type": "unknown"})
    status = "partial" if unknown_scheme else "declared"
    return {"status": status, "required": True, "schemes": schemes, "unauthenticated": False}


def _parse_param(raw: Any, *, context: str, flags: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TargetFailure("malformed", f"Parameter in {context} must be an object", operation="discover_api_surface")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise TargetFailure("malformed", f"Parameter in {context} missing non-empty 'name'", operation="discover_api_surface")
    name = _CONTROL_CHAR_RX.sub("", name).strip()
    loc_raw = raw.get("in")
    loc = loc_raw.strip().lower() if isinstance(loc_raw, str) and loc_raw.strip() else "unknown"
    if loc not in KNOWN_PARAM_LOCATIONS:
        loc = "unknown"

    required: bool | None = None
    if "required" in raw:
        required = _require_optional_strict_bool(raw["required"], field_name=f"{context}.params[{name}].required")

    schema = raw.get("schema")
    if schema is not None and not isinstance(schema, dict):
        raise TargetFailure("malformed", f"Parameter schema in {context}.params[{name}] must be an object", operation="discover_api_surface")
    schema_obj = schema or {}
    raw_type = schema_obj.get("type", raw.get("type"))
    dtype = raw_type.strip().lower() if isinstance(raw_type, str) and raw_type.strip() else "unknown"
    if dtype not in KNOWN_PARAM_TYPES:
        dtype = "unknown"

    bounds: dict[str, Any] = {}
    for bk in ("minimum", "maximum", "minLength", "maxLength", "pattern", "enum"):
        if bk in schema_obj:
            bounds[bk] = schema_obj[bk]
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


def _extract_body_params(raw_body: Any, *, context: str, flags: list[dict[str, str]]) -> list[dict[str, Any]]:
    if raw_body is None:
        return []
    if not isinstance(raw_body, dict):
        raise TargetFailure("malformed", f"requestBody in {context} must be an object", operation="discover_api_surface")
    body_required = _require_optional_strict_bool(raw_body.get("required"), field_name=f"{context}.requestBody.required") if "required" in raw_body else None
    content = raw_body.get("content")
    if not isinstance(content, dict) or not content:
        return []
    out: list[dict[str, Any]] = []
    for media_type, media_obj in sorted(content.items()):
        if not isinstance(media_obj, dict):
            continue
        schema = media_obj.get("schema")
        if not isinstance(schema, dict):
            continue
        req_fields = schema.get("required") if isinstance(schema.get("required"), list) else None
        props = schema.get("properties")
        if not isinstance(props, dict):
            continue
        for pname, pschema in sorted(props.items()):
            if not isinstance(pschema, dict):
                continue
            p_req = (pname in req_fields) if req_fields is not None else body_required
            out.append(
                _parse_param(
                    {"name": pname, "in": "body", "required": p_req, "schema": pschema},
                    context=f"{context}[{media_type}]",
                    flags=flags,
                )
            )
    return out


def _unknown_field_count(ep: dict[str, Any]) -> int:
    count = 0
    if ep["mutating"] is None:
        count += 1
    if ep["path"] is None:
        count += 1
    if ep["auth"]["status"] == "unknown":
        count += 1
    elif ep["auth"]["status"] == "partial":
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
    return count


def _safety_status(ep: dict[str, Any]) -> str:
    if not ep["declared"]:
        return "unknown"
    if ep["mutating"] is None:
        return "unknown"
    if ep["mutating"] is True:
        return "mutating"
    # Read-only method is only `read_only_bounded` when auth, bounds, and param types are known.
    if ep["auth"]["status"] in {"unknown", "partial"} or ep["bounds"]["status"] != "complete" or ep["path"] is None:
        return "unknown"
    if any(p["data_type"] == "unknown" or p["required"] is None for p in ep["params"]):
        return "unknown"
    return "read_only_bounded"


def _parse_openapi_spec(
    spec: Any,
    *,
    source_name: str,
    flags: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if not isinstance(spec, dict) or not spec:
        raise TargetFailure("malformed", f"OpenAPI spec {source_name!r} must be a non-empty JSON object", operation="discover_api_surface")
    paths = spec.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise TargetFailure("malformed", f"OpenAPI spec {source_name!r} missing non-empty 'paths' object", operation="discover_api_surface")

    has_top_sec = "security" in spec
    top_sec = spec.get("security")
    components = spec.get("components") if isinstance(spec.get("components"), dict) else {}
    sec_schemes = components.get("securitySchemes") if isinstance(components.get("securitySchemes"), dict) else {}
    top_bounds = spec.get("x-bounds")

    endpoints: list[dict[str, Any]] = []
    for raw_path, path_item in paths.items():
        clean_path, _ = _validate_endpoint_path(raw_path, context=f"{source_name}:{raw_path}", allow_external_url=False)
        if not isinstance(path_item, dict) or not path_item:
            raise TargetFailure("malformed", f"Path item {raw_path!r} in {source_name!r} must be a non-empty object", operation="discover_api_surface")
        shared_params = path_item.get("parameters") or []
        if not isinstance(shared_params, list):
            raise TargetFailure("malformed", f"Path parameters for {raw_path!r} must be a list", operation="discover_api_surface")

        for raw_method, op_obj in path_item.items():
            if raw_method in {"parameters", "summary", "description", "servers"}:
                continue
            if not isinstance(op_obj, dict):
                raise TargetFailure("malformed", f"Operation {raw_method} {raw_path} must be an object", operation="discover_api_surface")
            method, mutating, method_known = _classify_method(raw_method)
            if "x-mutating" in op_obj:
                explicit_mut = _require_strict_bool(op_obj["x-mutating"], field_name=f"{source_name}:{raw_method} {raw_path}.x-mutating")
                if mutating is not None and explicit_mut != mutating:
                    raise TargetFailure("conflict", f"Operation {method} {clean_path} x-mutating={explicit_mut} conflicts with HTTP method", operation="discover_api_surface")
                mutating = explicit_mut
            if "deprecated" in op_obj:
                _require_strict_bool(op_obj["deprecated"], field_name=f"{source_name}:{raw_method} {raw_path}.deprecated")

            op_id = _sanitize_label(
                op_obj.get("operationId") or op_obj.get("summary") or f"{method.lower()}_{clean_path}",
                fallback=f"{method.lower()}_{clean_path}",
                flags=flags,
                ref=f"{source_name}:{method} {clean_path}",
            )
            op_params_raw = op_obj.get("parameters") or []
            if not isinstance(op_params_raw, list):
                raise TargetFailure("malformed", f"Operation parameters for {method} {clean_path} must be a list", operation="discover_api_surface")
            params = [_parse_param(p, context=f"{method} {clean_path}", flags=flags) for p in [*shared_params, *op_params_raw]]
            params.extend(_extract_body_params(op_obj.get("requestBody"), context=f"{method} {clean_path}", flags=flags))
            if len(params) > MAX_PARAMS_PER_ENDPOINT:
                raise TargetFailure("selection", f"Parameter count exceeds MAX_PARAMS_PER_ENDPOINT={MAX_PARAMS_PER_ENDPOINT}", operation="discover_api_surface")

            auth = _parse_auth(
                op_obj.get("security"),
                top_sec,
                sec_schemes,
                has_op_security="security" in op_obj,
                has_top_security=has_top_sec,
                context=f"{method} {clean_path}",
            )
            bounds = _parse_bounds(op_obj.get("x-bounds") if "x-bounds" in op_obj else top_bounds, context=f"{method} {clean_path}")

            ep: dict[str, Any] = {
                "endpoint_id": f"ep:{sha256_hex(f'{method}:{clean_path}')[:16]}",
                "label": op_id,
                "source": source_name,
                "source_kind": "openapi_json",
                "method": method,
                "method_known": method_known,
                "path": clean_path,
                "external_action": False,
                "mutating": mutating,
                "declared": True,
                "params": params,
                "auth": auth,
                "bounds": bounds,
            }
            ep["unknown_field_count"] = _unknown_field_count(ep)
            ep["safety_status"] = _safety_status(ep)
            endpoints.append(ep)
    return endpoints


class _InertFormParser(HTMLParser):
    """Pure-stdlib HTML form extractor that never executes scripts or fetches URLs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None
        self._skip_depth = 0
        self.suspicious_hits: list[str] = []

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
            self._current = {
                "attrs": attr_map,
                "fields": [],
            }
        elif self._current is not None and t in {"input", "select", "textarea"}:
            self._current["fields"].append({"tag": t, "attrs": attr_map})

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth == 0 and t == "form" and self._current is not None:
            self.forms.append(self._current)
            self._current = None


def _parse_html_forms(
    html_text: str,
    *,
    source_name: str,
    flags: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if not isinstance(html_text, str) or not html_text.strip():
        raise TargetFailure("malformed", f"HTML form source {source_name!r} is empty", operation="discover_api_surface")
    parser = _InertFormParser()
    parser.feed(html_text)
    parser.close()
    if parser.suspicious_hits:
        flags.append({
            "ref": source_name,
            "action": "kept_as_inert_data",
            "reason": ",".join(sorted(set(parser.suspicious_hits))),
        })
    if not parser.forms:
        raise TargetFailure("malformed", f"HTML source {source_name!r} contains zero <form> elements", operation="discover_api_surface")

    endpoints: list[dict[str, Any]] = []
    for idx, form in enumerate(parser.forms):
        fattrs = form["attrs"]
        raw_method = fattrs.get("method")
        if raw_method is None or not raw_method.strip():
            # Missing method is explicitly unknown — NEVER silently defaulted to GET/safe.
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
            dtype = dtype_map.get(ftype, "unknown")
            if _SECRET_NAME_RX.search(fname) and a.get("value"):
                flags.append({"ref": f"{source_name}:form[{idx}]:{fname}", "action": "redacted", "reason": "secret_shaped_form_value"})
            if "required" in a and a["required"].strip().lower() in {"true", "false", "0", "1", "yes", "no"}:
                raise TargetFailure(
                    "malformed",
                    f"String-bool attribute required={a['required']!r} rejected in {source_name}:form[{idx}]:{fname}",
                    operation="discover_api_surface",
                )
            bounds: dict[str, Any] = {}
            for bk in ("maxlength", "minlength", "min", "max", "pattern"):
                if bk in a and a[bk] != "":
                    bounds[bk] = a[bk]
            params.append({
                "name": _CONTROL_CHAR_RX.sub("", fname),
                "location": "form",
                "data_type": dtype,
                "required": True if "required" in a else None,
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
            "auth": {"status": "unknown", "required": None, "schemes": [], "unauthenticated": None, "csrf_hint": csrf_hint},
            "bounds": {"status": "unknown", "values": {}},
        }
        ep["unknown_field_count"] = _unknown_field_count(ep)
        ep["safety_status"] = _safety_status(ep)
        endpoints.append(ep)
    return endpoints


def _seal_body(
    *,
    surface_id: str,
    source_digests: list[dict[str, str]],
    endpoints: list[dict[str, Any]],
    undeclared_endpoints: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema": API_SURFACE_SCHEMA,
        "surface_id": surface_id,
        "sources": source_digests,
        "endpoints": [
            {
                "endpoint_id": e["endpoint_id"],
                "method": e["method"],
                "path": e["path"],
                "source_kind": e["source_kind"],
                "mutating": e["mutating"],
                "safety_status": e["safety_status"],
                "auth_status": e["auth"]["status"],
                "bounds_status": e["bounds"]["status"],
                "param_count": len(e["params"]),
                "unknown_field_count": e["unknown_field_count"],
            }
            for e in endpoints
        ],
        "undeclared_endpoints": [
            {"method": u["method"], "path": u["path"], "mutating": u["mutating"], "safety_status": u["safety_status"]}
            for u in undeclared_endpoints
        ],
    }


def _evaluate(
    spec: dict[str, Any],
    *,
    base_dir: Path | None,
    source_label: str,
    budgets: Budgets,
) -> tuple[dict[str, Any], str]:
    op = "discover_api_surface"
    if not isinstance(spec, dict) or not spec:
        raise TargetFailure("malformed", "API surface manifest must be a non-empty JSON object", operation=op)
    _reject_unknown_keys(spec, _ALLOWED_MANIFEST_KEYS, context="api_surface_manifest")

    _require_strict_bool(spec.get("require_surface_seal", True), field_name="require_surface_seal")
    fail_on_undeclared_mutating = _require_strict_bool(
        spec.get("fail_on_undeclared_mutating", False),
        field_name="fail_on_undeclared_mutating",
    )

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
        endpoints.extend(_parse_openapi_spec(raw_obj, source_name=safe_rel, flags=flags))

    for idx, inline in enumerate(raw_openapi_specs):
        sname = f"inline_openapi[{idx}]"
        source_digests.append({"source": sname, "kind": "openapi_json", "sha256": sha256_hex(canonical_json(inline))})
        endpoints.extend(_parse_openapi_spec(inline, source_name=sname, flags=flags))

    for rel in raw_html_files:
        safe_rel = _safe_relative_file(rel, field_name="html_files")
        if files_root is None:
            raise TargetFailure("access", "Cannot resolve html_files without base_dir", operation="discover_api_surface")
        resolved = _resolve_confined(files_root, safe_rel, field_name="html_files")
        html_text = _strict_read_text(resolved, budgets.max_bytes)
        source_digests.append({"source": safe_rel, "kind": "html_form", "sha256": sha256_hex(resolved.read_bytes())})
        endpoints.extend(_parse_html_forms(html_text, source_name=safe_rel, flags=flags))

    for idx, html_text in enumerate(raw_html_forms):
        sname = f"inline_html[{idx}]"
        if not isinstance(html_text, str):
            raise TargetFailure("malformed", f"{sname} must be an HTML string", operation=op)
        source_digests.append({"source": sname, "kind": "html_form", "sha256": sha256_hex(html_text)})
        endpoints.extend(_parse_html_forms(html_text, source_name=sname, flags=flags))

    if len(endpoints) > MAX_ENDPOINTS:
        raise TargetFailure("selection", f"Endpoint count exceeds MAX_ENDPOINTS={MAX_ENDPOINTS}", operation=op)

    # Reject duplicate declared endpoints (exact, trailing-slash, case-method, param-alias).
    declared_keys: set[tuple[str, str]] = set()
    for ep in endpoints:
        if ep["path"] is None:
            continue
        key = _canonical_endpoint_key(ep["method"], ep["path"])
        if key in declared_keys:
            raise TargetFailure(
                "conflict",
                f"Duplicate endpoint detected: {ep['method']} {ep['path']}",
                operation=op,
            )
        declared_keys.add(key)

    # Cross-check optional observed endpoints; undeclared mutating/unknown endpoints read unknown.
    raw_observed = spec.get("observed_endpoints") or []
    if not isinstance(raw_observed, list):
        raise TargetFailure("malformed", "Field 'observed_endpoints' must be a list", operation=op)
    undeclared_endpoints: list[dict[str, Any]] = []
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
        if okey not in declared_keys:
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

    if undeclared_mutating_count > 0 and fail_on_undeclared_mutating:
        raise TargetFailure(
            "integrity",
            f"Undeclared mutating/unknown endpoint(s) observed (fail closed): {undeclared_mutating_count}",
            operation=op,
        )

    mutating_count = sum(1 for e in endpoints if e["mutating"] is True)
    unknown_endpoint_count = sum(1 for e in endpoints if e["safety_status"] == "unknown")
    total_unknown_fields = sum(e["unknown_field_count"] for e in endpoints) + len(undeclared_endpoints)
    surface_complete = unknown_endpoint_count == 0 and len(undeclared_endpoints) == 0 and total_unknown_fields == 0

    if undeclared_endpoints or (unknown_endpoint_count == len(endpoints) and endpoints):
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
            "bounds_status": e["bounds"]["status"],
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
                source_digests=sorted(source_digests, key=lambda x: x["source"]),
                endpoints=endpoints,
                undeclared_endpoints=undeclared_endpoints,
            )
        )
    )
    data: dict[str, Any] = {
        "schema": API_SURFACE_SCHEMA,
        "surface_id": surface_id,
        "label": label,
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
        "undeclared_endpoint_count": len(undeclared_endpoints),
        "undeclared_mutating_count": undeclared_mutating_count,
        "typed_ports": typed_ports,
        "endpoints": endpoints,
        "undeclared_endpoints": undeclared_endpoints,
        "surface_seal": seal,
        "flagged_inert_patterns": flags,
    }
    return data, seal


def compute_surface_seal(spec: dict[str, Any], *, base_dir: Path | None = None, budgets: Budgets | None = None) -> str:
    """Compute the canonical ``apis:<sha256>`` seal for an API surface manifest."""
    _, seal = _evaluate(
        {**spec, "fail_on_undeclared_mutating": False},
        base_dir=base_dir,
        source_label="<seal>",
        budgets=budgets or Budgets(),
    )
    return seal


def discover_api_surface(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    source_label: str = "<api_surface>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Discover typed API surface ports from declared specs/HTML and verify ``apis:`` seal."""
    op = "discover_api_surface"
    if not isinstance(spec, dict) or not spec:
        raise TargetFailure("malformed", "API surface manifest must be a non-empty JSON object", operation=op)
    require_seal = _require_strict_bool(spec.get("require_surface_seal", True), field_name="require_surface_seal")
    data, seal = _evaluate(spec, base_dir=base_dir, source_label=source_label, budgets=budgets or Budgets())

    declared_seal = spec.get("surface_seal")
    if declared_seal is None:
        if require_seal:
            raise TargetFailure("integrity", "Unsealed API surface manifest rejected (surface_seal required)", operation=op)
        seal_verified = False
    else:
        if not isinstance(declared_seal, str) or not _SEAL_RX.match(declared_seal.strip().lower()):
            raise TargetFailure("malformed", "Field 'surface_seal' must be 'apis:<64 hex>'", operation=op)
        if not hmac.compare_digest(declared_seal.strip().lower(), seal):
            raise TargetFailure("integrity", "API surface seal mismatch (forged or edited manifest)", operation=op)
        seal_verified = True

    data["seal_verified"] = seal_verified
    if not seal_verified:
        data["surface_complete"] = False
        data["absence_claimable"] = False
        data["coverage_status"] = "unknown"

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
    # Ensure repo root is on sys.path (handled by pipeline import) before importing _compose.contracts.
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
        "undeclared_endpoint_count": data["undeclared_endpoint_count"],
        "undeclared_mutating_count": data["undeclared_mutating_count"],
        "typed_ports": data["typed_ports"],
        "flagged_inert_patterns": data["flagged_inert_patterns"],
        "limitations": [
            "OpenAPI specs and HTML forms are parsed strictly as inert data with no live network calls and no script execution.",
            "Unknown or missing fields (auth, bounds, method, action, param type/required) remain 'unknown' and are never assumed safe.",
            "apis: seals are unkeyed SHA-256 tamper-evident checksums, not keyed cryptographic signatures.",
        ],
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
