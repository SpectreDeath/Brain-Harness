"""Pure-stdlib deterministic policy compiler, canonical hash, and drift detector.

Original stdlib implementation (no new dependencies, zero live network, inert JSON only):
- One declared policy source compiles deterministically per enforcement surface.
- Covered bound kinds: ``allowed_tools``, ``denied_tool_verbs``, ``allowed_endpoints``,
  ``read_only``, ``step_limits``, ``budget_caps``, ``network_bounds``.
- Unknown keys at source, bound, nested bound, surface, or artifact levels fail closed.
- Duplicate JSON object keys are rejected outright (never last-wins).
- Duplicate set entries (including canonical snake_case and collapsed collisions such as
  ``Write_File`` + ``writeFile`` or ``write_file`` + ``WRITEFILE``) are rejected outright.
- Strict types: integer bounds accept strict ``int`` only (never ``bool``, ``float``, or
  ``str``); decimal bounds normalize finite forms (``1`` / ``1.0`` / ``1e0`` -> ``1``,
  ``0.8`` / ``0.80`` / ``8e-1`` -> ``0.8``) via ``Decimal`` fixed-point serialization with
  zero scientific-notation or float-formatting drift.
- Non-ASCII / homoglyph / zero-width / BiDi / control characters are rejected on tool,
  verb, endpoint, and host identifiers; metadata strings are NFC-normalized.
- Canonical hash (unkeyed SHA-256) binds source identity + canonical bound values +
  surface id so an artifact compiled for surface A can never verify on surface B.
- Empty allowlists ALWAYS compile to deny-all (never allow-all); ``null`` bound values
  are rejected outright (never absent-and-weaker).
- Shape over label: effective posture derives strictly from bound values, never names.
- Missing compiled policy reports ``policy_status: "unknown"``, ``absence_claimable: false``.
- Unkeyed SHA-256 seals (``polc:``, ``polr:``, ``pold:``) provide tamper-evidence against
  accidental edits and inconsistent re-seals, not cryptographic authentication; source
  provenance is out of scope, and matching hash proves installed == source, never safety.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hmac
import ipaddress
import json
import math
from pathlib import Path
import re
from typing import Any
import unicodedata

from .io_guard import ComposeFailure, bounded_read_text, sha256_hex

POLICY_SOURCE_SCHEMA = "compose_core.policy_source/1"
COMPILED_POLICY_PAYLOAD_SCHEMA = "compose_core.compiled_policy_payload/1"
COMPILED_POLICY_SCHEMA = "compose_core.compiled_policy/1"
POLICY_DRIFT_REPORT_SCHEMA = "compose_core.policy_drift_report/1"
POLICY_MANIFEST_SCHEMA = "compose_core.policy_compile_manifest/1"

POLICY_SEAL_PREFIX = "polc:"
POLICY_RECORD_SEAL_PREFIX = "polr:"
POLICY_DRIFT_SEAL_PREFIX = "pold:"

MAX_POLICY_FILE_BYTES = 2 * 1024 * 1024
MAX_NUMERIC_TOKEN_LEN = 64
MAX_ABS_NUMBER = Decimal("1000000000000000000")  # 10**18
MAX_DECIMAL_PLACES = 6

MIN_MAX_STEPS = 1
MAX_MAX_STEPS = 10_000
DEFAULT_SOFT_WARN_FRACTION = Decimal("0.8")
MAX_SOFT_WARN_FRACTION = Decimal("0.95")
MIN_MAX_TOKENS = 1
MAX_MAX_TOKENS = 100_000_000
MAX_CAP_PCT = Decimal("100")
MIN_MAX_LOOPS = 1
MAX_MAX_LOOPS = 4
MAX_TIMEOUT_S = Decimal("30")
MIN_MAX_BYTES = 1
MAX_MAX_BYTES = 16 * 1024 * 1024
MAX_FRESHNESS_AGE_SECONDS = 365 * 86_400

COVERED_BOUND_KINDS: frozenset[str] = frozenset({
    "allowed_tools",
    "denied_tool_verbs",
    "allowed_endpoints",
    "read_only",
    "step_limits",
    "budget_caps",
    "network_bounds",
    "time_window",
})

SUPPORTED_SURFACES: frozenset[str] = frozenset({
    "kuku_mcp_gateway",
    "model_gateway",
    "step_budget_governor",
})

WIRED_SURFACES: frozenset[str] = frozenset({
    "kuku_mcp_gateway",
    "model_gateway",
})

UNWIRED_SURFACES: tuple[str, ...] = (
    "step_budget_governor",
    "destructive_guard",
    "permission_sandbox",
    "budget_ledger",
    "steering_inbox",
    "injection_shield",
    "dock_yaml_boundaries",
    "portal_mcp_bridge",
    "portal_kinetic_actions",
    "portal_acp_bridge",
)

POLICY_COMPILE_LIMITATIONS: tuple[str, ...] = (
    "Covered bound kinds (closed set; unknown keys or case variants rejected): allowed_tools, denied_tool_verbs, allowed_endpoints, read_only, step_limits, budget_caps, network_bounds, time_window.",
    "Canonicalization rules: duplicate JSON keys rejected (never last-wins); duplicate list entries including canonical snake_case and collapsed collisions rejected (never silently deduped); integer bounds require strict int (never bool/float/str); finite decimal bounds normalize 1/1.0/1e0 to 1 and 0.8/0.80/8e-1 to 0.8 in fixed-point JSON; metadata strings use Unicode NFC; non-ASCII/homoglyph/zero-width/BiDi/control chars are rejected on tool, verb, endpoint, and host identifiers.",
    "Policy floors: empty allowlists (allowed_tools: [], allowed_endpoints: []) ALWAYS compile to deny_all=true (never allow-all); null bound values are rejected outright (never treated as absent-and-weaker); unknown keys including allow_drift, skip_verify, permissive, allow_all, bypass, and strict block compile and verify.",
    "Unkeyed SHA-256 seals (polc:, polr:, pold:, ev:, govb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic authentication; source provenance is out of scope — anyone can recompile from a forged source.",
    "absence_claimable is strictly false always — a matching canonical hash proves installed artifact == compiled source, never that the source policy itself is safe or complete.",
    "Wired surfaces enforcing compiled policy verification: kuku_mcp_gateway (portal_core.connections), model_gateway (portal_core.model_gateway). Unwired surfaces (de-scoped in writing): step_budget_governor, destructive_guard, permission_sandbox, budget_ledger, steering_inbox, injection_shield, dock_yaml_boundaries, portal_mcp_bridge, portal_kinetic_actions, portal_acp_bridge.",
)

_KNOWN_SOURCE_KEYS = frozenset({
    "schema",
    "policy_id",
    "policy_version",
    "label",
    "issued_at_utc",
    "bounds",
    "surfaces",
    "notes",
})
_KNOWN_STEP_LIMIT_KEYS = frozenset({"max_steps", "soft_warn_fraction"})
_KNOWN_BUDGET_CAP_KEYS = frozenset({"max_tokens", "max_cap_pct", "max_loops"})
_KNOWN_NETWORK_BOUND_KEYS = frozenset({
    "loopback_only",
    "allow_remote_tls",
    "allowed_hosts",
    "timeout_s",
    "max_bytes",
})
_KNOWN_ARTIFACT_KEYS = frozenset({
    "schema",
    "policy_id",
    "policy_version",
    "surface_id",
    "source_canonical_sha256",
    "source_issued_at_utc",
    "compiled_at_utc",
    "canonical_payload",
    "canonical_hash",
    "policy_seal",
    "absence_claimable",
    "record_seal",
})
_KNOWN_MANIFEST_KEYS = frozenset({
    "schema",
    "case_id",
    "as_of_utc",
    "cases",
    "notes",
})
_KNOWN_CASE_KEYS = frozenset({
    "case_id",
    "description",
    "policy_source",
    "installed_artifacts",
    "surface_configs",
    "as_of_utc",
    "max_compile_age_seconds",
    "compile_at_utc",
    "compare_source",
})

_HEX64_LOWER_RX = re.compile(r"^[0-9a-f]{64}$")
_ISO_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_ENDPOINT_LABEL_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_HOSTNAME_RX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")

MUTATING_TOOL_VERBS: frozenset[str] = frozenset({
    "click",
    "type",
    "drag",
    "press",
    "hotkey",
    "write",
    "upload",
    "delete",
    "remove",
    "drop",
    "exec",
    "run",
    "shell",
    "pty",
    "launch",
    "kill",
    "install",
    "uninstall",
    "operate",
    "send",
    "patch",
    "put",
    "post",
})

_MUTATING_MCP_TOOL_RX = re.compile(
    r"(?:^|_)(?:" + "|".join(sorted(MUTATING_TOOL_VERBS)) + r")(?:$|_)",
    re.IGNORECASE,
)

# Catch concatenated single-token mutating tool names (e.g. WRITEFILE, CLICKAT, RUNSHELL, EDITFILE, SETVALUE).
_MUTATING_CONCAT_RX = re.compile(
    r"^(?:write|delete|remove|drop|exec|shell|launch|kill|install|uninstall|operate|upload|click|drag|hotkey|patch|edit|set|type|run|send)[a-z0-9]+$",
)

# Conservative read-only / restrictive label tokens used solely for contradiction warnings (never for enforcement).
_RESTRICTIVE_LABEL_RX = re.compile(
    r"(?:^|[^a-z0-9])(?:read[-_\s]?only|readonly|strict|safe|deny[-_\s]?all|locked[-_\s]?down|no[-_\s]?write|view[-_\s]?only)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)


class PolicyCompileFailure(ComposeFailure):
    """Structured fail-closed policy compilation / verification / drift failure."""


def _is_strict_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _has_forbidden_unicode(text: str) -> bool:
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs"):
            return True
    return False


def _has_non_ascii_or_forbidden(text: str) -> bool:
    if _has_forbidden_unicode(text):
        return True
    return any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in text)


def _normalize_metadata_str(value: Any, *, field_name: str, allow_empty: bool = False, operation: str = "policy_compile") -> str:
    if not isinstance(value, str):
        raise PolicyCompileFailure("malformed", f"{field_name} must be a string", operation=operation)
    if "\x00" in value or _has_forbidden_unicode(value):
        raise PolicyCompileFailure("malformed", f"{field_name} contains forbidden control/invisible/BiDi characters", operation=operation)
    cleaned = unicodedata.normalize("NFC", value).strip()
    if not allow_empty and not cleaned:
        raise PolicyCompileFailure("malformed", f"{field_name} must be a non-empty string", operation=operation)
    if len(cleaned.encode("utf-8")) > 4096:
        raise PolicyCompileFailure("malformed", f"{field_name} exceeds 4096 UTF-8 bytes", operation=operation)
    return cleaned


def canonicalize_tool_name(raw: Any, *, operation: str = "policy_compile") -> str:
    """Canonicalize an ASCII tool/verb name to lowercase snake_case, matching enforcement surfaces.

    Rejects non-strings, empty strings, control/zero-width/BiDi characters, and any
    non-ASCII characters (including homoglyphs and fullwidth confusables).
    """
    if not isinstance(raw, str):
        raise PolicyCompileFailure("malformed", "Tool/verb name must be a string", operation=operation)
    if _has_non_ascii_or_forbidden(raw):
        raise PolicyCompileFailure(
            "malformed",
            f"Tool/verb name rejected due to non-ASCII, homoglyph, control, or zero-width characters: {raw!r}",
            operation=operation,
        )
    cleaned = raw.strip()
    if not cleaned:
        raise PolicyCompileFailure("malformed", "Tool/verb name must be non-empty", operation=operation)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", cleaned)
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", s)
    s = re.sub(r"[^a-zA-Z0-9]+", "_", s)
    norm = s.strip("_").lower()
    if not norm:
        raise PolicyCompileFailure("malformed", f"Tool/verb name {raw!r} produced empty canonical form", operation=operation)
    return norm


def tool_collapsed_key(name: str, *, operation: str = "policy_compile") -> str:
    """Return separator-stripped lowercase key (maps Write_File, writeFile, write_file, WRITEFILE together)."""
    norm = canonicalize_tool_name(name, operation=operation)
    return norm.replace("_", "")


def is_mutating_tool_name(name: str, *, operation: str = "policy_compile") -> bool:
    """Return True if tool name matches any mutating/operate verb (snake_case, camelCase, or concatenated)."""
    norm = canonicalize_tool_name(name, operation=operation)
    if _MUTATING_MCP_TOOL_RX.search(norm):
        return True
    if "_" not in norm and _MUTATING_CONCAT_RX.match(norm):
        return True
    return False


def is_tool_denied_by_verbs(tool_name: str, denied_verbs_canonical: Iterable[str]) -> bool:
    """Check whether ``tool_name`` matches any canonical denied verb/tool via exact, collapsed, token, or concatenated mutating-verb match."""
    norm_t = canonicalize_tool_name(tool_name)
    col_t = norm_t.replace("_", "")
    tokens_t = set(norm_t.split("_"))
    for verb in denied_verbs_canonical:
        norm_v = canonicalize_tool_name(verb)
        col_v = norm_v.replace("_", "")
        if norm_t == norm_v or col_t == col_v or norm_v in tokens_t:
            return True
        if "_" not in norm_t and norm_v in MUTATING_TOOL_VERBS and norm_t.startswith(norm_v):
            return True
    return False


def canonicalize_endpoint_label(raw: Any, *, operation: str = "policy_compile") -> str:
    """Validate and return a clean ASCII model endpoint label (rejects homoglyphs, zero-width, whitespace)."""
    if not isinstance(raw, str):
        raise PolicyCompileFailure("malformed", "Endpoint label must be a string", operation=operation)
    if _has_non_ascii_or_forbidden(raw) or any(ch.isspace() for ch in raw):
        raise PolicyCompileFailure(
            "malformed",
            f"Endpoint label rejected due to non-ASCII, homoglyph, whitespace, or invisible characters: {raw!r}",
            operation=operation,
        )
    if not _ENDPOINT_LABEL_RX.fullmatch(raw):
        raise PolicyCompileFailure("malformed", f"Invalid endpoint label format: {raw!r}", operation=operation)
    return raw


def canonicalize_hostname(raw: Any, *, operation: str = "policy_compile") -> str:
    """Validate and return a lowercase ASCII hostname or canonical IP literal."""
    if not isinstance(raw, str):
        raise PolicyCompileFailure("malformed", "Hostname must be a string", operation=operation)
    if _has_non_ascii_or_forbidden(raw) or any(ch.isspace() for ch in raw):
        raise PolicyCompileFailure(
            "malformed",
            f"Hostname rejected due to non-ASCII, homoglyph, whitespace, or invisible characters: {raw!r}",
            operation=operation,
        )
    low = raw.lower()
    if "/" in low or "@" in low or "\\" in low or ".." in low:
        raise PolicyCompileFailure("malformed", f"Hostname must not contain URL path, userinfo, or traversal: {raw!r}", operation=operation)
    try:
        ip_obj = ipaddress.ip_address(low)
        return str(ip_obj)
    except ValueError:
        pass
    if len(low) > 253 or not _HOSTNAME_RX.fullmatch(low):
        raise PolicyCompileFailure("malformed", f"Invalid hostname format: {raw!r}", operation=operation)
    return low


def _reject_json_constant(token: str) -> Any:
    raise PolicyCompileFailure("malformed", f"Non-finite JSON constant rejected: {token}", operation="strict_parse_policy_json")


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise PolicyCompileFailure("conflict", f"Duplicate JSON key {key!r} rejected (never last-wins)", operation="strict_parse_policy_json")
        out[key] = val
    return out


def _parse_json_int(token: str) -> int:
    if len(token) > MAX_NUMERIC_TOKEN_LEN:
        raise PolicyCompileFailure("malformed", f"Integer token exceeds {MAX_NUMERIC_TOKEN_LEN} characters", operation="strict_parse_policy_json")
    val = int(token)
    if abs(val) > int(MAX_ABS_NUMBER):
        raise PolicyCompileFailure("malformed", f"Integer value exceeds allowed magnitude bound (10**18): {token[:24]}", operation="strict_parse_policy_json")
    return val


def _parse_json_float(token: str) -> Decimal:
    if len(token) > MAX_NUMERIC_TOKEN_LEN:
        raise PolicyCompileFailure("malformed", f"Number token exceeds {MAX_NUMERIC_TOKEN_LEN} characters", operation="strict_parse_policy_json")
    try:
        dec = Decimal(token)
    except InvalidOperation as exc:
        raise PolicyCompileFailure("malformed", f"Invalid decimal token: {token!r}", operation="strict_parse_policy_json") from exc
    if not dec.is_finite():
        raise PolicyCompileFailure("malformed", f"Non-finite number rejected: {token!r}", operation="strict_parse_policy_json")
    if abs(dec) > MAX_ABS_NUMBER:
        raise PolicyCompileFailure("malformed", f"Number value exceeds allowed magnitude bound (10**18): {token[:24]}", operation="strict_parse_policy_json")
    return dec


def strict_parse_policy_json(text: str, *, operation: str = "policy_compile") -> Any:
    """Parse JSON strictly rejecting duplicate keys, NaN/Infinity, and huge numbers."""
    if not isinstance(text, str):
        raise PolicyCompileFailure("malformed", "Policy JSON input must be a UTF-8 string", operation=operation)
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_dup_keys,
            parse_int=_parse_json_int,
            parse_float=_parse_json_float,
        )
    except PolicyCompileFailure:
        raise
    except json.JSONDecodeError as exc:
        raise PolicyCompileFailure("malformed", f"Invalid policy JSON: {exc}", operation=operation, format="json") from exc


def strict_read_policy_json(path: str | Path, *, max_bytes: int = MAX_POLICY_FILE_BYTES, operation: str = "policy_compile") -> Any:
    """Read and strictly parse a bounded UTF-8 policy JSON file."""
    text = bounded_read_text(path, max_bytes, operation=operation)
    return strict_parse_policy_json(text, operation=operation)


def _normalize_decimal(value: Any, *, field_name: str, operation: str = "policy_compile") -> int | Decimal:
    """Accept finite int/float/Decimal (never bool/str/None) and normalize 1/1.0/1e0 -> int(1)."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        raise PolicyCompileFailure("malformed", f"{field_name} must be a finite number (not bool/str/null)", operation=operation)
    if isinstance(value, int):
        if abs(value) > int(MAX_ABS_NUMBER):
            raise PolicyCompileFailure("malformed", f"{field_name} exceeds allowed magnitude bound", operation=operation)
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PolicyCompileFailure("malformed", f"{field_name} must be finite (NaN/Infinity rejected)", operation=operation)
        try:
            dec = Decimal(str(value))
        except InvalidOperation as exc:
            raise PolicyCompileFailure("malformed", f"{field_name} could not be converted to Decimal", operation=operation) from exc
    elif isinstance(value, Decimal):
        dec = value
    else:
        raise PolicyCompileFailure("malformed", f"{field_name} must be a finite number", operation=operation)
    if not dec.is_finite():
        raise PolicyCompileFailure("malformed", f"{field_name} must be finite (NaN/Infinity rejected)", operation=operation)
    if abs(dec) > MAX_ABS_NUMBER:
        raise PolicyCompileFailure("malformed", f"{field_name} exceeds allowed magnitude bound", operation=operation)
    normalized = dec.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -MAX_DECIMAL_PLACES:
        raise PolicyCompileFailure(
            "malformed",
            f"{field_name} exceeds maximum precision of {MAX_DECIMAL_PLACES} decimal places",
            operation=operation,
        )
    if normalized == normalized.to_integral_value():
        return int(normalized)
    return normalized


def _decimal_to_json_token(value: int | Decimal | float) -> str:
    """Format an int, Decimal, or finite float deterministically without scientific notation."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        if abs(value) > int(MAX_ABS_NUMBER):
            raise PolicyCompileFailure("malformed", "Integer exceeds magnitude bound in canonical serialization")
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PolicyCompileFailure("malformed", "Non-finite float rejected in canonical serialization")
        dec = Decimal(str(value)).normalize()
    else:
        if not value.is_finite():
            raise PolicyCompileFailure("malformed", "Non-finite Decimal rejected in canonical serialization")
        dec = value.normalize()
    if abs(dec) > MAX_ABS_NUMBER:
        raise PolicyCompileFailure("malformed", "Number exceeds magnitude bound in canonical serialization")
    if dec == 0:
        return "0"
    if dec == dec.to_integral_value():
        return str(int(dec))
    rendered = format(dec, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def canonical_policy_json(data: Any) -> str:
    """Serialize data to canonical zero-whitespace UTF-8 JSON with sorted keys and fixed-point numbers."""
    if data is None:
        return "null"
    if isinstance(data, bool):
        return "true" if data else "false"
    if isinstance(data, (int, float, Decimal)):
        return _decimal_to_json_token(data)
    if isinstance(data, str):
        if _has_forbidden_unicode(data):
            raise PolicyCompileFailure("malformed", "Forbidden control/invisible/BiDi character in canonical JSON string")
        return json.dumps(unicodedata.normalize("NFC", data), ensure_ascii=False)
    if isinstance(data, (list, tuple)):
        return "[" + ",".join(canonical_policy_json(item) for item in data) + "]"
    if isinstance(data, Mapping):
        parts: list[str] = []
        for key in sorted(data.keys(), key=str):
            if not isinstance(key, str):
                raise PolicyCompileFailure("malformed", f"Canonical JSON object key must be str, got {type(key).__name__}")
            parts.append(canonical_policy_json(key) + ":" + canonical_policy_json(data[key]))
        return "{" + ",".join(parts) + "}"
    raise PolicyCompileFailure("malformed", f"Unsupported type in canonical policy JSON: {type(data).__name__}")


def _to_plain_json_value(data: Any) -> Any:
    """Convert Decimal values into plain JSON-serializable int/float equivalents after normalization."""
    if isinstance(data, Decimal):
        dec = data.normalize()
        if dec == dec.to_integral_value():
            return int(dec)
        return float(format(dec, "f"))
    if isinstance(data, list):
        return [_to_plain_json_value(x) for x in data]
    if isinstance(data, Mapping):
        return {str(k): _to_plain_json_value(v) for k, v in sorted(data.items(), key=lambda kv: str(kv[0]))}
    return data


def _parse_iso_utc_strict(raw: Any, *, field_name: str, operation: str = "policy_compile") -> tuple[datetime, str]:
    if not isinstance(raw, str):
        raise PolicyCompileFailure("malformed", f"{field_name} must be an ISO-8601 UTC string", operation=operation)
    text = raw.strip()
    if _ISO_DT_Z_RX.match(text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise PolicyCompileFailure("malformed", f"{field_name} invalid calendar date: {raw!r}", operation=operation) from exc
        return dt, dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if _ISO_DATE_RX.match(text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise PolicyCompileFailure("malformed", f"{field_name} invalid calendar date: {raw!r}", operation=operation) from exc
        return dt, dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    raise PolicyCompileFailure("malformed", f"{field_name} must be YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ: {raw!r}", operation=operation)


def _validate_strict_int_bound(raw: Any, *, field_name: str, lo: int, hi: int, operation: str = "policy_compile") -> int:
    if not _is_strict_int(raw):
        raise PolicyCompileFailure(
            "malformed",
            f"{field_name} must be a strict integer in [{lo}, {hi}] (bool/float/str/null rejected)",
            operation=operation,
        )
    if raw < lo or raw > hi:
        raise PolicyCompileFailure("malformed", f"{field_name} out of range [{lo}, {hi}]: {raw}", operation=operation)
    return raw


def _validate_tool_set(raw: Any, *, field_name: str, operation: str = "policy_compile") -> list[str]:
    if not isinstance(raw, list):
        raise PolicyCompileFailure("malformed", f"{field_name} must be a list of tool/verb strings", operation=operation)
    seen_canon: dict[str, str] = {}
    seen_collapsed: dict[str, str] = {}
    for idx, item in enumerate(raw):
        if not isinstance(item, str):
            raise PolicyCompileFailure("malformed", f"{field_name}[{idx}] must be a string", operation=operation)
        canon = canonicalize_tool_name(item, operation=operation)
        collapsed = canon.replace("_", "")
        if canon in seen_canon:
            raise PolicyCompileFailure(
                "conflict",
                f"Duplicate canonical tool/verb in {field_name}: {item!r} collides with {seen_canon[canon]!r} (-> {canon!r})",
                operation=operation,
            )
        if collapsed in seen_collapsed:
            raise PolicyCompileFailure(
                "conflict",
                f"Duplicate collapsed tool/verb in {field_name}: {item!r} collides with {seen_collapsed[collapsed]!r} (-> {collapsed!r})",
                operation=operation,
            )
        seen_canon[canon] = item
        seen_collapsed[collapsed] = item
    return sorted(seen_canon.keys())


def _validate_endpoint_set(raw: Any, *, field_name: str, operation: str = "policy_compile") -> list[str]:
    if not isinstance(raw, list):
        raise PolicyCompileFailure("malformed", f"{field_name} must be a list of endpoint label strings", operation=operation)
    seen_exact: set[str] = set()
    seen_folded: dict[str, str] = {}
    for _idx, item in enumerate(raw):
        label = canonicalize_endpoint_label(item, operation=operation)
        folded = label.lower()
        if label in seen_exact:
            raise PolicyCompileFailure("conflict", f"Duplicate endpoint label in {field_name}: {label!r}", operation=operation)
        if folded in seen_folded:
            raise PolicyCompileFailure(
                "conflict",
                f"Case-colliding endpoint label in {field_name}: {label!r} collides with {seen_folded[folded]!r}",
                operation=operation,
            )
        seen_exact.add(label)
        seen_folded[folded] = label
    return sorted(seen_exact)


def _validate_hostname_set(raw: Any, *, field_name: str, operation: str = "policy_compile") -> list[str]:
    if not isinstance(raw, list):
        raise PolicyCompileFailure("malformed", f"{field_name} must be a list of hostnames/IPs", operation=operation)
    seen: set[str] = set()
    for item in raw:
        host = canonicalize_hostname(item, operation=operation)
        if host in seen:
            raise PolicyCompileFailure("conflict", f"Duplicate hostname in {field_name}: {host!r}", operation=operation)
        seen.add(host)
    return sorted(seen)


def _validate_bounds(raw_bounds: Any, *, operation: str = "policy_compile") -> dict[str, Any]:
    if not isinstance(raw_bounds, Mapping) or len(raw_bounds) == 0:
        raise PolicyCompileFailure("malformed", "bounds must be a non-empty JSON object", operation=operation)
    unknown = sorted(k for k in raw_bounds if k not in COVERED_BOUND_KINDS)
    if unknown:
        raise PolicyCompileFailure(
            "access",
            f"Unknown or unsupported bound kind(s) rejected: {unknown} (covered: {sorted(COVERED_BOUND_KINDS)})",
            operation=operation,
        )

    out: dict[str, Any] = {}
    for key in sorted(raw_bounds.keys()):
        val = raw_bounds[key]
        if val is None:
            raise PolicyCompileFailure("malformed", f"bounds.{key} cannot be null (never treated as absent-and-weaker)", operation=operation)

        if key == "allowed_tools":
            out[key] = _validate_tool_set(val, field_name="bounds.allowed_tools", operation=operation)
        elif key == "denied_tool_verbs":
            out[key] = _validate_tool_set(val, field_name="bounds.denied_tool_verbs", operation=operation)
        elif key == "allowed_endpoints":
            out[key] = _validate_endpoint_set(val, field_name="bounds.allowed_endpoints", operation=operation)
        elif key == "read_only":
            if not _is_strict_bool(val):
                raise PolicyCompileFailure("malformed", "bounds.read_only must be a strict boolean", operation=operation)
            out[key] = val
        elif key == "step_limits":
            if not isinstance(val, Mapping) or len(val) == 0:
                raise PolicyCompileFailure("malformed", "bounds.step_limits must be a non-empty object", operation=operation)
            unk = sorted(k for k in val if k not in _KNOWN_STEP_LIMIT_KEYS)
            if unk:
                raise PolicyCompileFailure("access", f"Unknown key(s) in bounds.step_limits: {unk}", operation=operation)
            if "max_steps" not in val:
                raise PolicyCompileFailure("malformed", "bounds.step_limits.max_steps is required", operation=operation)
            max_steps = _validate_strict_int_bound(
                val["max_steps"],
                field_name="bounds.step_limits.max_steps",
                lo=MIN_MAX_STEPS,
                hi=MAX_MAX_STEPS,
                operation=operation,
            )
            if "soft_warn_fraction" in val:
                if val["soft_warn_fraction"] is None:
                    raise PolicyCompileFailure("malformed", "bounds.step_limits.soft_warn_fraction cannot be null", operation=operation)
                swf = _normalize_decimal(val["soft_warn_fraction"], field_name="bounds.step_limits.soft_warn_fraction", operation=operation)
                swf_dec = Decimal(swf)
                if swf_dec <= Decimal("0") or swf_dec > MAX_SOFT_WARN_FRACTION:
                    raise PolicyCompileFailure(
                        "malformed",
                        f"bounds.step_limits.soft_warn_fraction must be in (0, {MAX_SOFT_WARN_FRACTION}]",
                        operation=operation,
                    )
            else:
                swf = DEFAULT_SOFT_WARN_FRACTION
            out[key] = {"max_steps": max_steps, "soft_warn_fraction": swf}
        elif key == "budget_caps":
            if not isinstance(val, Mapping) or len(val) == 0:
                raise PolicyCompileFailure("malformed", "bounds.budget_caps must be a non-empty object", operation=operation)
            unk = sorted(k for k in val if k not in _KNOWN_BUDGET_CAP_KEYS)
            if unk:
                raise PolicyCompileFailure("access", f"Unknown key(s) in bounds.budget_caps: {unk}", operation=operation)
            bc_out: dict[str, Any] = {}
            for bk in sorted(val.keys()):
                bv = val[bk]
                if bv is None:
                    raise PolicyCompileFailure("malformed", f"bounds.budget_caps.{bk} cannot be null", operation=operation)
                if bk == "max_tokens":
                    bc_out[bk] = _validate_strict_int_bound(
                        bv,
                        field_name="bounds.budget_caps.max_tokens",
                        lo=MIN_MAX_TOKENS,
                        hi=MAX_MAX_TOKENS,
                        operation=operation,
                    )
                elif bk == "max_loops":
                    bc_out[bk] = _validate_strict_int_bound(
                        bv,
                        field_name="bounds.budget_caps.max_loops",
                        lo=MIN_MAX_LOOPS,
                        hi=MAX_MAX_LOOPS,
                        operation=operation,
                    )
                elif bk == "max_cap_pct":
                    cap = _normalize_decimal(bv, field_name="bounds.budget_caps.max_cap_pct", operation=operation)
                    cap_dec = Decimal(cap)
                    if cap_dec <= Decimal("0") or cap_dec > MAX_CAP_PCT:
                        raise PolicyCompileFailure("malformed", "bounds.budget_caps.max_cap_pct must be in (0, 100]", operation=operation)
                    bc_out[bk] = cap
            out[key] = bc_out
        elif key == "network_bounds":
            if not isinstance(val, Mapping) or len(val) == 0:
                raise PolicyCompileFailure("malformed", "bounds.network_bounds must be a non-empty object", operation=operation)
            unk = sorted(k for k in val if k not in _KNOWN_NETWORK_BOUND_KEYS)
            if unk:
                raise PolicyCompileFailure("access", f"Unknown key(s) in bounds.network_bounds: {unk}", operation=operation)
            nb_out: dict[str, Any] = {}
            for nk in sorted(val.keys()):
                nv = val[nk]
                if nv is None:
                    raise PolicyCompileFailure("malformed", f"bounds.network_bounds.{nk} cannot be null", operation=operation)
                if nk in ("loopback_only", "allow_remote_tls"):
                    if not _is_strict_bool(nv):
                        raise PolicyCompileFailure("malformed", f"bounds.network_bounds.{nk} must be a strict boolean", operation=operation)
                    nb_out[nk] = nv
                elif nk == "allowed_hosts":
                    nb_out[nk] = _validate_hostname_set(nv, field_name="bounds.network_bounds.allowed_hosts", operation=operation)
                elif nk == "timeout_s":
                    ts = _normalize_decimal(nv, field_name="bounds.network_bounds.timeout_s", operation=operation)
                    ts_dec = Decimal(ts)
                    if ts_dec <= Decimal("0") or ts_dec > MAX_TIMEOUT_S:
                        raise PolicyCompileFailure("malformed", f"bounds.network_bounds.timeout_s must be in (0, {MAX_TIMEOUT_S}]", operation=operation)
                    nb_out[nk] = ts
                elif nk == "max_bytes":
                    nb_out[nk] = _validate_strict_int_bound(
                        nv,
                        field_name="bounds.network_bounds.max_bytes",
                        lo=MIN_MAX_BYTES,
                        hi=MAX_MAX_BYTES,
                        operation=operation,
                    )
            if nb_out.get("loopback_only") is True and nb_out.get("allow_remote_tls") is True:
                raise PolicyCompileFailure(
                    "conflict",
                    "bounds.network_bounds contradiction: loopback_only=true cannot be combined with allow_remote_tls=true",
                    operation=operation,
                )
            out[key] = nb_out
        elif key == "time_window":
            from .time_window import TimeWindowFailure, compile_time_window_bound, verify_time_window_bound

            try:
                if isinstance(val, Mapping) and any(k in val for k in ("bound_hash", "bound_seal", "derived_shape", "absence_claimable")):
                    out[key] = verify_time_window_bound(val, operation=operation)
                else:
                    out[key] = compile_time_window_bound(val, operation=operation)
            except TimeWindowFailure as exc:
                raise PolicyCompileFailure(
                    exc.failure_kind if exc.failure_kind in ("malformed", "conflict", "access", "integrity") else "malformed",
                    f"bounds.time_window invalid: {exc.reason}",
                    operation=operation,
                    integrity_check=exc.integrity_check,
                ) from exc
    return out


def validate_policy_source(source: Any, *, operation: str = "validate_policy_source") -> dict[str, Any]:
    """Validate and canonicalize a policy source object, enforcing all policy floors fail-closed."""
    if not isinstance(source, Mapping) or len(source) == 0:
        raise PolicyCompileFailure("malformed", "Policy source must be a non-empty JSON object", operation=operation)

    unknown = sorted(k for k in source if k not in _KNOWN_SOURCE_KEYS)
    if unknown:
        raise PolicyCompileFailure(
            "access",
            f"Unknown key(s) in policy source rejected (no bypass/override/permissive options permitted): {unknown}",
            operation=operation,
        )

    if "schema" in source and source["schema"] != POLICY_SOURCE_SCHEMA:
        raise PolicyCompileFailure(
            "malformed",
            f"Unexpected policy source schema {source['schema']!r}; expected {POLICY_SOURCE_SCHEMA!r}",
            operation=operation,
        )

    policy_id = _normalize_metadata_str(source.get("policy_id"), field_name="policy_id", operation=operation)
    policy_version = _normalize_metadata_str(source.get("policy_version"), field_name="policy_version", operation=operation)

    label: str | None = None
    if "label" in source:
        if source["label"] is None:
            raise PolicyCompileFailure("malformed", "label cannot be null", operation=operation)
        label = _normalize_metadata_str(source["label"], field_name="label", operation=operation)

    issued_at_utc: str | None = None
    if "issued_at_utc" in source:
        if source["issued_at_utc"] is None:
            raise PolicyCompileFailure("malformed", "issued_at_utc cannot be null", operation=operation)
        _, issued_at_utc = _parse_iso_utc_strict(source["issued_at_utc"], field_name="issued_at_utc", operation=operation)

    notes: str | None = None
    if "notes" in source:
        if source["notes"] is None:
            raise PolicyCompileFailure("malformed", "notes cannot be null", operation=operation)
        notes = _normalize_metadata_str(source["notes"], field_name="notes", allow_empty=True, operation=operation)

    if "bounds" not in source or source["bounds"] is None:
        raise PolicyCompileFailure("malformed", "bounds is required and cannot be null", operation=operation)
    bounds = _validate_bounds(source["bounds"], operation=operation)

    raw_surfaces = source.get("surfaces")
    if not isinstance(raw_surfaces, list) or len(raw_surfaces) == 0:
        raise PolicyCompileFailure("malformed", "surfaces must be a non-empty list of supported surface IDs", operation=operation)
    seen_surfaces: set[str] = set()
    for idx, item in enumerate(raw_surfaces):
        if not isinstance(item, str) or item not in SUPPORTED_SURFACES:
            raise PolicyCompileFailure(
                "access",
                f"surfaces[{idx}] unsupported or unknown surface {item!r} (supported: {sorted(SUPPORTED_SURFACES)})",
                operation=operation,
            )
        if item in seen_surfaces:
            raise PolicyCompileFailure("conflict", f"Duplicate surface ID {item!r} in surfaces", operation=operation)
        seen_surfaces.add(item)
    surfaces = sorted(seen_surfaces)

    # Required bounds per declared surface (missing allowlist/read_only/step_limits never default weaker).
    if "kuku_mcp_gateway" in surfaces:
        if "allowed_tools" not in bounds:
            raise PolicyCompileFailure("malformed", "Surface 'kuku_mcp_gateway' requires bounds.allowed_tools", operation=operation)
        if "read_only" not in bounds:
            raise PolicyCompileFailure("malformed", "Surface 'kuku_mcp_gateway' requires bounds.read_only", operation=operation)
    if "model_gateway" in surfaces:
        if "allowed_endpoints" not in bounds:
            raise PolicyCompileFailure("malformed", "Surface 'model_gateway' requires bounds.allowed_endpoints", operation=operation)
    if "step_budget_governor" in surfaces:
        if "step_limits" not in bounds:
            raise PolicyCompileFailure("malformed", "Surface 'step_budget_governor' requires bounds.step_limits", operation=operation)

    canonical_source: dict[str, Any] = {
        "schema": POLICY_SOURCE_SCHEMA,
        "policy_id": policy_id,
        "policy_version": policy_version,
        "bounds": bounds,
        "surfaces": surfaces,
    }
    if label is not None:
        canonical_source["label"] = label
    if issued_at_utc is not None:
        canonical_source["issued_at_utc"] = issued_at_utc
    if notes is not None:
        canonical_source["notes"] = notes
    return canonical_source


def _project_surface_bounds(canonical_source: dict[str, Any], surface_id: str) -> dict[str, Any]:
    bounds = canonical_source["bounds"]
    if surface_id == "kuku_mcp_gateway":
        ro = bool(bounds["read_only"])
        out: dict[str, Any] = {
            "read_only": ro,
            "allowed_modes": ["view"] if ro else ["view", "background", "operate"],
            "allowed_tools": list(bounds["allowed_tools"]),
            "denied_tool_verbs": list(bounds.get("denied_tool_verbs") or []),
        }
        if "network_bounds" in bounds:
            out["network_bounds"] = dict(bounds["network_bounds"])
        if "time_window" in bounds:
            out["time_window"] = dict(bounds["time_window"])
        return out
    if surface_id == "model_gateway":
        out = {
            "allowed_endpoints": list(bounds["allowed_endpoints"]),
        }
        if "read_only" in bounds:
            out["read_only"] = bool(bounds["read_only"])
        if "step_limits" in bounds:
            out["step_limits"] = dict(bounds["step_limits"])
        if "budget_caps" in bounds:
            out["budget_caps"] = dict(bounds["budget_caps"])
        if "network_bounds" in bounds:
            out["network_bounds"] = dict(bounds["network_bounds"])
        if "time_window" in bounds:
            out["time_window"] = dict(bounds["time_window"])
        return out
    if surface_id == "step_budget_governor":
        out = {
            "step_limits": dict(bounds["step_limits"]),
        }
        if "read_only" in bounds:
            out["read_only"] = bool(bounds["read_only"])
        if "budget_caps" in bounds:
            out["budget_caps"] = dict(bounds["budget_caps"])
        if "time_window" in bounds:
            out["time_window"] = dict(bounds["time_window"])
        return out
    raise PolicyCompileFailure("access", f"Unsupported surface_id {surface_id!r}", operation="compile_policy")


def _derive_effective_posture(
    surface_id: str,
    surface_bounds: dict[str, Any],
    *,
    declared_label: str | None,
) -> dict[str, Any]:
    """Derive effective posture strictly from bound values (shape over label)."""
    ro = surface_bounds.get("read_only")
    write_permitting = ro is False
    mutating_in_allowlist: list[str] = []
    effective_allowed_tools: list[str] = []
    deny_all = False

    if surface_id == "kuku_mcp_gateway":
        allow = list(surface_bounds.get("allowed_tools") or [])
        denied = list(surface_bounds.get("denied_tool_verbs") or [])
        for tool in allow:
            is_mut = is_mutating_tool_name(tool)
            is_den = is_tool_denied_by_verbs(tool, denied)
            if is_mut:
                mutating_in_allowlist.append(tool)
            if is_den:
                continue
            if ro is True and is_mut:
                continue
            effective_allowed_tools.append(tool)
        deny_all = len(effective_allowed_tools) == 0
        if deny_all:
            posture_verdict = "deny_all"
        elif write_permitting:
            posture_verdict = "write_permitting"
        else:
            posture_verdict = "read_only_allowlisted"
    elif surface_id == "model_gateway":
        eps = list(surface_bounds.get("allowed_endpoints") or [])
        deny_all = len(eps) == 0
        if deny_all:
            posture_verdict = "deny_all"
        elif write_permitting:
            posture_verdict = "write_permitting"
        else:
            posture_verdict = "read_only_bounded"
    else:
        if write_permitting:
            posture_verdict = "write_permitting"
        else:
            posture_verdict = "read_only_bounded"

    label_warnings: list[str] = []
    label_contradicts_shape = False
    if declared_label and _RESTRICTIVE_LABEL_RX.search(declared_label):
        if write_permitting:
            label_contradicts_shape = True
            label_warnings.append(
                f"label {declared_label!r} suggests restrictive/read-only posture but compiled bounds permit writes (read_only=false)"
            )
        if mutating_in_allowlist and not deny_all and write_permitting:
            label_warnings.append(
                f"mutating tool(s) {mutating_in_allowlist} allowed under label {declared_label!r}"
            )

    tw_bound = surface_bounds.get("time_window")
    if isinstance(tw_bound, Mapping):
        tw_shape = tw_bound.get("derived_shape") or {}
        if tw_shape.get("unrestricted_by_shape") is True and declared_label and _RESTRICTIVE_LABEL_RX.search(declared_label):
            label_contradicts_shape = True
            label_warnings.append(
                f"label {declared_label!r} suggests restrictive schedule but time_window covers 24x7 (unrestricted_by_shape)"
            )

    out: dict[str, Any] = {
        "deny_all": deny_all,
        "write_permitting": write_permitting,
        "posture_verdict": posture_verdict,
        "declared_label": declared_label,
        "label_contradicts_shape": label_contradicts_shape,
        "label_shape_warnings": label_warnings,
    }
    if isinstance(tw_bound, Mapping):
        tw_shape = tw_bound.get("derived_shape") or {}
        out["time_window_unrestricted_by_shape"] = bool(tw_shape.get("unrestricted_by_shape", False))
        out["time_window_bound_hash"] = tw_bound.get("bound_hash")
    if surface_id == "kuku_mcp_gateway":
        out["effective_allowed_tools"] = effective_allowed_tools
        out["mutating_tools_in_allowlist"] = mutating_in_allowlist
    return out


def _compute_record_seal(artifact_body: Mapping[str, Any]) -> str:
    body = {k: v for k, v in artifact_body.items() if k != "record_seal"}
    return POLICY_RECORD_SEAL_PREFIX + sha256_hex(canonical_policy_json(body))


def _compute_drift_report_seal(report_body: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report_body.items() if k != "report_seal"}
    return POLICY_DRIFT_SEAL_PREFIX + sha256_hex(canonical_policy_json(body))


def compile_policy_for_surface(
    source: Any,
    surface_id: str,
    *,
    compiled_at_utc: str | None = None,
) -> dict[str, Any]:
    """Deterministically compile a policy source for one target surface with a surface-bound canonical hash.

    No bypass/drift/permissive compile options exist.
    """
    canonical_source = validate_policy_source(source, operation="compile_policy_for_surface")
    if not isinstance(surface_id, str) or surface_id not in SUPPORTED_SURFACES:
        raise PolicyCompileFailure("access", f"Unsupported surface_id {surface_id!r}", operation="compile_policy_for_surface")
    if surface_id not in canonical_source["surfaces"]:
        raise PolicyCompileFailure(
            "access",
            f"Surface {surface_id!r} is not declared in policy source surfaces {canonical_source['surfaces']}",
            operation="compile_policy_for_surface",
        )

    source_issued_str = canonical_source.get("issued_at_utc")
    source_issued_dt: datetime | None = None
    if source_issued_str is not None:
        source_issued_dt, source_issued_str = _parse_iso_utc_strict(
            source_issued_str,
            field_name="source.issued_at_utc",
            operation="compile_policy_for_surface",
        )

    compiled_str: str | None = None
    if compiled_at_utc is not None:
        compiled_dt, compiled_str = _parse_iso_utc_strict(
            compiled_at_utc,
            field_name="compiled_at_utc",
            operation="compile_policy_for_surface",
        )
        if source_issued_dt is not None and compiled_dt < source_issued_dt:
            raise PolicyCompileFailure(
                "integrity",
                f"compiled_at_utc ({compiled_str}) is older than source issued_at_utc ({source_issued_str})",
                operation="compile_policy_for_surface",
                integrity_check="stale_compile_timestamp",
            )
    else:
        compiled_str = source_issued_str

    source_canonical_sha256 = sha256_hex(canonical_policy_json(canonical_source))
    surface_bounds = _project_surface_bounds(canonical_source, surface_id)
    effective_posture = _derive_effective_posture(
        surface_id,
        surface_bounds,
        declared_label=canonical_source.get("label"),
    )

    canonical_payload = {
        "schema": COMPILED_POLICY_PAYLOAD_SCHEMA,
        "source_identity": {
            "policy_id": canonical_source["policy_id"],
            "policy_version": canonical_source["policy_version"],
            "source_canonical_sha256": source_canonical_sha256,
        },
        "surface_id": surface_id,
        "surface_bounds": surface_bounds,
        "effective_posture": effective_posture,
    }
    canonical_form = canonical_policy_json(canonical_payload)
    canonical_hash = sha256_hex(canonical_form)
    policy_seal = POLICY_SEAL_PREFIX + canonical_hash

    artifact: dict[str, Any] = {
        "schema": COMPILED_POLICY_SCHEMA,
        "policy_id": canonical_source["policy_id"],
        "policy_version": canonical_source["policy_version"],
        "surface_id": surface_id,
        "source_canonical_sha256": source_canonical_sha256,
        "source_issued_at_utc": source_issued_str,
        "compiled_at_utc": compiled_str,
        "canonical_payload": _to_plain_json_value(canonical_payload),
        "canonical_hash": canonical_hash,
        "policy_seal": policy_seal,
        "absence_claimable": False,
    }
    artifact["record_seal"] = _compute_record_seal(artifact)
    return artifact


def compile_policy_bundle(
    source: Any,
    *,
    compiled_at_utc: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Compile a policy source deterministically for every declared surface."""
    canonical_source = validate_policy_source(source, operation="compile_policy_bundle")
    return {
        sid: compile_policy_for_surface(canonical_source, sid, compiled_at_utc=compiled_at_utc)
        for sid in canonical_source["surfaces"]
    }


def _validate_hex64_hash_or_seal(raw: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(raw, str):
        raise PolicyCompileFailure("integrity", f"{field_name} must be a lowercase 64-hex string (or polc: seal)", operation=operation)
    if raw.startswith(POLICY_SEAL_PREFIX):
        hex_part = raw[len(POLICY_SEAL_PREFIX) :]
    else:
        hex_part = raw
    if not _HEX64_LOWER_RX.fullmatch(hex_part):
        raise PolicyCompileFailure(
            "integrity",
            f"{field_name} invalid hash format (must be exact 64 lowercase hex chars, no truncation/uppercase)",
            operation=operation,
            integrity_check="invalid_hash_format",
        )
    return hex_part


def _validate_artifact_bounds_and_posture(payload: Mapping[str, Any], expected_surface_id: str, *, operation: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if payload.get("schema") != COMPILED_POLICY_PAYLOAD_SCHEMA:
        raise PolicyCompileFailure("integrity", f"Unexpected canonical_payload schema {payload.get('schema')!r}", operation=operation)
    if payload.get("surface_id") != expected_surface_id:
        raise PolicyCompileFailure(
            "integrity",
            f"Compiled policy surface mismatch: payload is for {payload.get('surface_id')!r}, expected {expected_surface_id!r}",
            operation=operation,
            integrity_check="cross_surface_hash_mismatch",
        )
    src_id = payload.get("source_identity")
    if not isinstance(src_id, Mapping):
        raise PolicyCompileFailure("integrity", "canonical_payload.source_identity must be an object", operation=operation)
    s_hash = src_id.get("source_canonical_sha256")
    if not isinstance(s_hash, str) or not _HEX64_LOWER_RX.fullmatch(s_hash):
        raise PolicyCompileFailure("integrity", "Invalid source_canonical_sha256 in canonical_payload", operation=operation)

    sb = payload.get("surface_bounds")
    if not isinstance(sb, Mapping) or len(sb) == 0:
        raise PolicyCompileFailure("integrity", "canonical_payload.surface_bounds must be a non-empty object", operation=operation)
    posture = payload.get("effective_posture")
    if not isinstance(posture, Mapping):
        raise PolicyCompileFailure("integrity", "canonical_payload.effective_posture must be an object", operation=operation)

    # Re-validate bound keys and types according to surface schema to catch tampered payloads.
    synthetic_bounds: dict[str, Any] = {}
    if expected_surface_id == "kuku_mcp_gateway":
        allowed_sb = {"read_only", "allowed_modes", "allowed_tools", "denied_tool_verbs", "network_bounds", "time_window"}
        unk = sorted(k for k in sb if k not in allowed_sb)
        if unk:
            raise PolicyCompileFailure("integrity", f"Unknown key(s) in kuku_mcp_gateway surface_bounds: {unk}", operation=operation)
        for req_k in ("read_only", "allowed_modes", "allowed_tools", "denied_tool_verbs"):
            if req_k not in sb:
                raise PolicyCompileFailure("integrity", f"Missing required kuku_mcp_gateway bound {req_k!r}", operation=operation)
        synthetic_bounds["read_only"] = sb["read_only"]
        synthetic_bounds["allowed_tools"] = sb["allowed_tools"]
        synthetic_bounds["denied_tool_verbs"] = sb["denied_tool_verbs"]
        if "network_bounds" in sb:
            synthetic_bounds["network_bounds"] = sb["network_bounds"]
        if "time_window" in sb:
            synthetic_bounds["time_window"] = sb["time_window"]
        validated_b = _validate_bounds(synthetic_bounds, operation=operation)
        exp_modes = ["view"] if validated_b["read_only"] else ["view", "background", "operate"]
        if list(sb["allowed_modes"]) != exp_modes:
            raise PolicyCompileFailure("integrity", "kuku_mcp_gateway allowed_modes contradicts read_only bound", operation=operation)
        rebuilt_sb = {
            "read_only": validated_b["read_only"],
            "allowed_modes": exp_modes,
            "allowed_tools": validated_b["allowed_tools"],
            "denied_tool_verbs": validated_b["denied_tool_verbs"],
        }
        if "network_bounds" in validated_b:
            rebuilt_sb["network_bounds"] = validated_b["network_bounds"]
        if "time_window" in validated_b:
            rebuilt_sb["time_window"] = validated_b["time_window"]
    elif expected_surface_id == "model_gateway":
        allowed_sb = {"allowed_endpoints", "read_only", "step_limits", "budget_caps", "network_bounds", "time_window"}
        unk = sorted(k for k in sb if k not in allowed_sb)
        if unk:
            raise PolicyCompileFailure("integrity", f"Unknown key(s) in model_gateway surface_bounds: {unk}", operation=operation)
        if "allowed_endpoints" not in sb:
            raise PolicyCompileFailure("integrity", "Missing required model_gateway bound 'allowed_endpoints'", operation=operation)
        for k, v in sb.items():
            synthetic_bounds[k] = v
        rebuilt_sb = _validate_bounds(synthetic_bounds, operation=operation)
    elif expected_surface_id == "step_budget_governor":
        allowed_sb = {"step_limits", "read_only", "budget_caps", "time_window"}
        unk = sorted(k for k in sb if k not in allowed_sb)
        if unk:
            raise PolicyCompileFailure("integrity", f"Unknown key(s) in step_budget_governor surface_bounds: {unk}", operation=operation)
        if "step_limits" not in sb:
            raise PolicyCompileFailure("integrity", "Missing required step_budget_governor bound 'step_limits'", operation=operation)
        for k, v in sb.items():
            synthetic_bounds[k] = v
        rebuilt_sb = _validate_bounds(synthetic_bounds, operation=operation)
    else:
        raise PolicyCompileFailure("access", f"Unsupported surface_id {expected_surface_id!r}", operation=operation)

    declared_label = posture.get("declared_label")
    if declared_label is not None:
        declared_label = _normalize_metadata_str(declared_label, field_name="effective_posture.declared_label", operation=operation)
    rederived_posture = _derive_effective_posture(expected_surface_id, rebuilt_sb, declared_label=declared_label)
    if canonical_policy_json(posture) != canonical_policy_json(rederived_posture):
        raise PolicyCompileFailure(
            "integrity",
            "effective_posture contradicts re-derived posture from surface_bounds",
            operation=operation,
            integrity_check="posture_mismatch",
        )
    return _to_plain_json_value(rebuilt_sb), rederived_posture


def verify_compiled_policy(
    artifact: Any,
    *,
    expected_surface_id: str,
    policy_source: Any | None = None,
    expected_policy_hash: str | None = None,
    as_of_utc: str | None = None,
    max_compile_age_seconds: int | None = None,
    operation: str = "verify_compiled_policy",
) -> dict[str, Any]:
    """Verify a compiled policy artifact fail-closed against hash, surface, timestamps, and source.

    Independently re-derives canonical JSON, canonical hash, effective posture, and (when
    ``policy_source`` is supplied) the full compiled artifact from source. Rejects any
    disagreement including re-sealed artifacts.
    """
    if not isinstance(expected_surface_id, str) or expected_surface_id not in SUPPORTED_SURFACES:
        raise PolicyCompileFailure("access", f"Unsupported expected_surface_id {expected_surface_id!r}", operation=operation)
    if not isinstance(artifact, Mapping) or len(artifact) == 0:
        raise PolicyCompileFailure("integrity", "Missing or non-object compiled policy artifact", operation=operation, integrity_check="missing_artifact")

    unknown = sorted(k for k in artifact if k not in _KNOWN_ARTIFACT_KEYS)
    if unknown:
        raise PolicyCompileFailure("access", f"Unknown key(s) in compiled policy artifact rejected: {unknown}", operation=operation)

    if artifact.get("schema") != COMPILED_POLICY_SCHEMA:
        raise PolicyCompileFailure("integrity", f"Unexpected compiled policy schema {artifact.get('schema')!r}", operation=operation)
    if artifact.get("absence_claimable") is not False:
        raise PolicyCompileFailure("integrity", "Compiled policy absence_claimable must be strict false", operation=operation)

    art_surface = artifact.get("surface_id")
    if art_surface != expected_surface_id:
        raise PolicyCompileFailure(
            "integrity",
            f"Compiled policy surface mismatch: artifact is for {art_surface!r}, expected {expected_surface_id!r}",
            operation=operation,
            integrity_check="cross_surface_hash_mismatch",
        )

    canonical_hash = artifact.get("canonical_hash")
    if not isinstance(canonical_hash, str) or not _HEX64_LOWER_RX.fullmatch(canonical_hash):
        raise PolicyCompileFailure(
            "integrity",
            "Missing or invalid canonical_hash (must be exact 64 lowercase hex chars)",
            operation=operation,
            integrity_check="invalid_canonical_hash",
        )
    policy_seal = artifact.get("policy_seal")
    expected_policy_seal = POLICY_SEAL_PREFIX + canonical_hash
    if not isinstance(policy_seal, str) or not hmac.compare_digest(policy_seal, expected_policy_seal):
        raise PolicyCompileFailure("integrity", "policy_seal mismatch against canonical_hash", operation=operation, integrity_check="policy_seal_mismatch")

    record_seal = artifact.get("record_seal")
    if not isinstance(record_seal, str) or not record_seal.startswith(POLICY_RECORD_SEAL_PREFIX):
        raise PolicyCompileFailure("integrity", "Missing or malformed record_seal", operation=operation, integrity_check="missing_record_seal")
    expected_record_seal = _compute_record_seal(artifact)
    if not hmac.compare_digest(record_seal, expected_record_seal):
        raise PolicyCompileFailure("integrity", "record_seal mismatch — artifact tampered", operation=operation, integrity_check="record_seal_mismatch")

    payload = artifact.get("canonical_payload")
    if not isinstance(payload, Mapping):
        raise PolicyCompileFailure("integrity", "Missing canonical_payload object", operation=operation)
    recomputed_hash = sha256_hex(canonical_policy_json(payload))
    if not hmac.compare_digest(recomputed_hash, canonical_hash):
        raise PolicyCompileFailure(
            "integrity",
            "canonical_hash does not match SHA-256 of canonical_payload (non-canonical or tampered artifact)",
            operation=operation,
            integrity_check="canonical_hash_mismatch",
        )

    surface_bounds, posture = _validate_artifact_bounds_and_posture(payload, expected_surface_id, operation=operation)
    src_id = payload["source_identity"]
    if artifact.get("policy_id") != src_id.get("policy_id") or artifact.get("policy_version") != src_id.get("policy_version"):
        raise PolicyCompileFailure("integrity", "Artifact policy_id/policy_version disagrees with canonical_payload", operation=operation)
    if artifact.get("source_canonical_sha256") != src_id.get("source_canonical_sha256"):
        raise PolicyCompileFailure("integrity", "Artifact source_canonical_sha256 disagrees with canonical_payload", operation=operation)

    # Timestamp checks: stale compile & future-dated compile record.
    src_issued_raw = artifact.get("source_issued_at_utc")
    compiled_raw = artifact.get("compiled_at_utc")
    src_issued_dt: datetime | None = None
    compiled_dt: datetime | None = None
    if src_issued_raw is not None:
        src_issued_dt, _ = _parse_iso_utc_strict(src_issued_raw, field_name="artifact.source_issued_at_utc", operation=operation)
    if compiled_raw is not None:
        compiled_dt, _ = _parse_iso_utc_strict(compiled_raw, field_name="artifact.compiled_at_utc", operation=operation)
    if src_issued_dt is not None and compiled_dt is not None and compiled_dt < src_issued_dt:
        raise PolicyCompileFailure(
            "integrity",
            "Stale compile artifact: compiled_at_utc precedes source_issued_at_utc",
            operation=operation,
            integrity_check="stale_compile_artifact",
        )

    if as_of_utc is not None:
        as_of_dt, _ = _parse_iso_utc_strict(as_of_utc, field_name="as_of_utc", operation=operation)
        if compiled_dt is not None and compiled_dt > as_of_dt:
            raise PolicyCompileFailure(
                "integrity",
                f"Future-dated compile record rejected: compiled_at_utc ({compiled_raw}) > as_of_utc ({as_of_utc})",
                operation=operation,
                integrity_check="future_dated_compile_record",
            )
        if src_issued_dt is not None and src_issued_dt > as_of_dt:
            raise PolicyCompileFailure(
                "integrity",
                f"Future-dated policy source rejected: source_issued_at_utc ({src_issued_raw}) > as_of_utc ({as_of_utc})",
                operation=operation,
                integrity_check="future_dated_source",
            )
        if max_compile_age_seconds is not None:
            age_limit = _validate_strict_int_bound(
                max_compile_age_seconds,
                field_name="max_compile_age_seconds",
                lo=1,
                hi=MAX_FRESHNESS_AGE_SECONDS,
                operation=operation,
            )
            if compiled_dt is None:
                raise PolicyCompileFailure(
                    "integrity",
                    "Missing compiled_at_utc when max_compile_age_seconds freshness floor is required",
                    operation=operation,
                    integrity_check="missing_compile_timestamp",
                )
            if (as_of_dt - compiled_dt).total_seconds() > age_limit:
                raise PolicyCompileFailure(
                    "integrity",
                    f"Compiled policy artifact expired (age > {age_limit}s)",
                    operation=operation,
                    integrity_check="expired_compile_artifact",
                )

    if expected_policy_hash is not None:
        exp_hex = _validate_hex64_hash_or_seal(expected_policy_hash, field_name="expected_policy_hash", operation=operation)
        if not hmac.compare_digest(exp_hex, canonical_hash):
            raise PolicyCompileFailure(
                "integrity",
                f"Installed policy hash mismatch: got {canonical_hash}, expected {exp_hex}",
                operation=operation,
                integrity_check="expected_hash_mismatch",
            )

    if policy_source is not None:
        rederived = compile_policy_for_surface(policy_source, expected_surface_id)
        if not hmac.compare_digest(rederived["source_canonical_sha256"], str(artifact.get("source_canonical_sha256"))):
            raise PolicyCompileFailure(
                "integrity",
                "Policy drift: installed artifact source hash does not match current policy source",
                operation=operation,
                integrity_check="source_drift",
            )
        if not hmac.compare_digest(rederived["canonical_hash"], canonical_hash):
            raise PolicyCompileFailure(
                "integrity",
                "Policy drift: installed artifact canonical_hash disagrees with re-derivation from policy source (catches re-sealed tampering)",
                operation=operation,
                integrity_check="rederivation_hash_mismatch",
            )
        if canonical_policy_json(rederived["canonical_payload"]) != canonical_policy_json(payload):
            raise PolicyCompileFailure(
                "integrity",
                "Policy drift: installed artifact payload disagrees with re-derivation from policy source",
                operation=operation,
                integrity_check="rederivation_payload_mismatch",
            )
        if rederived["source_issued_at_utc"] is not None:
            r_src_dt, _ = _parse_iso_utc_strict(rederived["source_issued_at_utc"], field_name="source.issued_at_utc", operation=operation)
            if compiled_dt is not None and compiled_dt < r_src_dt:
                raise PolicyCompileFailure(
                    "integrity",
                    "Stale compile artifact: compiled_at_utc precedes current policy source issued_at_utc",
                    operation=operation,
                    integrity_check="stale_compile_artifact",
                )

    return {
        "verified": True,
        "policy_status": "match",
        "surface_id": expected_surface_id,
        "policy_id": artifact["policy_id"],
        "policy_version": artifact["policy_version"],
        "canonical_hash": canonical_hash,
        "policy_seal": policy_seal,
        "record_seal": record_seal,
        "source_canonical_sha256": artifact["source_canonical_sha256"],
        "surface_bounds": surface_bounds,
        "effective_posture": posture,
        "absence_claimable": False,
    }


def _check_surface_config_widening(
    surface_id: str,
    compiled_bounds: Mapping[str, Any],
    surface_config: Any,
) -> list[str]:
    """Detect surface-local config overrides attempting to widen compiled bounds."""
    if surface_config is None:
        return []
    if not isinstance(surface_config, Mapping):
        return ["malformed_surface_config"]
    reasons: list[str] = []
    if surface_id == "kuku_mcp_gateway":
        if "read_only" in surface_config:
            if not _is_strict_bool(surface_config["read_only"]):
                reasons.append("invalid_surface_read_only_type")
            elif compiled_bounds.get("read_only") is True and surface_config["read_only"] is False:
                reasons.append("surface_override_widens_read_only")
        if "allowed_modes" in surface_config:
            raw_m = surface_config["allowed_modes"]
            if not isinstance(raw_m, list) or any(not isinstance(x, str) for x in raw_m):
                reasons.append("invalid_surface_allowed_modes")
            elif not set(raw_m).issubset(set(compiled_bounds.get("allowed_modes") or [])):
                reasons.append("surface_override_widens_allowed_modes")
        if "allowed_tools" in surface_config:
            raw_t = surface_config["allowed_tools"]
            if not isinstance(raw_t, list):
                reasons.append("invalid_surface_allowed_tools")
            else:
                compiled_t = set(compiled_bounds.get("allowed_tools") or [])
                try:
                    local_t = {canonicalize_tool_name(x) for x in raw_t}
                except PolicyCompileFailure:
                    reasons.append("invalid_surface_tool_name")
                else:
                    if not local_t.issubset(compiled_t):
                        reasons.append("surface_override_widens_allowed_tools")
    elif surface_id == "model_gateway":
        if "allowlist" in surface_config and surface_config["allowlist"] is not None:
            raw_ep = surface_config["allowlist"]
            if not isinstance(raw_ep, list):
                reasons.append("invalid_surface_allowlist")
            else:
                compiled_ep = set(compiled_bounds.get("allowed_endpoints") or [])
                if not set(raw_ep).issubset(compiled_ep):
                    reasons.append("surface_override_widens_allowed_endpoints")
        sb_local = surface_config.get("step_budget")
        sb_comp = compiled_bounds.get("step_limits")
        if isinstance(sb_local, Mapping) and isinstance(sb_comp, Mapping):
            if _is_strict_int(sb_local.get("max_steps")) and sb_local["max_steps"] > int(sb_comp["max_steps"]):
                reasons.append("surface_override_widens_max_steps")
    elif surface_id == "step_budget_governor":
        sb_comp = compiled_bounds.get("step_limits")
        if isinstance(sb_comp, Mapping) and "max_steps" in surface_config:
            if not _is_strict_int(surface_config["max_steps"]):
                reasons.append("invalid_surface_max_steps")
            elif surface_config["max_steps"] > int(sb_comp["max_steps"]):
                reasons.append("surface_override_widens_max_steps")
    return sorted(set(reasons))


def detect_policy_drift(
    policy_source: Any,
    installed_artifacts: Mapping[str, Any] | None,
    *,
    surface_configs: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    max_compile_age_seconds: int | None = None,
) -> dict[str, Any]:
    """Compare installed surface artifacts against compiled policy source with honest drift verdicts."""
    canonical_source = validate_policy_source(policy_source, operation="detect_policy_drift")
    source_sha = sha256_hex(canonical_policy_json(canonical_source))
    if installed_artifacts is not None and not isinstance(installed_artifacts, Mapping):
        raise PolicyCompileFailure("malformed", "installed_artifacts must be a mapping of surface_id -> artifact|null", operation="detect_policy_drift")
    artifacts_map: Mapping[str, Any] = installed_artifacts or {}
    configs_map: Mapping[str, Any] = surface_configs or {}

    all_surfaces = sorted(set(canonical_source["surfaces"]) | set(str(k) for k in artifacts_map.keys()))
    per_surface: dict[str, dict[str, Any]] = {}

    for sid in all_surfaces:
        if sid not in canonical_source["surfaces"]:
            per_surface[sid] = {
                "surface_id": sid,
                "policy_status": "drift",
                "match": False,
                "fail_closed": True,
                "expected_hash": None,
                "installed_hash": None,
                "posture_verdict": "unknown",
                "label_contradicts_shape": False,
                "reasons": ["undeclared_surface_artifact"],
                "absence_claimable": False,
            }
            continue

        expected_art = compile_policy_for_surface(canonical_source, sid)
        installed_art = artifacts_map.get(sid)
        if installed_art is None:
            per_surface[sid] = {
                "surface_id": sid,
                "policy_status": "unknown",
                "match": False,
                "fail_closed": True,
                "expected_hash": expected_art["canonical_hash"],
                "installed_hash": None,
                "posture_verdict": expected_art["canonical_payload"]["effective_posture"]["posture_verdict"],
                "label_contradicts_shape": bool(expected_art["canonical_payload"]["effective_posture"]["label_contradicts_shape"]),
                "reasons": ["missing_compiled_artifact"],
                "absence_claimable": False,
            }
            continue

        installed_hash = installed_art.get("canonical_hash") if isinstance(installed_art, Mapping) else None
        if not isinstance(installed_hash, str):
            installed_hash = None
        try:
            verified = verify_compiled_policy(
                installed_art,
                expected_surface_id=sid,
                policy_source=canonical_source,
                as_of_utc=as_of_utc,
                max_compile_age_seconds=max_compile_age_seconds,
                operation="detect_policy_drift",
            )
            widening_reasons = _check_surface_config_widening(
                sid,
                verified["surface_bounds"],
                configs_map.get(sid),
            )
            if widening_reasons:
                per_surface[sid] = {
                    "surface_id": sid,
                    "policy_status": "drift",
                    "match": False,
                    "fail_closed": True,
                    "expected_hash": expected_art["canonical_hash"],
                    "installed_hash": verified["canonical_hash"],
                    "posture_verdict": verified["effective_posture"]["posture_verdict"],
                    "label_contradicts_shape": bool(verified["effective_posture"]["label_contradicts_shape"]),
                    "reasons": widening_reasons,
                    "absence_claimable": False,
                }
            else:
                per_surface[sid] = {
                    "surface_id": sid,
                    "policy_status": "match",
                    "match": True,
                    "fail_closed": False,
                    "expected_hash": expected_art["canonical_hash"],
                    "installed_hash": verified["canonical_hash"],
                    "posture_verdict": verified["effective_posture"]["posture_verdict"],
                    "label_contradicts_shape": bool(verified["effective_posture"]["label_contradicts_shape"]),
                    "reasons": [],
                    "absence_claimable": False,
                }
        except PolicyCompileFailure as exc:
            reason_code = exc.integrity_check or exc.failure_kind or "verification_failed"
            per_surface[sid] = {
                "surface_id": sid,
                "policy_status": "drift",
                "match": False,
                "fail_closed": True,
                "expected_hash": expected_art["canonical_hash"],
                "installed_hash": installed_hash,
                "posture_verdict": expected_art["canonical_payload"]["effective_posture"]["posture_verdict"],
                "label_contradicts_shape": bool(expected_art["canonical_payload"]["effective_posture"]["label_contradicts_shape"]),
                "reasons": [reason_code],
                "error_detail": exc.reason,
                "absence_claimable": False,
            }

    match_count = sum(1 for v in per_surface.values() if v["policy_status"] == "match")
    drift_count = sum(1 for v in per_surface.values() if v["policy_status"] == "drift")
    unknown_count = sum(1 for v in per_surface.values() if v["policy_status"] == "unknown")
    surface_count = len(per_surface)
    policy_consistent = surface_count > 0 and match_count == surface_count and drift_count == 0 and unknown_count == 0

    if policy_consistent:
        fleet_status = "consistent"
    elif drift_count > 0:
        fleet_status = "drift"
    elif match_count > 0 and unknown_count > 0:
        fleet_status = "partial"
    else:
        fleet_status = "unknown"

    report: dict[str, Any] = {
        "schema": POLICY_DRIFT_REPORT_SCHEMA,
        "policy_id": canonical_source["policy_id"],
        "policy_version": canonical_source["policy_version"],
        "source_canonical_sha256": source_sha,
        "as_of_utc": as_of_utc,
        "fleet_status": fleet_status,
        "policy_consistent": policy_consistent,
        "absence_claimable": False,
        "counts": {
            "surface_count": surface_count,
            "match_count": match_count,
            "drift_count": drift_count,
            "unknown_count": unknown_count,
        },
        "surfaces": per_surface,
        "wired_surfaces": sorted(WIRED_SURFACES),
        "unwired_surfaces": list(UNWIRED_SURFACES),
    }
    report["report_seal"] = _compute_drift_report_seal(report)
    return report


def verify_policy_drift_report(
    report: Any,
    *,
    policy_source: Any,
    installed_artifacts: Mapping[str, Any] | None,
    surface_configs: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    max_compile_age_seconds: int | None = None,
) -> dict[str, Any]:
    """Verify a sealed drift report by independently re-deriving every verdict, count, and seal."""
    if not isinstance(report, Mapping) or report.get("schema") != POLICY_DRIFT_REPORT_SCHEMA:
        raise PolicyCompileFailure("integrity", "Missing or unexpected policy drift report schema", operation="verify_policy_drift_report")
    if report.get("absence_claimable") is not False:
        raise PolicyCompileFailure("integrity", "Drift report absence_claimable must be strict false", operation="verify_policy_drift_report")
    seal = report.get("report_seal")
    if not isinstance(seal, str) or not seal.startswith(POLICY_DRIFT_SEAL_PREFIX):
        raise PolicyCompileFailure("integrity", "Missing or malformed drift report_seal", operation="verify_policy_drift_report")
    expected_seal = _compute_drift_report_seal(report)
    if not hmac.compare_digest(seal, expected_seal):
        raise PolicyCompileFailure("integrity", "Drift report_seal mismatch — report tampered", operation="verify_policy_drift_report", integrity_check="report_seal_mismatch")

    rederived = detect_policy_drift(
        policy_source,
        installed_artifacts,
        surface_configs=surface_configs,
        as_of_utc=as_of_utc if as_of_utc is not None else report.get("as_of_utc"),
        max_compile_age_seconds=max_compile_age_seconds,
    )
    if report.get("policy_consistent") != rederived["policy_consistent"]:
        raise PolicyCompileFailure(
            "integrity",
            f"Supplied policy_consistent={report.get('policy_consistent')!r} contradicts re-derived {rederived['policy_consistent']!r}",
            operation="verify_policy_drift_report",
            integrity_check="consistent_claim_mismatch",
        )
    if report.get("fleet_status") != rederived["fleet_status"]:
        raise PolicyCompileFailure(
            "integrity",
            f"Supplied fleet_status={report.get('fleet_status')!r} contradicts re-derived {rederived['fleet_status']!r}",
            operation="verify_policy_drift_report",
            integrity_check="fleet_status_mismatch",
        )
    if canonical_policy_json(report.get("counts")) != canonical_policy_json(rederived["counts"]):
        raise PolicyCompileFailure(
            "integrity",
            "Supplied drift report counts contradict re-derived counts",
            operation="verify_policy_drift_report",
            integrity_check="counts_mismatch",
        )
    for sid, exp_sv in rederived["surfaces"].items():
        got_sv = (report.get("surfaces") or {}).get(sid) if isinstance(report.get("surfaces"), Mapping) else None
        if not isinstance(got_sv, Mapping):
            raise PolicyCompileFailure("integrity", f"Drift report missing surface {sid!r}", operation="verify_policy_drift_report")
        if got_sv.get("policy_status") != exp_sv["policy_status"] or got_sv.get("match") != exp_sv["match"]:
            raise PolicyCompileFailure(
                "integrity",
                f"Supplied surface verdict for {sid!r} ({got_sv.get('policy_status')!r}, match={got_sv.get('match')!r}) contradicts re-derivation ({exp_sv['policy_status']!r}, match={exp_sv['match']!r})",
                operation="verify_policy_drift_report",
                integrity_check="surface_verdict_mismatch",
            )
    if not hmac.compare_digest(seal, rederived["report_seal"]):
        raise PolicyCompileFailure(
            "integrity",
            "Drift report seal disagrees with re-derived report",
            operation="verify_policy_drift_report",
            integrity_check="rederivation_seal_mismatch",
        )
    return rederived


def evaluate_policy_compile_manifest(
    manifest: Any,
    *,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Evaluate a multi-case policy-compile & drift manifest deterministically as inert data."""
    if not isinstance(manifest, Mapping) or len(manifest) == 0:
        raise PolicyCompileFailure("malformed", "Policy compile manifest must be a non-empty JSON object", operation="evaluate_policy_compile_manifest")
    unk = sorted(k for k in manifest if k not in _KNOWN_MANIFEST_KEYS)
    if unk:
        raise PolicyCompileFailure("access", f"Unknown key(s) in policy compile manifest: {unk}", operation="evaluate_policy_compile_manifest")
    if manifest.get("schema") != POLICY_MANIFEST_SCHEMA:
        raise PolicyCompileFailure(
            "malformed",
            f"Unexpected manifest schema {manifest.get('schema')!r}; expected {POLICY_MANIFEST_SCHEMA!r}",
            operation="evaluate_policy_compile_manifest",
        )
    case_id = _normalize_metadata_str(manifest.get("case_id"), field_name="manifest.case_id", operation="evaluate_policy_compile_manifest")
    default_as_of = now_utc if now_utc is not None else manifest.get("as_of_utc")
    if default_as_of is not None:
        _, default_as_of = _parse_iso_utc_strict(default_as_of, field_name="manifest.as_of_utc", operation="evaluate_policy_compile_manifest")

    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or len(raw_cases) == 0:
        raise PolicyCompileFailure("malformed", "manifest.cases must be a non-empty list", operation="evaluate_policy_compile_manifest")

    seen_case_ids: set[str] = set()
    evaluated_cases: list[dict[str, Any]] = []
    for idx, raw_case in enumerate(raw_cases):
        if not isinstance(raw_case, Mapping):
            raise PolicyCompileFailure("malformed", f"cases[{idx}] must be an object", operation="evaluate_policy_compile_manifest")
        c_unk = sorted(k for k in raw_case if k not in _KNOWN_CASE_KEYS)
        if c_unk:
            raise PolicyCompileFailure("access", f"Unknown key(s) in cases[{idx}]: {c_unk}", operation="evaluate_policy_compile_manifest")
        cid = _normalize_metadata_str(raw_case.get("case_id"), field_name=f"cases[{idx}].case_id", operation="evaluate_policy_compile_manifest")
        if cid in seen_case_ids:
            raise PolicyCompileFailure("conflict", f"Duplicate case_id {cid!r} in manifest", operation="evaluate_policy_compile_manifest")
        seen_case_ids.add(cid)

        src = raw_case.get("policy_source")
        case_as_of = raw_case.get("as_of_utc") if "as_of_utc" in raw_case else default_as_of
        if "installed_artifacts" in raw_case:
            artifacts = raw_case["installed_artifacts"]
        else:
            artifacts = compile_policy_bundle(src, compiled_at_utc=raw_case.get("compile_at_utc"))

        drift = detect_policy_drift(
            src,
            artifacts,
            surface_configs=raw_case.get("surface_configs"),
            as_of_utc=case_as_of,
            max_compile_age_seconds=raw_case.get("max_compile_age_seconds"),
        )
        entry: dict[str, Any] = {
            "case_id": cid,
            "description": _normalize_metadata_str(raw_case["description"], field_name=f"cases[{idx}].description", allow_empty=True)
            if "description" in raw_case and raw_case["description"] is not None
            else "",
            "policy_id": drift["policy_id"],
            "policy_version": drift["policy_version"],
            "source_canonical_sha256": drift["source_canonical_sha256"],
            "fleet_status": drift["fleet_status"],
            "policy_consistent": drift["policy_consistent"],
            "absence_claimable": False,
            "counts": drift["counts"],
            "surfaces": drift["surfaces"],
            "report_seal": drift["report_seal"],
            "drift_report": drift,
        }
        if "compare_source" in raw_case and raw_case["compare_source"] is not None:
            comp_bundle = compile_policy_bundle(raw_case["compare_source"], compiled_at_utc=raw_case.get("compile_at_utc"))
            base_bundle = compile_policy_bundle(src, compiled_at_utc=raw_case.get("compile_at_utc"))
            entry["compare_hashes_identical"] = (
                {k: v["canonical_hash"] for k, v in comp_bundle.items()}
                == {k: v["canonical_hash"] for k, v in base_bundle.items()}
            )
        evaluated_cases.append(entry)

    total_surfaces = sum(c["counts"]["surface_count"] for c in evaluated_cases)
    total_match = sum(c["counts"]["match_count"] for c in evaluated_cases)
    total_drift = sum(c["counts"]["drift_count"] for c in evaluated_cases)
    total_unknown = sum(c["counts"]["unknown_count"] for c in evaluated_cases)
    fleet_consistent = total_surfaces > 0 and total_match == total_surfaces and total_drift == 0 and total_unknown == 0

    if fleet_consistent:
        overall_status = "consistent"
    elif total_drift > 0:
        overall_status = "drift"
    elif total_match > 0 and total_unknown > 0:
        overall_status = "partial"
    else:
        overall_status = "unknown"

    return {
        "schema": "compose_core.policy_compile_evaluation/1",
        "case_id": case_id,
        "as_of_utc": default_as_of,
        "status": overall_status,
        "policy_consistent": fleet_consistent,
        "absence_claimable": False,
        "counts": {
            "case_count": len(evaluated_cases),
            "surface_count": total_surfaces,
            "match_count": total_match,
            "drift_count": total_drift,
            "unknown_count": total_unknown,
        },
        "covered_bound_kinds": sorted(COVERED_BOUND_KINDS),
        "wired_surfaces": sorted(WIRED_SURFACES),
        "unwired_surfaces": list(UNWIRED_SURFACES),
        "cases": evaluated_cases,
        "limitations": list(POLICY_COMPILE_LIMITATIONS),
    }
