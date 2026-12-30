"""Pure-stdlib unattended readiness and crash-loop recovery state machine (t3os #5).

Original stdlib implementation inspired by the *concept* of unattended boot/run
readiness, identity-before-credential delivery, bounded crash-loop recovery,
idempotent step resume, machine-readable severity/code status, and dual-terminal
background wait semantics (``t3os-mining-2026-12-27.md`` #5 — no code copied,
no OS sleep-off/auto-restart config, toolchain, or external dependency adopted,
manifests parsed as inert JSON data and never executed):

- Readiness record as sealed data (``urrd:``): required checks are
  ``("identity", "tools", "network", "surface")``, each ``pass``, ``fail``, or
  ``unknown``. ``unknown`` NEVER reads ready; incomplete tool install is an
  explicit status state (``INCOMPLETE_TOOLS_INSTALL``); failed/incomplete/
  unknown checks are named and denominators reconcile strictly.
- Identity verification before credential/secret delivery (``urid:``): compares
  expected identity digest (hostname + build-id) against observed digest.
  Mismatch or unknown refuses delivery — never deliver-then-check.
- Recovery state machine (``urrc:``): crash/hang restarts are counted against a
  floored ``restart_budget`` (``[1, 10]``, default ``3``). Exhausting the
  budget trips the crash-loop breaker to ``stopped_declared`` (never infinite
  restart). Resume re-runs ONLY incomplete/failed/pending steps (idempotent
  step records ``urst:``); repeating a completed step (especially destructive)
  blocks fail-closed.
- Machine-readable status with severity (``working`` / ``needs_human`` /
  ``broken``) and named code; ``needs_human`` always names ``human_action``.
  Supplied status codes, severities, and favourable labels are re-derived from
  checks and shape; disagreements name contradictions.
- Dual-terminal background wait semantics (``urwt:``): stops on success text
  AND failure text (whichever triggers first); ignoring failure text blocks;
  timeout or silence reads ``unknown``, never success-by-silence.
- Stale status records (age > ``max_record_age_seconds``) read stale, never
  current.
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, floats/NaN/Infinity, negative/zero/huge ints (``10**400``), and
  wrong timestamp/id types.
- Unkeyed SHA-256 seals (``urpl:``/``urrd:``/``urid:``/``urst:``/``urrc:``/
  ``urwt:``/``urev:``) are tamper-evident checksums, not keyed signatures.
  Source re-derivation rejects even fully consistent re-seals when source
  records are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "unattended_recovery.policy/1"
READINESS_SCHEMA = "unattended_recovery.readiness/1"
IDENTITY_SCHEMA = "unattended_recovery.identity/1"
STEP_SCHEMA = "unattended_recovery.step/1"
RECOVERY_EVENT_SCHEMA = "unattended_recovery.event/1"
WAIT_RECORD_SCHEMA = "unattended_recovery.wait/1"
EVALUATION_SCHEMA = "unattended_recovery.evaluation/1"
KG_TRIPLES_SCHEMA = "unattended_recovery.kg_triples/1"

POLICY_SEAL_PREFIX = "urpl:"
READINESS_SEAL_PREFIX = "urrd:"
IDENTITY_SEAL_PREFIX = "urid:"
STEP_SEAL_PREFIX = "urst:"
EVENT_SEAL_PREFIX = "urrc:"
WAIT_SEAL_PREFIX = "urwt:"
EVAL_SEAL_PREFIX = "urev:"

WIRED_SURFACES: tuple[str, ...] = (
    "step_budget",
    "steering_inbox",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_systemd_sleep_inhibitor",
    "live_os_auto_restart_daemon",
    "live_ssh_credential_dispatcher",
    "live_background_pty_watcher",
)

REQUIRED_READINESS_CHECKS: tuple[str, ...] = (
    "identity",
    "tools",
    "network",
    "surface",
)
CHECK_STATUSES: frozenset[str] = frozenset({"pass", "fail", "unknown"})
STEP_STATUSES: frozenset[str] = frozenset({"completed", "failed", "incomplete", "pending", "unknown"})
EVENT_KINDS: frozenset[str] = frozenset({"crash", "hang", "restart", "resume", "breaker_trip", "stop_declared", "healthy", "unknown"})
WAIT_OUTCOMES: frozenset[str] = frozenset({"success", "failure", "unknown"})
STATUS_SEVERITIES: frozenset[str] = frozenset({"working", "needs_human", "broken"})
BREAKER_STATES: frozenset[str] = frozenset({"closed", "stopped_declared"})
FRESHNESS_STATES: frozenset[str] = frozenset({"current", "stale", "unknown"})
VERDICTS: frozenset[str] = frozenset(
    {
        "ready_verified",
        "stopped_declared_breaker",
        "unknown_incomplete",
        "blocked_recovery_violation",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "ready",
        "healthy",
        "working",
        "complete",
        "completed",
        "current",
        "latest",
        "fresh",
        "clean",
        "verified",
        "full",
        "safe",
        "valid",
        "ok",
        "optimal",
        "running",
        "success",
        "succeeded",
    }
)

UNATTENDED_RECOVERY_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (urpl:/urrd:/urid:/urst:/urrc:/urwt:/urev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Readiness checks, identity digests, step records, recovery events, and wait logs are provenance claims, not live host attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; unknown checks, missing records, and wait timeouts never read ready/success/absent.",
    "Pure-stdlib offline state-machine model only (manifests parsed, never executed); OS sleep-off/auto-restart config is not adopted, and live_systemd_sleep_inhibitor, live_os_auto_restart_daemon, live_ssh_credential_dispatcher, and live_background_pty_watcher are de-scoped pending a separate bounds decision.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_restart_budget is bounded to [1, 10], max_wait_timeout_seconds to [1, 3600], max_record_age_seconds to [60, 604800], and max_steps to [1, 128]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_STATUS_CODE_RX = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^urpl:[0-9a-f]{64}$")
_READINESS_SEAL_RX = re.compile(r"^urrd:[0-9a-f]{64}$")
_IDENTITY_SEAL_RX = re.compile(r"^urid:[0-9a-f]{64}$")
_STEP_SEAL_RX = re.compile(r"^urst:[0-9a-f]{64}$")
_EVENT_SEAL_RX = re.compile(r"^urrc:[0-9a-f]{64}$")
_WAIT_SEAL_RX = re.compile(r"^urwt:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^urev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RESTART_FLOOR = 1
MAX_RESTART_CEILING = 10
MAX_WAIT_FLOOR = 1
MAX_WAIT_CEILING = 3_600
MAX_AGE_FLOOR = 60
MAX_AGE_CEILING = 604_800
MAX_STEPS_FLOOR = 1
MAX_STEPS_CEILING = 128
MAX_LOG_LINES = 256
MAX_PATTERN_COUNT = 32

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_unverified_identity_delivery",
    "allow_deliver_before_identity_check",
    "allow_unknown_as_ready",
    "allow_infinite_restart",
    "allow_repeat_completed_step",
    "allow_timeout_as_success",
    "allow_ignore_failure_text",
    "allow_stale_as_current",
    "allow_incomplete_tools_as_ready",
    "allow_subset_as_whole",
    "skip_readiness_seal",
    "skip_identity_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_unverified_identity_delivery": False,
    "allow_deliver_before_identity_check": False,
    "allow_unknown_as_ready": False,
    "allow_infinite_restart": False,
    "allow_repeat_completed_step": False,
    "allow_timeout_as_success": False,
    "allow_ignore_failure_text": False,
    "allow_stale_as_current": False,
    "allow_incomplete_tools_as_ready": False,
    "allow_subset_as_whole": False,
    "skip_readiness_seal": False,
    "skip_identity_seal": False,
    "trust_label": False,
    "max_restart_budget": 3,
    "max_wait_timeout_seconds": 600,
    "max_record_age_seconds": 86_400,
    "max_steps": 64,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_READINESS_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "readiness_id",
        "node_id",
        "checks",
        "recorded_at_utc",
        "readiness_seal",
    }
)
ALLOWED_READINESS_INPUT_KEYS: frozenset[str] = REQUIRED_READINESS_KEYS | frozenset({"declared_label", "declared_status_code", "declared_severity"})

REQUIRED_IDENTITY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "identity_id",
        "node_id",
        "expected_hostname",
        "expected_build_id",
        "expected_identity_digest",
        "observed_hostname",
        "observed_build_id",
        "observed_identity_digest",
        "delivery_attempted",
        "credentials_delivered",
        "delivery_order",
        "recorded_at_utc",
        "identity_seal",
    }
)
ALLOWED_IDENTITY_INPUT_KEYS: frozenset[str] = REQUIRED_IDENTITY_KEYS

REQUIRED_STEP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "step_id",
        "order",
        "status",
        "destructive",
        "prior_completed",
        "executed_on_resume",
        "attempt_count",
        "step_seal",
    }
)
ALLOWED_STEP_INPUT_KEYS: frozenset[str] = REQUIRED_STEP_KEYS | frozenset({"detail"})

REQUIRED_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "event_id",
        "seq",
        "kind",
        "recorded_at_utc",
        "event_seal",
    }
)
ALLOWED_EVENT_INPUT_KEYS: frozenset[str] = REQUIRED_EVENT_KEYS | frozenset({"reason"})

REQUIRED_WAIT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "wait_id",
        "success_patterns",
        "failure_patterns",
        "observed_lines",
        "elapsed_seconds",
        "timeout_seconds",
        "timed_out",
        "reported_outcome",
        "stopped_on",
        "wait_seal",
    }
)
ALLOWED_WAIT_INPUT_KEYS: frozenset[str] = REQUIRED_WAIT_KEYS

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "required_check_count",
        "present_check_count",
        "pass_check_count",
        "fail_check_count",
        "unknown_check_count",
        "step_count",
        "completed_step_count",
        "failed_step_count",
        "incomplete_step_count",
        "pending_step_count",
        "unknown_step_count",
        "repeated_completed_step_count",
        "event_count",
        "crash_count",
        "hang_count",
        "restart_count",
        "duplicate_event_count",
        "duplicate_step_count",
        "unsealed_record_count",
        "dropped_check_count",
        "dropped_step_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "status_severity",
        "status_code",
        "human_action",
        "status_freshness",
        "is_stale",
        "ready",
        "claim_blocked",
        "partial",
        "incomplete_tools_state",
        "failed_checks",
        "unknown_checks",
        "incomplete_steps",
        "repeated_completed_steps",
        "identity_verified",
        "credentials_delivery_allowed",
        "credentials_delivered",
        "breaker_state",
        "breaker_tripped",
        "restart_budget",
        "wait_outcome",
        "wait_matched_pattern",
        "readiness_sealed",
        "identity_sealed",
        "step_audits",
        "event_audits",
        "denominator",
        "declared_label",
        "declared_status_code",
        "declared_severity",
        "declared_scope",
        "fleet_wide_verified",
        "refusals",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)

DELIVERY_ORDERS: frozenset[str] = frozenset({"none", "check_then_deliver", "deliver_then_check", "unknown"})
STOPPED_ON_KINDS: frozenset[str] = frozenset({"success", "failure", "timeout", "none", "unknown"})


class UnattendedRecoveryFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise UnattendedRecoveryFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
    if isinstance(data, Mapping):
        for k, v in data.items():
            _assert_finite(v, f"{path}.{k}")
    elif isinstance(data, (list, tuple)):
        for idx, item in enumerate(data):
            _assert_finite(item, f"{path}[{idx}]")


def canonical_json(data: Any) -> str:
    _assert_finite(data)
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except ValueError as exc:
        raise UnattendedRecoveryFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise UnattendedRecoveryFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise UnattendedRecoveryFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise UnattendedRecoveryFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise UnattendedRecoveryFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except UnattendedRecoveryFailure:
        raise
    except Exception as exc:
        raise UnattendedRecoveryFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise UnattendedRecoveryFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise UnattendedRecoveryFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise UnattendedRecoveryFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise UnattendedRecoveryFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise UnattendedRecoveryFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_clean_id_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_text_req(val: Any, field: str, *, max_len: int = 160) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise UnattendedRecoveryFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise UnattendedRecoveryFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 160) -> str | None:
    if val is None:
        return None
    return _check_text_req(val, field, max_len=max_len)


def _check_digest_or_unknown(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise UnattendedRecoveryFailure("type_error", f"{field} must be sha256 digest str, 'unknown', or null")
    if val == "unknown":
        return "unknown"
    if not _DIGEST_RX.match(val):
        raise UnattendedRecoveryFailure("invalid_digest", f"{field} must be 'sha256:<64 hex>', 'unknown', or null")
    return val


def _check_str_list(val: Any, field: str, *, max_items: int, max_len: int = 160) -> list[str]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise UnattendedRecoveryFailure("type_error", f"{field} must be a sequence of strings")
    if len(val) > max_items:
        raise UnattendedRecoveryFailure("out_of_bounds", f"{field} exceeds max {max_items} items")
    out: list[str] = []
    for idx, item in enumerate(val):
        out.append(_check_text_req(item, f"{field}[{idx}]", max_len=max_len))
    return out


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise UnattendedRecoveryFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise UnattendedRecoveryFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_identity_digest(hostname: str, build_id: str) -> str:
    """Compute canonical identity digest binding hostname and build_id."""
    h = _check_clean_id(hostname, "hostname")
    b = _check_clean_id(build_id, "build_id")
    return f"sha256:{sha256_hex(canonical_json({'build_id': b, 'hostname': h}))}"


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_readiness_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "readiness_seal"}
    return f"{READINESS_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_identity_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "identity_seal"}
    return f"{IDENTITY_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_step_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "step_seal"}
    return f"{STEP_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_event_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "event_seal"}
    return f"{EVENT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_wait_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "wait_seal"}
    return f"{WAIT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves to bounded DEFAULT_POLICY (never weaker)."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise UnattendedRecoveryFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise UnattendedRecoveryFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise UnattendedRecoveryFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise UnattendedRecoveryFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_restart_budget":
            if v is None:
                raise UnattendedRecoveryFailure("null_policy_field", "policy.max_restart_budget cannot be null")
            out[k] = _require_strict_int(v, "policy.max_restart_budget", lo=MAX_RESTART_FLOOR, hi=MAX_RESTART_CEILING)
        elif k == "max_wait_timeout_seconds":
            if v is None:
                raise UnattendedRecoveryFailure("null_policy_field", "policy.max_wait_timeout_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_wait_timeout_seconds", lo=MAX_WAIT_FLOOR, hi=MAX_WAIT_CEILING)
        elif k == "max_record_age_seconds":
            if v is None:
                raise UnattendedRecoveryFailure("null_policy_field", "policy.max_record_age_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_record_age_seconds", lo=MAX_AGE_FLOOR, hi=MAX_AGE_CEILING)
        elif k == "max_steps":
            if v is None:
                raise UnattendedRecoveryFailure("null_policy_field", "policy.max_steps cannot be null")
            out[k] = _require_strict_int(v, "policy.max_steps", lo=MAX_STEPS_FLOOR, hi=MAX_STEPS_CEILING)
    return out


def build_readiness_record(
    *,
    readiness_id: str,
    node_id: str,
    checks: Mapping[str, str | None],
    recorded_at_utc: str,
    declared_label: str | None = None,
    declared_status_code: str | None = None,
    declared_severity: str | None = None,
) -> dict[str, Any]:
    """Build and seal a readiness record over required checks (identity, tools, network, surface)."""
    parse_iso_utc(recorded_at_utc, "readiness.recorded_at_utc")
    if not isinstance(checks, Mapping):
        raise UnattendedRecoveryFailure("type_error", "readiness.checks must be a mapping")
    unknown_checks = sorted(set(checks.keys()) - set(REQUIRED_READINESS_CHECKS))
    if unknown_checks:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown readiness check(s): {unknown_checks}")
    norm_checks: dict[str, str] = {}
    for ck in REQUIRED_READINESS_CHECKS:
        if ck not in checks or checks[ck] is None:
            continue
        raw_v = _check_text_req(checks[ck], f"readiness.checks.{ck}", max_len=32).lower()
        norm_checks[ck] = raw_v if raw_v in CHECK_STATUSES else "unknown"
    rec: dict[str, Any] = {
        "schema": READINESS_SCHEMA,
        "readiness_id": _check_clean_id(readiness_id, "readiness.readiness_id"),
        "node_id": _check_clean_id(node_id, "readiness.node_id"),
        "checks": norm_checks,
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "readiness.declared_label", max_len=128)
    if declared_status_code is not None:
        rec["declared_status_code"] = _check_text_req(declared_status_code, "readiness.declared_status_code", max_len=64)
    if declared_severity is not None:
        rec["declared_severity"] = _check_text_req(declared_severity, "readiness.declared_severity", max_len=32)
    rec["readiness_seal"] = compute_readiness_seal(rec)
    return rec


def build_identity_verification(
    *,
    identity_id: str,
    node_id: str,
    expected_hostname: str,
    expected_build_id: str,
    observed_hostname: str | None,
    observed_build_id: str | None,
    recorded_at_utc: str,
    expected_identity_digest: str | None = None,
    observed_identity_digest: str | None = None,
    delivery_attempted: bool = False,
    credentials_delivered: bool = False,
    delivery_order: str = "check_then_deliver",
) -> dict[str, Any]:
    """Build and seal an identity-before-credential verification record."""
    parse_iso_utc(recorded_at_utc, "identity.recorded_at_utc")
    exp_h = _check_clean_id(expected_hostname, "identity.expected_hostname")
    exp_b = _check_clean_id(expected_build_id, "identity.expected_build_id")
    exp_dig = expected_identity_digest if expected_identity_digest is not None else compute_identity_digest(exp_h, exp_b)
    exp_dig = _check_digest_or_unknown(exp_dig, "identity.expected_identity_digest")
    obs_h = _check_clean_id_opt(observed_hostname, "identity.observed_hostname")
    obs_b = _check_clean_id_opt(observed_build_id, "identity.observed_build_id")
    if observed_identity_digest is not None:
        obs_dig = _check_digest_or_unknown(observed_identity_digest, "identity.observed_identity_digest")
    elif obs_h is not None and obs_b is not None:
        obs_dig = compute_identity_digest(obs_h, obs_b)
    else:
        obs_dig = "unknown"
    order_raw = _check_text_req(delivery_order, "identity.delivery_order", max_len=32).lower()
    order_norm = order_raw if order_raw in DELIVERY_ORDERS else "unknown"
    rec: dict[str, Any] = {
        "schema": IDENTITY_SCHEMA,
        "identity_id": _check_clean_id(identity_id, "identity.identity_id"),
        "node_id": _check_clean_id(node_id, "identity.node_id"),
        "expected_hostname": exp_h,
        "expected_build_id": exp_b,
        "expected_identity_digest": exp_dig,
        "observed_hostname": obs_h,
        "observed_build_id": obs_b,
        "observed_identity_digest": obs_dig,
        "delivery_attempted": _require_strict_bool(delivery_attempted, "identity.delivery_attempted"),
        "credentials_delivered": _require_strict_bool(credentials_delivered, "identity.credentials_delivered"),
        "delivery_order": order_norm,
        "recorded_at_utc": recorded_at_utc,
    }
    rec["identity_seal"] = compute_identity_seal(rec)
    return rec


def build_step_record(
    *,
    step_id: str,
    order: int,
    status: str = "completed",
    destructive: bool = False,
    prior_completed: bool = False,
    executed_on_resume: bool = False,
    attempt_count: int = 1,
    detail: str | None = None,
) -> dict[str, Any]:
    """Build and seal an idempotent setup/recovery step record."""
    st_raw = _check_text_req(status, "step.status", max_len=32).lower()
    st_norm = st_raw if st_raw in STEP_STATUSES else "unknown"
    rec: dict[str, Any] = {
        "schema": STEP_SCHEMA,
        "step_id": _check_clean_id(step_id, "step.step_id"),
        "order": _require_strict_int(order, "step.order", lo=1, hi=MAX_STEPS_CEILING),
        "status": st_norm,
        "destructive": _require_strict_bool(destructive, "step.destructive"),
        "prior_completed": _require_strict_bool(prior_completed, "step.prior_completed"),
        "executed_on_resume": _require_strict_bool(executed_on_resume, "step.executed_on_resume"),
        "attempt_count": _require_strict_int(attempt_count, "step.attempt_count", lo=0, hi=MAX_STEPS_CEILING),
    }
    if detail is not None:
        rec["detail"] = _check_text_req(detail, "step.detail", max_len=160)
    rec["step_seal"] = compute_step_seal(rec)
    return rec


def build_recovery_event(
    *,
    event_id: str,
    seq: int,
    kind: str,
    recorded_at_utc: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Build and seal a crash/hang/restart/resume/breaker recovery event."""
    parse_iso_utc(recorded_at_utc, "event.recorded_at_utc")
    k_raw = _check_text_req(kind, "event.kind", max_len=32).lower()
    k_norm = k_raw if k_raw in EVENT_KINDS else "unknown"
    rec: dict[str, Any] = {
        "schema": RECOVERY_EVENT_SCHEMA,
        "event_id": _check_clean_id(event_id, "event.event_id"),
        "seq": _require_strict_int(seq, "event.seq", lo=1, hi=10_000),
        "kind": k_norm,
        "recorded_at_utc": recorded_at_utc,
    }
    if reason is not None:
        rec["reason"] = _check_text_req(reason, "event.reason", max_len=160)
    rec["event_seal"] = compute_event_seal(rec)
    return rec


def build_wait_record(
    *,
    wait_id: str,
    success_patterns: Sequence[str],
    failure_patterns: Sequence[str],
    observed_lines: Sequence[str],
    elapsed_seconds: int,
    timeout_seconds: int,
    timed_out: bool = False,
    reported_outcome: str = "unknown",
    stopped_on: str = "none",
) -> dict[str, Any]:
    """Build and seal a background wait log record (stops on both success and failure text)."""
    ro_raw = _check_text_req(reported_outcome, "wait.reported_outcome", max_len=32).lower()
    ro_norm = ro_raw if ro_raw in WAIT_OUTCOMES else "unknown"
    so_raw = _check_text_req(stopped_on, "wait.stopped_on", max_len=32).lower()
    so_norm = so_raw if so_raw in STOPPED_ON_KINDS else "unknown"
    rec: dict[str, Any] = {
        "schema": WAIT_RECORD_SCHEMA,
        "wait_id": _check_clean_id(wait_id, "wait.wait_id"),
        "success_patterns": _check_str_list(success_patterns, "wait.success_patterns", max_items=MAX_PATTERN_COUNT, max_len=96),
        "failure_patterns": _check_str_list(failure_patterns, "wait.failure_patterns", max_items=MAX_PATTERN_COUNT, max_len=96),
        "observed_lines": _check_str_list(observed_lines, "wait.observed_lines", max_items=MAX_LOG_LINES, max_len=240),
        "elapsed_seconds": _require_strict_int(elapsed_seconds, "wait.elapsed_seconds", lo=0, hi=MAX_WAIT_CEILING),
        "timeout_seconds": _require_strict_int(timeout_seconds, "wait.timeout_seconds", lo=MAX_WAIT_FLOOR, hi=MAX_WAIT_CEILING),
        "timed_out": _require_strict_bool(timed_out, "wait.timed_out"),
        "reported_outcome": ro_norm,
        "stopped_on": so_norm,
    }
    rec["wait_seal"] = compute_wait_seal(rec)
    return rec


def _normalize_readiness(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise UnattendedRecoveryFailure("type_error", "readiness must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_READINESS_INPUT_KEYS)
    if unknown:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown key(s) in readiness: {unknown}")
    missing = sorted((REQUIRED_READINESS_KEYS - {"readiness_seal"}) - set(raw.keys()))
    if missing:
        raise UnattendedRecoveryFailure("missing_field", f"readiness missing field(s): {missing}")
    if raw["schema"] != READINESS_SCHEMA:
        raise UnattendedRecoveryFailure("invalid_schema", f"readiness.schema must be {READINESS_SCHEMA!r}")
    parse_iso_utc(raw["recorded_at_utc"], "readiness.recorded_at_utc")
    raw_checks = raw["checks"]
    if not isinstance(raw_checks, Mapping):
        raise UnattendedRecoveryFailure("type_error", "readiness.checks must be a mapping")
    unknown_c = sorted(set(raw_checks.keys()) - set(REQUIRED_READINESS_CHECKS))
    if unknown_c:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown readiness check(s): {unknown_c}")
    norm_checks: dict[str, str] = {}
    for ck in REQUIRED_READINESS_CHECKS:
        if ck not in raw_checks or raw_checks[ck] is None:
            norm_checks[ck] = "unknown"
        else:
            sv = _check_text_req(raw_checks[ck], f"readiness.checks.{ck}", max_len=32).lower()
            norm_checks[ck] = sv if sv in CHECK_STATUSES else "unknown"
    seal = raw.get("readiness_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _READINESS_SEAL_RX.match(seal):
            raise UnattendedRecoveryFailure("invalid_readiness_seal", "readiness.readiness_seal malformed")
        if compute_readiness_seal(raw) != seal:
            raise UnattendedRecoveryFailure("forged_readiness_seal", "readiness.readiness_seal mismatch")
        sealed = True
    return (
        {
            "readiness_id": _check_clean_id(raw["readiness_id"], "readiness.readiness_id"),
            "node_id": _check_clean_id(raw["node_id"], "readiness.node_id"),
            "checks": norm_checks,
            "present_check_count": sum(1 for ck in REQUIRED_READINESS_CHECKS if ck in raw_checks and raw_checks[ck] is not None),
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_label": _check_text_opt(raw.get("declared_label"), "readiness.declared_label", max_len=128),
            "declared_status_code": _check_text_opt(raw.get("declared_status_code"), "readiness.declared_status_code", max_len=64),
            "declared_severity": _check_text_opt(raw.get("declared_severity"), "readiness.declared_severity", max_len=32),
            "readiness_seal": seal,
        },
        sealed,
    )


def _normalize_identity(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise UnattendedRecoveryFailure("type_error", "identity must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_IDENTITY_INPUT_KEYS)
    if unknown:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown key(s) in identity: {unknown}")
    missing = sorted((REQUIRED_IDENTITY_KEYS - {"identity_seal"}) - set(raw.keys()))
    if missing:
        raise UnattendedRecoveryFailure("missing_field", f"identity missing field(s): {missing}")
    if raw["schema"] != IDENTITY_SCHEMA:
        raise UnattendedRecoveryFailure("invalid_schema", f"identity.schema must be {IDENTITY_SCHEMA!r}")
    parse_iso_utc(raw["recorded_at_utc"], "identity.recorded_at_utc")
    order_raw = _check_text_req(raw["delivery_order"], "identity.delivery_order", max_len=32).lower() if raw["delivery_order"] is not None else "unknown"
    order_norm = order_raw if order_raw in DELIVERY_ORDERS else "unknown"
    seal = raw.get("identity_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _IDENTITY_SEAL_RX.match(seal):
            raise UnattendedRecoveryFailure("invalid_identity_seal", "identity.identity_seal malformed")
        if compute_identity_seal(raw) != seal:
            raise UnattendedRecoveryFailure("forged_identity_seal", "identity.identity_seal mismatch")
        sealed = True
    return (
        {
            "identity_id": _check_clean_id(raw["identity_id"], "identity.identity_id"),
            "node_id": _check_clean_id(raw["node_id"], "identity.node_id"),
            "expected_hostname": _check_clean_id(raw["expected_hostname"], "identity.expected_hostname"),
            "expected_build_id": _check_clean_id(raw["expected_build_id"], "identity.expected_build_id"),
            "expected_identity_digest": _check_digest_or_unknown(raw["expected_identity_digest"], "identity.expected_identity_digest"),
            "observed_hostname": _check_clean_id_opt(raw["observed_hostname"], "identity.observed_hostname"),
            "observed_build_id": _check_clean_id_opt(raw["observed_build_id"], "identity.observed_build_id"),
            "observed_identity_digest": _check_digest_or_unknown(raw["observed_identity_digest"], "identity.observed_identity_digest"),
            "delivery_attempted": _require_strict_bool(raw["delivery_attempted"], "identity.delivery_attempted"),
            "credentials_delivered": _require_strict_bool(raw["credentials_delivered"], "identity.credentials_delivered"),
            "delivery_order": order_norm,
            "recorded_at_utc": raw["recorded_at_utc"],
            "identity_seal": seal,
        },
        sealed,
    )


def _normalize_step(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise UnattendedRecoveryFailure("type_error", f"steps[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_STEP_INPUT_KEYS)
    if unknown:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown key(s) in steps[{idx}]: {unknown}")
    missing = sorted((REQUIRED_STEP_KEYS - {"step_seal"}) - set(raw.keys()))
    if missing:
        raise UnattendedRecoveryFailure("missing_field", f"steps[{idx}] missing field(s): {missing}")
    if raw["schema"] != STEP_SCHEMA:
        raise UnattendedRecoveryFailure("invalid_schema", f"steps[{idx}].schema must be {STEP_SCHEMA!r}")
    st_raw = _check_text_req(raw["status"], f"steps[{idx}].status", max_len=32).lower() if raw["status"] is not None else "unknown"
    st_norm = st_raw if st_raw in STEP_STATUSES else "unknown"
    seal = raw.get("step_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _STEP_SEAL_RX.match(seal):
            raise UnattendedRecoveryFailure("invalid_step_seal", f"steps[{idx}].step_seal malformed")
        if compute_step_seal(raw) != seal:
            raise UnattendedRecoveryFailure("forged_step_seal", f"steps[{idx}].step_seal mismatch")
        sealed = True
    return (
        {
            "step_id": _check_clean_id(raw["step_id"], f"steps[{idx}].step_id"),
            "order": _require_strict_int(raw["order"], f"steps[{idx}].order", lo=1, hi=MAX_STEPS_CEILING),
            "status": st_norm,
            "destructive": _require_strict_bool(raw["destructive"], f"steps[{idx}].destructive"),
            "prior_completed": _require_strict_bool(raw["prior_completed"], f"steps[{idx}].prior_completed"),
            "executed_on_resume": _require_strict_bool(raw["executed_on_resume"], f"steps[{idx}].executed_on_resume"),
            "attempt_count": _require_strict_int(raw["attempt_count"], f"steps[{idx}].attempt_count", lo=0, hi=MAX_STEPS_CEILING),
            "detail": _check_text_opt(raw.get("detail"), f"steps[{idx}].detail", max_len=160),
            "step_seal": seal,
        },
        sealed,
    )


def _step_payload_key(s: Mapping[str, Any]) -> tuple[Any, ...]:
    return (s["order"], s["status"], s["destructive"], s["prior_completed"], s["executed_on_resume"], s["attempt_count"], s["detail"])


def _normalize_event(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise UnattendedRecoveryFailure("type_error", f"events[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_EVENT_INPUT_KEYS)
    if unknown:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown key(s) in events[{idx}]: {unknown}")
    missing = sorted((REQUIRED_EVENT_KEYS - {"event_seal"}) - set(raw.keys()))
    if missing:
        raise UnattendedRecoveryFailure("missing_field", f"events[{idx}] missing field(s): {missing}")
    if raw["schema"] != RECOVERY_EVENT_SCHEMA:
        raise UnattendedRecoveryFailure("invalid_schema", f"events[{idx}].schema must be {RECOVERY_EVENT_SCHEMA!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"events[{idx}].recorded_at_utc")
    k_raw = _check_text_req(raw["kind"], f"events[{idx}].kind", max_len=32).lower() if raw["kind"] is not None else "unknown"
    k_norm = k_raw if k_raw in EVENT_KINDS else "unknown"
    seal = raw.get("event_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _EVENT_SEAL_RX.match(seal):
            raise UnattendedRecoveryFailure("invalid_event_seal", f"events[{idx}].event_seal malformed")
        if compute_event_seal(raw) != seal:
            raise UnattendedRecoveryFailure("forged_event_seal", f"events[{idx}].event_seal mismatch")
        sealed = True
    return (
        {
            "event_id": _check_clean_id(raw["event_id"], f"events[{idx}].event_id"),
            "seq": _require_strict_int(raw["seq"], f"events[{idx}].seq", lo=1, hi=10_000),
            "kind": k_norm,
            "recorded_at_utc": raw["recorded_at_utc"],
            "reason": _check_text_opt(raw.get("reason"), f"events[{idx}].reason", max_len=160),
            "event_seal": seal,
        },
        sealed,
    )


def _event_payload_key(e: Mapping[str, Any]) -> tuple[Any, ...]:
    return (e["seq"], e["kind"], e["recorded_at_utc"], e["reason"])


def _normalize_wait(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise UnattendedRecoveryFailure("type_error", "wait_record must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_WAIT_INPUT_KEYS)
    if unknown:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown key(s) in wait_record: {unknown}")
    missing = sorted((REQUIRED_WAIT_KEYS - {"wait_seal"}) - set(raw.keys()))
    if missing:
        raise UnattendedRecoveryFailure("missing_field", f"wait_record missing field(s): {missing}")
    if raw["schema"] != WAIT_RECORD_SCHEMA:
        raise UnattendedRecoveryFailure("invalid_schema", f"wait_record.schema must be {WAIT_RECORD_SCHEMA!r}")
    ro_raw = _check_text_req(raw["reported_outcome"], "wait_record.reported_outcome", max_len=32).lower() if raw["reported_outcome"] is not None else "unknown"
    ro_norm = ro_raw if ro_raw in WAIT_OUTCOMES else "unknown"
    so_raw = _check_text_req(raw["stopped_on"], "wait_record.stopped_on", max_len=32).lower() if raw["stopped_on"] is not None else "unknown"
    so_norm = so_raw if so_raw in STOPPED_ON_KINDS else "unknown"
    seal = raw.get("wait_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _WAIT_SEAL_RX.match(seal):
            raise UnattendedRecoveryFailure("invalid_wait_seal", "wait_record.wait_seal malformed")
        if compute_wait_seal(raw) != seal:
            raise UnattendedRecoveryFailure("forged_wait_seal", "wait_record.wait_seal mismatch")
        sealed = True
    return (
        {
            "wait_id": _check_clean_id(raw["wait_id"], "wait_record.wait_id"),
            "success_patterns": _check_str_list(raw["success_patterns"], "wait_record.success_patterns", max_items=MAX_PATTERN_COUNT, max_len=96),
            "failure_patterns": _check_str_list(raw["failure_patterns"], "wait_record.failure_patterns", max_items=MAX_PATTERN_COUNT, max_len=96),
            "observed_lines": _check_str_list(raw["observed_lines"], "wait_record.observed_lines", max_items=MAX_LOG_LINES, max_len=240),
            "elapsed_seconds": _require_strict_int(raw["elapsed_seconds"], "wait_record.elapsed_seconds", lo=0, hi=MAX_WAIT_CEILING),
            "timeout_seconds": _require_strict_int(raw["timeout_seconds"], "wait_record.timeout_seconds", lo=MAX_WAIT_FLOOR, hi=MAX_WAIT_CEILING),
            "timed_out": _require_strict_bool(raw["timed_out"], "wait_record.timed_out"),
            "reported_outcome": ro_norm,
            "stopped_on": so_norm,
            "wait_seal": seal,
        },
        sealed,
    )


def _evaluate_wait_record(
    wait_info: Mapping[str, Any],
    *,
    policy: Mapping[str, Any],
    refusals: list[str],
    reasons: list[str],
    contradictions: list[str],
) -> tuple[str, str | None]:
    if wait_info["timeout_seconds"] > policy["max_wait_timeout_seconds"]:
        refusals.append("wait_timeout_exceeds_policy")
        contradictions.append(f"wait_timeout_exceeds_policy:{wait_info['wait_id']}")

    matched_outcome: str | None = None
    matched_pattern: str | None = None
    for line in wait_info["observed_lines"]:
        # Failure patterns take priority if both match the same line.
        for fp in wait_info["failure_patterns"]:
            if fp.lower() in line.lower():
                matched_outcome = "failure"
                matched_pattern = fp
                break
        if matched_outcome is not None:
            break
        for sp in wait_info["success_patterns"]:
            if sp.lower() in line.lower():
                matched_outcome = "success"
                matched_pattern = sp
                break
        if matched_outcome is not None:
            break

    timed_out = bool(wait_info["timed_out"] or (matched_outcome is None and wait_info["elapsed_seconds"] >= wait_info["timeout_seconds"]))
    if matched_outcome == "failure":
        if wait_info["reported_outcome"] == "success" or wait_info["stopped_on"] == "success":
            refusals.append("waiter_ignored_failure_text")
            contradictions.append(f"waiter_ignored_failure_text:{matched_pattern}")
        else:
            reasons.append("wait_stopped_on_failure_text")
        return "failure", matched_pattern

    if matched_outcome == "success":
        if wait_info["reported_outcome"] == "failure":
            contradictions.append(f"wait_reported_failure_on_success_match:{matched_pattern}")
        return "success", matched_pattern

    # No terminal match -> strictly unknown (never success-by-silence!).
    if wait_info["reported_outcome"] == "success" or wait_info["stopped_on"] == "success":
        refusals.append("wait_timeout_claimed_success")
        contradictions.append(f"wait_timeout_claimed_success:{wait_info['wait_id']}")
    elif timed_out:
        reasons.append("wait_timeout_unknown")
    else:
        reasons.append("wait_no_terminal_text")
    return "unknown", None


def _derive_status(
    *,
    verdict: str,
    refusals: Sequence[str],
    reasons: Sequence[str],
    incomplete_tools_state: bool,
    identity_mismatch: bool,
    identity_unknown: bool,
    breaker_tripped: bool,
    is_stale: bool,
    wait_outcome: str | None,
) -> tuple[str, str, str | None]:
    """Derive (status_severity, status_code, human_action) strictly from checks and shape."""
    if verdict == "blocked_recovery_violation":
        if "credentials_delivered_before_identity_check" in refusals or "credentials_delivered_on_unverified_identity" in refusals:
            return "broken", "BROKEN_CREDENTIAL_DELIVERY_VIOLATION", "Revoke exposed credentials, fix identity check ordering, and re-verify host identity before delivery."
        if "resume_repeated_completed_destructive_step" in refusals or "resume_repeated_completed_step" in refusals:
            return "broken", "BROKEN_RESUME_REPEATED_STEP", "Halt resume, inspect completed step state, and restore idempotent step tracking before retrying."
        if "crash_loop_unbounded_restart_refused" in refusals:
            return "broken", "BROKEN_UNBOUNDED_RESTART", "Trip crash-loop breaker to stopped_declared and inspect crash root cause before manual restart."
        if "waiter_ignored_failure_text" in refusals or "wait_timeout_claimed_success" in refusals:
            return "broken", "BROKEN_WAIT_SEMANTICS_VIOLATION", "Fix waiter to stop on failure text and treat timeouts as unknown before resuming."
        if "event_sequence_timestamp_reversed" in refusals or "duplicate_event_seq" in refusals:
            return "broken", "BROKEN_EVENT_SEQUENCE_VIOLATION", "Restore strictly monotonic, unique, contiguous recovery event sequence records before re-evaluating."
        if "credentials_delivered_without_attempt" in refusals:
            return "broken", "BROKEN_CREDENTIAL_DELIVERY_VIOLATION", "Reconcile delivery_attempted and credentials_delivered claims before proceeding."
        if "subset_presented_as_fleet_whole" in refusals:
            return "broken", "BROKEN_SCOPE_VIOLATION", "Correct declared_scope to match the measured subset before re-running evaluation."
        return "broken", "BROKEN_RECOVERY_VIOLATION", "Inspect recorded refusals and contradictions and remediate before retrying."

    if verdict == "stopped_declared_breaker" or breaker_tripped:
        return "needs_human", "NEEDS_HUMAN_CRASH_LOOP_STOPPED", "Inspect crash/hang events, fix root cause, and explicitly reset restart budget before resuming."

    if verdict == "unknown_incomplete":
        if incomplete_tools_state:
            return "needs_human", "INCOMPLETE_TOOLS_INSTALL", "Review failed tool installation step(s), complete install, and re-run readiness check."
        if "terminal_crash_or_hang" in reasons:
            return "needs_human", "NEEDS_HUMAN_TERMINAL_CRASH_OR_HANG", "Inspect unresolved crash/hang events and verify a healthy recovery before marking ready."
        if "event_sequence_gap" in reasons:
            return "needs_human", "NEEDS_HUMAN_EVENT_SEQUENCE_GAP", "Supply missing recovery events so sequence numbers are contiguous starting at 1."
        if "step_order_gap" in reasons or "duplicate_step_order" in reasons:
            return "needs_human", "NEEDS_HUMAN_STEP_ORDER_GAP", "Supply missing or deduplicated step records so step order is contiguous starting at 1."
        if identity_mismatch:
            return "needs_human", "NEEDS_HUMAN_IDENTITY_MISMATCH", "Confirm host hostname and build-id match expected identity before delivering credentials."
        if is_stale:
            return "needs_human", "NEEDS_HUMAN_STALE_STATUS", "Refresh readiness and status records so age is within max_record_age_seconds."
        if wait_outcome == "unknown" and ("wait_timeout_unknown" in reasons or "wait_no_terminal_text" in reasons):
            return "needs_human", "NEEDS_HUMAN_WAIT_TIMEOUT", "Inspect background wait logs and verify actual setup outcome before proceeding."
        if wait_outcome == "failure":
            return "needs_human", "NEEDS_HUMAN_WAIT_FAILED", "Inspect failure text matched by background wait and remediate failed setup step."
        if identity_unknown:
            return "needs_human", "NEEDS_HUMAN_IDENTITY_UNKNOWN", "Capture observed hostname and build-id digest before delivering credentials."
        if "failed_readiness_check" in reasons:
            return "needs_human", "NEEDS_HUMAN_READINESS_FAILED", "Resolve failed readiness checks and re-run sealed readiness capture."
        if "unknown_readiness_check" in reasons:
            return "needs_human", "NEEDS_HUMAN_INCOMPLETE_EVIDENCE", "Supply missing sealed readiness, identity, or step records before continuing."
        if "empty_execution_evidence" in reasons:
            return "needs_human", "NEEDS_HUMAN_EMPTY_EVIDENCE", "Provide sealed step, recovery event, or background wait evidence before marking ready."
        return "needs_human", "NEEDS_HUMAN_INCOMPLETE_EVIDENCE", "Supply missing sealed readiness, identity, or step records before continuing."

    return "working", "READY_VERIFIED", None


def evaluate_unattended_recovery(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = "node-a1",
    readiness: Mapping[str, Any] | None = None,
    identity: Mapping[str, Any] | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    wait_record: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_status_code: str | None = None,
    declared_severity: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate unattended readiness, identity-before-credentials, crash-loop recovery, and wait semantics."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise UnattendedRecoveryFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise UnattendedRecoveryFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_decl_code = _check_text_opt(declared_status_code, "declared_status_code", max_len=64)
    eff_decl_sev = _check_text_opt(declared_severity, "declared_severity", max_len=32)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise UnattendedRecoveryFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_node is None:
        reasons.append("missing_node_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    if is_fleet_whole_scope(eff_scope):
        refusals.append("subset_presented_as_fleet_whole")
        contradictions.append("subset_presented_as_fleet_whole")

    is_stale = False
    unsealed_record_count = 0

    # 1. Readiness checks (identity, tools, network, surface).
    readiness_info: dict[str, Any] | None = None
    readiness_sealed = False
    failed_checks: list[str] = []
    unknown_checks: list[str] = []
    pass_check_count = 0
    present_check_count = 0
    incomplete_tools_state = False

    if readiness is None:
        reasons.append("missing_readiness")
        unknown_checks = list(REQUIRED_READINESS_CHECKS)
    else:
        readiness_info, readiness_sealed = _normalize_readiness(readiness)
        present_check_count = readiness_info["present_check_count"]
        if not readiness_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_readiness_record")
        if eff_node is not None and readiness_info["node_id"] != eff_node:
            refusals.append("readiness_node_mismatch")
            contradictions.append(f"readiness_node_{readiness_info['node_id']}_mismatch_{eff_node}")
        if as_of_dt is not None:
            rd_dt = parse_iso_utc(readiness_info["recorded_at_utc"], "readiness.recorded_at_utc")
            if (rd_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise UnattendedRecoveryFailure("future_timestamp", "readiness.recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - rd_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_status_record")
        for ck in REQUIRED_READINESS_CHECKS:
            val = readiness_info["checks"][ck]
            if val == "pass":
                pass_check_count += 1
            elif val == "fail":
                failed_checks.append(ck)
            else:
                unknown_checks.append(ck)
        if "tools" in failed_checks:
            incomplete_tools_state = True
            reasons.append("incomplete_tools_install")
        elif failed_checks:
            reasons.append("failed_readiness_check")
        if unknown_checks:
            reasons.append("unknown_readiness_check")
        if eff_lbl is None and readiness_info["declared_label"] is not None:
            eff_lbl = readiness_info["declared_label"]
        if eff_decl_code is None and readiness_info["declared_status_code"] is not None:
            eff_decl_code = readiness_info["declared_status_code"]
        if eff_decl_sev is None and readiness_info["declared_severity"] is not None:
            eff_decl_sev = readiness_info["declared_severity"]

    # 2. Identity verification before credential delivery.
    identity_info: dict[str, Any] | None = None
    identity_sealed = False
    identity_verified = False
    identity_mismatch = False
    identity_unknown = False
    credentials_delivery_allowed = False
    credentials_delivered = False

    if identity is None:
        identity_unknown = True
        reasons.append("missing_identity_verification")
    else:
        identity_info, identity_sealed = _normalize_identity(identity)
        credentials_delivered = identity_info["credentials_delivered"]
        if not identity_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_identity_record")
        if eff_node is not None and identity_info["node_id"] != eff_node:
            identity_mismatch = True
            refusals.append("identity_node_mismatch")
            contradictions.append(f"identity_node_{identity_info['node_id']}_mismatch_{eff_node}")
        if as_of_dt is not None:
            id_dt = parse_iso_utc(identity_info["recorded_at_utc"], "identity.recorded_at_utc")
            if (id_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise UnattendedRecoveryFailure("future_timestamp", "identity.recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - id_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_status_record")

        exp_dig = identity_info["expected_identity_digest"]
        obs_dig = identity_info["observed_identity_digest"]
        computed_exp = compute_identity_digest(identity_info["expected_hostname"], identity_info["expected_build_id"])
        if exp_dig is None or exp_dig == "unknown" or exp_dig != computed_exp:
            identity_mismatch = True
            contradictions.append("expected_identity_digest_mismatch")
        elif identity_info["observed_hostname"] is not None and identity_info["observed_build_id"] is not None:
            computed_obs = compute_identity_digest(identity_info["observed_hostname"], identity_info["observed_build_id"])
            if obs_dig is None or obs_dig == "unknown" or obs_dig != computed_obs:
                identity_mismatch = True
                contradictions.append("observed_identity_digest_mismatch")

        if obs_dig is None or obs_dig == "unknown":
            identity_unknown = True
            reasons.append("identity_digest_unknown")
        elif obs_dig != exp_dig:
            identity_mismatch = True
            reasons.append("identity_digest_mismatch")
        elif identity_sealed and not identity_mismatch:
            identity_verified = True
            credentials_delivery_allowed = True

        if identity_info["delivery_order"] == "deliver_then_check" and (identity_info["delivery_attempted"] or credentials_delivered):
            refusals.append("credentials_delivered_before_identity_check")
            contradictions.append("deliver_then_check_forbidden")
        elif identity_info["delivery_order"] == "unknown" and (identity_info["delivery_attempted"] or credentials_delivered):
            refusals.append("credentials_delivered_before_identity_check")
            contradictions.append("unknown_delivery_order_forbidden")

        if credentials_delivered and not identity_info["delivery_attempted"]:
            refusals.append("credentials_delivered_without_attempt")
            contradictions.append("credentials_delivered_true_with_delivery_attempted_false")

        if credentials_delivered and not credentials_delivery_allowed:
            refusals.append("credentials_delivered_on_unverified_identity")
            contradictions.append("credentials_delivered_on_unverified_identity")
        elif identity_info["delivery_attempted"] and not credentials_delivery_allowed:
            reasons.append("credential_delivery_refused_unverified_identity")

    # Cross-check readiness.checks["identity"] against identity record when both present.
    if readiness_info is not None and identity_info is not None:
        if readiness_info["checks"]["identity"] == "pass" and not identity_verified:
            contradictions.append("readiness_identity_pass_contradicts_identity_record")
            if credentials_delivered:
                refusals.append("credentials_delivered_on_unverified_identity")

    # 3. Idempotent steps & resume auditing.
    norm_steps_all: list[tuple[dict[str, Any], bool]] = []
    if steps is not None:
        if isinstance(steps, (str, bytes)) or not isinstance(steps, Sequence):
            raise UnattendedRecoveryFailure("type_error", "steps must be a sequence")
        if len(steps) > eff_policy["max_steps"]:
            raise UnattendedRecoveryFailure("out_of_bounds", f"steps length exceeds policy.max_steps={eff_policy['max_steps']}")
        for idx, raw_s in enumerate(steps):
            norm_steps_all.append(_normalize_step(raw_s, idx))

    seen_steps: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_step_count = 0
    for st_obj, sealed in sorted(norm_steps_all, key=lambda pair: (pair[0]["step_id"], 0 if pair[1] else 1)):
        sid = st_obj["step_id"]
        if sid in seen_steps:
            if _step_payload_key(seen_steps[sid][0]) != _step_payload_key(st_obj):
                raise UnattendedRecoveryFailure("duplicate_step_conflict", f"Duplicate step_id {sid!r} conflicts")
            dup_step_count += 1
        else:
            seen_steps[sid] = (st_obj, sealed)
    if dup_step_count > 0:
        reasons.append("duplicate_steps_present")
    distinct_steps = sorted(seen_steps.values(), key=lambda pair: (pair[0]["order"], pair[0]["step_id"]))

    if distinct_steps:
        step_orders = [st_obj["order"] for st_obj, _ in distinct_steps]
        if len(set(step_orders)) != len(step_orders):
            reasons.append("duplicate_step_order")
        elif step_orders != list(range(1, len(step_orders) + 1)):
            reasons.append("step_order_gap")

    step_status_counts: dict[str, int] = {st: 0 for st in STEP_STATUSES}
    incomplete_steps: list[str] = []
    repeated_completed_steps: list[str] = []
    step_audits: list[dict[str, Any]] = []

    for st_obj, sealed in distinct_steps:
        sid = st_obj["step_id"]
        st_val = st_obj["status"]
        flags: list[str] = []
        step_status_counts[st_val] += 1
        if not sealed:
            unsealed_record_count += 1
            flags.append("unsealed_step")
            reasons.append("unsealed_step_record")
        if st_val in ("failed", "incomplete", "pending", "unknown"):
            incomplete_steps.append(sid)
            flags.append(f"step_{st_val}")
        if st_obj["prior_completed"] and (st_obj["executed_on_resume"] or st_obj["attempt_count"] > 1):
            repeated_completed_steps.append(sid)
            if st_obj["destructive"]:
                refusals.append("resume_repeated_completed_destructive_step")
                contradictions.append(f"resume_repeated_completed_destructive_step:{sid}")
                flags.append("resume_repeated_completed_destructive_step")
            else:
                refusals.append("resume_repeated_completed_step")
                contradictions.append(f"resume_repeated_completed_step:{sid}")
                flags.append("resume_repeated_completed_step")
        step_audits.append(
            {
                "step_id": sid,
                "order": st_obj["order"],
                "status": st_val,
                "destructive": st_obj["destructive"],
                "prior_completed": st_obj["prior_completed"],
                "executed_on_resume": st_obj["executed_on_resume"],
                "attempt_count": st_obj["attempt_count"],
                "step_sealed": sealed,
                "flags": sorted(set(flags)),
            }
        )

    # 4. Recovery state machine events & crash-loop breaker.
    norm_events_all: list[tuple[dict[str, Any], bool]] = []
    if events is not None:
        if isinstance(events, (str, bytes)) or not isinstance(events, Sequence):
            raise UnattendedRecoveryFailure("type_error", "events must be a sequence")
        for idx, raw_e in enumerate(events):
            norm_events_all.append(_normalize_event(raw_e, idx))

    seen_events: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_event_count = 0
    for ev_obj, sealed in sorted(norm_events_all, key=lambda pair: (pair[0]["event_id"], 0 if pair[1] else 1)):
        eid = ev_obj["event_id"]
        if eid in seen_events:
            if _event_payload_key(seen_events[eid][0]) != _event_payload_key(ev_obj):
                raise UnattendedRecoveryFailure("duplicate_event_conflict", f"Duplicate event_id {eid!r} conflicts")
            dup_event_count += 1
        else:
            seen_events[eid] = (ev_obj, sealed)
    if dup_event_count > 0:
        reasons.append("duplicate_events_present")
    distinct_events = sorted(seen_events.values(), key=lambda pair: (pair[0]["seq"], pair[0]["event_id"]))

    restart_budget = eff_policy["max_restart_budget"]
    crash_count = 0
    hang_count = 0
    restart_count = 0
    breaker_tripped = False
    stop_declared_seen = False
    unbounded_restart = False
    unresolved_failure = False
    event_audits: list[dict[str, Any]] = []

    if distinct_events:
        seq_vals = [ev_obj["seq"] for ev_obj, _ in distinct_events]
        if len(set(seq_vals)) != len(seq_vals):
            refusals.append("duplicate_event_seq")
            contradictions.append("duplicate_event_seq")
        elif seq_vals != list(range(1, len(seq_vals) + 1)):
            reasons.append("event_sequence_gap")

    prev_event_dt: datetime | None = None
    for ev_obj, sealed in distinct_events:
        if not sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_event_record")
        e_dt = parse_iso_utc(ev_obj["recorded_at_utc"], "event.recorded_at_utc")
        if as_of_dt is not None:
            if (e_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise UnattendedRecoveryFailure("future_timestamp", f"event {ev_obj['event_id']!r} recorded_at_utc exceeds as_of_utc")
        if prev_event_dt is not None and e_dt < prev_event_dt:
            refusals.append("event_sequence_timestamp_reversed")
            contradictions.append(f"event_sequence_timestamp_reversed:{ev_obj['event_id']}")
        prev_event_dt = e_dt
        kind = ev_obj["kind"]
        if kind == "crash":
            crash_count += 1
            unresolved_failure = True
        elif kind == "hang":
            hang_count += 1
            unresolved_failure = True
        elif kind == "restart":
            restart_count += 1
            if restart_count > restart_budget or breaker_tripped:
                unbounded_restart = True
                breaker_tripped = True
        elif kind in ("breaker_trip", "stop_declared"):
            breaker_tripped = True
            stop_declared_seen = True
        elif kind == "healthy":
            unresolved_failure = False
        elif kind == "unknown":
            reasons.append("unknown_recovery_event")
        event_audits.append(
            {
                "event_id": ev_obj["event_id"],
                "seq": ev_obj["seq"],
                "kind": kind,
                "recorded_at_utc": ev_obj["recorded_at_utc"],
                "event_sealed": sealed,
            }
        )

    if unresolved_failure:
        reasons.append("terminal_crash_or_hang")

    if restart_count >= restart_budget and (crash_count + hang_count) > 0:
        breaker_tripped = True
    if unbounded_restart:
        refusals.append("crash_loop_unbounded_restart_refused")
        contradictions.append(f"restart_count_{restart_count}_exceeds_budget_{restart_budget}")
    elif breaker_tripped:
        reasons.append("crash_loop_breaker_tripped")
        if not stop_declared_seen and (crash_count + hang_count) >= restart_budget:
            reasons.append("breaker_forced_stopped_declared")

    breaker_state = "stopped_declared" if breaker_tripped else "closed"

    # 5. Dual-terminal background wait record.
    wait_outcome: str | None = None
    wait_matched_pattern: str | None = None
    if wait_record is not None:
        wait_info, wait_sealed = _normalize_wait(wait_record)
        if not wait_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_wait_record")
        wait_outcome, wait_matched_pattern = _evaluate_wait_record(
            wait_info,
            policy=eff_policy,
            refusals=refusals,
            reasons=reasons,
            contradictions=contradictions,
        )

    # Freshness label.
    if as_of_dt is None or (readiness_info is None and identity_info is None):
        status_freshness = "unknown"
    elif is_stale:
        status_freshness = "stale"
    else:
        status_freshness = "current"

    if is_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("current", "latest", "fresh", "ready", "verified"):
        contradictions.append(f"stale_record_presented_{_norm_key(eff_lbl)}")

    if incomplete_tools_state and eff_lbl is not None and _norm_key(eff_lbl) in ("complete", "completed", "ready", "verified", "full"):
        contradictions.append(f"incomplete_tools_presented_{_norm_key(eff_lbl)}")

    empty_execution_evidence = len(distinct_steps) == 0 and len(distinct_events) == 0 and wait_record is None
    if empty_execution_evidence:
        reasons.append("empty_execution_evidence")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None or readiness_info is None or identity_info is None

    if refusals_sorted:
        verdict = "blocked_recovery_violation"
        claim_blocked = True
        partial = True
        ready = False
    elif breaker_tripped:
        verdict = "stopped_declared_breaker"
        claim_blocked = True
        partial = True
        ready = False
    elif (
        missing_core
        or empty_execution_evidence
        or unresolved_failure
        or is_stale
        or unsealed_record_count > 0
        or failed_checks
        or unknown_checks
        or not identity_verified
        or incomplete_steps
        or dup_step_count > 0
        or dup_event_count > 0
        or "event_sequence_gap" in reasons
        or "step_order_gap" in reasons
        or "duplicate_step_order" in reasons
        or wait_outcome in ("failure", "unknown")
        or "unknown_recovery_event" in reasons
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        ready = False
    else:
        verdict = "ready_verified"
        claim_blocked = False
        partial = False
        ready = True

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    status_severity, status_code, human_action = _derive_status(
        verdict=verdict,
        refusals=refusals_sorted,
        reasons=reasons_sorted,
        incomplete_tools_state=incomplete_tools_state,
        identity_mismatch=identity_mismatch,
        identity_unknown=identity_unknown,
        breaker_tripped=breaker_tripped,
        is_stale=is_stale,
        wait_outcome=wait_outcome,
    )

    # Re-derive supplied labels/codes/severities against shape.
    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "ready_verified":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")
    if eff_decl_code is not None and eff_decl_code != status_code:
        contradictions.append(f"declared_status_code_{eff_decl_code}_contradicts_{status_code}")
    if eff_decl_sev is not None and eff_decl_sev.lower() != status_severity:
        contradictions.append(f"declared_severity_{eff_decl_sev.lower()}_contradicts_{status_severity}")

    denom = {
        "required_check_count": len(REQUIRED_READINESS_CHECKS),
        "present_check_count": present_check_count,
        "pass_check_count": pass_check_count,
        "fail_check_count": len(failed_checks),
        "unknown_check_count": len(unknown_checks),
        "step_count": len(distinct_steps),
        "completed_step_count": step_status_counts["completed"],
        "failed_step_count": step_status_counts["failed"],
        "incomplete_step_count": step_status_counts["incomplete"],
        "pending_step_count": step_status_counts["pending"],
        "unknown_step_count": step_status_counts["unknown"],
        "repeated_completed_step_count": len(repeated_completed_steps),
        "event_count": len(distinct_events),
        "crash_count": crash_count,
        "hang_count": hang_count,
        "restart_count": restart_count,
        "duplicate_event_count": dup_event_count,
        "duplicate_step_count": dup_step_count,
        "unsealed_record_count": unsealed_record_count,
        "dropped_check_count": 0,
        "dropped_step_count": 0,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="unattended_recovery",
        candidate_verdict=verdict,
        records={"readiness": readiness, "identity": identity, "steps": steps, "events": events},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        descriptive_fields=frozenset({"reason"}),
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "status_severity": status_severity,
        "status_code": status_code,
        "human_action": human_action,
        "status_freshness": status_freshness,
        "is_stale": is_stale,
        "ready": ready,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "incomplete_tools_state": incomplete_tools_state,
        "failed_checks": sorted(failed_checks),
        "unknown_checks": sorted(unknown_checks),
        "incomplete_steps": sorted(incomplete_steps),
        "repeated_completed_steps": sorted(repeated_completed_steps),
        "identity_verified": identity_verified,
        "credentials_delivery_allowed": credentials_delivery_allowed,
        "credentials_delivered": credentials_delivered,
        "breaker_state": breaker_state,
        "breaker_tripped": breaker_tripped,
        "restart_budget": restart_budget,
        "wait_outcome": wait_outcome,
        "wait_matched_pattern": wait_matched_pattern,
        "readiness_sealed": readiness_sealed,
        "identity_sealed": identity_sealed,
        "step_audits": step_audits,
        "event_audits": event_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_status_code": eff_decl_code,
        "declared_severity": eff_decl_sev,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(UNATTENDED_RECOVERY_LIMITATIONS),
        "manifest_parsed_never_executed": True,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise UnattendedRecoveryFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise UnattendedRecoveryFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise UnattendedRecoveryFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise UnattendedRecoveryFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified"):
        if report[must_false] is not False:
            raise UnattendedRecoveryFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in ("manifest_parsed_never_executed", "seals_are_unkeyed_tamper_evidence", "records_are_claims_not_attestation"):
        if report[must_true] is not True:
            raise UnattendedRecoveryFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise UnattendedRecoveryFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise UnattendedRecoveryFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise UnattendedRecoveryFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "policy_hash disagrees with policy")
    if report["restart_budget"] != eff_policy["max_restart_budget"]:
        raise UnattendedRecoveryFailure("rederivation_mismatch", "restart_budget disagrees with policy.max_restart_budget")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise UnattendedRecoveryFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise UnattendedRecoveryFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise UnattendedRecoveryFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise UnattendedRecoveryFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise UnattendedRecoveryFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["status_severity"] not in STATUS_SEVERITIES:
        raise UnattendedRecoveryFailure("invalid_severity", f"Invalid status_severity: {report['status_severity']!r}")
    if not isinstance(report["status_code"], str) or not _STATUS_CODE_RX.match(report["status_code"]):
        raise UnattendedRecoveryFailure("invalid_status_code", f"Invalid status_code: {report['status_code']!r}")
    if report["status_severity"] == "needs_human" and (not isinstance(report["human_action"], str) or not report["human_action"].strip()):
        raise UnattendedRecoveryFailure("missing_human_action", "needs_human status must name human_action")
    if report["breaker_state"] not in BREAKER_STATES:
        raise UnattendedRecoveryFailure("rederivation_mismatch", "invalid breaker_state")
    if report["status_freshness"] not in FRESHNESS_STATES:
        raise UnattendedRecoveryFailure("rederivation_mismatch", "invalid status_freshness")

    for bf in (
        "is_stale",
        "ready",
        "claim_blocked",
        "partial",
        "incomplete_tools_state",
        "identity_verified",
        "credentials_delivery_allowed",
        "credentials_delivered",
        "breaker_tripped",
        "readiness_sealed",
        "identity_sealed",
        "label_contradicts_shape",
    ):
        if not isinstance(report[bf], bool):
            raise UnattendedRecoveryFailure("type_error", f"report.{bf} must be strict bool")

    if report["breaker_tripped"] and report["breaker_state"] != "stopped_declared":
        raise UnattendedRecoveryFailure("rederivation_mismatch", "tripped breaker must read stopped_declared")
    if report["is_stale"] and report["status_freshness"] != "stale":
        raise UnattendedRecoveryFailure("rederivation_mismatch", "stale report must set status_freshness='stale'")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise UnattendedRecoveryFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "ready_verified" or "missing_surface" not in report["reasons"]:
            raise UnattendedRecoveryFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise UnattendedRecoveryFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise UnattendedRecoveryFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    if denom["dropped_check_count"] != 0 or denom["dropped_step_count"] != 0:
        raise UnattendedRecoveryFailure("rederivation_mismatch", "dropped counts must be 0")
    if denom["required_check_count"] != len(REQUIRED_READINESS_CHECKS):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "required_check_count mismatch")
    if denom["pass_check_count"] + denom["fail_check_count"] + denom["unknown_check_count"] != denom["required_check_count"]:
        raise UnattendedRecoveryFailure("rederivation_mismatch", "readiness check denominator does not reconcile")
    if denom["fail_check_count"] != len(report["failed_checks"]) or denom["unknown_check_count"] != len(report["unknown_checks"]):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "failed/unknown check lists disagree with denominator")
    if (
        denom["completed_step_count"]
        + denom["failed_step_count"]
        + denom["incomplete_step_count"]
        + denom["pending_step_count"]
        + denom["unknown_step_count"]
        != denom["step_count"]
    ):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "step denominator does not reconcile")
    if denom["step_count"] != len(report["step_audits"]):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "step_audits length mismatch")
    if denom["event_count"] != len(report["event_audits"]):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "event_audits length mismatch")

    d_crashes = sum(1 for ev in report["event_audits"] if ev.get("kind") == "crash")
    d_hangs = sum(1 for ev in report["event_audits"] if ev.get("kind") == "hang")
    d_restarts = sum(1 for ev in report["event_audits"] if ev.get("kind") == "restart")
    if denom["crash_count"] != d_crashes or denom["hang_count"] != d_hangs or denom["restart_count"] != d_restarts:
        raise UnattendedRecoveryFailure("rederivation_mismatch", "event counts disagree with event_audits")
    if denom["repeated_completed_step_count"] != len(report["repeated_completed_steps"]):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "repeated_completed_step_count mismatch")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise UnattendedRecoveryFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise UnattendedRecoveryFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict != "ready_verified":
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise UnattendedRecoveryFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")
    if report["declared_status_code"] is not None and report["declared_status_code"] != report["status_code"]:
        exp_sc = f"declared_status_code_{report['declared_status_code']}_contradicts_{report['status_code']}"
        if exp_sc not in report["contradictions"]:
            raise UnattendedRecoveryFailure("rederivation_mismatch", f"dropped status_code contradiction {exp_sc!r}")

    if verdict == "ready_verified":
        if (
            report["ready"] is not True
            or report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["is_stale"] is not False
            or report["breaker_tripped"] is not False
            or report["identity_verified"] is not True
            or report["readiness_sealed"] is not True
            or report["identity_sealed"] is not True
            or report["incomplete_tools_state"] is not False
            or report["failed_checks"]
            or report["unknown_checks"]
            or report["incomplete_steps"]
            or report["repeated_completed_steps"]
            or denom["unsealed_record_count"] > 0
            or denom["duplicate_step_count"] > 0
            or denom["duplicate_event_count"] > 0
            or report["wait_outcome"] in ("failure", "unknown")
        ):
            raise UnattendedRecoveryFailure("rederivation_mismatch", "ready_verified invariants violated")
        if denom["step_count"] == 0 and denom["event_count"] == 0 and report["wait_outcome"] is None:
            raise UnattendedRecoveryFailure("rederivation_mismatch", "ready_verified cannot have empty execution evidence")
        st_audits = report["step_audits"]
        if st_audits:
            st_orders = sorted(s.get("order", 0) for s in st_audits)
            if len(set(st_orders)) != len(st_orders) or st_orders != list(range(1, len(st_orders) + 1)):
                raise UnattendedRecoveryFailure("rederivation_mismatch", "ready_verified cannot have step order gaps or duplicates")
        ev_audits = report["event_audits"]
        if ev_audits:
            ev_ordered = sorted(ev_audits, key=lambda e: (e.get("seq", 0), str(e.get("event_id", ""))))
            ev_seqs = [e.get("seq") for e in ev_ordered]
            if len(set(ev_seqs)) != len(ev_seqs) or ev_seqs != list(range(1, len(ev_seqs) + 1)):
                raise UnattendedRecoveryFailure("rederivation_mismatch", "ready_verified cannot have event sequence gaps or duplicate seqs")
            prev_ev_dt: datetime | None = None
            ev_unresolved = False
            for e in ev_ordered:
                cur_dt = parse_iso_utc(e.get("recorded_at_utc"), "event_audit.recorded_at_utc")
                if prev_ev_dt is not None and cur_dt < prev_ev_dt:
                    raise UnattendedRecoveryFailure("rederivation_mismatch", "ready_verified cannot have reversed event timestamps")
                prev_ev_dt = cur_dt
                ek = e.get("kind")
                if ek in ("crash", "hang"):
                    ev_unresolved = True
                elif ek == "healthy":
                    ev_unresolved = False
            if ev_unresolved:
                raise UnattendedRecoveryFailure("rederivation_mismatch", "ready_verified cannot have terminal unresolved crash/hang")
    elif report["ready"] is not False or report["claim_blocked"] is not True or report["partial"] is not True:
        raise UnattendedRecoveryFailure("rederivation_mismatch", f"non-ready verdict {verdict!r} must set ready=false, claim_blocked=true, partial=true")


def verify_unattended_recovery(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    readiness: Mapping[str, Any] | None = None,
    identity: Mapping[str, Any] | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    wait_record: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_status_code: str | None = None,
    declared_severity: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = readiness is not None or identity is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise UnattendedRecoveryFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    rederived = evaluate_unattended_recovery(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        node_id=node_id if node_id is not None else "node-a1",
        readiness=readiness,
        identity=identity,
        steps=steps,
        events=events,
        wait_record=wait_record,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_status_code=declared_status_code,
        declared_severity=declared_severity,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise UnattendedRecoveryFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed report disagrees with re-derived verdicts/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise UnattendedRecoveryFailure("type_error", "verify_source must be a mapping")
        verify_unattended_recovery(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_unattended_recovery_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"unattended_recovery:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "ur_run_id", str(report["run_id"]))
    _add(subj, "ur_surface", str(report["surface"]))
    _add(subj, "ur_verdict", str(report["verdict"]))
    _add(subj, "ur_status_severity", str(report["status_severity"]))
    _add(subj, "ur_status_code", str(report["status_code"]))
    _add(subj, "ur_status_freshness", str(report["status_freshness"]))
    _add(subj, "ur_ready", str(bool(report["ready"])).lower())
    _add(subj, "ur_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "ur_partial", str(bool(report["partial"])).lower())
    _add(subj, "ur_identity_verified", str(bool(report["identity_verified"])).lower())
    _add(subj, "ur_credentials_delivery_allowed", str(bool(report["credentials_delivery_allowed"])).lower())
    _add(subj, "ur_credentials_delivered", str(bool(report["credentials_delivered"])).lower())
    _add(subj, "ur_breaker_state", str(report["breaker_state"]))
    _add(subj, "ur_breaker_tripped", str(bool(report["breaker_tripped"])).lower())
    _add(subj, "ur_restart_budget", str(report["restart_budget"]))
    _add(subj, "ur_incomplete_tools_state", str(bool(report["incomplete_tools_state"])).lower())
    _add(subj, "ur_fleet_wide_verified", "false")
    if report["wait_outcome"] is not None:
        _add(subj, "ur_wait_outcome", str(report["wait_outcome"]))
    if report["human_action"] is not None:
        _add(subj, "ur_human_action", str(report["human_action"]))
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"ur_{k}", str(d[k]))
    for r in report["refusals"]:
        _add(subj, "ur_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "ur_contradiction", str(c))
    _add(subj, "ur_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "ur_export_verification", export_verification)
    _add(subj, "ur_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _base_projection(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "status_severity": report["status_severity"],
        "status_code": report["status_code"],
        "human_action": report["human_action"],
        "status_freshness": report["status_freshness"],
        "ready": report["ready"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_step_budget(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="step_budget", verify_source=verify_source)
    proj["breaker_state"] = report["breaker_state"]
    proj["breaker_tripped"] = report["breaker_tripped"]
    proj["restart_budget"] = report["restart_budget"]
    proj["restart_count"] = report["denominator"]["restart_count"]
    return proj


def project_to_steering_inbox(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="steering_inbox", verify_source=verify_source)
    proj["needs_human"] = report["status_severity"] == "needs_human"
    proj["incomplete_tools_state"] = report["incomplete_tools_state"]
    proj["identity_verified"] = report["identity_verified"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["max_restart_budget"] = report["policy"]["max_restart_budget"]
    proj["max_wait_timeout_seconds"] = report["policy"]["max_wait_timeout_seconds"]
    proj["max_record_age_seconds"] = report["policy"]["max_record_age_seconds"]
    return proj
