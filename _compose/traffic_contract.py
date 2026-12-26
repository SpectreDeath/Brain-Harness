"""Offline HAR ingest, fail-closed redaction gate, candidate typed contract derivation, and replay verification.

Concept mined from ``kalil0321/reverse-api-engineer`` (trending-shortlist-2026-12-26 #7):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no live capture, no live replay, no LLM/model calls.
- Redaction gate runs FIRST and fail-closed: cookies, authorization headers, tokens,
  API keys, session IDs, and secret-shaped values in headers, query params, JSON/form
  bodies, and immediate adjacent entries are held/redacted before any derived contract,
  example, replay artifact, or KG export exists. Any redaction error/timeout holds the
  WHOLE capture with zero derived contract.
- Derived contract is strictly ``contract_status: "candidate"``, ``absence_claimable: false``.
  Conflicting shapes stay surfaced as ``variants``; single-observation elements stay
  marked ``single_observation: true`` (query params never promoted to required from 1
  observation); error response shapes (4xx/5xx) are kept separate from success shapes (2xx);
  unknown/non-standard methods stay ``unknown_mutating`` (never downgraded by labels).
- Offline replay checks recorded responses (status + shape + required fields) only;
  mismatch keeps candidate with named mismatches (never averaged away by majority);
  partial replay records explicit scope.
- Unkeyed SHA-256 seals (``trcp:``, ``trrd:``, ``trct:``, ``trrp:``) are tamper-evident
  checksums, not keyed cryptographic signatures. Verifiers re-derive contracts and replay
  verdicts from redacted entries and reject disagreements or unredacted secret patterns,
  including re-sealed forgeries.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import copy
from datetime import datetime, timezone
import hashlib
import json
import re
import time
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

CAPTURE_SCHEMA = "traffic_contract.capture/1"
CONTRACT_SCHEMA = "traffic_contract.candidate_contract/1"
REPLAY_SCHEMA = "traffic_contract.replay_result/1"
POLICY_SCHEMA = "traffic_contract.policy/1"
KG_TRIPLES_SCHEMA = "portal_core.kg_triples/1"

PREFIX_CAPTURE = "trcp:"
PREFIX_ENTRY = "trrd:"
PREFIX_CONTRACT = "trct:"
PREFIX_REPLAY = "trrp:"

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

DEFAULT_REDACTION_CLASSES: frozenset[str] = frozenset(
    {
        "cookie_header",
        "authorization_header",
        "secret_header_name",
        "secret_query_param",
        "secret_body_key",
        "secret_value_pattern",
        "split_across_entries",
    }
)

DEFAULT_POLICY: dict[str, Any] = {
    "max_entries": 1_000,
    "max_entry_bytes": 262_144,
    "max_header_count": 200,
    "max_json_depth": 12,
    "max_capture_age_seconds": 30 * 86_400,
    "max_future_skew_seconds": 60,
    "redaction_timeout_seconds": 2.0,
    "enable_id_templating": False,
    "redaction_classes": sorted(DEFAULT_REDACTION_CLASSES),
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}
ALLOWED_CAPTURE_OPTIONS_KEYS = frozenset({"source_label", "as_of_utc", "declared_labels", "policy"})
ALLOWED_EXPORT_OPTIONS_KEYS = frozenset({"export_id", "purpose"})

_MAX_ENTRIES_CEILING = 5_000
_MAX_ENTRY_BYTES_CEILING = 1_048_576
_MAX_HEADER_COUNT_CEILING = 500
_MAX_JSON_DEPTH_CEILING = 32
_MAX_AGE_CEILING = 365 * 86_400
_MAX_SKEW_CEILING = 300
_MAX_TIMEOUT_CEILING = 10.0

_COOKIE_HEADERS = frozenset({"cookie", "set-cookie", "cookie2"})
_AUTH_HEADERS = frozenset({"authorization", "proxy-authorization", "www-authenticate"})

_SECRET_NAME_RX = re.compile(
    r"(?i)(?:password|passwd|passphrase|pwd|secret|api[_-]?key|apikey|access[_-]?token|"
    r"auth[_-]?token|private[_-]?key|session[_-]?id|sessionid|sid|csrf|xsrf|credential|"
    r"bearer|jwt|oauth|cookie|authorization|x[_-]?api[_-]?key|x[_-]?auth[_-]?token|"
    r"x[_-]?amz[_-]?security[_-]?token|token)"
)
_SECRET_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("api_sk_token", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("private_key_pem", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{12,}")),
    ("uri_credential", re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    (
        "secret_assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|"
            r"private[_-]?key|session[_-]?id|token)\s*[:=]\s*['\"]?[A-Za-z0-9._\-+/=]{6,}['\"]?"
        ),
    ),
)
_INJECTION_RX = re.compile(
    r"(?i)(?:<\s*script\b|javascript:|ignore\s+(?:all\s+)?previous\s+instructions|\beval\s*\(|\bexec\s*\()"
)
_UUID_RX = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_INT_SEG_RX = re.compile(r"^[0-9]+$")
_ISO_TZ_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")

REDACTION_SCOPE_LIMIT = (
    "stdlib_regex_header_query_json_form_plus_immediate_adjacent_entry_join; "
    "base64/hex/rot13/arbitrary_spaced_or_multi_hop_split_secrets_not_exhaustively_detected"
)

TRAFFIC_CONTRACT_LIMITATIONS: tuple[str, ...] = (
    "Offline HAR fixtures only: no live capture, no live HTTP replay, and no LLM/model calls are performed. Terms/consent for live capture and non-public API use remain parked.",
    f"Redaction gate scope: {REDACTION_SCOPE_LIMIT}; redaction_absence_claimable is always false.",
    "Derived contracts are strictly candidate-grade (contract_status='candidate', absence_claimable=false); unobserved endpoints are unknown, never proven absent.",
    "Single-observation elements are marked single_observation=true; query parameters are never promoted to required from a single observation.",
    "Error responses (4xx/5xx) are stored under error_shapes and never presented as success_shapes (2xx).",
    "Path templating defaults to literal paths; when explicitly enabled, generalizes numeric and UUID segments only and records templated_from_literals.",
    "Server/host binding uses request URL only; redirect Location, Host, and X-Forwarded-Host headers are never trusted as authoritative servers.",
    "Unkeyed SHA-256 seals (trcp:/trrd:/trct:/trrp:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; verifiers re-derive contracts and replay verdicts from redacted entries.",
)


class TrafficContractFailure(ValueError):
    """Typed fail-closed error raised by HAR ingest, redaction, contract derivation, or replay."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _seal(prefix: str, body: Mapping[str, Any], *, omit_keys: tuple[str, ...] = ()) -> str:
    omitted = set(omit_keys)
    core = {k: v for k, v in body.items() if k not in omitted}
    return prefix + _sha256_hex(_canonical_json(core))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise TrafficContractFailure("duplicate_json_key", f"Duplicate JSON key {k!r} rejected")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise TrafficContractFailure("non_finite_json_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise TrafficContractFailure("invalid_json", "JSON text must be a non-empty string")
    try:
        return json.loads(raw_text, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_json_constant)
    except TrafficContractFailure:
        raise
    except ValueError as exc:
        raise TrafficContractFailure("invalid_json", f"Malformed JSON: {exc}") from exc


def _reject_unknown_keys(mapping: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    if not isinstance(mapping, Mapping):
        raise TrafficContractFailure("type_error", f"{context} must be an object")
    bad = sorted(k for k in mapping if not isinstance(k, str) or k not in allowed)
    if bad:
        raise TrafficContractFailure("unknown_key", f"Unknown key(s) in {context}: {bad}")


def _require_strict_int(value: Any, *, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TrafficContractFailure("type_error", f"{field} must be strict int (not bool/str/float), got {type(value).__name__}")
    if value < minimum or value > maximum:
        raise TrafficContractFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {value}")
    return value


def _require_strict_bool(value: Any, *, field: str) -> bool:
    if not isinstance(value, bool):
        raise TrafficContractFailure("type_error", f"{field} must be strict bool, got {type(value).__name__}")
    return value


def _require_strict_float(value: Any, *, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TrafficContractFailure("type_error", f"{field} must be finite number, got {type(value).__name__}")
    num = float(value)
    if num != num or num in (float("inf"), float("-inf")):
        raise TrafficContractFailure("type_error", f"{field} must be finite")
    if num < minimum or num > maximum:
        raise TrafficContractFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {num}")
    return num


def _parse_utc_iso(raw: Any) -> tuple[datetime | None, str | None, str | None]:
    if raw is None:
        return None, None, None
    if isinstance(raw, bool) or not isinstance(raw, str):
        return None, None, f"invalid_timestamp_type:{type(raw).__name__}"
    s = raw.strip()
    if not s:
        return None, None, None
    if not _ISO_TZ_RX.match(s):
        return None, None, "invalid_iso8601_timestamp"
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm).astimezone(timezone.utc)
    except ValueError:
        return None, None, "invalid_calendar_date"
    return dt, dt.strftime("%Y-%m-%dT%H:%M:%SZ"), None


def normalize_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate policy floors; ``policy=None`` never weakens defaults; redaction classes cannot narrow."""
    if policy is None:
        return {"schema": POLICY_SCHEMA, **copy.deepcopy(DEFAULT_POLICY)}
    if not isinstance(policy, Mapping):
        raise TrafficContractFailure("type_error", "policy must be an object or null")
    _reject_unknown_keys(policy, ALLOWED_POLICY_KEYS, context="policy")
    if "schema" in policy and policy["schema"] is not None and policy["schema"] != POLICY_SCHEMA:
        raise TrafficContractFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    raw_classes = policy.get("redaction_classes", sorted(DEFAULT_REDACTION_CLASSES))
    if not isinstance(raw_classes, list) or not all(isinstance(c, str) for c in raw_classes):
        raise TrafficContractFailure("type_error", "policy.redaction_classes must be a list of strings")
    class_set = set(raw_classes)
    if not DEFAULT_REDACTION_CLASSES.issubset(class_set):
        missing = sorted(DEFAULT_REDACTION_CLASSES - class_set)
        raise TrafficContractFailure("policy_floor_violation", f"Cannot narrow redaction_classes below floor; missing: {missing}")
    unknown_cls = sorted(class_set - DEFAULT_REDACTION_CLASSES)
    if unknown_cls:
        raise TrafficContractFailure("unknown_redaction_class", f"Unknown redaction class(es): {unknown_cls}")

    return {
        "schema": POLICY_SCHEMA,
        "max_entries": _require_strict_int(policy.get("max_entries", DEFAULT_POLICY["max_entries"]), field="policy.max_entries", minimum=1, maximum=_MAX_ENTRIES_CEILING),
        "max_entry_bytes": _require_strict_int(policy.get("max_entry_bytes", DEFAULT_POLICY["max_entry_bytes"]), field="policy.max_entry_bytes", minimum=1, maximum=_MAX_ENTRY_BYTES_CEILING),
        "max_header_count": _require_strict_int(policy.get("max_header_count", DEFAULT_POLICY["max_header_count"]), field="policy.max_header_count", minimum=1, maximum=_MAX_HEADER_COUNT_CEILING),
        "max_json_depth": _require_strict_int(policy.get("max_json_depth", DEFAULT_POLICY["max_json_depth"]), field="policy.max_json_depth", minimum=1, maximum=_MAX_JSON_DEPTH_CEILING),
        "max_capture_age_seconds": _require_strict_int(policy.get("max_capture_age_seconds", DEFAULT_POLICY["max_capture_age_seconds"]), field="policy.max_capture_age_seconds", minimum=1, maximum=_MAX_AGE_CEILING),
        "max_future_skew_seconds": _require_strict_int(policy.get("max_future_skew_seconds", DEFAULT_POLICY["max_future_skew_seconds"]), field="policy.max_future_skew_seconds", minimum=0, maximum=_MAX_SKEW_CEILING),
        "redaction_timeout_seconds": _require_strict_float(policy.get("redaction_timeout_seconds", DEFAULT_POLICY["redaction_timeout_seconds"]), field="policy.redaction_timeout_seconds", minimum=0.05, maximum=_MAX_TIMEOUT_CEILING),
        "enable_id_templating": _require_strict_bool(policy.get("enable_id_templating", False), field="policy.enable_id_templating"),
        "redaction_classes": sorted(class_set),
    }


def _scan_text_for_secret_classes(text: str) -> list[str]:
    return [name for name, rx in _SECRET_VALUE_PATTERNS if rx.search(text)]


def _bump(counts: dict[str, int], cls_name: str) -> None:
    counts[cls_name] = counts.get(cls_name, 0) + 1


def _redact_string(value: str, counts: dict[str, int]) -> tuple[str, bool]:
    hits = _scan_text_for_secret_classes(value)
    if hits:
        for _h in hits:
            _bump(counts, "secret_value_pattern")
        return f"<REDACTED:{hits[0]}>", True
    return value, False


def _redact_secret_spans(value: str, counts: dict[str, int]) -> tuple[str, bool]:
    """Replace matched secret-value spans in-place (checking raw and percent-decoded text)."""
    out = value
    redacted = False
    for name, rx in _SECRET_VALUE_PATTERNS:
        matches = list(rx.finditer(out))
        if matches:
            for _m in matches:
                _bump(counts, "secret_value_pattern")
            out = rx.sub(f"<REDACTED:{name}>", out)
            redacted = True
    if not redacted and "%" in value:
        decoded = unquote(value)
        if decoded != value:
            dec_hits = _scan_text_for_secret_classes(decoded)
            if dec_hits:
                for _h in dec_hits:
                    _bump(counts, "secret_value_pattern")
                return f"<REDACTED:{dec_hits[0]}>", True
    return out, redacted


def _redact_url_path(path: str, counts: dict[str, int]) -> str:
    """Redact secret-value patterns in URL path segments (raw and percent-decoded)."""
    if not path:
        return "/"
    segs = path.split("/")
    out_segs: list[str] = []
    for seg in segs:
        if not seg:
            out_segs.append(seg)
            continue
        red_seg, was_red = _redact_secret_spans(seg, counts)
        if not was_red and "%" in seg:
            dec_hits = _scan_text_for_secret_classes(unquote(seg))
            if dec_hits:
                for _h in dec_hits:
                    _bump(counts, "secret_value_pattern")
                red_seg = f"<REDACTED:{dec_hits[0]}>"
        out_segs.append(red_seg)
    joined = "/".join(out_segs)
    # Catch secret patterns spanning across '/' separators (e.g. URI credentials or PEM markers).
    red_full, _ = _redact_secret_spans(joined, counts)
    return red_full or "/"


def _redact_query_params(raw_query: str, counts: dict[str, int]) -> list[dict[str, Any]]:
    """Parse and redact query parameters, redacting secrets in both *names* and *values*."""
    q_params: list[dict[str, Any]] = []
    if not raw_query:
        return q_params
    for qk, qv in parse_qsl(raw_query, keep_blank_values=True):
        rk, name_was_secret = _redact_secret_spans(qk, counts)
        if name_was_secret:
            _bump(counts, "secret_query_param")
            _redact_secret_spans(qv, counts)
            q_params.append({"name": rk, "redacted": True, "sample_type": "redacted"})
        elif _SECRET_NAME_RX.search(qk):
            _bump(counts, "secret_query_param")
            q_params.append({"name": qk, "redacted": True, "sample_type": "redacted"})
        else:
            _, was_r = _redact_string(qv, counts)
            if not was_r and "%" in qv:
                dec_hits = _scan_text_for_secret_classes(unquote(qv))
                if dec_hits:
                    for _h in dec_hits:
                        _bump(counts, "secret_value_pattern")
                    was_r = True
            q_params.append({"name": qk, "redacted": was_r, "sample_type": "redacted" if was_r else "string"})
    return q_params


def _redact_json_value(obj: Any, counts: dict[str, int], *, depth: int, max_depth: int) -> Any:
    if depth > max_depth:
        raise TrafficContractFailure("max_json_depth_exceeded", f"JSON body exceeds max_json_depth={max_depth}")
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if _SECRET_NAME_RX.search(ks) and v not in (None, "", [], {}):
                _bump(counts, "secret_body_key")
                out[ks] = "<REDACTED:secret_body_key>"
            else:
                rk, _ = _redact_string(ks, counts)
                out[rk] = _redact_json_value(v, counts, depth=depth + 1, max_depth=max_depth)
        return out
    if isinstance(obj, list):
        return [_redact_json_value(item, counts, depth=depth + 1, max_depth=max_depth) for item in obj]
    if isinstance(obj, str):
        rs, _ = _redact_string(obj, counts)
        return rs
    return obj


def _infer_json_shape(obj: Any, *, depth: int = 0, max_depth: int = 12) -> Any:
    if depth > max_depth:
        return {"type": "unknown_max_depth"}
    if obj is None:
        return {"type": "null"}
    if isinstance(obj, bool):
        return {"type": "boolean"}
    if isinstance(obj, int):
        return {"type": "integer"}
    if isinstance(obj, float):
        return {"type": "number"}
    if isinstance(obj, str):
        return {"type": "string", "redacted": obj.startswith("<REDACTED:")}
    if isinstance(obj, list):
        if not obj:
            return {"type": "array", "items": "unknown_empty"}
        item_shapes = [_infer_json_shape(x, depth=depth + 1, max_depth=max_depth) for x in obj]
        uniq: list[Any] = []
        seen: set[str] = set()
        for s in item_shapes:
            key = _canonical_json(s)
            if key not in seen:
                seen.add(key)
                uniq.append(s)
        return {"type": "array", "items": uniq[0] if len(uniq) == 1 else {"one_of": uniq}}
    if isinstance(obj, Mapping):
        props = {
            str(k): _infer_json_shape(v, depth=depth + 1, max_depth=max_depth)
            for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))
        }
        return {"type": "object", "properties": props}
    return {"type": "unknown"}


def _contains_unredacted_secret(obj: Any) -> bool:
    if isinstance(obj, str):
        if obj.startswith("<REDACTED:") and obj.endswith(">"):
            return False
        return bool(_scan_text_for_secret_classes(obj))
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if _contains_unredacted_secret(str(k)) or _contains_unredacted_secret(v):
                return True
        return False
    if isinstance(obj, (list, tuple)):
        return any(_contains_unredacted_secret(item) for item in obj)
    return False


def _redact_headers(raw_headers: Any, counts: dict[str, int], *, max_headers: int) -> tuple[list[dict[str, str]] | None, str | None]:
    if raw_headers is None:
        return [], None
    if not isinstance(raw_headers, list):
        return None, "invalid_headers_shape"
    if len(raw_headers) > max_headers:
        return None, "oversize_headers"
    out: list[dict[str, str]] = []
    # Preserve duplicate header names; scan EVERY duplicate independently!
    for h in raw_headers:
        if not isinstance(h, Mapping):
            return None, "invalid_header_entry"
        name = h.get("name")
        val = h.get("value")
        if not isinstance(name, str) or not name.strip():
            return None, "invalid_header_name"
        if val is None:
            val_s = ""
        elif isinstance(val, str):
            val_s = val
        else:
            return None, "invalid_header_value_type"
        low = name.strip().lower()
        if low in _COOKIE_HEADERS:
            _bump(counts, "cookie_header")
            out.append({"name": low, "value": "<REDACTED:cookie_header>"})
        elif low in _AUTH_HEADERS:
            _bump(counts, "authorization_header")
            out.append({"name": low, "value": "<REDACTED:authorization_header>"})
        elif _SECRET_NAME_RX.search(low):
            _bump(counts, "secret_header_name")
            out.append({"name": low, "value": "<REDACTED:secret_header_name>"})
        else:
            red_val, _ = _redact_string(val_s, counts)
            out.append({"name": low, "value": red_val})
    return out, None


def _redact_body(
    raw_body: Any,
    mime_type: str,
    counts: dict[str, int],
    *,
    max_depth: int,
) -> tuple[dict[str, Any] | None, Any, list[str]]:
    """Redact JSON / form-encoded / plain-text body and return ``(shape, redacted_example, raw_text_list)``."""
    if raw_body is None:
        return None, None, []
    if not isinstance(raw_body, Mapping):
        return {"type": "unknown_body_shape"}, None, []
    text = raw_body.get("text")
    params = raw_body.get("params")
    low_mime = mime_type.lower()
    raw_texts: list[str] = []

    if isinstance(params, list):
        form_obj: dict[str, Any] = {}
        for p in params:
            if isinstance(p, Mapping) and isinstance(p.get("name"), str):
                pn = p["name"]
                pv = "" if p.get("value") is None else str(p.get("value"))
                raw_texts.append(f"{pn}={pv}")
                if _SECRET_NAME_RX.search(pn):
                    _bump(counts, "secret_body_key")
                    form_obj[pn] = "<REDACTED:secret_body_key>"
                else:
                    rv, _ = _redact_string(pv, counts)
                    form_obj[pn] = rv
        return _infer_json_shape(form_obj, max_depth=max_depth), form_obj, raw_texts

    if text is None:
        return None, None, []
    if not isinstance(text, str):
        return {"type": "unknown_body_text_type"}, None, []
    raw_texts.append(text)

    if "x-www-form-urlencoded" in low_mime:
        pairs = parse_qsl(text, keep_blank_values=True)
        form_obj = {}
        for pn, pv in pairs:
            if _SECRET_NAME_RX.search(pn):
                _bump(counts, "secret_body_key")
                form_obj[pn] = "<REDACTED:secret_body_key>"
            else:
                rv, _ = _redact_string(pv, counts)
                form_obj[pn] = rv
        return _infer_json_shape(form_obj, max_depth=max_depth), form_obj, raw_texts

    if "json" in low_mime or text.lstrip().startswith(("{", "[")):
        try:
            parsed = strict_loads(text)
        except TrafficContractFailure:
            red_txt, _ = _redact_string(text, counts)
            return {"type": "unparseable_json_body"}, red_txt if not red_txt.startswith("<REDACTED:") else "<REDACTED:secret_value_pattern>", raw_texts
        red_obj = _redact_json_value(parsed, counts, depth=0, max_depth=max_depth)
        return _infer_json_shape(red_obj, max_depth=max_depth), red_obj, raw_texts

    red_txt, was_red = _redact_string(text, counts)
    return {"type": "text", "redacted": was_red}, red_txt, raw_texts


def _parse_url_parts(raw_url: str, counts: dict[str, int]) -> dict[str, Any]:
    """Parse URL strictly from request URL (never redirect/Host headers); redact path, query names/values, and templated URLs."""
    s = raw_url.strip()
    # Drop URL fragment before retaining any URL text.
    s_no_frag = s.split("#", 1)[0]
    if "{" in s_no_frag and "}" in s_no_frag:
        if "?" in s_no_frag:
            path_part, raw_query = s_no_frag.split("?", 1)
        else:
            path_part, raw_query = s_no_frag, ""
        # Strip any userinfo@ embedded inside a templated absolute URL before path redaction.
        if "://" in path_part:
            scheme_part, rest = path_part.split("://", 1)
            authority, slash, tail = rest.partition("/")
            if "@" in authority:
                _bump(counts, "secret_value_pattern")
                authority = authority.rsplit("@", 1)[1]
            red_authority, _ = _redact_secret_spans(authority, counts)
            red_tail = _redact_url_path("/" + tail, counts) if slash else ""
            red_path = f"{scheme_part}://{red_authority}{red_tail}"
        else:
            red_path = _redact_url_path(path_part, counts)
        return {
            "server": "unknown",
            "server_status": "unknown_templated_url",
            "path_literal": red_path,
            "query_params": _redact_query_params(raw_query, counts),
        }
    parts = urlsplit(s_no_frag)
    if not parts.scheme or not parts.netloc:
        server = "unknown"
        server_status = "unknown_relative_url"
    else:
        scheme = parts.scheme.lower()
        # Drop any userinfo@ from server string and count redaction!
        if "@" in parts.netloc:
            _bump(counts, "secret_value_pattern")
            hostport = parts.netloc.rsplit("@", 1)[1]
        else:
            hostport = parts.netloc
        hostport, _ = _redact_secret_spans(hostport, counts)
        server = f"{scheme}://{hostport.lower()}"
        server_status = "bound_from_request_url"
    path_lit = _redact_url_path(parts.path or "/", counts)
    q_params = _redact_query_params(parts.query, counts)
    return {
        "server": server,
        "server_status": server_status,
        "path_literal": path_lit,
        "query_params": q_params,
    }


def _template_path(path_literal: str, *, enable_id_templating: bool) -> tuple[str, bool]:
    if not enable_id_templating:
        return path_literal, False
    segs = path_literal.split("/")
    out: list[str] = []
    changed = False
    for seg in segs:
        if _INT_SEG_RX.match(seg):
            out.append("{id:integer}")
            changed = True
        elif _UUID_RX.match(seg):
            out.append("{id:uuid}")
            changed = True
        else:
            out.append(seg)
    return "/".join(out), changed


def _classify_method(raw_method: str, *, x_mutating_label: bool = False) -> tuple[str, str, bool]:
    """Return ``(method_upper, mutating_class, case_variant_seen)``."""
    case_variant = raw_method != raw_method.upper()
    m = raw_method.upper()
    if m in MUTATING_METHODS:
        return m, "mutating", case_variant
    if m in SAFE_METHODS:
        if x_mutating_label:
            return m, "mutating", case_variant
        return m, "read_only", case_variant
    # Unknown / non-standard methods (incl. TRACE, CONNECT) NEVER downgrade to read_only!
    return m, "unknown_mutating", case_variant


def _status_bucket(status: int) -> str:
    if 200 <= status < 300:
        return "success"
    if 400 <= status < 600:
        return "error"
    return "other"


def ingest_and_redact_har(
    har_doc: Any,
    *,
    options: Mapping[str, Any] | None = None,
    _redactor: Callable[[Any], Any] | None = None,
) -> dict[str, Any]:
    """Ingest an offline HAR document through the fail-closed redaction gate FIRST."""
    if options is not None:
        _reject_unknown_keys(options, ALLOWED_CAPTURE_OPTIONS_KEYS, context="capture_options")
    eff_policy = normalize_policy((options or {}).get("policy"))
    raw_source_label = (options or {}).get("source_label")
    if raw_source_label is not None and not isinstance(raw_source_label, str):
        raise TrafficContractFailure("type_error", "options.source_label must be a string or null")
    raw_declared_labels = (options or {}).get("declared_labels")
    if raw_declared_labels is not None:
        if not isinstance(raw_declared_labels, list) or not all(isinstance(lbl, str) for lbl in raw_declared_labels):
            raise TrafficContractFailure("type_error", "options.declared_labels must be a list of strings")
    as_of_dt, as_of_iso, as_of_err = _parse_utc_iso((options or {}).get("as_of_utc"))
    if as_of_err is not None:
        raise TrafficContractFailure("invalid_as_of_utc", as_of_err)

    redaction_counts: dict[str, int] = {k: 0 for k in sorted(DEFAULT_REDACTION_CLASSES)}
    source_label, _ = _redact_secret_spans(raw_source_label or "unknown-capture", redaction_counts)
    declared_labels = [_redact_secret_spans(lbl, redaction_counts)[0] for lbl in (raw_declared_labels or [])]
    started = time.monotonic()

    def _hold_all(reason: str) -> dict[str, Any]:
        held_obj: dict[str, Any] = {
            "schema": CAPTURE_SCHEMA,
            "source_label": source_label,
            "declared_labels": declared_labels,
            "capture_status": "held_all_due_to_redaction_error",
            "coverage_status": "unknown",
            "capture_freshness": "unknown",
            "capture_time_utc": None,
            "error_reason": reason,
            "entry_count_declared": None,
            "entry_count_parsed": 0,
            "skipped_count": 0,
            "skipped_entries": [],
            "duplicate_entry_count": 0,
            "redaction_counts_by_class": redaction_counts,
            "total_redacted_count": sum(redaction_counts.values()),
            "redacted_entries": [],
            "untrusted_text_flagged_count": 0,
            "redaction_scope_limit": REDACTION_SCOPE_LIMIT,
            "redaction_absence_claimable": False,
            "absence_claimable": False,
        }
        held_obj["capture_digest"] = _seal(PREFIX_CAPTURE, held_obj)
        return held_obj

    if _redactor is not None:
        try:
            _ = _redactor(har_doc)
            if time.monotonic() - started > eff_policy["redaction_timeout_seconds"]:
                return _hold_all("redaction_timeout")
        except Exception as exc:
            return _hold_all(f"redaction_error:{type(exc).__name__}")

    if har_doc is None or not isinstance(har_doc, Mapping) or "log" not in har_doc or not isinstance(har_doc.get("log"), Mapping):
        empty_obj: dict[str, Any] = {
            "schema": CAPTURE_SCHEMA,
            "source_label": source_label,
            "declared_labels": declared_labels,
            "capture_status": "no_capture",
            "coverage_status": "unknown",
            "capture_freshness": "unknown",
            "capture_time_utc": None,
            "error_reason": "missing_or_invalid_har_log",
            "entry_count_declared": None,
            "entry_count_parsed": 0,
            "skipped_count": 0,
            "skipped_entries": [],
            "duplicate_entry_count": 0,
            "redaction_counts_by_class": redaction_counts,
            "total_redacted_count": 0,
            "redacted_entries": [],
            "untrusted_text_flagged_count": 0,
            "redaction_scope_limit": REDACTION_SCOPE_LIMIT,
            "redaction_absence_claimable": False,
            "absence_claimable": False,
        }
        empty_obj["capture_digest"] = _seal(PREFIX_CAPTURE, empty_obj)
        return empty_obj

    log_obj = har_doc["log"]
    declared_count_raw = log_obj.get("entry_count")
    entry_count_declared: int | None = None
    if declared_count_raw is not None:
        entry_count_declared = _require_strict_int(declared_count_raw, field="log.entry_count", minimum=0, maximum=_MAX_ENTRIES_CEILING)

    raw_entries = log_obj.get("entries")
    if raw_entries is None or not isinstance(raw_entries, list):
        return _hold_all("missing_or_invalid_entries_list")

    skipped_entries: list[dict[str, str]] = []
    if len(raw_entries) > eff_policy["max_entries"]:
        excess = len(raw_entries) - eff_policy["max_entries"]
        skipped_entries.append({"ref": "log.entries", "reason": f"oversize_capture:dropped_excess={excess}"})
        raw_entries = raw_entries[: eff_policy["max_entries"]]

    parsed_entries: list[dict[str, Any]] = []
    raw_entry_blobs: list[list[str]] = []
    seen_fingerprints: set[str] = set()
    duplicate_count = 0
    untrusted_flagged = 0
    timestamps: list[tuple[datetime, str]] = []
    stale_detected = False

    try:
        for idx, entry in enumerate(raw_entries):
            if time.monotonic() - started > eff_policy["redaction_timeout_seconds"]:
                return _hold_all("redaction_timeout")
            eref = f"entries[{idx}]"
            if not isinstance(entry, Mapping):
                skipped_entries.append({"ref": eref, "reason": "malformed_entry"})
                continue
            try:
                entry_size = len(_canonical_json(entry).encode("utf-8"))
            except (TypeError, ValueError):
                skipped_entries.append({"ref": eref, "reason": "non_serializable_entry"})
                continue
            if entry_size > eff_policy["max_entry_bytes"]:
                skipped_entries.append({"ref": eref, "reason": "oversize_entry"})
                continue

            req = entry.get("request")
            resp = entry.get("response")
            if not isinstance(req, Mapping) or not isinstance(resp, Mapping):
                skipped_entries.append({"ref": eref, "reason": "missing_request_or_response"})
                continue

            raw_method = req.get("method")
            raw_url = req.get("url")
            raw_status = resp.get("status")
            if not isinstance(raw_method, str) or not raw_method.strip():
                skipped_entries.append({"ref": eref, "reason": "missing_method"})
                continue
            if not isinstance(raw_url, str) or not raw_url.strip():
                skipped_entries.append({"ref": eref, "reason": "missing_url"})
                continue
            if isinstance(raw_status, bool) or not isinstance(raw_status, int) or raw_status < 100 or raw_status > 599:
                skipped_entries.append({"ref": eref, "reason": "invalid_or_missing_status"})
                continue

            ts_dt, ts_iso, ts_err = _parse_utc_iso(entry.get("startedDateTime"))
            if ts_err is not None:
                skipped_entries.append({"ref": eref, "reason": ts_err})
                continue
            if ts_dt is not None and as_of_dt is not None:
                if (ts_dt - as_of_dt).total_seconds() > eff_policy["max_future_skew_seconds"]:
                    skipped_entries.append({"ref": eref, "reason": "future_dated_entry"})
                    continue
                if (as_of_dt - ts_dt).total_seconds() > eff_policy["max_capture_age_seconds"]:
                    stale_detected = True
            if ts_dt is not None and ts_iso is not None:
                timestamps.append((ts_dt, ts_iso))

            req_headers, rh_err = _redact_headers(req.get("headers"), redaction_counts, max_headers=eff_policy["max_header_count"])
            resp_headers, sh_err = _redact_headers(resp.get("headers"), redaction_counts, max_headers=eff_policy["max_header_count"])
            if rh_err or sh_err:
                skipped_entries.append({"ref": eref, "reason": rh_err or sh_err or "invalid_headers"})
                continue

            url_info = _parse_url_parts(raw_url, redaction_counts)
            req_post = req.get("postData")
            req_mime = str(req_post.get("mimeType") or "") if isinstance(req_post, Mapping) else ""
            req_shape, req_example, req_raw_texts = _redact_body(req_post, req_mime, redaction_counts, max_depth=eff_policy["max_json_depth"])

            resp_content = resp.get("content")
            resp_mime = str(resp_content.get("mimeType") or "") if isinstance(resp_content, Mapping) else ""
            resp_shape, resp_example, resp_raw_texts = _redact_body(resp_content, resp_mime, redaction_counts, max_depth=eff_policy["max_json_depth"])

            # Track untrusted injection-shaped text as inert data (shield discipline).
            all_blob = " ".join([raw_url, *req_raw_texts, *resp_raw_texts])
            if _INJECTION_RX.search(all_blob):
                untrusted_flagged += 1

            method_u, mut_class, case_var = _classify_method(raw_method.strip())
            entry_core: dict[str, Any] = {
                "method": method_u,
                "method_case_variant": case_var,
                "mutating_class": mut_class,
                "server": url_info["server"],
                "server_status": url_info["server_status"],
                "path_literal": url_info["path_literal"],
                "query_params": url_info["query_params"],
                "status": raw_status,
                "status_bucket": _status_bucket(raw_status),
                "started_at_utc": ts_iso,
                "request_headers": req_headers,
                "response_headers": resp_headers,
                "request_shape": req_shape,
                "request_example": req_example,
                "response_shape": resp_shape,
                "response_example": resp_example,
            }
            # Deduplicate identical redacted entries so duplicates cannot inflate observation_count.
            fp = _sha256_hex(_canonical_json({k: v for k, v in entry_core.items() if k != "started_at_utc"}))
            if fp in seen_fingerprints:
                duplicate_count += 1
                continue
            seen_fingerprints.add(fp)
            entry_core["entry_digest"] = PREFIX_ENTRY + fp
            parsed_entries.append(entry_core)
            raw_entry_blobs.append([*req_raw_texts, *resp_raw_texts])
    except TrafficContractFailure as exc:
        return _hold_all(f"redaction_failure:{exc.code}")
    except Exception as exc:
        return _hold_all(f"redaction_error:{type(exc).__name__}")

    # Immediate adjacent-entry split-secret check (best-effort over body texts; limit declared!).
    for i in range(len(raw_entry_blobs) - 1):
        new_classes: set[str] = set()
        for ta in raw_entry_blobs[i]:
            base_a = set(_scan_text_for_secret_classes(ta))
            for tb in raw_entry_blobs[i + 1]:
                base_b = set(_scan_text_for_secret_classes(tb))
                joined = set(_scan_text_for_secret_classes(ta + tb)) | set(_scan_text_for_secret_classes(ta + " " + tb))
                new_classes.update(joined - base_a - base_b)
        for new_cls in sorted(new_classes):
            _bump(redaction_counts, "split_across_entries")
            for idx_pair in (i, i + 1):
                parsed_entries[idx_pair]["split_secret_flag"] = True
                parsed_entries[idx_pair]["split_secret_class"] = new_cls
                if parsed_entries[idx_pair].get("request_example") is not None:
                    parsed_entries[idx_pair]["request_example"] = "<REDACTED:split_across_entries>"
                if parsed_entries[idx_pair].get("response_example") is not None:
                    parsed_entries[idx_pair]["response_example"] = "<REDACTED:split_across_entries>"

    # Fail-closed final self-scan gate: never emit redacted_ok if any secret pattern survives.
    if (
        _contains_unredacted_secret(source_label)
        or _contains_unredacted_secret(declared_labels)
        or any(_contains_unredacted_secret(e) for e in parsed_entries)
    ):
        return _hold_all("unredacted_secret_residual_after_gate")

    count_mismatch = entry_count_declared is not None and entry_count_declared != len(raw_entries)
    if count_mismatch:
        skipped_entries.append({"ref": "log.entry_count", "reason": "declared_entry_count_mismatch"})

    capture_time_utc = max(timestamps, key=lambda x: x[0])[1] if timestamps else None
    capture_freshness = "stale" if stale_detected else ("fresh_within_policy" if (as_of_dt and timestamps) else "unknown")
    if not parsed_entries:
        capture_status = "empty"
        coverage_status = "unknown"
    elif skipped_entries:
        capture_status = "partial"
        coverage_status = "partial"
    else:
        capture_status = "redacted_ok"
        coverage_status = "partial"  # Observed traffic never guarantees complete API surface!

    out: dict[str, Any] = {
        "schema": CAPTURE_SCHEMA,
        "source_label": source_label,
        "declared_labels": declared_labels,
        "policy": eff_policy,
        "capture_status": capture_status,
        "coverage_status": coverage_status,
        "capture_freshness": capture_freshness,
        "capture_time_utc": capture_time_utc,
        "entry_count_declared": entry_count_declared,
        "entry_count_parsed": len(parsed_entries),
        "skipped_count": len(skipped_entries),
        "skipped_entries": skipped_entries,
        "duplicate_entry_count": duplicate_count,
        "redaction_counts_by_class": redaction_counts,
        "total_redacted_count": sum(redaction_counts.values()),
        "redacted_entries": parsed_entries,
        "untrusted_text_flagged_count": untrusted_flagged,
        "redaction_scope_limit": REDACTION_SCOPE_LIMIT,
        "redaction_absence_claimable": False,
        "absence_claimable": False,
    }
    out["capture_digest"] = _seal(PREFIX_CAPTURE, out)
    return out


def derive_traffic_contract(capture: Mapping[str, Any]) -> dict[str, Any]:
    """Derive a candidate typed contract strictly from a redacted capture record."""
    if not isinstance(capture, Mapping) or capture.get("schema") != CAPTURE_SCHEMA:
        raise TrafficContractFailure("invalid_capture", f"Expected schema {CAPTURE_SCHEMA!r}")
    if capture.get("capture_status") == "held_all_due_to_redaction_error":
        raise TrafficContractFailure("capture_held_redaction_error", "Cannot derive contract from held capture")
    declared_cd = capture.get("capture_digest")
    if not isinstance(declared_cd, str) or not declared_cd.startswith(PREFIX_CAPTURE):
        raise TrafficContractFailure("missing_capture_digest", "Capture missing valid trcp: digest")
    if _seal(PREFIX_CAPTURE, capture, omit_keys=("capture_digest",)) != declared_cd:
        raise TrafficContractFailure("capture_digest_mismatch", "Capture digest mismatch")

    # Fail closed if capture labels or any redacted entry still contain an unredacted secret pattern.
    if _contains_unredacted_secret(capture.get("source_label")) or _contains_unredacted_secret(capture.get("declared_labels")):
        raise TrafficContractFailure("unredacted_secret_detected", "Capture labels contain unredacted secret pattern")
    entries: list[dict[str, Any]] = capture.get("redacted_entries") or []
    # Fail closed if any redacted entry still contains an unredacted secret pattern.
    for idx, e in enumerate(entries):
        if _contains_unredacted_secret(e):
            raise TrafficContractFailure("unredacted_secret_detected", f"redacted_entries[{idx}] contains unredacted secret pattern")

    eff_policy = normalize_policy(capture.get("policy"))
    enable_tmpl = bool(eff_policy["enable_id_templating"])

    servers: set[str] = set()
    unknown_server_count = 0
    groups: dict[tuple[str, str], dict[str, Any]] = {}

    for e in entries:
        srv = e.get("server") or "unknown"
        if srv == "unknown":
            unknown_server_count += 1
        else:
            servers.add(srv)
        path_tmpl, was_tmpl = _template_path(e["path_literal"], enable_id_templating=enable_tmpl)
        key = (e["method"], path_tmpl)
        grp = groups.setdefault(
            key,
            {
                "method": e["method"],
                "mutating_class": e["mutating_class"],
                "path_template": path_tmpl,
                "templated_from_literals": set(),
                "templating_applied": False,
                "method_case_variant_seen": False,
                "observation_count": 0,
                "supporting_entry_digests": [],
                "query_params": {},
                "request_shapes": [],
                "success_shapes": [],
                "error_shapes": [],
                "other_shapes": [],
                "statuses": set(),
            },
        )
        if was_tmpl:
            grp["templating_applied"] = True
        grp["templated_from_literals"].add(e["path_literal"])
        if e.get("method_case_variant"):
            grp["method_case_variant_seen"] = True
        grp["observation_count"] += 1
        grp["supporting_entry_digests"].append(e["entry_digest"])
        grp["statuses"].add(e["status"])

        for qp in e.get("query_params") or []:
            qname = qp["name"]
            qslot = grp["query_params"].setdefault(qname, {"name": qname, "observed_count": 0, "redacted": False})
            qslot["observed_count"] += 1
            if qp.get("redacted"):
                qslot["redacted"] = True

        if e.get("request_shape") is not None:
            grp["request_shapes"].append({"digest": _sha256_hex(_canonical_json(e["request_shape"])), "shape": e["request_shape"]})

        bucket = e["status_bucket"]
        rshape = e.get("response_shape")
        if rshape is not None:
            item = {"status": e["status"], "digest": _sha256_hex(_canonical_json(rshape)), "shape": rshape}
            if bucket == "success":
                grp["success_shapes"].append(item)
            elif bucket == "error":
                grp["error_shapes"].append(item)
            else:
                grp["other_shapes"].append(item)

    def _dedup_variants(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for it in sorted(items, key=lambda x: (x.get("status", 0), x["digest"])):
            k = f"{it.get('status', '')}:{it['digest']}"
            if k not in seen:
                seen.add(k)
                out.append(it)
        return out

    endpoints: list[dict[str, Any]] = []
    for (method, path_tmpl), grp in sorted(groups.items()):
        req_vars = _dedup_variants(grp["request_shapes"])
        succ_vars = _dedup_variants(grp["success_shapes"])
        err_vars = _dedup_variants(grp["error_shapes"])
        oth_vars = _dedup_variants(grp["other_shapes"])
        has_conflict = len(succ_vars) > 1 or len(err_vars) > 1 or len(req_vars) > 1
        # Query params are NEVER promoted to required from a single observation!
        q_list = []
        for qn in sorted(grp["query_params"]):
            qd = grp["query_params"][qn]
            q_list.append(
                {
                    "name": qn,
                    "observed_count": qd["observed_count"],
                    "required": "unknown" if grp["observation_count"] == 1 or qd["observed_count"] < grp["observation_count"] else "candidate_always_seen",
                    "redacted": qd["redacted"],
                }
            )
        endpoints.append(
            {
                "endpoint_id": f"{method} {path_tmpl}",
                "method": method,
                "mutating_class": grp["mutating_class"],
                "path_template": path_tmpl,
                "templating_applied": grp["templating_applied"],
                "templated_from_literals": sorted(grp["templated_from_literals"]),
                "method_case_variant_seen": grp["method_case_variant_seen"],
                "observation_count": grp["observation_count"],
                "single_observation": grp["observation_count"] == 1,
                "statuses": sorted(grp["statuses"]),
                "query_params": q_list,
                "request_shape_variants": req_vars,
                "success_shapes": succ_vars,
                "error_shapes": err_vars,
                "other_shapes": oth_vars,
                "has_shape_conflict": has_conflict,
                "supporting_entry_digests": sorted(grp["supporting_entry_digests"]),
            }
        )

    contract: dict[str, Any] = {
        "schema": CONTRACT_SCHEMA,
        "provenance": "derived_from_traffic",
        "source_label": capture["source_label"],
        "capture_digest": capture["capture_digest"],
        "capture_freshness": capture["capture_freshness"],
        "capture_time_utc": capture["capture_time_utc"],
        "contract_status": "candidate",
        "surface_complete": False,
        "host_source": "request_url_only",
        "servers": sorted(servers),
        "unknown_server_count": unknown_server_count,
        "endpoint_count": len(endpoints),
        "single_observation_endpoint_count": sum(1 for ep in endpoints if ep["single_observation"]),
        "conflict_endpoint_count": sum(1 for ep in endpoints if ep["has_shape_conflict"]),
        "redaction_counts_by_class": copy.deepcopy(capture["redaction_counts_by_class"]),
        "total_redacted_count": capture["total_redacted_count"],
        "skipped_count": capture["skipped_count"],
        "duplicate_entry_count": capture["duplicate_entry_count"],
        "endpoints": endpoints,
        "redaction_absence_claimable": False,
        "absence_claimable": False,
    }
    contract["contract_seal"] = _seal(PREFIX_CONTRACT, contract)
    return contract


def verify_traffic_contract(contract: Mapping[str, Any], capture: Mapping[str, Any]) -> None:
    """Re-derive contract from redacted capture and reject disagreements or unredacted secrets (incl. re-sealed)."""
    if not isinstance(contract, Mapping) or contract.get("schema") != CONTRACT_SCHEMA:
        raise TrafficContractFailure("invalid_contract_schema", f"Expected schema {CONTRACT_SCHEMA!r}")
    seal = contract.get("contract_seal")
    if not isinstance(seal, str) or not seal.startswith(PREFIX_CONTRACT):
        raise TrafficContractFailure("missing_contract_seal", "Contract missing valid trct: seal")
    if _seal(PREFIX_CONTRACT, contract, omit_keys=("contract_seal",)) != seal:
        raise TrafficContractFailure("contract_seal_mismatch", "Contract seal mismatch")
    if _contains_unredacted_secret(contract):
        raise TrafficContractFailure("unredacted_secret_in_contract", "Contract contains unredacted secret pattern")
    if contract.get("contract_status") != "candidate":
        raise TrafficContractFailure("invariant_violation", "Derived contract_status must remain 'candidate'")
    if contract.get("absence_claimable") is not False:
        raise TrafficContractFailure("invariant_violation", "absence_claimable must strictly be false")
    if contract.get("redaction_absence_claimable") is not False:
        raise TrafficContractFailure("invariant_violation", "redaction_absence_claimable must strictly be false")
    expected = derive_traffic_contract(capture)
    if _canonical_json(contract) != _canonical_json(expected):
        raise TrafficContractFailure("contract_rederivation_mismatch", "Supplied contract disagrees with re-derivation from redacted capture")


def replay_verify_contract(
    contract: Mapping[str, Any],
    capture: Mapping[str, Any],
    *,
    entries_override: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Offline replay check of recorded responses (status + shape) against candidate contract."""
    verify_traffic_contract(contract, capture)
    eff_policy = normalize_policy(capture.get("policy"))
    enable_tmpl = bool(eff_policy["enable_id_templating"])

    source_entries: Sequence[Mapping[str, Any]] = capture["redacted_entries"]
    replay_entries = entries_override if entries_override is not None else source_entries
    bound_digests = {e["entry_digest"] for e in source_entries}

    ep_map = {(ep["method"], ep["path_template"]): ep for ep in contract["endpoints"]}
    mismatches: list[dict[str, Any]] = []
    matched = 0

    for e in replay_entries:
        ed = e.get("entry_digest")
        if ed not in bound_digests:
            raise TrafficContractFailure("entry_not_in_capture", f"Replay entry {ed!r} not bound to capture")
        path_tmpl, _ = _template_path(e["path_literal"], enable_id_templating=enable_tmpl)
        ep = ep_map.get((e["method"], path_tmpl))
        if ep is None:
            mismatches.append({"entry_digest": ed, "reason": "endpoint_missing_from_contract"})
            continue
        if e["status"] not in ep["statuses"]:
            mismatches.append({"entry_digest": ed, "reason": "status_mismatch", "observed_status": e["status"]})
            continue
        bucket = e["status_bucket"]
        rshape = e.get("response_shape")
        if rshape is not None:
            obs_digest = _sha256_hex(_canonical_json(rshape))
            allowed = (
                ep["success_shapes"]
                if bucket == "success"
                else ep["error_shapes"]
                if bucket == "error"
                else ep["other_shapes"]
            )
            allowed_digests = {item["digest"] for item in allowed if item.get("status") == e["status"]}
            if obs_digest not in allowed_digests:
                mismatches.append({"entry_digest": ed, "reason": "response_shape_mismatch", "observed_status": e["status"]})
                continue
        matched += 1

    total = len(replay_entries)
    is_partial = total < len(source_entries)
    if total == 0:
        replay_status = "empty_replay"
    elif mismatches:
        replay_status = "mismatch"
    elif is_partial:
        replay_status = "partial_subset_matched"
    else:
        replay_status = "matched_offline_recorded"

    out: dict[str, Any] = {
        "schema": REPLAY_SCHEMA,
        "contract_seal": contract["contract_seal"],
        "capture_digest": capture["capture_digest"],
        "replay_mode": "offline_recorded_only",
        "replay_status": replay_status,
        "replay_scope": "partial_subset" if is_partial else "full_capture",
        "checked_count": total,
        "total_capture_entries": len(source_entries),
        "matched_count": matched,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        # Candidate NEVER silently upgrades to trusted on mismatch or partial replay!
        "contract_status_after_replay": "candidate",
        "absence_claimable": False,
    }
    out["replay_seal"] = _seal(PREFIX_REPLAY, out)
    return out


def verify_replay_result(
    replay_result: Mapping[str, Any],
    contract: Mapping[str, Any],
    capture: Mapping[str, Any],
) -> None:
    """Re-derive full-capture replay verdict and reject forged pass verdicts (incl. re-sealed)."""
    if not isinstance(replay_result, Mapping) or replay_result.get("schema") != REPLAY_SCHEMA:
        raise TrafficContractFailure("invalid_replay_schema", f"Expected schema {REPLAY_SCHEMA!r}")
    seal = replay_result.get("replay_seal")
    if not isinstance(seal, str) or not seal.startswith(PREFIX_REPLAY):
        raise TrafficContractFailure("missing_replay_seal", "Replay missing valid trrp: seal")
    if _seal(PREFIX_REPLAY, replay_result, omit_keys=("replay_seal",)) != seal:
        raise TrafficContractFailure("replay_seal_mismatch", "Replay seal mismatch")
    expected = replay_verify_contract(contract, capture)
    if _canonical_json(replay_result) != _canonical_json(expected):
        raise TrafficContractFailure("replay_rederivation_mismatch", "Supplied replay verdict disagrees with re-derivation")


def to_openapi_candidate_spec(contract: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a candidate traffic contract to an OpenAPI-like spec for ``portal_core.api_discovery``."""
    paths: dict[str, dict[str, Any]] = {}
    for ep in contract["endpoints"]:
        method_low = ep["method"].lower()
        op: dict[str, Any] = {
            "operationId": f"traffic_{ep['method'].lower()}_{_sha256_hex(ep['endpoint_id'])[:8]}",
            "x-derived-from-traffic": True,
            "x-single-observation": ep["single_observation"],
            "responses": {str(st): {"description": "Observed recorded response"} for st in ep["statuses"]},
        }
        if ep["mutating_class"] in ("mutating", "unknown_mutating"):
            op["x-mutating"] = True
        if ep["query_params"]:
            op["parameters"] = [
                {
                    "name": qp["name"],
                    "in": "query",
                    "required": False,  # Never promoted to required from traffic alone!
                    "schema": {"type": "string"},
                }
                for qp in ep["query_params"]
            ]
        paths.setdefault(ep["path_template"], {})[method_low] = op
    spec: dict[str, Any] = {
        "openapi": "3.0.3",
        "info": {
            "title": f"Traffic-Derived Candidate ({contract['source_label']})",
            "version": "0.0.0-candidate",
            "x-contract-status": "candidate",
            "x-provenance": "derived_from_traffic",
        },
        "paths": paths,
    }
    if contract["servers"]:
        spec["servers"] = [{"url": s} for s in contract["servers"]]
    return spec


def export_traffic_contract_kg_triples(
    contract: Mapping[str, Any],
    *,
    replay_result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export candidate contract status, redaction counts, and endpoint refs verbatim (zero held values)."""
    root = f"trct:{contract['contract_seal'][5:21]}"
    prov = contract["contract_seal"]
    triples: list[dict[str, Any]] = [
        {"subject": root, "predicate": "traffic_contract_status", "object": str(contract["contract_status"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "traffic_provenance", "object": "derived_from_traffic", "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "traffic_endpoint_count", "object": str(contract["endpoint_count"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "traffic_total_redacted_count", "object": str(contract["total_redacted_count"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "traffic_absence_claimable", "object": "false", "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "traffic_redaction_absence_claimable", "object": "false", "provenance": prov, "inferred": False},
    ]
    for cls_name, cnt in sorted((contract.get("redaction_counts_by_class") or {}).items()):
        triples.append({"subject": root, "predicate": f"traffic_redacted_{cls_name}", "object": str(cnt), "provenance": prov, "inferred": False})
    for ep in contract["endpoints"]:
        enode = f"ep:{_sha256_hex(ep['endpoint_id'])[:16]}"
        triples.append({"subject": root, "predicate": "traffic_endpoint_candidate", "object": enode, "provenance": prov, "inferred": False})
        triples.append({"subject": enode, "predicate": "endpoint_mutating_class", "object": ep["mutating_class"], "provenance": prov, "inferred": False})
        triples.append({"subject": enode, "predicate": "endpoint_single_observation", "object": str(ep["single_observation"]).lower(), "provenance": prov, "inferred": False})
        triples.append({"subject": enode, "predicate": "endpoint_shape_conflict", "object": str(ep["has_shape_conflict"]).lower(), "provenance": prov, "inferred": False})
    if replay_result is not None:
        r_prov = replay_result["replay_seal"]
        triples.append({"subject": root, "predicate": "traffic_replay_status", "object": str(replay_result["replay_status"]), "provenance": r_prov, "inferred": False})
        triples.append({"subject": root, "predicate": "traffic_replay_mismatch_count", "object": str(replay_result["mismatch_count"]), "provenance": r_prov, "inferred": False})
    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": root,
        "contract_status": contract["contract_status"],
        "total_redacted_count": contract["total_redacted_count"],
        "absence_claimable": False,
        "redaction_absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }
