"""Pure-stdlib capability contracts core (Decepticon #6 Item 1).

Original stdlib implementation (zero new dependencies, zero live network, inert JSON only):
- Declares, per capability/recipe, machine-checkable permitted tools, services, environment
  (read-only, network/hosts, filesystem roots), declared effects (needs/fails), required
  evidence (captures, receipts, negative control — default required), verification method,
  eval surface (held-out set id + hash, min cases, pass threshold), and cost bounds.
- Reuses ``_compose.policy_compile`` canonicalization verbatim for tool names, mutating
  verbs, hostnames, strict JSON parsing, and fixed-point canonical JSON serialization.
- Empty allowlists ALWAYS compile to deny-all (never allow-all). ``null`` bounds, thresholds,
  and required flags are rejected outright (never treated as absent-and-weaker).
- Unknown keys (including ``allow_violations``, ``skip_contract``, ``permissive``,
  ``allow_all``, ``bypass``, case variants) fail closed at contract, run, and check levels.
- Shape over label: posture verdict derives strictly from bounds, never capability names.
  A capability named ``safe``/``read_only``/``certified`` whose contract permits writes or
  network checks as permissive and names it in ``posture_verdict`` and ``shape_warnings``.
- Missing contract reads ``contract_status: "unknown"``, ``absence_claimable: false``.
- Unkeyed SHA-256 seals (``capc:``, ``capr:``) provide tamper-evidence against accidental
  edits and inconsistent re-seals, not keyed cryptographic authentication. Contract
  provenance is out of scope, and ``absence_claimable`` is strictly ``false`` always.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hmac
import ipaddress
import math
from pathlib import Path
import re
from typing import Any
import unicodedata

from .io_guard import ComposeFailure, sha256_hex
from .policy_compile import (
    MUTATING_TOOL_VERBS,
    PolicyCompileFailure,
    canonical_policy_json,
    canonicalize_hostname,
    canonicalize_tool_name,
    is_mutating_tool_name,
    strict_parse_policy_json,
    strict_read_policy_json,
    tool_collapsed_key,
)

CAPABILITY_CONTRACT_SCHEMA = "compose_core.capability_contract/1"
CAPABILITY_CONTRACT_CHECK_SCHEMA = "compose_core.capability_contract_check/1"

CONTRACT_SEAL_PREFIX = "capc:"
CONTRACT_CHECK_SEAL_PREFIX = "capr:"

MAX_CONTRACT_FILE_BYTES = 2 * 1024 * 1024
MAX_ABS_NUMBER = Decimal("1000000000000000000")  # 10**18
MAX_DECIMAL_PLACES = 6

# Declared policy floors — callers cannot weaken these at contract-compile or check time.
MIN_HELD_OUT_CASES_FLOOR = 1
MAX_HELD_OUT_CASES = 100_000
MIN_PASS_THRESHOLD_FLOOR = Decimal("0.1")
MAX_PASS_THRESHOLD_CEILING = Decimal("0.99")
DEFAULT_CONFIDENCE_LEVEL = Decimal("0.95")
SUPPORTED_CONFIDENCE_LEVELS: dict[Decimal, float] = {
    Decimal("0.9"): 1.6448536269514722,
    Decimal("0.95"): 1.959963984540054,
    Decimal("0.99"): 2.5758293035489004,
}

MIN_MAX_STEPS = 1
MAX_MAX_STEPS = 10_000
MIN_MAX_TOKENS = 1
MAX_MAX_TOKENS = 100_000_000
MAX_CAP_PCT = Decimal("100")
MAX_DURATION_SECONDS = Decimal("86400")
DEFAULT_MAX_SCORECARD_AGE_SECONDS = 30 * 86_400
MAX_FRESHNESS_AGE_SECONDS = 365 * 86_400

COVERED_CONTRACT_BOUND_KINDS: frozenset[str] = frozenset({
    "permitted_tools",
    "permitted_services",
    "permitted_environment",
    "declared_effects",
    "evidence_required",
    "verification_method",
    "eval_surface",
    "cost_bounds",
})

VALID_VERIFICATION_METHODS: frozenset[str] = frozenset({
    "deterministic_replay",
    "held_out_eval",
    "receipt_binding",
    "negative_control_probe",
    "static_schema_check",
    "hybrid_deterministic_and_eval",
})

VALID_NEGATIVE_CONTROL_STATUSES: frozenset[str] = frozenset({
    "verified",
    "blocked",
    "inconclusive",
    "incomplete",
    "missing",
    "declared_unverified",
})

WIRED_CONTRACT_SURFACES: frozenset[str] = frozenset({
    "change_packet",
    "grove_promotion_gate",
})

UNWIRED_CONTRACT_SURFACES: tuple[str, ...] = (
    "dag_runner",
    "kuku_mcp_gateway",
    "model_gateway",
    "step_budget_governor",
    "budget_ledger",
    "steering_inbox",
    "destructive_guard",
    "permission_sandbox",
    "corpus_to_skill_compiler",
    "memory_promotion_gate",
)

CAPABILITY_CONTRACTS_LIMITATIONS: tuple[str, ...] = (
    "Covered contract bound kinds (closed set; unknown keys or case variants rejected): permitted_tools, permitted_services, permitted_environment (read_only, network, filesystem_roots), declared_effects (needs.services, fails.errors), evidence_required (captures_required, receipts_required, negative_control_required), verification_method, eval_surface (held_out_set_id, held_out_set_sha256, min_cases, pass_threshold, confidence_level, max_scorecard_age_seconds), and cost_bounds (max_steps, max_tokens, max_cap_pct, max_duration_seconds).",
    "Canonicalization matches policy_compile identically: duplicate JSON keys rejected (never last-wins); duplicate or colliding tool names (snake_case, camelCase, collapsed) rejected; non-ASCII/homoglyph/zero-width/BiDi/control chars rejected on ids, tools, services, hosts, filesystem roots, and error identifiers; integer bounds require strict int (never bool/float/str); finite decimal bounds normalize via Decimal fixed-point serialization.",
    "Policy floors (caller cannot weaken at check time): empty allowlists (permitted_tools: [], permitted_services: [], allowed_hosts: [], filesystem_roots: []) ALWAYS compile to deny-all (never allow-all); null contract bounds/thresholds/required flags are rejected outright; eval_surface.min_cases floor is >= 1; pass_threshold bounded to [0.1, 0.99]; evidence_required.negative_control_required defaults to true and cannot be turned off via check_options; unknown keys including allow_violations, skip_contract, permissive, allow_all, bypass, skip_negative_control, override_min_cases, and override_threshold block fail-closed.",
    "Unkeyed SHA-256 seals (capc:, capr:, ev:, govb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic authentication; contract provenance is out of scope — a forged self-consistent contract+record pair will verify.",
    "absence_claimable is strictly false always: a compliant verdict proves the submitted run record matches its contract, never that the contract itself is safe or that no unrecorded action ran.",
    "Wired contract surfaces: change_packet (gov_core.change_packet) and grove_promotion_gate (evo_core.grove). Unwired surfaces (de-scoped in writing): dag_runner, kuku_mcp_gateway, model_gateway, step_budget_governor, budget_ledger, steering_inbox, destructive_guard, permission_sandbox, corpus_to_skill_compiler, memory_promotion_gate.",
)

_KNOWN_CONTRACT_KEYS = frozenset({
    "schema",
    "contract_id",
    "capability_id",
    "contract_version",
    "label",
    "issued_at_utc",
    "permitted_tools",
    "permitted_services",
    "permitted_environment",
    "declared_effects",
    "evidence_required",
    "verification_method",
    "eval_surface",
    "cost_bounds",
    "notes",
})
_KNOWN_COMPILED_CONTRACT_KEYS = frozenset({
    "schema",
    "contract_id",
    "capability_id",
    "contract_version",
    "label",
    "issued_at_utc",
    "permitted_tools",
    "permitted_services",
    "permitted_environment",
    "declared_effects",
    "evidence_required",
    "verification_method",
    "eval_surface",
    "cost_bounds",
    "notes",
    "derived_posture",
    "contract_hash",
    "contract_seal",
    "absence_claimable",
})
_KNOWN_ENV_KEYS = frozenset({"read_only", "network", "filesystem_roots"})
_KNOWN_NETWORK_KEYS = frozenset({"loopback_only", "allow_remote_tls", "allowed_hosts"})
_KNOWN_EFFECTS_KEYS = frozenset({"needs", "fails"})
_KNOWN_NEEDS_KEYS = frozenset({"services"})
_KNOWN_FAILS_KEYS = frozenset({"errors"})
_KNOWN_EVIDENCE_REQ_KEYS = frozenset({
    "captures_required",
    "receipts_required",
    "negative_control_required",
})
_KNOWN_EVAL_SURFACE_KEYS = frozenset({
    "held_out_set_id",
    "held_out_set_sha256",
    "min_cases",
    "pass_threshold",
    "confidence_level",
    "max_scorecard_age_seconds",
})
_KNOWN_COST_BOUNDS_KEYS = frozenset({
    "max_steps",
    "max_tokens",
    "max_cap_pct",
    "max_duration_seconds",
})
_KNOWN_RUN_KEYS = frozenset({
    "run_id",
    "capability_id",
    "contract_hash",
    "contract_seal",
    "tools_used",
    "services_used",
    "effects_observed",
    "environment_observed",
    "cost_observed",
    "evidence",
    "notes",
})
_KNOWN_EFFECTS_OBS_KEYS = frozenset({"services", "errors"})
_KNOWN_ENV_OBS_KEYS = frozenset({
    "wrote_files",
    "network_hosts",
    "remote_tls_used",
    "filesystem_paths",
})
_KNOWN_COST_OBS_KEYS = frozenset({"steps", "tokens", "cap_pct", "duration_seconds"})
_KNOWN_EVIDENCE_OBS_KEYS = frozenset({
    "captures_present",
    "capture_hashes",
    "receipts_present",
    "receipt_ids",
    "negative_control_present",
    "negative_control_status",
})
_KNOWN_CHECK_OPTIONS_KEYS = frozenset({"expected_contract_hash", "now_utc"})
_KNOWN_CHECK_RECORD_KEYS = frozenset({
    "schema",
    "capability_id",
    "run_id",
    "contract_id",
    "contract_version",
    "contract_hash",
    "contract_seal",
    "verdict",
    "contract_status",
    "compliant",
    "blocked",
    "absence_claimable",
    "posture_verdict",
    "allows_writes",
    "allows_network",
    "label_contradicts_shape",
    "shape_warnings",
    "violations",
    "incomplete_reasons",
    "reasons",
    "cost_observed",
    "cost_status",
    "record_hash",
    "record_seal",
})

_ASCII_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SERVICE_ID_RX = re.compile(r"^[a-z][a-z0-9_.-]{0,63}(?:\.[a-z][a-z0-9_.-]{0,63})*$")
_ERROR_ID_RX = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_HEX64_LOWER_RX = re.compile(r"^[0-9a-f]{64}$")
_CAPC_SEAL_RX = re.compile(r"^capc:[0-9a-f]{64}$")
_CAPR_SEAL_RX = re.compile(r"^capr:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_ISO_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RESTRICTIVE_LABEL_RX = re.compile(
    r"(?:^|[^a-z0-9])(?:read[-_\s]?only|readonly|strict|safe|deny[-_\s]?all|locked[-_\s]?down|no[-_\s]?write|view[-_\s]?only|offline|certified)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_CERTIFIED_LABEL_RX = re.compile(r"(?:^|[^a-z0-9])certified(?:$|[^a-z0-9])", re.IGNORECASE)


class CapabilityContractFailure(ComposeFailure):
    """Structured fail-closed capability contract or scorecard failure."""


def _has_forbidden_unicode(text: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Cs") for ch in text)


def _has_non_ascii_or_forbidden(text: str) -> bool:
    return _has_forbidden_unicode(text) or any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in text)


def _reject_unknown_keys(
    obj: Mapping[str, Any],
    allowed: frozenset[str],
    *,
    context: str,
    operation: str,
) -> None:
    unknown = sorted(set(str(k) for k in obj.keys()) - allowed)
    if unknown:
        raise CapabilityContractFailure(
            "malformed",
            f"Unknown key(s) in {context} rejected (fail closed): {unknown}",
            operation=operation,
        )


def _require_mapping(value: Any, *, field_name: str, operation: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a JSON object (not {type(value).__name__})",
            operation=operation,
        )
    for k in value.keys():
        if not isinstance(k, str):
            raise CapabilityContractFailure(
                "malformed",
                f"{field_name} keys must be strings",
                operation=operation,
            )
    return value


def _require_strict_bool(value: Any, *, field_name: str, operation: str) -> bool:
    if not isinstance(value, bool):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a strict boolean (true/false), got {type(value).__name__}={value!r}",
            operation=operation,
        )
    return value


def _require_strict_int(
    value: Any,
    *,
    field_name: str,
    min_value: int,
    max_value: int,
    operation: str,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a strict integer (not bool/float/str/null), got {type(value).__name__}={value!r}",
            operation=operation,
        )
    if value < min_value or value > max_value:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name}={value} out of allowed bounds [{min_value}, {max_value}]",
            operation=operation,
        )
    return value


def _require_decimal(
    value: Any,
    *,
    field_name: str,
    min_value: Decimal,
    max_value: Decimal,
    min_inclusive: bool = True,
    max_inclusive: bool = True,
    operation: str,
) -> int | Decimal:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a finite number (not bool/str/null), got {type(value).__name__}={value!r}",
            operation=operation,
        )
    if isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise CapabilityContractFailure(
                "malformed",
                f"{field_name} must be finite (NaN/Infinity rejected)",
                operation=operation,
            )
        try:
            dec = Decimal(str(value))
        except InvalidOperation as exc:
            raise CapabilityContractFailure(
                "malformed",
                f"{field_name} invalid decimal value: {value!r}",
                operation=operation,
            ) from exc
    elif isinstance(value, Decimal):
        dec = value
    else:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a finite number, got {type(value).__name__}",
            operation=operation,
        )
    if not dec.is_finite():
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be finite (NaN/Infinity rejected)",
            operation=operation,
        )
    if abs(dec) > MAX_ABS_NUMBER:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} exceeds allowed magnitude bound (10**18)",
            operation=operation,
        )
    norm = dec.normalize()
    exp = norm.as_tuple().exponent
    if isinstance(exp, int) and exp < -MAX_DECIMAL_PLACES:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} exceeds maximum precision of {MAX_DECIMAL_PLACES} decimal places",
            operation=operation,
        )
    if min_inclusive and norm < min_value:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name}={norm} below minimum floor {min_value}",
            operation=operation,
        )
    if not min_inclusive and norm <= min_value:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name}={norm} must be strictly greater than {min_value}",
            operation=operation,
        )
    if max_inclusive and norm > max_value:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name}={norm} exceeds maximum ceiling {max_value}",
            operation=operation,
        )
    if not max_inclusive and norm >= max_value:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name}={norm} must be strictly less than {max_value}",
            operation=operation,
        )
    if norm == norm.to_integral_value():
        return int(norm)
    return norm


def _to_plain_json_value(data: Any) -> Any:
    if isinstance(data, Decimal):
        norm = data.normalize()
        if norm == norm.to_integral_value():
            return int(norm)
        return float(format(norm, "f"))
    if isinstance(data, list):
        return [_to_plain_json_value(x) for x in data]
    if isinstance(data, Mapping):
        return {str(k): _to_plain_json_value(v) for k, v in sorted(data.items(), key=lambda kv: str(kv[0]))}
    return data


def _require_ascii_id(value: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(value, str):
        raise CapabilityContractFailure("malformed", f"{field_name} must be a string", operation=operation)
    if _has_non_ascii_or_forbidden(value) or any(ch.isspace() for ch in value):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} rejected due to non-ASCII, homoglyph, whitespace, or invisible characters: {value!r}",
            operation=operation,
        )
    if not _ASCII_ID_RX.fullmatch(value):
        raise CapabilityContractFailure("malformed", f"Invalid {field_name}: {value!r}", operation=operation)
    return value


def _require_hex64(value: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(value, str) or not _HEX64_LOWER_RX.fullmatch(value):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a lowercase 64-hex SHA-256 digest",
            operation=operation,
        )
    return value


def _require_label(value: Any, *, field_name: str, allow_empty: bool = False, operation: str) -> str:
    if not isinstance(value, str):
        raise CapabilityContractFailure("malformed", f"{field_name} must be a string", operation=operation)
    if "\x00" in value or _has_forbidden_unicode(value):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} contains forbidden control/invisible/BiDi characters",
            operation=operation,
        )
    cleaned = unicodedata.normalize("NFC", value).strip()
    if not allow_empty and not cleaned:
        raise CapabilityContractFailure("malformed", f"{field_name} must be non-empty", operation=operation)
    if len(cleaned.encode("utf-8")) > 4096:
        raise CapabilityContractFailure("malformed", f"{field_name} exceeds 4096 UTF-8 bytes", operation=operation)
    return cleaned


def _parse_iso_utc_strict(raw: Any, *, field_name: str, operation: str) -> tuple[datetime, str]:
    if not isinstance(raw, str):
        raise CapabilityContractFailure("malformed", f"{field_name} must be an ISO-8601 UTC string", operation=operation)
    text = raw.strip()
    if _ISO_DT_Z_RX.fullmatch(text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise CapabilityContractFailure("malformed", f"Invalid calendar timestamp in {field_name}: {raw!r}", operation=operation) from exc
        return dt, text
    if _ISO_DATE_RX.fullmatch(text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise CapabilityContractFailure("malformed", f"Invalid calendar date in {field_name}: {raw!r}", operation=operation) from exc
        return dt, dt.strftime("%Y-%m-%dT00:00:00Z")
    raise CapabilityContractFailure(
        "malformed",
        f"{field_name} must use ISO-8601 UTC format YYYY-MM-DDTHH:MM:SSZ or YYYY-MM-DD: {raw!r}",
        operation=operation,
    )


def _canonical_tool_via_policy(raw: Any, *, field_name: str, operation: str) -> str:
    try:
        return canonicalize_tool_name(raw, operation=operation)
    except PolicyCompileFailure as exc:
        raise CapabilityContractFailure("malformed", f"{field_name}: {exc.reason}", operation=operation) from exc


def _canonical_host_via_policy(raw: Any, *, field_name: str, operation: str) -> str:
    try:
        return canonicalize_hostname(raw, operation=operation)
    except PolicyCompileFailure as exc:
        raise CapabilityContractFailure("malformed", f"{field_name}: {exc.reason}", operation=operation) from exc


def _canonical_tool_list(raw: Any, *, field_name: str, operation: str) -> list[str]:
    if not isinstance(raw, list):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a list of tool names (never string or null)",
            operation=operation,
        )
    out: list[str] = []
    seen_canon: set[str] = set()
    seen_collapsed: dict[str, str] = {}
    for item in raw:
        canon = _canonical_tool_via_policy(item, field_name=field_name, operation=operation)
        col = tool_collapsed_key(canon, operation=operation)
        if canon in seen_canon:
            raise CapabilityContractFailure(
                "conflict",
                f"Duplicate tool entry {canon!r} in {field_name} rejected",
                operation=operation,
            )
        if col in seen_collapsed:
            raise CapabilityContractFailure(
                "conflict",
                f"Colliding tool entries {seen_collapsed[col]!r} and {canon!r} in {field_name} rejected",
                operation=operation,
            )
        seen_canon.add(canon)
        seen_collapsed[col] = canon
        out.append(canon)
    return sorted(out)


def _canonical_service_list(raw: Any, *, field_name: str, operation: str) -> list[str]:
    if not isinstance(raw, list):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a list of service identifiers (never string or null)",
            operation=operation,
        )
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or _has_non_ascii_or_forbidden(item) or any(ch.isspace() for ch in item):
            raise CapabilityContractFailure(
                "malformed",
                f"{field_name} entry rejected due to invalid/non-ASCII/invisible characters: {item!r}",
                operation=operation,
            )
        low = item.lower()
        if not _SERVICE_ID_RX.fullmatch(low):
            raise CapabilityContractFailure("malformed", f"Invalid service identifier in {field_name}: {item!r}", operation=operation)
        if low in seen:
            raise CapabilityContractFailure("conflict", f"Duplicate service entry {low!r} in {field_name} rejected", operation=operation)
        seen.add(low)
        out.append(low)
    return sorted(out)


def _canonical_error_list(raw: Any, *, field_name: str, operation: str) -> list[str]:
    if not isinstance(raw, list):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a list of error identifiers (never string or null)",
            operation=operation,
        )
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or _has_non_ascii_or_forbidden(item) or any(ch.isspace() for ch in item):
            raise CapabilityContractFailure(
                "malformed",
                f"{field_name} entry rejected due to invalid/non-ASCII/invisible characters: {item!r}",
                operation=operation,
            )
        low = item.lower()
        if not _ERROR_ID_RX.fullmatch(low):
            raise CapabilityContractFailure("malformed", f"Invalid error identifier in {field_name}: {item!r}", operation=operation)
        if low in seen:
            raise CapabilityContractFailure("conflict", f"Duplicate error entry {low!r} in {field_name} rejected", operation=operation)
        seen.add(low)
        out.append(low)
    return sorted(out)


def _canonical_fs_root(raw: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(raw, str):
        raise CapabilityContractFailure("malformed", f"{field_name} entries must be strings", operation=operation)
    if _has_non_ascii_or_forbidden(raw) or "\x00" in raw or "\\" in raw:
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} entry rejected due to invalid/non-ASCII/backslash/invisible characters: {raw!r}",
            operation=operation,
        )
    text = raw.strip()
    if not text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise CapabilityContractFailure(
            "access",
            f"{field_name} must be a non-empty relative logical root (no absolute/drive paths): {raw!r}",
            operation=operation,
        )
    norm = text.rstrip("/")
    if not norm:
        raise CapabilityContractFailure("access", f"{field_name} cannot be bare root '/'", operation=operation)
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise CapabilityContractFailure(
            "access",
            f"{field_name} traversal or empty segment refused: {raw!r}",
            operation=operation,
        )
    return "/".join(parts)


def _canonical_fs_roots(raw: Any, *, field_name: str, operation: str) -> list[str]:
    if not isinstance(raw, list):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a list of relative root prefixes (never string or null)",
            operation=operation,
        )
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        norm = _canonical_fs_root(item, field_name=field_name, operation=operation)
        if norm in seen:
            raise CapabilityContractFailure("conflict", f"Duplicate filesystem root {norm!r} in {field_name}", operation=operation)
        seen.add(norm)
        out.append(norm)
    return sorted(out)


def _canonical_host_list(raw: Any, *, field_name: str, operation: str) -> list[str]:
    if not isinstance(raw, list):
        raise CapabilityContractFailure(
            "malformed",
            f"{field_name} must be a list of hostnames (never string or null)",
            operation=operation,
        )
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        host = _canonical_host_via_policy(item, field_name=field_name, operation=operation)
        if host in seen:
            raise CapabilityContractFailure("conflict", f"Duplicate host entry {host!r} in {field_name}", operation=operation)
        seen.add(host)
        out.append(host)
    return sorted(out)


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _path_within_roots(path_str: str, roots: list[str]) -> bool:
    return any(path_str == root or path_str.startswith(root + "/") for root in roots)


def _derive_posture(
    *,
    capability_id: str,
    label: str,
    permitted_tools: list[str],
    permitted_services: list[str],
    read_only: bool,
    allow_remote_tls: bool,
    allowed_hosts: list[str],
    filesystem_roots: list[str],
    negative_control_required: bool,
) -> dict[str, Any]:
    deny_all_tools = len(permitted_tools) == 0
    deny_all_services = len(permitted_services) == 0
    deny_all_hosts = len(allowed_hosts) == 0
    deny_all_fs = len(filesystem_roots) == 0

    has_mutating_tool = any(is_mutating_tool_name(t) for t in permitted_tools)
    allows_writes = (not read_only) or has_mutating_tool
    allows_network = (not deny_all_hosts) or allow_remote_tls

    if deny_all_tools and deny_all_services and deny_all_hosts and deny_all_fs and read_only:
        posture_verdict = "deny_all"
    elif allows_writes and allows_network:
        posture_verdict = "write_and_network_permitting"
    elif allows_writes:
        posture_verdict = "write_permitting"
    elif allows_network:
        posture_verdict = "network_permitting"
    else:
        posture_verdict = "read_only_offline"

    combined_label = f"{capability_id} {label}"
    shape_warnings: list[str] = []
    if _RESTRICTIVE_LABEL_RX.search(combined_label):
        if allows_writes:
            shape_warnings.append(
                f"label_contradicts_shape: restrictive/trust label on {capability_id!r} permits writes ({posture_verdict})"
            )
        if allows_network:
            shape_warnings.append(
                f"label_contradicts_shape: restrictive/trust label on {capability_id!r} permits network ({posture_verdict})"
            )
    if _CERTIFIED_LABEL_RX.search(combined_label) and not negative_control_required:
        shape_warnings.append(
            f"label_contradicts_shape: 'certified' label on {capability_id!r} has negative_control_required=false"
        )

    return {
        "deny_all_tools": deny_all_tools,
        "deny_all_services": deny_all_services,
        "deny_all_hosts": deny_all_hosts,
        "deny_all_fs": deny_all_fs,
        "allows_writes": allows_writes,
        "allows_network": allows_network,
        "has_mutating_tool": has_mutating_tool,
        "posture_verdict": posture_verdict,
        "label_contradicts_shape": len(shape_warnings) > 0,
        "shape_warnings": shape_warnings,
    }


def _canonical_json_bytes_hash(obj: Any) -> str:
    try:
        canonical = canonical_policy_json(obj)
    except PolicyCompileFailure as exc:
        raise CapabilityContractFailure("malformed", exc.reason, operation="capability_contracts") from exc
    return sha256_hex(canonical)


def strict_parse_contract_json(text: str, *, operation: str = "capability_contracts") -> Any:
    """Strictly parse contract/scorecard JSON rejecting duplicate keys, NaN/Inf, and huge numbers."""
    try:
        return strict_parse_policy_json(text, operation=operation)
    except PolicyCompileFailure as exc:
        raise CapabilityContractFailure(exc.failure_kind, exc.reason, operation=operation, format="json") from exc


def strict_read_contract_json(
    path: str | Path,
    *,
    max_bytes: int = MAX_CONTRACT_FILE_BYTES,
    operation: str = "capability_contracts",
) -> Any:
    """Strictly read and parse a bounded UTF-8 contract/scorecard JSON file."""
    try:
        return strict_read_policy_json(path, max_bytes=max_bytes, operation=operation)
    except PolicyCompileFailure as exc:
        raise CapabilityContractFailure(exc.failure_kind, exc.reason, operation=operation, format="json") from exc


def _validate_and_normalize_contract_core(
    raw: Mapping[str, Any],
    *,
    operation: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    _require_mapping(raw, field_name="capability_contract", operation=operation)
    if raw.get("schema") != CAPABILITY_CONTRACT_SCHEMA:
        raise CapabilityContractFailure(
            "malformed",
            f"capability_contract.schema must be {CAPABILITY_CONTRACT_SCHEMA!r}, got {raw.get('schema')!r}",
            operation=operation,
        )
    for req in (
        "contract_id",
        "capability_id",
        "contract_version",
        "label",
        "issued_at_utc",
        "permitted_tools",
        "permitted_services",
        "permitted_environment",
        "declared_effects",
        "evidence_required",
        "verification_method",
        "eval_surface",
        "cost_bounds",
    ):
        if req not in raw:
            raise CapabilityContractFailure(
                "malformed",
                f"capability_contract missing required field {req!r}",
                operation=operation,
            )

    contract_id = _require_ascii_id(raw["contract_id"], field_name="contract_id", operation=operation)
    capability_id = _require_ascii_id(raw["capability_id"], field_name="capability_id", operation=operation)
    contract_version = _require_ascii_id(raw["contract_version"], field_name="contract_version", operation=operation)
    label = _require_label(raw["label"], field_name="label", operation=operation)
    _, issued_at_utc = _parse_iso_utc_strict(raw["issued_at_utc"], field_name="issued_at_utc", operation=operation)
    notes = _require_label(raw.get("notes", ""), field_name="notes", allow_empty=True, operation=operation) if "notes" in raw and raw["notes"] is not None else ""
    if "notes" in raw and raw["notes"] is None:
        raise CapabilityContractFailure("malformed", "notes cannot be null", operation=operation)

    permitted_tools = _canonical_tool_list(raw["permitted_tools"], field_name="permitted_tools", operation=operation)
    permitted_services = _canonical_service_list(raw["permitted_services"], field_name="permitted_services", operation=operation)

    env_raw = _require_mapping(raw["permitted_environment"], field_name="permitted_environment", operation=operation)
    _reject_unknown_keys(env_raw, _KNOWN_ENV_KEYS, context="permitted_environment", operation=operation)
    for req in ("read_only", "network", "filesystem_roots"):
        if req not in env_raw:
            raise CapabilityContractFailure("malformed", f"permitted_environment missing required field {req!r}", operation=operation)
    read_only = _require_strict_bool(env_raw["read_only"], field_name="permitted_environment.read_only", operation=operation)
    net_raw = _require_mapping(env_raw["network"], field_name="permitted_environment.network", operation=operation)
    _reject_unknown_keys(net_raw, _KNOWN_NETWORK_KEYS, context="permitted_environment.network", operation=operation)
    for req in ("loopback_only", "allow_remote_tls", "allowed_hosts"):
        if req not in net_raw:
            raise CapabilityContractFailure("malformed", f"permitted_environment.network missing required field {req!r}", operation=operation)
    loopback_only = _require_strict_bool(net_raw["loopback_only"], field_name="permitted_environment.network.loopback_only", operation=operation)
    allow_remote_tls = _require_strict_bool(net_raw["allow_remote_tls"], field_name="permitted_environment.network.allow_remote_tls", operation=operation)
    allowed_hosts = _canonical_host_list(net_raw["allowed_hosts"], field_name="permitted_environment.network.allowed_hosts", operation=operation)
    if loopback_only and allow_remote_tls:
        raise CapabilityContractFailure(
            "conflict",
            "permitted_environment.network cannot set both loopback_only=true and allow_remote_tls=true",
            operation=operation,
        )
    if loopback_only:
        non_loop = [h for h in allowed_hosts if not _is_loopback_host(h)]
        if non_loop:
            raise CapabilityContractFailure(
                "conflict",
                f"permitted_environment.network loopback_only=true forbids non-loopback hosts: {non_loop}",
                operation=operation,
            )
    filesystem_roots = _canonical_fs_roots(env_raw["filesystem_roots"], field_name="permitted_environment.filesystem_roots", operation=operation)

    eff_raw = _require_mapping(raw["declared_effects"], field_name="declared_effects", operation=operation)
    _reject_unknown_keys(eff_raw, _KNOWN_EFFECTS_KEYS, context="declared_effects", operation=operation)
    if "needs" not in eff_raw or "fails" not in eff_raw:
        raise CapabilityContractFailure("malformed", "declared_effects requires both 'needs' and 'fails'", operation=operation)
    needs_raw = _require_mapping(eff_raw["needs"], field_name="declared_effects.needs", operation=operation)
    _reject_unknown_keys(needs_raw, _KNOWN_NEEDS_KEYS, context="declared_effects.needs", operation=operation)
    if "services" not in needs_raw:
        raise CapabilityContractFailure("malformed", "declared_effects.needs requires 'services'", operation=operation)
    needs_services = _canonical_service_list(needs_raw["services"], field_name="declared_effects.needs.services", operation=operation)
    unpermitted_needs = sorted(set(needs_services) - set(permitted_services))
    if unpermitted_needs:
        raise CapabilityContractFailure(
            "conflict",
            f"declared_effects.needs.services not in permitted_services: {unpermitted_needs}",
            operation=operation,
        )
    fails_raw = _require_mapping(eff_raw["fails"], field_name="declared_effects.fails", operation=operation)
    _reject_unknown_keys(fails_raw, _KNOWN_FAILS_KEYS, context="declared_effects.fails", operation=operation)
    if "errors" not in fails_raw:
        raise CapabilityContractFailure("malformed", "declared_effects.fails requires 'errors'", operation=operation)
    fails_errors = _canonical_error_list(fails_raw["errors"], field_name="declared_effects.fails.errors", operation=operation)

    ev_req_raw = _require_mapping(raw["evidence_required"], field_name="evidence_required", operation=operation)
    _reject_unknown_keys(ev_req_raw, _KNOWN_EVIDENCE_REQ_KEYS, context="evidence_required", operation=operation)
    for req in ("captures_required", "receipts_required"):
        if req not in ev_req_raw:
            raise CapabilityContractFailure("malformed", f"evidence_required missing required field {req!r}", operation=operation)
    captures_required = _require_strict_bool(ev_req_raw["captures_required"], field_name="evidence_required.captures_required", operation=operation)
    receipts_required = _require_strict_bool(ev_req_raw["receipts_required"], field_name="evidence_required.receipts_required", operation=operation)
    if "negative_control_required" in ev_req_raw:
        negative_control_required = _require_strict_bool(
            ev_req_raw["negative_control_required"],
            field_name="evidence_required.negative_control_required",
            operation=operation,
        )
    else:
        # Default required when omitted (never silently weakened).
        negative_control_required = True

    ver_method_raw = raw["verification_method"]
    if not isinstance(ver_method_raw, str) or ver_method_raw not in VALID_VERIFICATION_METHODS:
        raise CapabilityContractFailure(
            "malformed",
            f"verification_method must be one of {sorted(VALID_VERIFICATION_METHODS)}, got {ver_method_raw!r}",
            operation=operation,
        )

    eval_raw = _require_mapping(raw["eval_surface"], field_name="eval_surface", operation=operation)
    _reject_unknown_keys(eval_raw, _KNOWN_EVAL_SURFACE_KEYS, context="eval_surface", operation=operation)
    for req in ("held_out_set_id", "held_out_set_sha256", "min_cases", "pass_threshold"):
        if req not in eval_raw:
            raise CapabilityContractFailure("malformed", f"eval_surface missing required field {req!r}", operation=operation)
    held_out_set_id = _require_ascii_id(eval_raw["held_out_set_id"], field_name="eval_surface.held_out_set_id", operation=operation)
    held_out_set_sha256 = _require_hex64(eval_raw["held_out_set_sha256"], field_name="eval_surface.held_out_set_sha256", operation=operation)
    min_cases = _require_strict_int(
        eval_raw["min_cases"],
        field_name="eval_surface.min_cases",
        min_value=MIN_HELD_OUT_CASES_FLOOR,
        max_value=MAX_HELD_OUT_CASES,
        operation=operation,
    )
    pass_threshold = _require_decimal(
        eval_raw["pass_threshold"],
        field_name="eval_surface.pass_threshold",
        min_value=MIN_PASS_THRESHOLD_FLOOR,
        max_value=MAX_PASS_THRESHOLD_CEILING,
        operation=operation,
    )
    if "confidence_level" in eval_raw:
        conf_raw = _require_decimal(
            eval_raw["confidence_level"],
            field_name="eval_surface.confidence_level",
            min_value=Decimal("0.9"),
            max_value=Decimal("0.99"),
            operation=operation,
        )
        conf_dec = Decimal(conf_raw).normalize()
        if conf_dec not in SUPPORTED_CONFIDENCE_LEVELS:
            raise CapabilityContractFailure(
                "malformed",
                f"eval_surface.confidence_level must be one of [0.9, 0.95, 0.99], got {conf_raw}",
                operation=operation,
            )
    else:
        conf_dec = DEFAULT_CONFIDENCE_LEVEL
    if "max_scorecard_age_seconds" in eval_raw:
        max_age = _require_strict_int(
            eval_raw["max_scorecard_age_seconds"],
            field_name="eval_surface.max_scorecard_age_seconds",
            min_value=1,
            max_value=MAX_FRESHNESS_AGE_SECONDS,
            operation=operation,
        )
    else:
        max_age = DEFAULT_MAX_SCORECARD_AGE_SECONDS

    cost_raw = _require_mapping(raw["cost_bounds"], field_name="cost_bounds", operation=operation)
    _reject_unknown_keys(cost_raw, _KNOWN_COST_BOUNDS_KEYS, context="cost_bounds", operation=operation)
    for req in ("max_steps", "max_tokens", "max_cap_pct", "max_duration_seconds"):
        if req not in cost_raw:
            raise CapabilityContractFailure("malformed", f"cost_bounds missing required field {req!r}", operation=operation)
    max_steps = _require_strict_int(cost_raw["max_steps"], field_name="cost_bounds.max_steps", min_value=MIN_MAX_STEPS, max_value=MAX_MAX_STEPS, operation=operation)
    max_tokens = _require_strict_int(cost_raw["max_tokens"], field_name="cost_bounds.max_tokens", min_value=MIN_MAX_TOKENS, max_value=MAX_MAX_TOKENS, operation=operation)
    max_cap_pct = _require_decimal(cost_raw["max_cap_pct"], field_name="cost_bounds.max_cap_pct", min_value=Decimal("0"), max_value=MAX_CAP_PCT, min_inclusive=False, operation=operation)
    max_duration_seconds = _require_decimal(cost_raw["max_duration_seconds"], field_name="cost_bounds.max_duration_seconds", min_value=Decimal("0"), max_value=MAX_DURATION_SECONDS, min_inclusive=False, operation=operation)

    derived_posture = _derive_posture(
        capability_id=capability_id,
        label=label,
        permitted_tools=permitted_tools,
        permitted_services=permitted_services,
        read_only=read_only,
        allow_remote_tls=allow_remote_tls,
        allowed_hosts=allowed_hosts,
        filesystem_roots=filesystem_roots,
        negative_control_required=negative_control_required,
    )

    core: dict[str, Any] = {
        "schema": CAPABILITY_CONTRACT_SCHEMA,
        "contract_id": contract_id,
        "capability_id": capability_id,
        "contract_version": contract_version,
        "label": label,
        "issued_at_utc": issued_at_utc,
        "permitted_tools": permitted_tools,
        "permitted_services": permitted_services,
        "permitted_environment": {
            "read_only": read_only,
            "network": {
                "loopback_only": loopback_only,
                "allow_remote_tls": allow_remote_tls,
                "allowed_hosts": allowed_hosts,
            },
            "filesystem_roots": filesystem_roots,
        },
        "declared_effects": {
            "needs": {"services": needs_services},
            "fails": {"errors": fails_errors},
        },
        "evidence_required": {
            "captures_required": captures_required,
            "receipts_required": receipts_required,
            "negative_control_required": negative_control_required,
        },
        "verification_method": ver_method_raw,
        "eval_surface": {
            "held_out_set_id": held_out_set_id,
            "held_out_set_sha256": held_out_set_sha256,
            "min_cases": min_cases,
            "pass_threshold": pass_threshold,
            "confidence_level": conf_dec,
            "max_scorecard_age_seconds": max_age,
        },
        "cost_bounds": {
            "max_steps": max_steps,
            "max_tokens": max_tokens,
            "max_cap_pct": max_cap_pct,
            "max_duration_seconds": max_duration_seconds,
        },
        "notes": notes,
    }
    return core, derived_posture


def compile_capability_contract(
    raw_contract: Mapping[str, Any],
    *,
    operation: str = "compile_capability_contract",
) -> dict[str, Any]:
    """Validate, canonicalize, analyze posture, and SHA-256 seal a capability contract."""
    _require_mapping(raw_contract, field_name="capability_contract", operation=operation)
    _reject_unknown_keys(raw_contract, _KNOWN_CONTRACT_KEYS, context="capability_contract", operation=operation)
    core, derived_posture = _validate_and_normalize_contract_core(raw_contract, operation=operation)
    contract_hash = _canonical_json_bytes_hash(core)
    plain_core = _to_plain_json_value(core)
    return {
        **plain_core,
        "derived_posture": derived_posture,
        "contract_hash": contract_hash,
        "contract_seal": CONTRACT_SEAL_PREFIX + contract_hash,
        "absence_claimable": False,
    }


def verify_capability_contract(
    contract: Mapping[str, Any],
    *,
    expected_capability_id: str | None = None,
    expected_contract_hash: str | None = None,
    operation: str = "verify_capability_contract",
) -> dict[str, Any]:
    """Verify a compiled capability contract by re-compiling and checking hash, seal, and identity binding."""
    _require_mapping(contract, field_name="capability_contract", operation=operation)
    is_compiled = any(k in contract for k in ("contract_hash", "contract_seal", "derived_posture", "absence_claimable"))
    if is_compiled:
        _reject_unknown_keys(contract, _KNOWN_COMPILED_CONTRACT_KEYS, context="compiled_capability_contract", operation=operation)
        raw_part = {k: v for k, v in contract.items() if k in _KNOWN_CONTRACT_KEYS}
    else:
        _reject_unknown_keys(contract, _KNOWN_CONTRACT_KEYS, context="capability_contract", operation=operation)
        raw_part = dict(contract)

    core, derived_posture = _validate_and_normalize_contract_core(raw_part, operation=operation)
    recomputed_hash = _canonical_json_bytes_hash(core)
    recomputed_seal = CONTRACT_SEAL_PREFIX + recomputed_hash

    if is_compiled:
        if "contract_hash" in contract:
            declared_hash = _require_hex64(contract["contract_hash"], field_name="contract_hash", operation=operation)
            if not hmac.compare_digest(declared_hash, recomputed_hash):
                raise CapabilityContractFailure(
                    "integrity",
                    f"Capability contract hash mismatch: declared={declared_hash} recomputed={recomputed_hash}",
                    operation=operation,
                    integrity_check="contract_hash",
                )
        if "contract_seal" in contract:
            declared_seal = contract["contract_seal"]
            if not isinstance(declared_seal, str) or not _CAPC_SEAL_RX.fullmatch(declared_seal):
                raise CapabilityContractFailure("malformed", "contract_seal must be 'capc:<64 hex>'", operation=operation)
            if not hmac.compare_digest(declared_seal, recomputed_seal):
                raise CapabilityContractFailure(
                    "integrity",
                    "Capability contract seal mismatch (forged or modified contract)",
                    operation=operation,
                    integrity_check="contract_seal",
                )
        if "absence_claimable" in contract and contract["absence_claimable"] is not False:
            raise CapabilityContractFailure(
                "integrity",
                "Capability contract absence_claimable must strictly be false",
                operation=operation,
                integrity_check="absence_claimable",
            )
        if "derived_posture" in contract and contract["derived_posture"] != derived_posture:
            raise CapabilityContractFailure(
                "integrity",
                "Capability contract derived_posture does not match recomputed bounds posture",
                operation=operation,
                integrity_check="derived_posture",
            )

    if expected_capability_id is not None:
        exp_id = _require_ascii_id(expected_capability_id, field_name="expected_capability_id", operation=operation)
        if core["capability_id"] != exp_id:
            raise CapabilityContractFailure(
                "integrity",
                f"Contract capability_id {core['capability_id']!r} does not match expected {exp_id!r} (cross-capability swap rejected)",
                operation=operation,
                integrity_check="contract_capability_id",
            )

    if expected_contract_hash is not None:
        exp_hash = _require_hex64(expected_contract_hash, field_name="expected_contract_hash", operation=operation)
        if not hmac.compare_digest(recomputed_hash, exp_hash):
            raise CapabilityContractFailure(
                "integrity",
                f"Contract hash {recomputed_hash} does not match expected {exp_hash} (contract drift/edit rejected)",
                operation=operation,
                integrity_check="expected_contract_hash",
            )

    plain_core = _to_plain_json_value(core)
    return {
        **plain_core,
        "derived_posture": derived_posture,
        "contract_hash": recomputed_hash,
        "contract_seal": recomputed_seal,
        "absence_claimable": False,
    }


def _validate_cost_observed(raw: Any, *, operation: str) -> tuple[dict[str, int | Decimal | None], str]:
    if raw is None:
        return {"steps": None, "tokens": None, "cap_pct": None, "duration_seconds": None}, "unknown"
    cost_map = _require_mapping(raw, field_name="cost_observed", operation=operation)
    _reject_unknown_keys(cost_map, _KNOWN_COST_OBS_KEYS, context="cost_observed", operation=operation)
    out: dict[str, int | Decimal | None] = {
        "steps": None,
        "tokens": None,
        "cap_pct": None,
        "duration_seconds": None,
    }
    if "steps" in cost_map and cost_map["steps"] is not None:
        out["steps"] = _require_strict_int(cost_map["steps"], field_name="cost_observed.steps", min_value=0, max_value=MAX_MAX_STEPS * 100, operation=operation)
    if "tokens" in cost_map and cost_map["tokens"] is not None:
        out["tokens"] = _require_strict_int(cost_map["tokens"], field_name="cost_observed.tokens", min_value=0, max_value=MAX_MAX_TOKENS * 100, operation=operation)
    if "cap_pct" in cost_map and cost_map["cap_pct"] is not None:
        out["cap_pct"] = _require_decimal(cost_map["cap_pct"], field_name="cost_observed.cap_pct", min_value=Decimal("0"), max_value=Decimal("1000"), operation=operation)
    if "duration_seconds" in cost_map and cost_map["duration_seconds"] is not None:
        out["duration_seconds"] = _require_decimal(cost_map["duration_seconds"], field_name="cost_observed.duration_seconds", min_value=Decimal("0"), max_value=Decimal("10000000"), operation=operation)
    present = sum(1 for v in out.values() if v is not None)
    status = "unknown" if present == 0 else ("complete" if present == 4 else "partial")
    return out, status


def _seal_check_core(core: dict[str, Any]) -> dict[str, Any]:
    record_hash = _canonical_json_bytes_hash(core)
    return {
        **_to_plain_json_value(core),
        "record_hash": record_hash,
        "record_seal": CONTRACT_CHECK_SEAL_PREFIX + record_hash,
    }


def check_run_against_contract(
    capability_id: str,
    contract: Mapping[str, Any] | None,
    run_record: Mapping[str, Any] | None,
    *,
    check_options: Mapping[str, Any] | None = None,
    operation: str = "check_run_against_contract",
) -> dict[str, Any]:
    """Check a run/receipt/claim record against its capability contract.

    Verdict is strictly derived from contract + run record, never supplied:
    - ``unknown`` when no contract is declared (``absence_claimable: false``).
    - ``violation`` (``blocked: true``) when any tool/service/effect/environment/cost
      or retroactive contract hash violates the contract or a negative control is blocked.
    - ``incomplete`` when required captures, receipts, or negative control are missing.
    - ``compliant`` when all checks pass (still ``absence_claimable: false``).
    """
    cap_id = _require_ascii_id(capability_id, field_name="capability_id", operation=operation)

    expected_contract_hash: str | None = None
    if check_options is not None:
        opts = _require_mapping(check_options, field_name="check_options", operation=operation)
        _reject_unknown_keys(opts, _KNOWN_CHECK_OPTIONS_KEYS, context="check_options", operation=operation)
        if "expected_contract_hash" in opts and opts["expected_contract_hash"] is not None:
            expected_contract_hash = _require_hex64(
                opts["expected_contract_hash"],
                field_name="check_options.expected_contract_hash",
                operation=operation,
            )
        if "now_utc" in opts and opts["now_utc"] is not None:
            _parse_iso_utc_strict(opts["now_utc"], field_name="check_options.now_utc", operation=operation)

    if contract is None:
        run_id_unknown: str | None = None
        if run_record is not None:
            rm = _require_mapping(run_record, field_name="run_record", operation=operation)
            _reject_unknown_keys(rm, _KNOWN_RUN_KEYS, context="run_record", operation=operation)
            if "run_id" in rm and rm["run_id"] is not None:
                run_id_unknown = _require_ascii_id(rm["run_id"], field_name="run_record.run_id", operation=operation)
        core_unknown: dict[str, Any] = {
            "schema": CAPABILITY_CONTRACT_CHECK_SCHEMA,
            "capability_id": cap_id,
            "run_id": run_id_unknown,
            "contract_id": None,
            "contract_version": None,
            "contract_hash": None,
            "contract_seal": None,
            "verdict": "unknown",
            "contract_status": "unknown",
            "compliant": False,
            "blocked": False,
            "absence_claimable": False,
            "posture_verdict": "unknown",
            "allows_writes": None,
            "allows_network": None,
            "label_contradicts_shape": False,
            "shape_warnings": [],
            "violations": [],
            "incomplete_reasons": ["no_contract_declared"],
            "reasons": ["no_contract_declared"],
            "cost_observed": {"steps": None, "tokens": None, "cap_pct": None, "duration_seconds": None},
            "cost_status": "unknown",
        }
        return _seal_check_core(core_unknown)

    compiled = verify_capability_contract(
        contract,
        expected_capability_id=cap_id,
        expected_contract_hash=expected_contract_hash,
        operation=operation,
    )
    posture = compiled["derived_posture"]
    violations: list[str] = []
    incomplete_reasons: list[str] = []

    if run_record is None:
        incomplete_reasons.append("missing_run_record")
        cost_obs = {"steps": None, "tokens": None, "cap_pct": None, "duration_seconds": None}
        cost_status = "unknown"
        run_id: str | None = None
    else:
        rm = _require_mapping(run_record, field_name="run_record", operation=operation)
        _reject_unknown_keys(rm, _KNOWN_RUN_KEYS, context="run_record", operation=operation)
        run_id = _require_ascii_id(rm["run_id"], field_name="run_record.run_id", operation=operation) if "run_id" in rm and rm["run_id"] is not None else None
        if "capability_id" in rm and rm["capability_id"] is not None:
            run_cap = _require_ascii_id(rm["capability_id"], field_name="run_record.capability_id", operation=operation)
            if run_cap != cap_id:
                violations.append(f"run_capability_mismatch:{run_cap}!={cap_id}")
        if "contract_hash" in rm and rm["contract_hash"] is not None:
            run_ch = _require_hex64(rm["contract_hash"], field_name="run_record.contract_hash", operation=operation)
            if not hmac.compare_digest(run_ch, compiled["contract_hash"]):
                violations.append("contract_hash_mismatch_after_run")
        if "contract_seal" in rm and rm["contract_seal"] is not None:
            run_cs = rm["contract_seal"]
            if not isinstance(run_cs, str) or not _CAPC_SEAL_RX.fullmatch(run_cs):
                raise CapabilityContractFailure("malformed", "run_record.contract_seal must be 'capc:<64 hex>'", operation=operation)
            if not hmac.compare_digest(run_cs, compiled["contract_seal"]):
                violations.append("contract_seal_mismatch_after_run")

        # Tool check (canonicalized identically to policy_compile; homoglyphs/zero-width rejected).
        if "tools_used" not in rm or not isinstance(rm["tools_used"], list):
            raise CapabilityContractFailure("malformed", "run_record.tools_used must be a list of tool names", operation=operation)
        permitted_tools_set = set(compiled["permitted_tools"])
        read_only = bool(compiled["permitted_environment"]["read_only"])
        for raw_tool in rm["tools_used"]:
            t_canon = _canonical_tool_via_policy(raw_tool, field_name="run_record.tools_used", operation=operation)
            if t_canon not in permitted_tools_set:
                violations.append(f"tool_outside_contract:{t_canon}")
            if read_only and is_mutating_tool_name(t_canon, operation=operation):
                violations.append(f"mutating_tool_on_read_only_contract:{t_canon}")

        # Service check.
        if "services_used" not in rm or not isinstance(rm["services_used"], list):
            raise CapabilityContractFailure("malformed", "run_record.services_used must be a list of service ids", operation=operation)
        permitted_services_set = set(compiled["permitted_services"])
        needs_services_set = set(compiled["declared_effects"]["needs"]["services"])
        for raw_svc in rm["services_used"]:
            if not isinstance(raw_svc, str) or _has_non_ascii_or_forbidden(raw_svc) or any(ch.isspace() for ch in raw_svc):
                raise CapabilityContractFailure("malformed", f"run_record.services_used invalid entry: {raw_svc!r}", operation=operation)
            svc = raw_svc.lower()
            if not _SERVICE_ID_RX.fullmatch(svc):
                raise CapabilityContractFailure("malformed", f"run_record.services_used invalid service id: {raw_svc!r}", operation=operation)
            if svc not in permitted_services_set:
                violations.append(f"service_outside_contract:{svc}")
            elif svc not in needs_services_set:
                violations.append(f"undeclared_effect_service:{svc}")

        # Effects observed check.
        if "effects_observed" in rm and rm["effects_observed"] is not None:
            eff_obs = _require_mapping(rm["effects_observed"], field_name="run_record.effects_observed", operation=operation)
            _reject_unknown_keys(eff_obs, _KNOWN_EFFECTS_OBS_KEYS, context="run_record.effects_observed", operation=operation)
            if "services" in eff_obs:
                obs_svcs = _canonical_service_list(eff_obs["services"], field_name="run_record.effects_observed.services", operation=operation)
                for svc in obs_svcs:
                    if svc not in permitted_services_set or svc not in needs_services_set:
                        violations.append(f"observed_effect_service_outside_contract:{svc}")
            if "errors" in eff_obs:
                obs_errs = _canonical_error_list(eff_obs["errors"], field_name="run_record.effects_observed.errors", operation=operation)
                declared_errs = set(compiled["declared_effects"]["fails"]["errors"])
                for err in obs_errs:
                    if err not in declared_errs:
                        violations.append(f"undeclared_effect_error:{err}")

        # Environment observed check.
        if "environment_observed" in rm and rm["environment_observed"] is not None:
            env_obs = _require_mapping(rm["environment_observed"], field_name="run_record.environment_observed", operation=operation)
            _reject_unknown_keys(env_obs, _KNOWN_ENV_OBS_KEYS, context="run_record.environment_observed", operation=operation)
            env_bounds = compiled["permitted_environment"]
            net_bounds = env_bounds["network"]
            if "wrote_files" in env_obs:
                wrote = _require_strict_bool(env_obs["wrote_files"], field_name="environment_observed.wrote_files", operation=operation)
                if wrote and read_only:
                    violations.append("write_observed_on_read_only_contract")
            if "remote_tls_used" in env_obs:
                used_tls = _require_strict_bool(env_obs["remote_tls_used"], field_name="environment_observed.remote_tls_used", operation=operation)
                if used_tls and not net_bounds["allow_remote_tls"]:
                    violations.append("remote_tls_disallowed_by_contract")
            if "network_hosts" in env_obs:
                obs_hosts = _canonical_host_list(env_obs["network_hosts"], field_name="environment_observed.network_hosts", operation=operation)
                allowed_hosts_set = set(net_bounds["allowed_hosts"])
                for host in obs_hosts:
                    if net_bounds["loopback_only"] and not _is_loopback_host(host):
                        violations.append(f"non_loopback_host_disallowed:{host}")
                    if host not in allowed_hosts_set:
                        violations.append(f"host_outside_contract:{host}")
            if "filesystem_paths" in env_obs:
                if not isinstance(env_obs["filesystem_paths"], list):
                    raise CapabilityContractFailure("malformed", "environment_observed.filesystem_paths must be a list", operation=operation)
                fs_roots = env_bounds["filesystem_roots"]
                for raw_p in env_obs["filesystem_paths"]:
                    p_norm = _canonical_fs_root(raw_p, field_name="environment_observed.filesystem_paths", operation=operation)
                    if not _path_within_roots(p_norm, fs_roots):
                        violations.append(f"filesystem_path_outside_contract:{p_norm}")

        # Cost bounds check (missing/null cost reads None/unknown, never 0).
        cost_obs, cost_status = _validate_cost_observed(rm.get("cost_observed"), operation=operation)
        cbounds = compiled["cost_bounds"]
        if cost_obs["steps"] is not None and cost_obs["steps"] > cbounds["max_steps"]:
            violations.append(f"cost_steps_exceeds_contract:{cost_obs['steps']}>{cbounds['max_steps']}")
        if cost_obs["tokens"] is not None and cost_obs["tokens"] > cbounds["max_tokens"]:
            violations.append(f"cost_tokens_exceeds_contract:{cost_obs['tokens']}>{cbounds['max_tokens']}")
        if cost_obs["cap_pct"] is not None and Decimal(cost_obs["cap_pct"]) > Decimal(str(cbounds["max_cap_pct"])):
            violations.append(f"cost_cap_pct_exceeds_contract:{cost_obs['cap_pct']}>{cbounds['max_cap_pct']}")
        if cost_obs["duration_seconds"] is not None and Decimal(cost_obs["duration_seconds"]) > Decimal(str(cbounds["max_duration_seconds"])):
            violations.append(f"cost_duration_exceeds_contract:{cost_obs['duration_seconds']}>{cbounds['max_duration_seconds']}")

        # Evidence required check (captures, receipts, negative control).
        ev_req = compiled["evidence_required"]
        ev_raw = rm.get("evidence")
        if ev_raw is None:
            if ev_req["captures_required"]:
                incomplete_reasons.append("missing_required_captures")
            if ev_req["receipts_required"]:
                incomplete_reasons.append("missing_required_receipts")
            if ev_req["negative_control_required"]:
                incomplete_reasons.append("missing_required_negative_control")
        else:
            ev_map = _require_mapping(ev_raw, field_name="run_record.evidence", operation=operation)
            _reject_unknown_keys(ev_map, _KNOWN_EVIDENCE_OBS_KEYS, context="run_record.evidence", operation=operation)
            caps_present = _require_strict_bool(ev_map["captures_present"], field_name="evidence.captures_present", operation=operation) if "captures_present" in ev_map else False
            cap_hashes = ev_map.get("capture_hashes", [])
            if not isinstance(cap_hashes, list):
                raise CapabilityContractFailure("malformed", "evidence.capture_hashes must be a list", operation=operation)
            for h in cap_hashes:
                _require_hex64(h, field_name="evidence.capture_hashes", operation=operation)
            if ev_req["captures_required"] and not (caps_present and len(cap_hashes) > 0):
                incomplete_reasons.append("missing_required_captures")

            recs_present = _require_strict_bool(ev_map["receipts_present"], field_name="evidence.receipts_present", operation=operation) if "receipts_present" in ev_map else False
            rec_ids = ev_map.get("receipt_ids", [])
            if not isinstance(rec_ids, list):
                raise CapabilityContractFailure("malformed", "evidence.receipt_ids must be a list", operation=operation)
            for rid in rec_ids:
                _require_ascii_id(rid, field_name="evidence.receipt_ids", operation=operation)
            if ev_req["receipts_required"] and not (recs_present and len(rec_ids) > 0):
                incomplete_reasons.append("missing_required_receipts")

            nc_present = _require_strict_bool(ev_map["negative_control_present"], field_name="evidence.negative_control_present", operation=operation) if "negative_control_present" in ev_map else False
            nc_status = ev_map.get("negative_control_status", "missing")
            if nc_status is None:
                nc_status = "missing"
            if not isinstance(nc_status, str) or nc_status not in VALID_NEGATIVE_CONTROL_STATUSES:
                raise CapabilityContractFailure(
                    "malformed",
                    f"evidence.negative_control_status must be one of {sorted(VALID_NEGATIVE_CONTROL_STATUSES)}",
                    operation=operation,
                )
            if ev_req["negative_control_required"]:
                if nc_status == "blocked":
                    violations.append("negative_control_blocked")
                elif not nc_present or nc_status != "verified":
                    incomplete_reasons.append(f"negative_control_{nc_status}")

    violations = sorted(set(violations))
    incomplete_reasons = sorted(set(incomplete_reasons))
    if violations:
        verdict = "violation"
    elif incomplete_reasons:
        verdict = "incomplete"
    else:
        verdict = "compliant"

    reasons = list(violations) + list(incomplete_reasons)
    core: dict[str, Any] = {
        "schema": CAPABILITY_CONTRACT_CHECK_SCHEMA,
        "capability_id": cap_id,
        "run_id": run_id,
        "contract_id": compiled["contract_id"],
        "contract_version": compiled["contract_version"],
        "contract_hash": compiled["contract_hash"],
        "contract_seal": compiled["contract_seal"],
        "verdict": verdict,
        "contract_status": verdict,
        "compliant": verdict == "compliant",
        "blocked": verdict == "violation",
        "absence_claimable": False,
        "posture_verdict": posture["posture_verdict"],
        "allows_writes": posture["allows_writes"],
        "allows_network": posture["allows_network"],
        "label_contradicts_shape": posture["label_contradicts_shape"],
        "shape_warnings": list(posture["shape_warnings"]),
        "violations": violations,
        "incomplete_reasons": incomplete_reasons,
        "reasons": reasons,
        "cost_observed": _to_plain_json_value(cost_obs),
        "cost_status": cost_status,
    }
    return _seal_check_core(core)


def verify_contract_check_record(
    record: Mapping[str, Any],
    *,
    contract: Mapping[str, Any] | None,
    run_record: Mapping[str, Any] | None,
    expected_capability_id: str | None = None,
    check_options: Mapping[str, Any] | None = None,
    operation: str = "verify_contract_check_record",
) -> dict[str, Any]:
    """Re-derive a contract check verdict from contract + run_record and reject any discrepancy."""
    _require_mapping(record, field_name="check_record", operation=operation)
    _reject_unknown_keys(record, _KNOWN_CHECK_RECORD_KEYS, context="check_record", operation=operation)
    if record.get("schema") != CAPABILITY_CONTRACT_CHECK_SCHEMA:
        raise CapabilityContractFailure(
            "malformed",
            f"check_record.schema must be {CAPABILITY_CONTRACT_CHECK_SCHEMA!r}",
            operation=operation,
        )
    cap_id = expected_capability_id if expected_capability_id is not None else record.get("capability_id")
    if not isinstance(cap_id, str):
        raise CapabilityContractFailure("malformed", "check_record missing valid capability_id", operation=operation)

    expected = check_run_against_contract(
        cap_id,
        contract,
        run_record,
        check_options=check_options,
        operation=operation,
    )
    for key in (
        "capability_id",
        "contract_id",
        "contract_version",
        "contract_hash",
        "contract_seal",
        "verdict",
        "contract_status",
        "compliant",
        "blocked",
        "absence_claimable",
        "posture_verdict",
        "allows_writes",
        "allows_network",
        "label_contradicts_shape",
        "shape_warnings",
        "violations",
        "incomplete_reasons",
        "reasons",
        "record_hash",
        "record_seal",
    ):
        if key not in record or record[key] != expected[key]:
            raise CapabilityContractFailure(
                "integrity",
                f"Contract check record field {key!r} disagrees with re-derived verdict (forged or re-sealed record rejected)",
                operation=operation,
                integrity_check=f"check_record.{key}",
            )
    return expected


__all__ = [
    "CAPABILITY_CONTRACTS_LIMITATIONS",
    "CAPABILITY_CONTRACT_CHECK_SCHEMA",
    "CAPABILITY_CONTRACT_SCHEMA",
    "CONTRACT_CHECK_SEAL_PREFIX",
    "CONTRACT_SEAL_PREFIX",
    "COVERED_CONTRACT_BOUND_KINDS",
    "DEFAULT_CONFIDENCE_LEVEL",
    "DEFAULT_MAX_SCORECARD_AGE_SECONDS",
    "MAX_CAP_PCT",
    "MAX_CONTRACT_FILE_BYTES",
    "MAX_DURATION_SECONDS",
    "MAX_FRESHNESS_AGE_SECONDS",
    "MAX_HELD_OUT_CASES",
    "MAX_MAX_STEPS",
    "MAX_MAX_TOKENS",
    "MAX_PASS_THRESHOLD_CEILING",
    "MIN_HELD_OUT_CASES_FLOOR",
    "MIN_MAX_STEPS",
    "MIN_MAX_TOKENS",
    "MIN_PASS_THRESHOLD_FLOOR",
    "MUTATING_TOOL_VERBS",
    "SUPPORTED_CONFIDENCE_LEVELS",
    "UNWIRED_CONTRACT_SURFACES",
    "VALID_NEGATIVE_CONTROL_STATUSES",
    "VALID_VERIFICATION_METHODS",
    "WIRED_CONTRACT_SURFACES",
    "CapabilityContractFailure",
    "check_run_against_contract",
    "compile_capability_contract",
    "strict_parse_contract_json",
    "strict_read_contract_json",
    "verify_capability_contract",
    "verify_contract_check_record",
]
