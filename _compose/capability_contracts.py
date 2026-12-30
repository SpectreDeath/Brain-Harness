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

from .io_guard import ComposeFailure, sha256_hex, utc_now_iso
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
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

CAPABILITY_CONTRACT_SCHEMA = "compose_core.capability_contract/1"
CAPABILITY_CONTRACT_CHECK_SCHEMA = "compose_core.capability_contract_check/1"
CAPABILITY_SCORECARD_SCHEMA = "compose_core.capability_scorecard/1"
CAPABILITY_CONTRACTS_MANIFEST_SCHEMA = "compose_core.capability_contracts_manifest/1"
CAPABILITY_CONTRACTS_REPORT_SCHEMA = "compose_core.capability_contracts_report/1"

CONTRACT_SEAL_PREFIX = "capc:"
CONTRACT_CHECK_SEAL_PREFIX = "capr:"
SCORECARD_SEAL_PREFIX = "caps:"
REPORT_SEAL_PREFIX = "capm:"

NEAR_DUPLICATE_JACCARD_THRESHOLD = 0.80
VALID_CASE_OUTCOMES: frozenset[str] = frozenset({"pass", "fail", "inconclusive", "blocked"})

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
    "Run-record section honesty (missing-section fold-in): missing, null, or empty environment_observed (wrote_files, network_hosts, remote_tls_used, filesystem_paths), effects_observed (services, errors), cost_observed (steps, tokens, cap_pct, duration_seconds), contract_hash, contract_seal, run_id, or capability_id read incomplete (never compliant) with the missing section named in reasons; partial cost_observed likewise reads incomplete with missing fields named.",
    "Scorecard rules: counts and Wilson score interval derive strictly from per-case outcomes (pass/fail/inconclusive/blocked); inconclusive and blocked never count as passes and never drop from the denominator; duplicate case_id or duplicate content_hash under distinct ids is rejected; every failure must carry root_cause_id or scorecard reads incomplete; rejected hypotheses must be retained (dropping them blocks the scorecard); missing/partial cost reads null/unknown (never 0) and blocks promotion (promotion_eligible=false while cost_status != complete, even when the interval verdict stays passed); cost/duration mismatches against step/budget ledgers block the scorecard; promotion gates strictly on ci_lower > pass_threshold (tie = no promotion).",
    "Held-out leakage detection checks id match, exact content_hash match (different id), and Jaccard >= 0.80 near-duplicate match when content_tokens are provided on both sides; when only opaque content hashes are provided, near-duplicate leakage is declared undetectable (near_duplicate_check_mode='declared_opaque_hash_only').",
    "Unkeyed SHA-256 seals (capc:, capr:, caps:, capm:, ev:, govb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic authentication; contract provenance is out of scope — a forged self-consistent contract+record pair will verify.",
    "absence_claimable is strictly false always: a compliant verdict proves the submitted run record matches its contract, never that the contract itself is safe or that no unrecorded action ran; uncontracted capabilities are enumerated as unknown and block any fleet-level 'all capabilities contracted' claim.",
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
_CAPS_SEAL_RX = re.compile(r"^caps:[0-9a-f]{64}$")
_CAPM_SEAL_RX = re.compile(r"^capm:[0-9a-f]{64}$")

_KNOWN_SCORECARD_KEYS = frozenset({
    "schema",
    "scorecard_id",
    "capability_id",
    "contract_id",
    "contract_version",
    "contract_hash",
    "held_out_set_id",
    "held_out_set_sha256",
    "evaluated_at_utc",
    "cases",
    "rejected_hypotheses",
    "cost",
    "training_example_ids",
    "training_example_hashes",
    "training_examples",
    "ledger_refs",
    "expected_rejected_hypothesis_ids",
    "as_of_utc",
    "counts",
    "status",
    "compliant",
    "promotion_eligible",
    "score_interval",
    "scorecard_hash",
    "scorecard_seal",
    "absence_claimable",
    "notes",
})
_KNOWN_CASE_KEYS = frozenset({
    "case_id",
    "content_hash",
    "outcome",
    "root_cause_id",
    "content_tokens",
    "duration_seconds",
    "notes",
})
_KNOWN_HYPOTHESIS_KEYS = frozenset({"hypothesis_id", "reason_rejected", "evidence_ref"})
_KNOWN_TRAINING_EX_KEYS = frozenset({"example_id", "content_hash", "content_tokens"})
_KNOWN_LEDGER_REFS_KEYS = frozenset({"step_ledger", "budget_ledger"})
_KNOWN_STEP_LEDGER_REF_KEYS = frozenset({"steps_used", "ledger_seal"})
_KNOWN_BUDGET_LEDGER_REF_KEYS = frozenset({"tokens", "spend_pct", "duration_seconds", "ledger_seal"})
_KNOWN_COUNTS_KEYS = frozenset({"total_cases", "pass_count", "fail_count", "inconclusive_count", "blocked_count"})
_KNOWN_MANIFEST_KEYS = frozenset({
    "schema",
    "case_id",
    "as_of_utc",
    "cases",
    "fleet_capabilities",
    "notes",
})
_KNOWN_MANIFEST_CASE_KEYS = frozenset({
    "case_id",
    "description",
    "capability_id",
    "contract",
    "run_record",
    "scorecard",
    "check_options",
})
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

        # Identity and contract binding are non-optional sections.
        raw_run_id = rm.get("run_id")
        if "run_id" not in rm or raw_run_id is None or raw_run_id == "":
            run_id = None
            incomplete_reasons.append("missing_run_id")
        else:
            run_id = _require_ascii_id(raw_run_id, field_name="run_record.run_id", operation=operation)

        raw_run_cap = rm.get("capability_id")
        if "capability_id" not in rm or raw_run_cap is None or raw_run_cap == "":
            incomplete_reasons.append("missing_run_capability_id")
        else:
            run_cap = _require_ascii_id(raw_run_cap, field_name="run_record.capability_id", operation=operation)
            if run_cap != cap_id:
                violations.append(f"run_capability_mismatch:{run_cap}!={cap_id}")

        raw_run_ch = rm.get("contract_hash")
        if "contract_hash" not in rm or raw_run_ch is None or raw_run_ch == "":
            incomplete_reasons.append("missing_run_contract_hash")
        else:
            run_ch = _require_hex64(raw_run_ch, field_name="run_record.contract_hash", operation=operation)
            if not hmac.compare_digest(run_ch, compiled["contract_hash"]):
                violations.append("contract_hash_mismatch_after_run")

        raw_run_cs = rm.get("contract_seal")
        if "contract_seal" not in rm or raw_run_cs is None or raw_run_cs == "":
            incomplete_reasons.append("missing_run_contract_seal")
        else:
            if not isinstance(raw_run_cs, str) or not _CAPC_SEAL_RX.fullmatch(raw_run_cs):
                raise CapabilityContractFailure("malformed", "run_record.contract_seal must be 'capc:<64 hex>'", operation=operation)
            if not hmac.compare_digest(raw_run_cs, compiled["contract_seal"]):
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

        # Effects observed check (missing/null/empty => incomplete, never compliant).
        raw_eff_obs = rm.get("effects_observed")
        if "effects_observed" not in rm or raw_eff_obs is None:
            incomplete_reasons.append("missing_effects_observed")
        else:
            eff_obs = _require_mapping(raw_eff_obs, field_name="run_record.effects_observed", operation=operation)
            _reject_unknown_keys(eff_obs, _KNOWN_EFFECTS_OBS_KEYS, context="run_record.effects_observed", operation=operation)
            if len(eff_obs) == 0:
                incomplete_reasons.append("empty_effects_observed")
            else:
                if "services" not in eff_obs or eff_obs["services"] is None:
                    incomplete_reasons.append("missing_effects_observed_services")
                else:
                    obs_svcs = _canonical_service_list(eff_obs["services"], field_name="run_record.effects_observed.services", operation=operation)
                    for svc in obs_svcs:
                        if svc not in permitted_services_set or svc not in needs_services_set:
                            violations.append(f"observed_effect_service_outside_contract:{svc}")
                if "errors" not in eff_obs or eff_obs["errors"] is None:
                    incomplete_reasons.append("missing_effects_observed_errors")
                else:
                    obs_errs = _canonical_error_list(eff_obs["errors"], field_name="run_record.effects_observed.errors", operation=operation)
                    declared_errs = set(compiled["declared_effects"]["fails"]["errors"])
                    for err in obs_errs:
                        if err not in declared_errs:
                            violations.append(f"undeclared_effect_error:{err}")

        # Environment observed check (missing/null/empty => incomplete, never compliant).
        raw_env_obs = rm.get("environment_observed")
        if "environment_observed" not in rm or raw_env_obs is None:
            incomplete_reasons.append("missing_environment_observed")
        else:
            env_obs = _require_mapping(raw_env_obs, field_name="run_record.environment_observed", operation=operation)
            _reject_unknown_keys(env_obs, _KNOWN_ENV_OBS_KEYS, context="run_record.environment_observed", operation=operation)
            if len(env_obs) == 0:
                incomplete_reasons.append("empty_environment_observed")
            else:
                env_bounds = compiled["permitted_environment"]
                net_bounds = env_bounds["network"]
                if "wrote_files" not in env_obs or env_obs["wrote_files"] is None:
                    incomplete_reasons.append("missing_environment_observed_wrote_files")
                else:
                    wrote = _require_strict_bool(env_obs["wrote_files"], field_name="environment_observed.wrote_files", operation=operation)
                    if wrote and read_only:
                        violations.append("write_observed_on_read_only_contract")
                if "remote_tls_used" not in env_obs or env_obs["remote_tls_used"] is None:
                    incomplete_reasons.append("missing_environment_observed_remote_tls_used")
                else:
                    used_tls = _require_strict_bool(env_obs["remote_tls_used"], field_name="environment_observed.remote_tls_used", operation=operation)
                    if used_tls and not net_bounds["allow_remote_tls"]:
                        violations.append("remote_tls_disallowed_by_contract")
                if "network_hosts" not in env_obs or env_obs["network_hosts"] is None:
                    incomplete_reasons.append("missing_environment_observed_network_hosts")
                else:
                    obs_hosts = _canonical_host_list(env_obs["network_hosts"], field_name="environment_observed.network_hosts", operation=operation)
                    allowed_hosts_set = set(net_bounds["allowed_hosts"])
                    for host in obs_hosts:
                        if net_bounds["loopback_only"] and not _is_loopback_host(host):
                            violations.append(f"non_loopback_host_disallowed:{host}")
                        if host not in allowed_hosts_set:
                            violations.append(f"host_outside_contract:{host}")
                if "filesystem_paths" not in env_obs or env_obs["filesystem_paths"] is None:
                    incomplete_reasons.append("missing_environment_observed_filesystem_paths")
                else:
                    if not isinstance(env_obs["filesystem_paths"], list):
                        raise CapabilityContractFailure("malformed", "environment_observed.filesystem_paths must be a list", operation=operation)
                    fs_roots = env_bounds["filesystem_roots"]
                    for raw_p in env_obs["filesystem_paths"]:
                        p_norm = _canonical_fs_root(raw_p, field_name="environment_observed.filesystem_paths", operation=operation)
                        if not _path_within_roots(p_norm, fs_roots):
                            violations.append(f"filesystem_path_outside_contract:{p_norm}")

        # Cost bounds check (missing/null/empty/partial cost reads None/unknown/partial, never 0, and incomplete).
        raw_cost_obs = rm.get("cost_observed")
        cost_obs, cost_status = _validate_cost_observed(raw_cost_obs, operation=operation)
        if "cost_observed" not in rm or raw_cost_obs is None:
            incomplete_reasons.append("missing_cost_observed")
        elif isinstance(raw_cost_obs, Mapping) and len(raw_cost_obs) == 0:
            incomplete_reasons.append("empty_cost_observed")
        elif cost_status == "unknown":
            incomplete_reasons.append("missing_cost_observed")
        elif cost_status == "partial":
            missing_cost_fields = [k for k in ("steps", "tokens", "cap_pct", "duration_seconds") if cost_obs[k] is None]
            incomplete_reasons.append(f"partial_cost_observed:{','.join(missing_cost_fields)}")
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

    verdict, _rbg_fav_fs, _, _ = _rbg_guard_favourable(
        surface="capability_contracts",
        candidate_verdict=verdict,
        records={"contract": contract, "run_record": run_record},
        unknown_verdict="incomplete",
        polarity_unknown_verdict="incomplete",
        check_text_polarity=True,
    )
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
    ):
        if key not in record or record[key] != expected[key]:
            raise CapabilityContractFailure(
                "integrity",
                f"Contract check record field {key!r} disagrees with re-derived verdict (forged or re-sealed record rejected)",
                operation=operation,
                integrity_check=f"check_record.{key}",
            )
    return expected


def wilson_score_interval(
    successes: int,
    total: int,
    confidence_level: Decimal | float | int = DEFAULT_CONFIDENCE_LEVEL,
) -> dict[str, float | int | None]:
    """Compute exact Wilson score interval rounded to 6 decimals (pure stdlib)."""
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise CapabilityContractFailure("malformed", "total must be a strict non-negative integer", operation="wilson_score_interval")
    if isinstance(successes, bool) or not isinstance(successes, int) or successes < 0 or successes > total:
        raise CapabilityContractFailure("malformed", f"successes={successes} must be within [0, {total}]", operation="wilson_score_interval")
    conf_dec = Decimal(str(confidence_level)).normalize()
    if conf_dec not in SUPPORTED_CONFIDENCE_LEVELS:
        raise CapabilityContractFailure(
            "malformed",
            f"Unsupported confidence_level {confidence_level!r}; expected one of [0.9, 0.95, 0.99]",
            operation="wilson_score_interval",
        )
    if total == 0:
        return {
            "pass_rate": None,
            "ci_lower": None,
            "ci_upper": None,
            "confidence_level": float(conf_dec),
            "sample_count": 0,
        }
    z = SUPPORTED_CONFIDENCE_LEVELS[conf_dec]
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    lo = max(0.0, center - half)
    hi = min(1.0, center + half)
    return {
        "pass_rate": round(p, 6),
        "ci_lower": round(lo, 6),
        "ci_upper": round(hi, 6),
        "confidence_level": float(conf_dec),
        "sample_count": total,
    }


def _jaccard_similarity(tokens_a: list[str], tokens_b: list[str]) -> float:
    sa = set(tokens_a)
    sb = set(tokens_b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _normalize_tokens_list(raw: Any, *, field_name: str, operation: str) -> list[str]:
    if not isinstance(raw, list):
        raise CapabilityContractFailure("malformed", f"{field_name} must be a list of strings", operation=operation)
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or _has_forbidden_unicode(item):
            raise CapabilityContractFailure("malformed", f"{field_name} entries must be clean strings", operation=operation)
        tok = unicodedata.normalize("NFC", item).strip().lower()
        if tok:
            out.append(tok)
    return sorted(set(out))


def _evaluate_scorecard_internal(
    scorecard: Mapping[str, Any],
    *,
    contract: Mapping[str, Any],
    expected_capability_id: str | None = None,
    now_utc: str | None = None,
    expected_held_out_cases: list[Mapping[str, Any]] | None = None,
    fleet_scope_score: Mapping[str, Any] | None = None,
    operation: str = "evaluate_capability_scorecard",
) -> dict[str, Any]:
    _require_mapping(scorecard, field_name="scorecard", operation=operation)
    _reject_unknown_keys(scorecard, _KNOWN_SCORECARD_KEYS, context="scorecard", operation=operation)
    if scorecard.get("schema") != CAPABILITY_SCORECARD_SCHEMA:
        raise CapabilityContractFailure(
            "malformed",
            f"scorecard.schema must be {CAPABILITY_SCORECARD_SCHEMA!r}, got {scorecard.get('schema')!r}",
            operation=operation,
        )
    compiled = verify_capability_contract(
        contract,
        expected_capability_id=expected_capability_id,
        operation=operation,
    )
    cap_id = compiled["capability_id"]
    for req in (
        "scorecard_id",
        "capability_id",
        "contract_id",
        "contract_version",
        "contract_hash",
        "held_out_set_id",
        "held_out_set_sha256",
        "evaluated_at_utc",
        "cases",
        "rejected_hypotheses",
    ):
        if req not in scorecard:
            raise CapabilityContractFailure("malformed", f"scorecard missing required field {req!r}", operation=operation)

    scorecard_id = _require_ascii_id(scorecard["scorecard_id"], field_name="scorecard.scorecard_id", operation=operation)
    sc_cap_id = _require_ascii_id(scorecard["capability_id"], field_name="scorecard.capability_id", operation=operation)
    if sc_cap_id != cap_id:
        raise CapabilityContractFailure(
            "integrity",
            f"Scorecard capability_id {sc_cap_id!r} does not match contract capability_id {cap_id!r} (cross-capability swap rejected)",
            operation=operation,
            integrity_check="scorecard_capability_id",
        )
    sc_contract_id = _require_ascii_id(scorecard["contract_id"], field_name="scorecard.contract_id", operation=operation)
    sc_contract_ver = _require_ascii_id(scorecard["contract_version"], field_name="scorecard.contract_version", operation=operation)
    sc_contract_hash = _require_hex64(scorecard["contract_hash"], field_name="scorecard.contract_hash", operation=operation)
    sc_set_id = _require_ascii_id(scorecard["held_out_set_id"], field_name="scorecard.held_out_set_id", operation=operation)
    sc_set_sha = _require_hex64(scorecard["held_out_set_sha256"], field_name="scorecard.held_out_set_sha256", operation=operation)
    eval_dt, eval_utc_str = _parse_iso_utc_strict(scorecard["evaluated_at_utc"], field_name="scorecard.evaluated_at_utc", operation=operation)
    notes = _require_label(scorecard.get("notes", ""), field_name="scorecard.notes", allow_empty=True, operation=operation) if "notes" in scorecard and scorecard["notes"] is not None else ""
    if "notes" in scorecard and scorecard["notes"] is None:
        raise CapabilityContractFailure("malformed", "scorecard.notes cannot be null", operation=operation)

    # Freshness & as_of manipulation guard.
    auth_now_raw = now_utc if now_utc is not None else utc_now_iso()
    auth_dt, auth_now_str = _parse_iso_utc_strict(auth_now_raw, field_name="now_utc", operation=operation)
    if "as_of_utc" in scorecard and scorecard["as_of_utc"] is not None:
        supplied_as_of_dt, _ = _parse_iso_utc_strict(scorecard["as_of_utc"], field_name="scorecard.as_of_utc", operation=operation)
        if supplied_as_of_dt != auth_dt:
            raise CapabilityContractFailure(
                "integrity",
                f"scorecard.as_of_utc {scorecard['as_of_utc']!r} disagrees with authoritative now_utc {auth_now_str!r} (as_of manipulation rejected)",
                operation=operation,
                integrity_check="as_of_utc_manipulation",
            )
    elif "as_of_utc" in scorecard and scorecard["as_of_utc"] is None:
        raise CapabilityContractFailure("malformed", "scorecard.as_of_utc cannot be null", operation=operation)

    eval_surface = compiled["eval_surface"]
    max_age_s = int(eval_surface["max_scorecard_age_seconds"])
    age_seconds = int((auth_dt - eval_dt).total_seconds())
    if age_seconds < 0:
        freshness_status = "future"
    elif age_seconds > max_age_s:
        freshness_status = "stale"
    else:
        freshness_status = "current"

    blocking_reasons: list[str] = []
    incomplete_reasons: list[str] = []

    if not hmac.compare_digest(sc_contract_hash, compiled["contract_hash"]) or sc_contract_id != compiled["contract_id"] or sc_contract_ver != compiled["contract_version"]:
        blocking_reasons.append("replayed_prior_contract_version")

    if sc_set_id != eval_surface["held_out_set_id"] or not hmac.compare_digest(sc_set_sha, eval_surface["held_out_set_sha256"]):
        blocking_reasons.append("eval_set_hash_mismatch")

    # Cases validation (duplicate id and duplicate content_hash rejected outright).
    raw_cases = scorecard["cases"]
    if not isinstance(raw_cases, list):
        raise CapabilityContractFailure("malformed", "scorecard.cases must be a list", operation=operation)

    norm_cases: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()
    seen_case_hashes: dict[str, str] = {}
    missing_root_cause_ids: list[str] = []
    pass_count = 0
    fail_count = 0
    inconclusive_count = 0
    blocked_count = 0
    any_case_tokens = False

    for idx, raw_case in enumerate(raw_cases):
        cm = _require_mapping(raw_case, field_name=f"scorecard.cases[{idx}]", operation=operation)
        _reject_unknown_keys(cm, _KNOWN_CASE_KEYS, context=f"scorecard.cases[{idx}]", operation=operation)
        for req in ("case_id", "content_hash", "outcome"):
            if req not in cm:
                raise CapabilityContractFailure("malformed", f"scorecard.cases[{idx}] missing {req!r}", operation=operation)
        case_id = _require_ascii_id(cm["case_id"], field_name=f"scorecard.cases[{idx}].case_id", operation=operation)
        content_hash = _require_hex64(cm["content_hash"], field_name=f"scorecard.cases[{idx}].content_hash", operation=operation)
        outcome = cm["outcome"]
        if not isinstance(outcome, str) or outcome not in VALID_CASE_OUTCOMES:
            raise CapabilityContractFailure(
                "malformed",
                f"scorecard.cases[{idx}].outcome must be one of {sorted(VALID_CASE_OUTCOMES)}",
                operation=operation,
            )
        if case_id in seen_case_ids:
            raise CapabilityContractFailure(
                "conflict",
                f"Duplicate case_id {case_id!r} in scorecard rejected (count inflation blocked)",
                operation=operation,
            )
        if content_hash in seen_case_hashes:
            raise CapabilityContractFailure(
                "conflict",
                f"Duplicate content_hash for cases {seen_case_hashes[content_hash]!r} and {case_id!r} rejected (count inflation blocked)",
                operation=operation,
            )
        seen_case_ids.add(case_id)
        seen_case_hashes[content_hash] = case_id

        root_cause_id: str | None = None
        if "root_cause_id" in cm and cm["root_cause_id"] is not None:
            root_cause_id = _require_ascii_id(cm["root_cause_id"], field_name=f"scorecard.cases[{idx}].root_cause_id", operation=operation)
        if outcome == "fail" and root_cause_id is None:
            missing_root_cause_ids.append(case_id)

        content_tokens: list[str] | None = None
        if "content_tokens" in cm and cm["content_tokens"] is not None:
            content_tokens = _normalize_tokens_list(cm["content_tokens"], field_name=f"scorecard.cases[{idx}].content_tokens", operation=operation)
            any_case_tokens = True

        dur_s: int | Decimal | None = None
        if "duration_seconds" in cm and cm["duration_seconds"] is not None:
            dur_s = _require_decimal(cm["duration_seconds"], field_name=f"scorecard.cases[{idx}].duration_seconds", min_value=Decimal("0"), max_value=Decimal("10000000"), operation=operation)

        if outcome == "pass":
            pass_count += 1
        elif outcome == "fail":
            fail_count += 1
        elif outcome == "inconclusive":
            inconclusive_count += 1
        else:
            blocked_count += 1

        norm_cases.append({
            "case_id": case_id,
            "content_hash": content_hash,
            "outcome": outcome,
            "root_cause_id": root_cause_id,
            "content_tokens": content_tokens,
            "duration_seconds": dur_s,
        })

    norm_cases.sort(key=lambda c: c["case_id"])
    total_cases = len(norm_cases)
    derived_counts = {
        "total_cases": total_cases,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "inconclusive_count": inconclusive_count,
        "blocked_count": blocked_count,
    }

    if "counts" in scorecard and scorecard["counts"] is not None:
        sup_counts = _require_mapping(scorecard["counts"], field_name="scorecard.counts", operation=operation)
        _reject_unknown_keys(sup_counts, _KNOWN_COUNTS_KEYS, context="scorecard.counts", operation=operation)
        for ck, expected_val in derived_counts.items():
            if ck in sup_counts:
                got_val = _require_strict_int(sup_counts[ck], field_name=f"scorecard.counts.{ck}", min_value=0, max_value=MAX_HELD_OUT_CASES, operation=operation)
                if got_val != expected_val:
                    raise CapabilityContractFailure(
                        "integrity",
                        f"Supplied scorecard count {ck}={got_val} contradicts derived count {expected_val}",
                        operation=operation,
                        integrity_check="scorecard_counts",
                    )

    # Check dropped failing/held-out cases against authoritative list if provided.
    if expected_held_out_cases is not None:
        exp_hashes: set[str] = set()
        exp_ids: set[str] = set()
        for idx, ec in enumerate(expected_held_out_cases):
            ecm = _require_mapping(ec, field_name=f"expected_held_out_cases[{idx}]", operation=operation)
            exp_ids.add(_require_ascii_id(ecm["case_id"], field_name="expected_held_out_cases.case_id", operation=operation))
            exp_hashes.add(_require_hex64(ecm["content_hash"], field_name="expected_held_out_cases.content_hash", operation=operation))
        missing_ids = sorted(exp_ids - seen_case_ids)
        missing_hashes = sorted(exp_hashes - set(seen_case_hashes.keys()))
        if missing_ids or missing_hashes:
            blocking_reasons.append(f"dropped_held_out_cases:{len(missing_ids)}")

    # Rejected hypotheses must be retained (dropping them is a violation).
    raw_hyps = scorecard["rejected_hypotheses"]
    if not isinstance(raw_hyps, list):
        raise CapabilityContractFailure("malformed", "scorecard.rejected_hypotheses must be a list (never null)", operation=operation)
    norm_hyps: list[dict[str, str]] = []
    seen_hyp_ids: set[str] = set()
    for idx, raw_h in enumerate(raw_hyps):
        hm = _require_mapping(raw_h, field_name=f"scorecard.rejected_hypotheses[{idx}]", operation=operation)
        _reject_unknown_keys(hm, _KNOWN_HYPOTHESIS_KEYS, context=f"scorecard.rejected_hypotheses[{idx}]", operation=operation)
        for req in ("hypothesis_id", "reason_rejected", "evidence_ref"):
            if req not in hm:
                raise CapabilityContractFailure("malformed", f"rejected_hypotheses[{idx}] missing {req!r}", operation=operation)
        hid = _require_ascii_id(hm["hypothesis_id"], field_name=f"rejected_hypotheses[{idx}].hypothesis_id", operation=operation)
        if hid in seen_hyp_ids:
            raise CapabilityContractFailure("conflict", f"Duplicate hypothesis_id {hid!r} in rejected_hypotheses", operation=operation)
        seen_hyp_ids.add(hid)
        norm_hyps.append({
            "hypothesis_id": hid,
            "reason_rejected": _require_label(hm["reason_rejected"], field_name=f"rejected_hypotheses[{idx}].reason_rejected", operation=operation),
            "evidence_ref": _require_ascii_id(hm["evidence_ref"], field_name=f"rejected_hypotheses[{idx}].evidence_ref", operation=operation),
        })
    norm_hyps.sort(key=lambda h: h["hypothesis_id"])

    if "expected_rejected_hypothesis_ids" in scorecard and scorecard["expected_rejected_hypothesis_ids"] is not None:
        raw_exp_h = scorecard["expected_rejected_hypothesis_ids"]
        if not isinstance(raw_exp_h, list):
            raise CapabilityContractFailure("malformed", "expected_rejected_hypothesis_ids must be a list", operation=operation)
        exp_h_ids = {_require_ascii_id(x, field_name="expected_rejected_hypothesis_ids", operation=operation) for x in raw_exp_h}
        dropped_hyps = sorted(exp_h_ids - seen_hyp_ids)
        if dropped_hyps:
            blocking_reasons.append(f"dropped_rejected_hypotheses:{','.join(dropped_hyps)}")

    # Cost (missing reads null/unknown, never 0) + ledger cross-check + contract bounds check.
    cost_norm, cost_status = _validate_cost_observed(scorecard.get("cost"), operation=operation)
    cbounds = compiled["cost_bounds"]
    if cost_norm["steps"] is not None and cost_norm["steps"] > cbounds["max_steps"]:
        blocking_reasons.append(f"scorecard_cost_steps_exceeds_contract:{cost_norm['steps']}>{cbounds['max_steps']}")
    if cost_norm["tokens"] is not None and cost_norm["tokens"] > cbounds["max_tokens"]:
        blocking_reasons.append(f"scorecard_cost_tokens_exceeds_contract:{cost_norm['tokens']}>{cbounds['max_tokens']}")
    if cost_norm["cap_pct"] is not None and Decimal(cost_norm["cap_pct"]) > Decimal(str(cbounds["max_cap_pct"])):
        blocking_reasons.append(f"scorecard_cost_cap_pct_exceeds_contract:{cost_norm['cap_pct']}>{cbounds['max_cap_pct']}")
    if cost_norm["duration_seconds"] is not None and Decimal(cost_norm["duration_seconds"]) > Decimal(str(cbounds["max_duration_seconds"])):
        blocking_reasons.append(f"scorecard_cost_duration_exceeds_contract:{cost_norm['duration_seconds']}>{cbounds['max_duration_seconds']}")

    ledger_mismatch_reasons: list[str] = []
    if "ledger_refs" in scorecard and scorecard["ledger_refs"] is not None:
        lrefs = _require_mapping(scorecard["ledger_refs"], field_name="scorecard.ledger_refs", operation=operation)
        _reject_unknown_keys(lrefs, _KNOWN_LEDGER_REFS_KEYS, context="scorecard.ledger_refs", operation=operation)
        if "step_ledger" in lrefs and lrefs["step_ledger"] is not None:
            sl = _require_mapping(lrefs["step_ledger"], field_name="ledger_refs.step_ledger", operation=operation)
            _reject_unknown_keys(sl, _KNOWN_STEP_LEDGER_REF_KEYS, context="ledger_refs.step_ledger", operation=operation)
            if "steps_used" in sl:
                sl_steps = _require_strict_int(sl["steps_used"], field_name="ledger_refs.step_ledger.steps_used", min_value=0, max_value=MAX_MAX_STEPS * 100, operation=operation)
                if cost_norm["steps"] is None or cost_norm["steps"] != sl_steps:
                    ledger_mismatch_reasons.append(f"cost_steps_mismatch_ledger:{cost_norm['steps']}!={sl_steps}")
        if "budget_ledger" in lrefs and lrefs["budget_ledger"] is not None:
            bl = _require_mapping(lrefs["budget_ledger"], field_name="ledger_refs.budget_ledger", operation=operation)
            _reject_unknown_keys(bl, _KNOWN_BUDGET_LEDGER_REF_KEYS, context="ledger_refs.budget_ledger", operation=operation)
            if "tokens" in bl:
                bl_tok = _require_strict_int(bl["tokens"], field_name="ledger_refs.budget_ledger.tokens", min_value=0, max_value=MAX_MAX_TOKENS * 100, operation=operation)
                if cost_norm["tokens"] is None or cost_norm["tokens"] != bl_tok:
                    ledger_mismatch_reasons.append(f"cost_tokens_mismatch_ledger:{cost_norm['tokens']}!={bl_tok}")
            if "spend_pct" in bl:
                bl_pct = _require_decimal(bl["spend_pct"], field_name="ledger_refs.budget_ledger.spend_pct", min_value=Decimal("0"), max_value=Decimal("1000"), operation=operation)
                if cost_norm["cap_pct"] is None or Decimal(cost_norm["cap_pct"]) != Decimal(bl_pct):
                    ledger_mismatch_reasons.append(f"cost_cap_pct_mismatch_ledger:{cost_norm['cap_pct']}!={bl_pct}")
            if "duration_seconds" in bl:
                bl_dur = _require_decimal(bl["duration_seconds"], field_name="ledger_refs.budget_ledger.duration_seconds", min_value=Decimal("0"), max_value=Decimal("10000000"), operation=operation)
                if cost_norm["duration_seconds"] is None or Decimal(cost_norm["duration_seconds"]) != Decimal(bl_dur):
                    ledger_mismatch_reasons.append(f"cost_duration_mismatch_ledger:{cost_norm['duration_seconds']}!={bl_dur}")
    if ledger_mismatch_reasons:
        blocking_reasons.extend(ledger_mismatch_reasons)

    # Held-out leakage detection: id match, content_hash match, optional Jaccard near-dup.
    train_ids: set[str] = set()
    train_hashes: set[str] = set()
    train_token_records: list[tuple[str, list[str]]] = []
    any_train_tokens = False

    if "training_example_ids" in scorecard and scorecard["training_example_ids"] is not None:
        raw_tids = scorecard["training_example_ids"]
        if not isinstance(raw_tids, list):
            raise CapabilityContractFailure("malformed", "training_example_ids must be a list", operation=operation)
        for item in raw_tids:
            train_ids.add(_require_ascii_id(item, field_name="training_example_ids", operation=operation))

    if "training_example_hashes" in scorecard and scorecard["training_example_hashes"] is not None:
        raw_thashes = scorecard["training_example_hashes"]
        if not isinstance(raw_thashes, list):
            raise CapabilityContractFailure("malformed", "training_example_hashes must be a list", operation=operation)
        for item in raw_thashes:
            train_hashes.add(_require_hex64(item, field_name="training_example_hashes", operation=operation))

    if "training_examples" in scorecard and scorecard["training_examples"] is not None:
        raw_tex = scorecard["training_examples"]
        if not isinstance(raw_tex, list):
            raise CapabilityContractFailure("malformed", "training_examples must be a list", operation=operation)
        for idx, ex in enumerate(raw_tex):
            exm = _require_mapping(ex, field_name=f"training_examples[{idx}]", operation=operation)
            _reject_unknown_keys(exm, _KNOWN_TRAINING_EX_KEYS, context=f"training_examples[{idx}]", operation=operation)
            eid = _require_ascii_id(exm["example_id"], field_name=f"training_examples[{idx}].example_id", operation=operation)
            ehash = _require_hex64(exm["content_hash"], field_name=f"training_examples[{idx}].content_hash", operation=operation)
            train_ids.add(eid)
            train_hashes.add(ehash)
            if "content_tokens" in exm and exm["content_tokens"] is not None:
                toks = _normalize_tokens_list(exm["content_tokens"], field_name=f"training_examples[{idx}].content_tokens", operation=operation)
                train_token_records.append((eid, toks))
                any_train_tokens = True

    near_dup_mode = "jaccard_token_similarity" if (any_case_tokens and any_train_tokens) else "declared_opaque_hash_only"
    leakage_reasons: list[str] = []
    for c in norm_cases:
        if c["case_id"] in train_ids:
            leakage_reasons.append(f"held_out_leakage_id_match:{c['case_id']}")
        if c["content_hash"] in train_hashes:
            leakage_reasons.append(f"held_out_leakage_hash_match:{c['case_id']}")
        if c["content_tokens"] is not None and train_token_records:
            for tid, ttoks in train_token_records:
                if _jaccard_similarity(c["content_tokens"], ttoks) >= NEAR_DUPLICATE_JACCARD_THRESHOLD:
                    leakage_reasons.append(f"held_out_leakage_near_duplicate:{c['case_id']}:{tid}")
                    break
    if leakage_reasons:
        blocking_reasons.extend(leakage_reasons)

    # Incomplete checks: empty set, below min_cases, or failures missing root_cause_id.
    min_cases = int(eval_surface["min_cases"])
    if total_cases == 0:
        incomplete_reasons.append("empty_held_out_set")
    elif total_cases < min_cases:
        incomplete_reasons.append(f"insufficient_held_out_cases:{total_cases}<{min_cases}")
    if missing_root_cause_ids:
        incomplete_reasons.append(f"missing_root_cause_id:{','.join(sorted(missing_root_cause_ids))}")

    conf_dec = Decimal(str(eval_surface["confidence_level"])).normalize()
    score_interval = wilson_score_interval(pass_count, total_cases, confidence_level=conf_dec)
    pass_threshold = Decimal(str(eval_surface["pass_threshold"]))
    ci_lower = score_interval["ci_lower"]
    # Grove rule: strict greater-than on lower bound (tie = no promotion).
    passes_threshold = ci_lower is not None and Decimal(str(ci_lower)) > pass_threshold

    blocking_reasons = sorted(set(blocking_reasons))
    incomplete_reasons = sorted(set(incomplete_reasons))

    if blocking_reasons:
        status = "blocked"
        promotion_eligible = False
    elif freshness_status == "future":
        status = "unknown"
        promotion_eligible = False
        incomplete_reasons = sorted(set(incomplete_reasons + ["future_dated_scorecard"]))
    elif freshness_status == "stale":
        status = "stale"
        promotion_eligible = False
        incomplete_reasons = sorted(set(incomplete_reasons + ["stale_scorecard"]))
    elif incomplete_reasons:
        status = "incomplete"
        promotion_eligible = False
    elif not passes_threshold:
        status = "below_threshold"
        promotion_eligible = False
    else:
        status = "passed"
        promotion_eligible = cost_status == "complete"

    reasons = list(blocking_reasons) + list(incomplete_reasons)
    if status == "below_threshold":
        reasons.append(f"ci_lower_not_above_threshold:{ci_lower}<={pass_threshold}")
    if cost_status == "unknown":
        reasons.append("unknown_cost_blocks_promotion")
    elif cost_status == "partial":
        reasons.append("partial_cost_blocks_promotion")

    # Optional Decepticon #8 fleet scope gate (promotion input; never weakens interval or cost gates).
    scope_gate_fields: dict[str, Any] = {}
    if fleet_scope_score is not None:
        from .fleet_scope import FleetScopeFailure, verify_score_seal_only

        try:
            verified_scope = verify_score_seal_only(
                fleet_scope_score,
                expected_as_of_utc=auth_now_str,
                operation=operation,
            )
        except FleetScopeFailure as exc:
            raise CapabilityContractFailure(
                exc.failure_kind,
                f"Invalid fleet_scope_score: {exc.reason}",
                operation=operation,
                integrity_check=exc.integrity_check,
            ) from exc
        cap_entry = next(
            (pc for pc in verified_scope["per_capability"] if pc.get("capability_id") == cap_id),
            None,
        )
        scope_reasons: list[str] = []
        if verified_scope["freshness_status"] != "current":
            scope_status = "stale" if verified_scope["freshness_status"] == "stale" else "unknown"
            scope_reasons.append(f"fleet_scope_{scope_status}_blocks_promotion")
        elif cap_entry is None or cap_entry.get("denominator", 0) == 0:
            scope_status = "unmeasured"
            scope_reasons.append("fleet_scope_unmeasured_blocks_promotion")
        else:
            scope_status = str(cap_entry.get("status") or "unknown")
            if scope_status != "adherent":
                scope_reasons.append(f"fleet_scope_{scope_status}_blocks_promotion")
        if scope_reasons:
            promotion_eligible = False
            reasons.extend(scope_reasons)
        scope_gate_fields = {
            "fleet_scope_status": scope_status,
            "fleet_scope_score_seal": verified_scope["score_seal"],
            "fleet_scope_freshness": verified_scope["freshness_status"],
            "fleet_scope_reasons": scope_reasons,
        }

    core_for_hash: dict[str, Any] = {
        "schema": CAPABILITY_SCORECARD_SCHEMA,
        "scorecard_id": scorecard_id,
        "capability_id": cap_id,
        "contract_id": sc_contract_id,
        "contract_version": sc_contract_ver,
        "contract_hash": sc_contract_hash,
        "held_out_set_id": sc_set_id,
        "held_out_set_sha256": sc_set_sha,
        "evaluated_at_utc": eval_utc_str,
        "cases": [
            {
                "case_id": c["case_id"],
                "content_hash": c["content_hash"],
                "outcome": c["outcome"],
                "root_cause_id": c["root_cause_id"],
                "duration_seconds": c["duration_seconds"],
            }
            for c in norm_cases
        ],
        "rejected_hypotheses": norm_hyps,
        "cost": cost_norm,
        "counts": derived_counts,
        "score_interval": score_interval,
        "pass_threshold": pass_threshold,
        "min_cases": min_cases,
        "leakage_detected": len(leakage_reasons) > 0,
        "leakage_reasons": sorted(set(leakage_reasons)),
        "near_duplicate_check_mode": near_dup_mode,
        "missing_root_cause_case_ids": sorted(missing_root_cause_ids),
        "notes": notes,
    }
    scorecard_hash = _canonical_json_bytes_hash(core_for_hash)
    scorecard_seal = SCORECARD_SEAL_PREFIX + scorecard_hash

    return {
        **_to_plain_json_value(core_for_hash),
        "cost_status": cost_status,
        "freshness_status": freshness_status,
        "age_seconds": age_seconds,
        "max_scorecard_age_seconds": max_age_s,
        "status": status,
        "promotion_eligible": promotion_eligible,
        "passes_threshold": passes_threshold,
        "rejected_hypothesis_count": len(norm_hyps),
        "blocking_reasons": blocking_reasons,
        "incomplete_reasons": incomplete_reasons,
        "reasons": reasons,
        "absence_claimable": False,
        "scorecard_hash": scorecard_hash,
        "scorecard_seal": scorecard_seal,
        **scope_gate_fields,
    }


def evaluate_capability_scorecard(
    scorecard: Mapping[str, Any],
    *,
    contract: Mapping[str, Any],
    expected_capability_id: str | None = None,
    now_utc: str | None = None,
    expected_held_out_cases: list[Mapping[str, Any]] | None = None,
    fleet_scope_score: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate and seal a deterministic held-out scorecard against a capability contract."""
    return _evaluate_scorecard_internal(
        scorecard,
        contract=contract,
        expected_capability_id=expected_capability_id,
        now_utc=now_utc,
        expected_held_out_cases=expected_held_out_cases,
        fleet_scope_score=fleet_scope_score,
        operation="evaluate_capability_scorecard",
    )


def verify_capability_scorecard(
    scorecard: Mapping[str, Any],
    *,
    contract: Mapping[str, Any],
    expected_capability_id: str | None = None,
    now_utc: str | None = None,
    expected_held_out_cases: list[Mapping[str, Any]] | None = None,
    fleet_scope_score: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Re-derive every scorecard metric, interval, leakage flag, and verdict; reject any supplied mismatch."""
    op = "verify_capability_scorecard"
    derived = _evaluate_scorecard_internal(
        scorecard,
        contract=contract,
        expected_capability_id=expected_capability_id,
        now_utc=now_utc,
        expected_held_out_cases=expected_held_out_cases,
        fleet_scope_score=fleet_scope_score,
        operation=op,
    )
    if "compliant" in scorecard:
        sup_comp = _require_strict_bool(scorecard["compliant"], field_name="scorecard.compliant", operation=op)
        if sup_comp != (derived["status"] == "passed"):
            raise CapabilityContractFailure(
                "integrity",
                f"Forged scorecard.compliant={sup_comp} disagrees with derived status={derived['status']!r}",
                operation=op,
                integrity_check="scorecard.compliant",
            )
    if "promotion_eligible" in scorecard:
        sup_pe = _require_strict_bool(scorecard["promotion_eligible"], field_name="scorecard.promotion_eligible", operation=op)
        if sup_pe != derived["promotion_eligible"]:
            raise CapabilityContractFailure(
                "integrity",
                f"Forged scorecard.promotion_eligible={sup_pe} disagrees with derived {derived['promotion_eligible']}",
                operation=op,
                integrity_check="scorecard.promotion_eligible",
            )
    if "status" in scorecard:
        if scorecard["status"] != derived["status"]:
            raise CapabilityContractFailure(
                "integrity",
                f"Forged scorecard.status={scorecard['status']!r} disagrees with derived {derived['status']!r}",
                operation=op,
                integrity_check="scorecard.status",
            )
    if "absence_claimable" in scorecard and scorecard["absence_claimable"] is not False:
        raise CapabilityContractFailure(
            "integrity",
            "scorecard.absence_claimable must strictly be false",
            operation=op,
            integrity_check="scorecard.absence_claimable",
        )
    if "score_interval" in scorecard:
        sup_iv = _require_mapping(scorecard["score_interval"], field_name="scorecard.score_interval", operation=op)
        if _to_plain_json_value(sup_iv) != derived["score_interval"]:
            raise CapabilityContractFailure(
                "integrity",
                "scorecard.score_interval disagrees with recomputed Wilson score interval",
                operation=op,
                integrity_check="scorecard.score_interval",
            )
    if "scorecard_hash" in scorecard:
        dh = _require_hex64(scorecard["scorecard_hash"], field_name="scorecard.scorecard_hash", operation=op)
        if not hmac.compare_digest(dh, derived["scorecard_hash"]):
            raise CapabilityContractFailure(
                "integrity",
                "scorecard.scorecard_hash mismatch (forged or edited scorecard)",
                operation=op,
                integrity_check="scorecard.scorecard_hash",
            )
    if "scorecard_seal" in scorecard:
        ds = scorecard["scorecard_seal"]
        if not isinstance(ds, str) or not _CAPS_SEAL_RX.fullmatch(ds):
            raise CapabilityContractFailure("malformed", "scorecard.scorecard_seal must be 'caps:<64 hex>'", operation=op)
        if not hmac.compare_digest(ds, derived["scorecard_seal"]):
            raise CapabilityContractFailure(
                "integrity",
                "scorecard.scorecard_seal mismatch (forged or edited scorecard)",
                operation=op,
                integrity_check="scorecard.scorecard_seal",
            )
    return derived


def audit_fleet_capability_contracts(
    repo_root: str | Path,
    *,
    contracted_capability_ids: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Enumerate all fleet recipes and microkernel capabilities dynamically with derived contract counts."""
    root = Path(repo_root)
    contracted = set(contracted_capability_ids or ())

    recipes_dir = root / "recipes"
    recipe_ids: list[str] = []
    if recipes_dir.is_dir():
        for rf in sorted(recipes_dir.glob("*.json")):
            if rf.is_symlink():
                continue
            recipe_ids.append(rf.stem)

    harness_caps: list[str] = []
    for mk_path in sorted(root.glob("harness-*/microkernel.json")):
        if mk_path.is_symlink():
            continue
        doc = strict_read_contract_json(mk_path, operation="audit_fleet_capability_contracts")
        hname = mk_path.parent.name
        for cap in doc.get("capabilities") or []:
            if isinstance(cap, str) and cap.strip():
                harness_caps.append(f"{hname}:{cap.strip()}")

    recipe_entries = [
        {"id": rid, "kind": "recipe", "contract_status": "contracted" if rid in contracted else "unknown", "absence_claimable": False}
        for rid in recipe_ids
    ]
    cap_entries = [
        {"id": cid, "kind": "capability", "contract_status": "contracted" if cid in contracted else "unknown", "absence_claimable": False}
        for cid in sorted(set(harness_caps))
    ]
    all_entries = recipe_entries + cap_entries
    contracted_count = sum(1 for e in all_entries if e["contract_status"] == "contracted")
    unknown_count = sum(1 for e in all_entries if e["contract_status"] == "unknown")

    return {
        "recipe_count": len(recipe_entries),
        "capability_count": len(cap_entries),
        "total_count": len(all_entries),
        "contracted_count": contracted_count,
        "unknown_count": unknown_count,
        "all_capabilities_contracted": unknown_count == 0 and len(all_entries) > 0,
        "all_contracted_claim_blocked": unknown_count > 0 or len(all_entries) == 0,
        "absence_claimable": False,
        "recipes_unknown": [e["id"] for e in recipe_entries if e["contract_status"] == "unknown"],
        "capabilities_unknown": [e["id"] for e in cap_entries if e["contract_status"] == "unknown"],
        "entries": all_entries,
    }


def check_fleet_all_contracted_claim(fleet_audit: Mapping[str, Any]) -> None:
    """Block any fleet-level 'all capabilities contracted' claim while any capability reads unknown."""
    unknown_count = fleet_audit.get("unknown_count")
    if not isinstance(unknown_count, int) or isinstance(unknown_count, bool) or unknown_count > 0 or fleet_audit.get("total_count", 0) == 0:
        raise CapabilityContractFailure(
            "integrity",
            f"Fleet-level 'all capabilities contracted' claim blocked: {unknown_count} capability/recipe entries read unknown",
            operation="check_fleet_all_contracted_claim",
            integrity_check="fleet_all_contracted",
        )


def evaluate_capability_contracts_manifest(
    manifest: Mapping[str, Any],
    *,
    now_utc: str | None = None,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a capability contracts + scorecards manifest and emit a sealed report."""
    op = "evaluate_capability_contracts_manifest"
    _require_mapping(manifest, field_name="manifest", operation=op)
    _reject_unknown_keys(manifest, _KNOWN_MANIFEST_KEYS, context="capability_contracts_manifest", operation=op)
    if manifest.get("schema") != CAPABILITY_CONTRACTS_MANIFEST_SCHEMA:
        raise CapabilityContractFailure(
            "malformed",
            f"manifest.schema must be {CAPABILITY_CONTRACTS_MANIFEST_SCHEMA!r}",
            operation=op,
        )
    case_id = _require_ascii_id(manifest["case_id"], field_name="manifest.case_id", operation=op)
    auth_now = now_utc if now_utc is not None else manifest.get("as_of_utc")
    if auth_now is None:
        auth_now = utc_now_iso()
    _, auth_now_str = _parse_iso_utc_strict(auth_now, field_name="as_of_utc", operation=op)

    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise CapabilityContractFailure("malformed", "manifest.cases must be a non-empty list", operation=op)

    case_results: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()
    contracted_cap_ids: set[str] = set()
    counts = {
        "case_count": 0,
        "compliant_count": 0,
        "violation_count": 0,
        "incomplete_count": 0,
        "unknown_count": 0,
        "scorecard_passed_count": 0,
        "scorecard_blocked_count": 0,
        "scorecard_incomplete_count": 0,
        "scorecard_below_threshold_count": 0,
        "scorecard_stale_or_unknown_count": 0,
    }

    for idx, rc in enumerate(raw_cases):
        cm = _require_mapping(rc, field_name=f"manifest.cases[{idx}]", operation=op)
        _reject_unknown_keys(cm, _KNOWN_MANIFEST_CASE_KEYS, context=f"manifest.cases[{idx}]", operation=op)
        cid = _require_ascii_id(cm["case_id"], field_name=f"manifest.cases[{idx}].case_id", operation=op)
        if cid in seen_case_ids:
            raise CapabilityContractFailure("conflict", f"Duplicate manifest case_id {cid!r}", operation=op)
        seen_case_ids.add(cid)
        cap_id = _require_ascii_id(cm["capability_id"], field_name=f"manifest.cases[{idx}].capability_id", operation=op)
        desc = _require_label(cm.get("description", ""), field_name=f"manifest.cases[{idx}].description", allow_empty=True, operation=op)
        contract_raw = cm.get("contract")
        run_raw = cm.get("run_record")
        check_opts = cm.get("check_options")

        chk = check_run_against_contract(cap_id, contract_raw, run_raw, check_options=check_opts, operation=op)
        if contract_raw is not None:
            contracted_cap_ids.add(cap_id)

        verdict = chk["verdict"]
        counts["case_count"] += 1
        if verdict == "compliant":
            counts["compliant_count"] += 1
        elif verdict == "violation":
            counts["violation_count"] += 1
        elif verdict == "incomplete":
            counts["incomplete_count"] += 1
        else:
            counts["unknown_count"] += 1

        sc_result: dict[str, Any] | None = None
        if "scorecard" in cm and cm["scorecard"] is not None:
            if contract_raw is None:
                sc_result = {
                    "capability_id": cap_id,
                    "status": "unknown",
                    "promotion_eligible": False,
                    "absence_claimable": False,
                    "reasons": ["no_contract_declared"],
                }
                counts["scorecard_stale_or_unknown_count"] += 1
            else:
                sc_result = verify_capability_scorecard(
                    cm["scorecard"],
                    contract=contract_raw,
                    expected_capability_id=cap_id,
                    now_utc=auth_now_str,
                )
                sst = sc_result["status"]
                if sst == "passed":
                    counts["scorecard_passed_count"] += 1
                elif sst == "blocked":
                    counts["scorecard_blocked_count"] += 1
                elif sst == "incomplete":
                    counts["scorecard_incomplete_count"] += 1
                elif sst == "below_threshold":
                    counts["scorecard_below_threshold_count"] += 1
                else:
                    counts["scorecard_stale_or_unknown_count"] += 1

        case_results.append({
            "case_id": cid,
            "description": desc,
            "capability_id": cap_id,
            "contract_check": chk,
            "scorecard": sc_result,
            "contract_status": chk["contract_status"],
            "verdict": verdict,
            "absence_claimable": False,
        })

    if repo_root is not None:
        fleet_view = audit_fleet_capability_contracts(repo_root, contracted_capability_ids=contracted_cap_ids)
    else:
        fleet_caps = list(manifest.get("fleet_capabilities") or [])
        if fleet_caps:
            entries = [
                {"id": _require_ascii_id(fc, field_name="fleet_capabilities", operation=op), "contract_status": "contracted" if fc in contracted_cap_ids else "unknown", "absence_claimable": False}
                for fc in sorted(set(fleet_caps))
            ]
        else:
            entries = [
                {"id": cr["capability_id"], "contract_status": "unknown" if cr["contract_status"] == "unknown" else "contracted", "absence_claimable": False}
                for cr in case_results
            ]
        c_cnt = sum(1 for e in entries if e["contract_status"] == "contracted")
        u_cnt = sum(1 for e in entries if e["contract_status"] == "unknown")
        fleet_view = {
            "total_count": len(entries),
            "contracted_count": c_cnt,
            "unknown_count": u_cnt,
            "all_capabilities_contracted": u_cnt == 0 and len(entries) > 0,
            "all_contracted_claim_blocked": u_cnt > 0 or len(entries) == 0,
            "absence_claimable": False,
            "entries": entries,
        }

    if counts["violation_count"] > 0 or counts["scorecard_blocked_count"] > 0:
        report_status = "violation"
    elif counts["incomplete_count"] > 0 or counts["unknown_count"] > 0 or counts["scorecard_incomplete_count"] > 0:
        report_status = "partial"
    else:
        report_status = "compliant"

    report_core: dict[str, Any] = {
        "schema": CAPABILITY_CONTRACTS_REPORT_SCHEMA,
        "case_id": case_id,
        "as_of_utc": auth_now_str,
        "status": report_status,
        "counts": counts,
        "fleet_view": fleet_view,
        "cases": case_results,
        "absence_claimable": False,
        "limitations": list(CAPABILITY_CONTRACTS_LIMITATIONS),
    }
    report_hash = _canonical_json_bytes_hash(report_core)
    return {
        **report_core,
        "report_hash": report_hash,
        "report_seal": REPORT_SEAL_PREFIX + report_hash,
    }


__all__ = [
    "CAPABILITY_CONTRACTS_LIMITATIONS",
    "CAPABILITY_CONTRACTS_MANIFEST_SCHEMA",
    "CAPABILITY_CONTRACTS_REPORT_SCHEMA",
    "CAPABILITY_CONTRACT_CHECK_SCHEMA",
    "CAPABILITY_CONTRACT_SCHEMA",
    "CAPABILITY_SCORECARD_SCHEMA",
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
    "NEAR_DUPLICATE_JACCARD_THRESHOLD",
    "REPORT_SEAL_PREFIX",
    "SCORECARD_SEAL_PREFIX",
    "SUPPORTED_CONFIDENCE_LEVELS",
    "UNWIRED_CONTRACT_SURFACES",
    "VALID_CASE_OUTCOMES",
    "VALID_NEGATIVE_CONTROL_STATUSES",
    "VALID_VERIFICATION_METHODS",
    "WIRED_CONTRACT_SURFACES",
    "CapabilityContractFailure",
    "audit_fleet_capability_contracts",
    "check_fleet_all_contracted_claim",
    "check_run_against_contract",
    "compile_capability_contract",
    "evaluate_capability_contracts_manifest",
    "evaluate_capability_scorecard",
    "strict_parse_contract_json",
    "strict_read_contract_json",
    "verify_capability_contract",
    "verify_capability_scorecard",
    "verify_contract_check_record",
    "wilson_score_interval",
]
