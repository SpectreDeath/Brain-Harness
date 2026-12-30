"""Pure-stdlib three-way update reconciliation preserving local change (t3os #3).

Original stdlib implementation inspired by the *concept* of agent-assisted
three-way update reconciliation (``t3os-mining-2026-12-27.md`` #3 — no code
copied, no external toolchain or dependency adopted, manifests parsed as inert
JSON data and never executed):
- Three-way decision per item strictly derived from ``(base_digest,
  incoming_digest, local_digest)`` plus service/timer enablement state:
  ``install``, ``already_done``, ``keep_local_and_merge``, ``keep_deleted``,
  ``install_new``, ``delete_unmodified``, or ``ask``.
- Local changes win same-setting conflicts by default; deleted-locally stays
  deleted; gone-in-incoming deletes ONLY if unmodified; disabled service/timer
  counts as local change and stays off; untouched items are never modified.
- Supplied ``declared_decision`` labels are re-derived and rejected on
  disagreement (shape governs over favourable labels such as ``clean``,
  ``verified``, ``full``, ``latest``, ``safe``, ``complete``).
- Append-only update history uses sealed records (``twuh:``) with strict
  monotonic ``order`` (order is trusted over timestamps). Interrupted updates
  resume idempotently (already-matching items derive ``already_done`` and are
  never re-applied). Dropped/missing history events block completion.
- Declined versions are recorded as sealed records (``twud:``) and never
  re-offered; a strictly newer version is a new offer. Version-scoped consent
  (``twuc:``) binds one exact version and never covers the next.
- Backup manifest (``twub:``) captures pre-change digests and explicitly lists
  added items (``install_new``) before any modification. Doctor/check runs
  before and after; worsened or dropped checks are explicitly named.
- Pending restarts are recorded as state and NEVER performed inside the
  updating session (``restart_performed_in_session: false``).
- Shared token-normalized scope checks (``_compose.scope_tokens``) contradict
  subset-as-whole claims without false-positiving on ``totality``/``subtotal``/
  ``subset_sample``.
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, NaN/Infinity, negative/zero/huge ints (``10**400``), and wrong
  timestamp/id types.
- Unkeyed SHA-256 seals (``twup:``/``twui:``/``twuh:``/``twub:``/``twud:``/
  ``twuc:``/``twue:``) are tamper-evident checksums, not keyed signatures.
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

POLICY_SCHEMA = "three_way_update.policy/1"
ITEM_SCHEMA = "three_way_update.item/1"
HISTORY_EVENT_SCHEMA = "three_way_update.history_event/1"
BACKUP_MANIFEST_SCHEMA = "three_way_update.backup_manifest/1"
DECLINED_VERSION_SCHEMA = "three_way_update.declined_version/1"
VERSION_CONSENT_SCHEMA = "three_way_update.consent/1"
DOCTOR_CHECK_SCHEMA = "three_way_update.doctor_check/1"
EVALUATION_SCHEMA = "three_way_update.evaluation/1"
KG_TRIPLES_SCHEMA = "three_way_update.kg_triples/1"

POLICY_SEAL_PREFIX = "twup:"
ITEM_SEAL_PREFIX = "twui:"
HISTORY_SEAL_PREFIX = "twuh:"
BACKUP_SEAL_PREFIX = "twub:"
DECLINED_SEAL_PREFIX = "twud:"
CONSENT_SEAL_PREFIX = "twuc:"
EVAL_SEAL_PREFIX = "twue:"

WIRED_SURFACES: tuple[str, ...] = (
    "task_workspace",
    "sync_sequence",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_filesystem_updater",
    "live_service_manager_ctl",
    "live_package_manager_bridge",
    "live_session_restarter",
)

ITEM_KINDS: frozenset[str] = frozenset({"file", "config", "service_timer", "unknown"})
DECISIONS: frozenset[str] = frozenset(
    {
        "install",
        "already_done",
        "keep_local_and_merge",
        "keep_deleted",
        "install_new",
        "delete_unmodified",
        "ask",
    }
)
MODIFYING_DECISIONS: frozenset[str] = frozenset({"install", "install_new", "delete_unmodified"})

HISTORY_EVENT_KINDS: frozenset[str] = frozenset(
    {
        "started",
        "applied",
        "skipped_with_reason",
        "kept",
        "pending_restart",
        "stopped_with_state",
    }
)

DOCTOR_STATUSES: frozenset[str] = frozenset({"pass", "warn", "fail", "unknown"})
_DOCTOR_RANK: dict[str, int] = {"pass": 0, "warn": 1, "unknown": 2, "fail": 3}

VERDICTS: frozenset[str] = frozenset(
    {
        "complete_reconciled",
        "partial_preserved_pending",
        "unknown_incomplete",
        "blocked_conflict",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "complete",
        "valid",
        "ok",
        "optimal",
        "applied",
        "reconciled",
        "synced",
    }
)

THREE_WAY_UPDATE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (twup:/twui:/twuh:/twub:/twud:/twuc:/twue:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded digests, backup manifests, append-only history events, declined versions, consent records, and doctor checks are provenance claims, not live filesystem/systemd/package-manager attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; unknown digests or missing doctor/backup/history sections never read clean or complete.",
    "Pure-stdlib offline reconciliation only (manifests parsed, never executed; pending restarts recorded, never performed inside the updating session); live_filesystem_updater, live_service_manager_ctl, live_package_manager_bridge, and live_session_restarter are de-scoped pending a separate OS/bounds decision.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_record_age_seconds and max_consent_ttl_seconds are bounded to [60, 604800] (1 minute to 7 days); null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_VERSION_RX = re.compile(r"^[0-9]+(?:\.[0-9]+){0,3}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^twup:[0-9a-f]{64}$")
_ITEM_SEAL_RX = re.compile(r"^twui:[0-9a-f]{64}$")
_HISTORY_SEAL_RX = re.compile(r"^twuh:[0-9a-f]{64}$")
_BACKUP_SEAL_RX = re.compile(r"^twub:[0-9a-f]{64}$")
_DECLINED_SEAL_RX = re.compile(r"^twud:[0-9a-f]{64}$")
_CONSENT_SEAL_RX = re.compile(r"^twuc:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^twue:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_AGE_FLOOR = 60
MAX_AGE_CEILING = 604_800
MAX_ITEMS_CEILING = 1_000
MAX_HISTORY_CEILING = 2_000
MAX_DOCTOR_CEILING = 512

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_overwrite_local_change",
    "allow_resurrect_deleted",
    "allow_reenable_disabled_service",
    "allow_reoffer_declined_version",
    "allow_cross_version_consent",
    "allow_in_session_restart",
    "allow_missing_backup",
    "allow_dropped_history",
    "allow_unknown_as_clean",
    "allow_subset_as_whole",
    "skip_item_seal",
    "skip_history_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_overwrite_local_change": False,
    "allow_resurrect_deleted": False,
    "allow_reenable_disabled_service": False,
    "allow_reoffer_declined_version": False,
    "allow_cross_version_consent": False,
    "allow_in_session_restart": False,
    "allow_missing_backup": False,
    "allow_dropped_history": False,
    "allow_unknown_as_clean": False,
    "allow_subset_as_whole": False,
    "skip_item_seal": False,
    "skip_history_seal": False,
    "trust_label": False,
    "max_items": 256,
    "max_history_events": 1_000,
    "max_doctor_checks": 128,
    "max_record_age_seconds": 604_800,
    "max_consent_ttl_seconds": 86_400,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_ITEM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "item_id",
        "path_label",
        "item_kind",
        "base_digest",
        "incoming_digest",
        "local_digest",
        "base_enabled",
        "incoming_enabled",
        "local_enabled",
        "requires_restart",
        "item_seal",
    }
)
ALLOWED_ITEM_INPUT_KEYS: frozenset[str] = REQUIRED_ITEM_KEYS | frozenset({"declared_decision", "requires_ask", "note"})

REQUIRED_HISTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "event_id",
        "order",
        "event_kind",
        "version",
        "item_id",
        "reason",
        "recorded_at_utc",
        "event_seal",
    }
)
ALLOWED_HISTORY_INPUT_KEYS: frozenset[str] = REQUIRED_HISTORY_KEYS

REQUIRED_BACKUP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "backup_id",
        "target_version",
        "created_at_utc",
        "items",
        "added_items",
        "backup_seal",
    }
)
ALLOWED_BACKUP_INPUT_KEYS: frozenset[str] = REQUIRED_BACKUP_KEYS

REQUIRED_BACKUP_ITEM_KEYS: frozenset[str] = frozenset({"item_id", "pre_change_digest"})

REQUIRED_DECLINED_KEYS: frozenset[str] = frozenset(
    {"schema", "version", "declined_at_utc", "reason", "decline_seal"}
)
ALLOWED_DECLINED_INPUT_KEYS: frozenset[str] = REQUIRED_DECLINED_KEYS

REQUIRED_CONSENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "consent_id",
        "consent_version",
        "approver_label",
        "approved_at_utc",
        "expires_at_utc",
        "consent_seal",
    }
)
ALLOWED_CONSENT_INPUT_KEYS: frozenset[str] = REQUIRED_CONSENT_KEYS

REQUIRED_DOCTOR_KEYS: frozenset[str] = frozenset({"schema", "check_id", "status", "detail"})
ALLOWED_DOCTOR_INPUT_KEYS: frozenset[str] = REQUIRED_DOCTOR_KEYS

REQUIRED_ITEM_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "item_id",
        "path_label",
        "item_kind",
        "decision",
        "declared_decision",
        "will_modify",
        "local_change_preserved",
        "disabled_service_stays_off",
        "requires_restart",
        "item_sealed",
        "resumed_from_history",
        "reasons",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "total_input_item_count",
        "distinct_item_count",
        "duplicate_item_count",
        "dropped_item_count",
        "install_count",
        "install_new_count",
        "delete_unmodified_count",
        "already_done_count",
        "keep_local_and_merge_count",
        "keep_deleted_count",
        "ask_count",
        "modifying_item_count",
        "unsealed_item_count",
        "history_event_count",
        "unsealed_history_count",
        "history_gap_count",
        "history_ghost_item_count",
        "history_wrong_version_count",
        "worsened_doctor_check_count",
        "new_failing_doctor_check_count",
        "unknown_doctor_check_count",
        "dropped_doctor_check_count",
        "backup_item_count",
        "backup_added_item_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "target_version",
        "base_version",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "local_change_wins",
        "overwrite_allowed",
        "reoffer_allowed",
        "cross_version_consent_allowed",
        "pending_restart_required",
        "restart_performed_in_session",
        "backup_manifest_present",
        "backup_manifest_complete",
        "backup_manifest_seal",
        "consent_present",
        "consent_valid_for_version",
        "consent_seal",
        "declined_version_blocked",
        "new_version_offer",
        "doctor_before_present",
        "doctor_after_present",
        "worsened_checks",
        "new_failing_checks",
        "unknown_doctor_checks",
        "dropped_doctor_checks",
        "history_order_verified",
        "interrupted_resume_detected",
        "item_audits",
        "history_summary",
        "denominator",
        "declared_label",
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


class ThreeWayUpdateFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise ThreeWayUpdateFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise ThreeWayUpdateFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ThreeWayUpdateFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise ThreeWayUpdateFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise ThreeWayUpdateFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise ThreeWayUpdateFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except ThreeWayUpdateFailure:
        raise
    except Exception as exc:
        raise ThreeWayUpdateFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise ThreeWayUpdateFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise ThreeWayUpdateFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise ThreeWayUpdateFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise ThreeWayUpdateFailure("type_error", f"{field} must be strict bool")
    return val


def _require_opt_bool(val: Any, field: str) -> bool | None:
    if val is None:
        return None
    return _require_strict_bool(val, field)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise ThreeWayUpdateFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 128) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise ThreeWayUpdateFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise ThreeWayUpdateFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 128) -> str | None:
    if val is None:
        return None
    return _check_text_req(val, field, max_len=max_len)


def _check_version(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _VERSION_RX.match(val):
        raise ThreeWayUpdateFailure("invalid_version", f"{field} must be dotted numeric version (e.g. '1.2.3')")
    return val


def _version_tuple(ver: str) -> tuple[int, ...]:
    parts = [int(p) for p in ver.split(".")]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def _check_digest_or_unknown(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise ThreeWayUpdateFailure("type_error", f"{field} must be sha256 digest str, 'unknown', or null")
    if val == "unknown":
        return "unknown"
    if not _DIGEST_RX.match(val):
        raise ThreeWayUpdateFailure("invalid_digest", f"{field} must be 'sha256:<64 hex>', 'unknown', or null")
    return val


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise ThreeWayUpdateFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ThreeWayUpdateFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_item_seal(item: Mapping[str, Any]) -> str:
    body = {k: v for k, v in item.items() if k != "item_seal"}
    return f"{ITEM_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_history_event_seal(ev: Mapping[str, Any]) -> str:
    body = {k: v for k, v in ev.items() if k != "event_seal"}
    return f"{HISTORY_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_backup_seal(backup: Mapping[str, Any]) -> str:
    body = {k: v for k, v in backup.items() if k != "backup_seal"}
    return f"{BACKUP_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_declined_seal(decl: Mapping[str, Any]) -> str:
    body = {k: v for k, v in decl.items() if k != "decline_seal"}
    return f"{DECLINED_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_consent_seal(consent: Mapping[str, Any]) -> str:
    body = {k: v for k, v in consent.items() if k != "consent_seal"}
    return f"{CONSENT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves to bounded DEFAULT_POLICY (never weaker)."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise ThreeWayUpdateFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise ThreeWayUpdateFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise ThreeWayUpdateFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise ThreeWayUpdateFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_items":
            if v is None:
                raise ThreeWayUpdateFailure("null_policy_field", "policy.max_items cannot be null")
            out[k] = _require_strict_int(v, "policy.max_items", lo=1, hi=MAX_ITEMS_CEILING)
        elif k == "max_history_events":
            if v is None:
                raise ThreeWayUpdateFailure("null_policy_field", "policy.max_history_events cannot be null")
            out[k] = _require_strict_int(v, "policy.max_history_events", lo=1, hi=MAX_HISTORY_CEILING)
        elif k == "max_doctor_checks":
            if v is None:
                raise ThreeWayUpdateFailure("null_policy_field", "policy.max_doctor_checks cannot be null")
            out[k] = _require_strict_int(v, "policy.max_doctor_checks", lo=1, hi=MAX_DOCTOR_CEILING)
        elif k in ("max_record_age_seconds", "max_consent_ttl_seconds"):
            if v is None:
                raise ThreeWayUpdateFailure("null_policy_field", f"policy.{k} cannot be null")
            out[k] = _require_strict_int(v, f"policy.{k}", lo=MAX_AGE_FLOOR, hi=MAX_AGE_CEILING)
    return out


def _normalize_item_kind(raw_kind: str | None) -> str:
    if raw_kind is None:
        return "unknown"
    kind_low = raw_kind.lower()
    if kind_low in ITEM_KINDS:
        return kind_low
    if _norm_key(kind_low) == "servicetimer":
        return "service_timer"
    return "unknown"


def derive_three_way_decision(
    *,
    item_kind: str,
    base_digest: str | None,
    incoming_digest: str | None,
    local_digest: str | None,
    base_enabled: bool | None = None,
    incoming_enabled: bool | None = None,
    local_enabled: bool | None = None,
    requires_ask: bool = False,
) -> tuple[str, bool, bool, bool, list[str]]:
    """Derive three-way decision strictly from digests and enablement shape.

    Enablement fields are honoured for EVERY item kind (including ``timer``,
    ``service``, ``config``, ``file``, ``unknown``, and separator/case/
    concatenated variants). Returns ``(decision, will_modify,
    local_change_preserved, disabled_stays_off, reasons)``.
    """
    reasons: list[str] = []
    if requires_ask:
        return "ask", False, False, False, ["explicit_ask_required"]
    if "unknown" in (base_digest, incoming_digest, local_digest):
        return "ask", False, False, False, ["unknown_digest"]

    norm_kind = _normalize_item_kind(item_kind)
    has_enablement_shape = (
        norm_kind == "service_timer"
        or base_enabled is not None
        or incoming_enabled is not None
        or local_enabled is not None
    )
    if has_enablement_shape:
        if local_enabled is None and (
            base_enabled is not None
            or incoming_enabled is not None
            or (norm_kind == "service_timer" and incoming_digest is not None)
        ):
            return "ask", False, False, False, ["unknown_service_enablement"]
        if local_enabled is False and (
            incoming_enabled is True
            or base_enabled is True
            or (norm_kind == "unknown" and incoming_digest != local_digest)
        ):
            reasons.append("disabled_service_stays_off")
            if norm_kind == "unknown":
                reasons.append("disabled_unknown_kind_preserved")
            return "keep_local_and_merge", False, True, True, reasons

    if base_digest is None and incoming_digest is None and local_digest is None:
        return "ask", False, False, False, ["all_digests_absent"]

    if base_digest is not None and local_digest is None:
        return "keep_deleted", False, True, False, ["locally_deleted_stays_deleted"]

    if base_digest is not None and incoming_digest is None and local_digest is not None:
        if local_digest == base_digest:
            return "delete_unmodified", True, False, False, ["gone_in_incoming_unmodified"]
        return "keep_local_and_merge", False, True, False, ["gone_in_incoming_locally_modified"]

    if base_digest is None and incoming_digest is not None and local_digest is None:
        return "install_new", True, False, False, ["new_in_incoming"]

    if base_digest is None and incoming_digest is None and local_digest is not None:
        return "keep_local_and_merge", False, True, False, ["local_only_untouched"]

    # Both incoming and local are present (base is present or None).
    if incoming_digest == local_digest:
        return "already_done", False, False, False, ["matches_incoming"]

    if base_digest is None:
        return "keep_local_and_merge", False, True, False, ["both_added_local_wins"]

    if local_digest == base_digest:
        return "install", True, False, False, ["unmodified_update_available"]

    if incoming_digest == base_digest:
        return "keep_local_and_merge", False, True, False, ["local_modified_incoming_unchanged"]

    return "keep_local_and_merge", False, True, False, ["conflict_local_wins_merge_needed"]


def build_update_item(
    *,
    item_id: str,
    path_label: str,
    item_kind: str = "file",
    base_digest: str | None = None,
    incoming_digest: str | None = None,
    local_digest: str | None = None,
    base_enabled: bool | None = None,
    incoming_enabled: bool | None = None,
    local_enabled: bool | None = None,
    requires_restart: bool = False,
    declared_decision: str | None = None,
    requires_ask: bool = False,
    note: str | None = None,
) -> dict[str, Any]:
    """Build and seal an inert update reconciliation item (parsed, never executed)."""
    kind_raw = _check_text_req(item_kind, "item.item_kind", max_len=32).lower()
    kind = _normalize_item_kind(kind_raw)
    item: dict[str, Any] = {
        "schema": ITEM_SCHEMA,
        "item_id": _check_clean_id(item_id, "item.item_id"),
        "path_label": _check_text_req(path_label, "item.path_label", max_len=128),
        "item_kind": kind,
        "base_digest": _check_digest_or_unknown(base_digest, "item.base_digest"),
        "incoming_digest": _check_digest_or_unknown(incoming_digest, "item.incoming_digest"),
        "local_digest": _check_digest_or_unknown(local_digest, "item.local_digest"),
        "base_enabled": _require_opt_bool(base_enabled, "item.base_enabled"),
        "incoming_enabled": _require_opt_bool(incoming_enabled, "item.incoming_enabled"),
        "local_enabled": _require_opt_bool(local_enabled, "item.local_enabled"),
        "requires_restart": _require_strict_bool(requires_restart, "item.requires_restart"),
    }
    if declared_decision is not None:
        item["declared_decision"] = _check_text_req(declared_decision, "item.declared_decision", max_len=64)
    if requires_ask:
        item["requires_ask"] = True
    if note is not None:
        item["note"] = _check_text_req(note, "item.note", max_len=256)
    item["item_seal"] = compute_item_seal(item)
    return item


def build_history_event(
    *,
    event_id: str,
    order: int,
    event_kind: str,
    version: str,
    recorded_at_utc: str,
    item_id: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Build and seal an append-only update history event (order trusted over timestamps)."""
    parse_iso_utc(recorded_at_utc, "history.recorded_at_utc")
    ek = _check_text_req(event_kind, "history.event_kind", max_len=64).lower()
    if ek not in HISTORY_EVENT_KINDS:
        raise ThreeWayUpdateFailure("invalid_event_kind", f"Unknown event_kind: {event_kind!r}")
    rsn = _check_text_opt(reason, "history.reason", max_len=256)
    if ek == "skipped_with_reason" and rsn is None:
        raise ThreeWayUpdateFailure("missing_reason", "skipped_with_reason event requires non-empty reason")
    ev: dict[str, Any] = {
        "schema": HISTORY_EVENT_SCHEMA,
        "event_id": _check_clean_id(event_id, "history.event_id"),
        "order": _require_strict_int(order, "history.order", lo=1, hi=MAX_HISTORY_CEILING * 10),
        "event_kind": ek,
        "version": _check_version(version, "history.version"),
        "item_id": _check_clean_id(item_id, "history.item_id") if item_id is not None else None,
        "reason": rsn,
        "recorded_at_utc": recorded_at_utc,
    }
    ev["event_seal"] = compute_history_event_seal(ev)
    return ev


def build_backup_manifest(
    *,
    backup_id: str,
    target_version: str,
    created_at_utc: str,
    items: Sequence[Mapping[str, Any]],
    added_items: Sequence[str] = (),
) -> dict[str, Any]:
    """Build and seal a pre-change backup manifest listing pre-change digests and added items."""
    parse_iso_utc(created_at_utc, "backup.created_at_utc")
    norm_items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, raw in enumerate(items):
        if not isinstance(raw, Mapping) or set(raw.keys()) != REQUIRED_BACKUP_ITEM_KEYS:
            raise ThreeWayUpdateFailure("invalid_backup_item", f"backup.items[{idx}] must have keys {sorted(REQUIRED_BACKUP_ITEM_KEYS)}")
        iid = _check_clean_id(raw["item_id"], f"backup.items[{idx}].item_id")
        if iid in seen:
            raise ThreeWayUpdateFailure("duplicate_backup_item", f"Duplicate item_id in backup manifest: {iid!r}")
        seen.add(iid)
        dig = _check_digest_or_unknown(raw["pre_change_digest"], f"backup.items[{idx}].pre_change_digest")
        norm_items.append({"item_id": iid, "pre_change_digest": dig})
    norm_items.sort(key=lambda x: x["item_id"])
    added_sorted = sorted({_check_clean_id(a, "backup.added_items[]") for a in added_items})
    bm: dict[str, Any] = {
        "schema": BACKUP_MANIFEST_SCHEMA,
        "backup_id": _check_clean_id(backup_id, "backup.backup_id"),
        "target_version": _check_version(target_version, "backup.target_version"),
        "created_at_utc": created_at_utc,
        "items": norm_items,
        "added_items": added_sorted,
    }
    bm["backup_seal"] = compute_backup_seal(bm)
    return bm


def build_declined_version(
    *,
    version: str,
    declined_at_utc: str,
    reason: str,
) -> dict[str, Any]:
    """Build and seal a declined-version record (declined version never re-offered)."""
    parse_iso_utc(declined_at_utc, "declined.declined_at_utc")
    decl: dict[str, Any] = {
        "schema": DECLINED_VERSION_SCHEMA,
        "version": _check_version(version, "declined.version"),
        "declined_at_utc": declined_at_utc,
        "reason": _check_text_req(reason, "declined.reason", max_len=256),
    }
    decl["decline_seal"] = compute_declined_seal(decl)
    return decl


def build_version_consent(
    *,
    consent_id: str,
    consent_version: str,
    approver_label: str,
    approved_at_utc: str,
    expires_at_utc: str,
) -> dict[str, Any]:
    """Build and seal a version-scoped consent record (never covers any other version)."""
    app_dt = parse_iso_utc(approved_at_utc, "consent.approved_at_utc")
    exp_dt = parse_iso_utc(expires_at_utc, "consent.expires_at_utc")
    if exp_dt < app_dt:
        raise ThreeWayUpdateFailure("invalid_expiry", "consent.expires_at_utc cannot precede approved_at_utc")
    consent: dict[str, Any] = {
        "schema": VERSION_CONSENT_SCHEMA,
        "consent_id": _check_clean_id(consent_id, "consent.consent_id"),
        "consent_version": _check_version(consent_version, "consent.consent_version"),
        "approver_label": _check_clean_id(approver_label, "consent.approver_label"),
        "approved_at_utc": approved_at_utc,
        "expires_at_utc": expires_at_utc,
    }
    consent["consent_seal"] = compute_consent_seal(consent)
    return consent


def build_doctor_check(*, check_id: str, status: str, detail: str = "ok") -> dict[str, Any]:
    st = _check_text_req(status, "doctor.status", max_len=32).lower()
    if st not in DOCTOR_STATUSES:
        st = "unknown"
    return {
        "schema": DOCTOR_CHECK_SCHEMA,
        "check_id": _check_clean_id(check_id, "doctor.check_id"),
        "status": st,
        "detail": _check_text_req(detail, "doctor.detail", max_len=256),
    }


def _normalize_item(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise ThreeWayUpdateFailure("type_error", f"items[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_ITEM_INPUT_KEYS)
    if unknown:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in items[{idx}]: {unknown}")
    missing = sorted((REQUIRED_ITEM_KEYS - {"item_seal"}) - set(raw.keys()))
    if missing:
        raise ThreeWayUpdateFailure("missing_field", f"items[{idx}] missing field(s): {missing}")
    if raw["schema"] != ITEM_SCHEMA:
        raise ThreeWayUpdateFailure("invalid_schema", f"items[{idx}].schema must be {ITEM_SCHEMA!r}")

    kind_raw = _check_text_req(raw["item_kind"], f"items[{idx}].item_kind", max_len=32).lower() if raw["item_kind"] is not None else "unknown"
    kind = _normalize_item_kind(kind_raw)
    req_ask = _require_strict_bool(raw["requires_ask"], f"items[{idx}].requires_ask") if "requires_ask" in raw else False
    decl_dec = _check_text_opt(raw.get("declared_decision"), f"items[{idx}].declared_decision", max_len=64)
    seal = raw.get("item_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _ITEM_SEAL_RX.match(seal):
            raise ThreeWayUpdateFailure("invalid_item_seal", f"items[{idx}].item_seal malformed")
        if compute_item_seal(raw) != seal:
            raise ThreeWayUpdateFailure("forged_item_seal", f"items[{idx}].item_seal mismatch")
        sealed = True
    return (
        {
            "item_id": _check_clean_id(raw["item_id"], f"items[{idx}].item_id"),
            "path_label": _check_text_req(raw["path_label"], f"items[{idx}].path_label", max_len=128),
            "item_kind": kind,
            "base_digest": _check_digest_or_unknown(raw["base_digest"], f"items[{idx}].base_digest"),
            "incoming_digest": _check_digest_or_unknown(raw["incoming_digest"], f"items[{idx}].incoming_digest"),
            "local_digest": _check_digest_or_unknown(raw["local_digest"], f"items[{idx}].local_digest"),
            "base_enabled": _require_opt_bool(raw["base_enabled"], f"items[{idx}].base_enabled"),
            "incoming_enabled": _require_opt_bool(raw["incoming_enabled"], f"items[{idx}].incoming_enabled"),
            "local_enabled": _require_opt_bool(raw["local_enabled"], f"items[{idx}].local_enabled"),
            "requires_restart": _require_strict_bool(raw["requires_restart"], f"items[{idx}].requires_restart"),
            "declared_decision": decl_dec,
            "requires_ask": req_ask,
            "item_seal": seal,
        },
        sealed,
    )


def _item_payload_key(it: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        it["path_label"],
        it["item_kind"],
        it["base_digest"],
        it["incoming_digest"],
        it["local_digest"],
        it["base_enabled"],
        it["incoming_enabled"],
        it["local_enabled"],
        it["requires_restart"],
        it["declared_decision"],
        it["requires_ask"],
    )


def _normalize_history(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise ThreeWayUpdateFailure("type_error", f"history[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_HISTORY_INPUT_KEYS)
    if unknown:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in history[{idx}]: {unknown}")
    missing = sorted((REQUIRED_HISTORY_KEYS - {"event_seal"}) - set(raw.keys()))
    if missing:
        raise ThreeWayUpdateFailure("missing_field", f"history[{idx}] missing field(s): {missing}")
    if raw["schema"] != HISTORY_EVENT_SCHEMA:
        raise ThreeWayUpdateFailure("invalid_schema", f"history[{idx}].schema must be {HISTORY_EVENT_SCHEMA!r}")
    ek = _check_text_req(raw["event_kind"], f"history[{idx}].event_kind", max_len=64).lower()
    if ek not in HISTORY_EVENT_KINDS:
        raise ThreeWayUpdateFailure("invalid_event_kind", f"Unknown history event_kind: {ek!r}")
    rsn = _check_text_opt(raw["reason"], f"history[{idx}].reason", max_len=256)
    if ek == "skipped_with_reason" and rsn is None:
        raise ThreeWayUpdateFailure("missing_reason", f"history[{idx}] skipped_with_reason requires non-empty reason")
    parse_iso_utc(raw["recorded_at_utc"], f"history[{idx}].recorded_at_utc")
    seal = raw.get("event_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _HISTORY_SEAL_RX.match(seal):
            raise ThreeWayUpdateFailure("invalid_history_seal", f"history[{idx}].event_seal malformed")
        if compute_history_event_seal(raw) != seal:
            raise ThreeWayUpdateFailure("forged_history_seal", f"history[{idx}].event_seal mismatch")
        sealed = True
    return (
        {
            "event_id": _check_clean_id(raw["event_id"], f"history[{idx}].event_id"),
            "order": _require_strict_int(raw["order"], f"history[{idx}].order", lo=1, hi=MAX_HISTORY_CEILING * 10),
            "event_kind": ek,
            "version": _check_version(raw["version"], f"history[{idx}].version"),
            "item_id": _check_clean_id(raw["item_id"], f"history[{idx}].item_id") if raw["item_id"] is not None else None,
            "reason": rsn,
            "recorded_at_utc": raw["recorded_at_utc"],
            "event_seal": seal,
        },
        sealed,
    )


def _normalize_backup(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise ThreeWayUpdateFailure("type_error", "backup_manifest must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_BACKUP_INPUT_KEYS)
    if unknown:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in backup_manifest: {unknown}")
    missing = sorted((REQUIRED_BACKUP_KEYS - {"backup_seal"}) - set(raw.keys()))
    if missing:
        raise ThreeWayUpdateFailure("missing_field", f"backup_manifest missing field(s): {missing}")
    if raw["schema"] != BACKUP_MANIFEST_SCHEMA:
        raise ThreeWayUpdateFailure("invalid_schema", f"backup_manifest.schema must be {BACKUP_MANIFEST_SCHEMA!r}")
    parse_iso_utc(raw["created_at_utc"], "backup_manifest.created_at_utc")
    raw_items = raw["items"]
    if isinstance(raw_items, (str, bytes)) or not isinstance(raw_items, Sequence):
        raise ThreeWayUpdateFailure("type_error", "backup_manifest.items must be a sequence")
    b_map: dict[str, str | None] = {}
    for idx, bi in enumerate(raw_items):
        if not isinstance(bi, Mapping) or set(bi.keys()) != REQUIRED_BACKUP_ITEM_KEYS:
            raise ThreeWayUpdateFailure("invalid_backup_item", f"backup_manifest.items[{idx}] malformed")
        iid = _check_clean_id(bi["item_id"], f"backup_manifest.items[{idx}].item_id")
        if iid in b_map:
            raise ThreeWayUpdateFailure("duplicate_backup_item", f"Duplicate item_id in backup_manifest: {iid!r}")
        b_map[iid] = _check_digest_or_unknown(bi["pre_change_digest"], f"backup_manifest.items[{idx}].pre_change_digest")
    raw_added = raw["added_items"]
    if isinstance(raw_added, (str, bytes)) or not isinstance(raw_added, Sequence):
        raise ThreeWayUpdateFailure("type_error", "backup_manifest.added_items must be a sequence")
    added_set = {_check_clean_id(a, "backup_manifest.added_items[]") for a in raw_added}
    seal = raw.get("backup_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _BACKUP_SEAL_RX.match(seal):
            raise ThreeWayUpdateFailure("invalid_backup_seal", "backup_manifest.backup_seal malformed")
        if compute_backup_seal(raw) != seal:
            raise ThreeWayUpdateFailure("forged_backup_seal", "backup_manifest.backup_seal mismatch")
        sealed = True
    return (
        {
            "backup_id": _check_clean_id(raw["backup_id"], "backup_manifest.backup_id"),
            "target_version": _check_version(raw["target_version"], "backup_manifest.target_version"),
            "created_at_utc": raw["created_at_utc"],
            "item_digests": b_map,
            "added_items": added_set,
            "backup_seal": seal,
        },
        sealed,
    )


def _normalize_declined(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise ThreeWayUpdateFailure("type_error", f"declined_versions[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_DECLINED_INPUT_KEYS)
    if unknown:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in declined_versions[{idx}]: {unknown}")
    missing = sorted((REQUIRED_DECLINED_KEYS - {"decline_seal"}) - set(raw.keys()))
    if missing:
        raise ThreeWayUpdateFailure("missing_field", f"declined_versions[{idx}] missing field(s): {missing}")
    if raw["schema"] != DECLINED_VERSION_SCHEMA:
        raise ThreeWayUpdateFailure("invalid_schema", f"declined_versions[{idx}].schema must be {DECLINED_VERSION_SCHEMA!r}")
    parse_iso_utc(raw["declined_at_utc"], f"declined_versions[{idx}].declined_at_utc")
    seal = raw.get("decline_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _DECLINED_SEAL_RX.match(seal):
            raise ThreeWayUpdateFailure("invalid_decline_seal", f"declined_versions[{idx}].decline_seal malformed")
        if compute_declined_seal(raw) != seal:
            raise ThreeWayUpdateFailure("forged_decline_seal", f"declined_versions[{idx}].decline_seal mismatch")
        sealed = True
    return (
        {
            "version": _check_version(raw["version"], f"declined_versions[{idx}].version"),
            "declined_at_utc": raw["declined_at_utc"],
            "reason": _check_text_req(raw["reason"], f"declined_versions[{idx}].reason", max_len=256),
            "decline_seal": seal,
        },
        sealed,
    )


def _normalize_consent(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise ThreeWayUpdateFailure("type_error", "consent must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_CONSENT_INPUT_KEYS)
    if unknown:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in consent: {unknown}")
    missing = sorted((REQUIRED_CONSENT_KEYS - {"consent_seal"}) - set(raw.keys()))
    if missing:
        raise ThreeWayUpdateFailure("missing_field", f"consent missing field(s): {missing}")
    if raw["schema"] != VERSION_CONSENT_SCHEMA:
        raise ThreeWayUpdateFailure("invalid_schema", f"consent.schema must be {VERSION_CONSENT_SCHEMA!r}")
    app_dt = parse_iso_utc(raw["approved_at_utc"], "consent.approved_at_utc")
    exp_dt = parse_iso_utc(raw["expires_at_utc"], "consent.expires_at_utc")
    if exp_dt < app_dt:
        raise ThreeWayUpdateFailure("invalid_expiry", "consent.expires_at_utc cannot precede approved_at_utc")
    seal = raw.get("consent_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _CONSENT_SEAL_RX.match(seal):
            raise ThreeWayUpdateFailure("invalid_consent_seal", "consent.consent_seal malformed")
        if compute_consent_seal(raw) != seal:
            raise ThreeWayUpdateFailure("forged_consent_seal", "consent.consent_seal mismatch")
        sealed = True
    return (
        {
            "consent_id": _check_clean_id(raw["consent_id"], "consent.consent_id"),
            "consent_version": _check_version(raw["consent_version"], "consent.consent_version"),
            "approver_label": _check_clean_id(raw["approver_label"], "consent.approver_label"),
            "approved_at_utc": raw["approved_at_utc"],
            "expires_at_utc": raw["expires_at_utc"],
            "consent_seal": seal,
        },
        sealed,
    )


def _normalize_doctor_list(raw: Sequence[Mapping[str, Any]], field: str, max_checks: int) -> dict[str, str]:
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ThreeWayUpdateFailure("type_error", f"{field} must be a sequence")
    if len(raw) > max_checks:
        raise ThreeWayUpdateFailure("out_of_bounds", f"{field} exceeds policy.max_doctor_checks")
    out: dict[str, str] = {}
    for idx, entry in enumerate(raw):
        if not isinstance(entry, Mapping):
            raise ThreeWayUpdateFailure("type_error", f"{field}[{idx}] must be a mapping")
        unknown = sorted(set(entry.keys()) - ALLOWED_DOCTOR_INPUT_KEYS)
        if unknown:
            raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in {field}[{idx}]: {unknown}")
        missing = sorted(REQUIRED_DOCTOR_KEYS - set(entry.keys()))
        if missing:
            raise ThreeWayUpdateFailure("missing_field", f"{field}[{idx}] missing field(s): {missing}")
        if entry["schema"] != DOCTOR_CHECK_SCHEMA:
            raise ThreeWayUpdateFailure("invalid_schema", f"{field}[{idx}].schema must be {DOCTOR_CHECK_SCHEMA!r}")
        cid = _check_clean_id(entry["check_id"], f"{field}[{idx}].check_id")
        if cid in out:
            raise ThreeWayUpdateFailure("duplicate_doctor_check", f"Duplicate check_id in {field}: {cid!r}")
        st_raw = _check_text_req(entry["status"], f"{field}[{idx}].status", max_len=32).lower()
        out[cid] = st_raw if st_raw in DOCTOR_STATUSES else "unknown"
        _check_text_req(entry["detail"], f"{field}[{idx}].detail", max_len=256)
    return out


def evaluate_three_way_update(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = "fleet-gov-1",
    base_version: str | None = None,
    target_version: str | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    history: Sequence[Mapping[str, Any]] | None = None,
    backup_manifest: Mapping[str, Any] | None = None,
    declined_versions: Sequence[Mapping[str, Any]] | None = None,
    consent: Mapping[str, Any] | None = None,
    doctor_before: Sequence[Mapping[str, Any]] | None = None,
    doctor_after: Sequence[Mapping[str, Any]] | None = None,
    expected_history_event_ids: Sequence[str] | None = None,
    restart_performed_in_session: bool = False,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate three-way update reconciliation preserving local changes and deletions."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise ThreeWayUpdateFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise ThreeWayUpdateFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_base_ver = _check_version(base_version, "base_version") if base_version is not None else None
    eff_target_ver = _check_version(target_version, "target_version") if target_version is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    restart_flag = _require_strict_bool(restart_performed_in_session, "restart_performed_in_session")

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise ThreeWayUpdateFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_fleet is None:
        reasons.append("missing_fleet_id")
    if eff_target_ver is None:
        reasons.append("missing_target_version")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    if restart_flag:
        refusals.append("session_restart_forbidden")
        contradictions.append("session_restart_performed_mid_update")

    fleet_scope_claim = is_fleet_whole_scope(eff_scope)
    if fleet_scope_claim:
        refusals.append("subset_presented_as_fleet_whole")
        contradictions.append("subset_presented_as_fleet_whole")

    # Normalize & deduplicate items deterministically (shuffled input yields identical verdict & seal).
    norm_items_all: list[tuple[dict[str, Any], bool]] = []
    if items is not None:
        if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
            raise ThreeWayUpdateFailure("type_error", "items must be a sequence")
        if len(items) > eff_policy["max_items"]:
            raise ThreeWayUpdateFailure("out_of_bounds", "items exceeds policy.max_items")
        for idx, raw_it in enumerate(items):
            norm_items_all.append(_normalize_item(raw_it, idx))
    else:
        reasons.append("missing_items")

    seen_items: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_item_count = 0
    for it, sealed in sorted(norm_items_all, key=lambda pair: (pair[0]["item_id"], 0 if pair[1] else 1)):
        iid = it["item_id"]
        if iid in seen_items:
            if _item_payload_key(seen_items[iid][0]) != _item_payload_key(it):
                raise ThreeWayUpdateFailure("duplicate_item_conflict", f"Duplicate item_id {iid!r} conflicts")
            dup_item_count += 1
        else:
            seen_items[iid] = (it, sealed)
    if dup_item_count > 0:
        reasons.append("duplicate_items_present")
    distinct_items = [seen_items[iid] for iid in sorted(seen_items.keys())]

    # Normalize append-only history (order trusted over timestamps; must be contiguous, item-valid, and version-bound).
    hist_events: list[tuple[dict[str, Any], bool]] = []
    unsealed_hist_count = 0
    hist_order_verified = True
    seen_ev_ids: dict[str, dict[str, Any]] = {}
    seen_orders: dict[int, str] = {}
    applied_hist_ids: set[str] = set()
    applied_event_dts: list[datetime] = []
    hist_gap_count = 0
    hist_ghost_item_count = 0
    hist_wrong_version_count = 0
    hist_has_pending_restart = False
    hist_has_stopped = False
    hist_kind_counts: dict[str, int] = {k: 0 for k in sorted(HISTORY_EVENT_KINDS)}
    redundant_reapply = False

    if history is not None:
        if isinstance(history, (str, bytes)) or not isinstance(history, Sequence):
            raise ThreeWayUpdateFailure("type_error", "history must be a sequence")
        if len(history) > eff_policy["max_history_events"]:
            raise ThreeWayUpdateFailure("out_of_bounds", "history exceeds policy.max_history_events")
        for idx, raw_ev in enumerate(history):
            ev, sealed = _normalize_history(raw_ev, idx)
            if as_of_dt is not None:
                ev_dt = parse_iso_utc(ev["recorded_at_utc"], f"history[{idx}].recorded_at_utc")
                if (ev_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise ThreeWayUpdateFailure("future_timestamp", f"history[{idx}].recorded_at_utc exceeds as_of_utc")
            if ev["event_id"] in seen_ev_ids:
                raise ThreeWayUpdateFailure("duplicate_history_event", f"Duplicate history event_id: {ev['event_id']!r}")
            if ev["order"] in seen_orders:
                raise ThreeWayUpdateFailure("duplicate_history_order", f"Duplicate history order: {ev['order']}")
            seen_ev_ids[ev["event_id"]] = ev
            seen_orders[ev["order"]] = ev["event_id"]
            hist_events.append((ev, sealed))
        hist_events.sort(key=lambda pair: pair[0]["order"])
        if hist_events:
            orders = [ev["order"] for ev, _ in hist_events]
            hist_gap_count = orders[-1] - len(orders)
            if hist_gap_count > 0:
                hist_order_verified = False
                refusals.append("history_order_gap")
                contradictions.append(f"history_order_gap_count:{hist_gap_count}")
        seen_applied_pairs: set[tuple[str, str]] = set()
        ghost_ids: list[str] = []
        wrong_ver_ids: list[str] = []
        for ev, sealed in hist_events:
            if not sealed:
                unsealed_hist_count += 1
            hist_kind_counts[ev["event_kind"]] += 1
            if eff_target_ver is not None and ev["version"] != eff_target_ver:
                hist_wrong_version_count += 1
                wrong_ver_ids.append(f"{ev['event_id']}@{ev['version']}")
            if ev["item_id"] is not None and items is not None and ev["item_id"] not in seen_items:
                hist_ghost_item_count += 1
                ghost_ids.append(f"{ev['event_id']}:{ev['item_id']}")
            if ev["event_kind"] == "applied" and ev["item_id"] is not None:
                applied_event_dts.append(parse_iso_utc(ev["recorded_at_utc"], "history.recorded_at_utc"))
                pair = (ev["version"], ev["item_id"])
                if pair in seen_applied_pairs:
                    redundant_reapply = True
                seen_applied_pairs.add(pair)
                if eff_target_ver is None or ev["version"] == eff_target_ver:
                    applied_hist_ids.add(ev["item_id"])
            if ev["event_kind"] == "pending_restart":
                hist_has_pending_restart = True
            if ev["event_kind"] == "stopped_with_state":
                hist_has_stopped = True
        if ghost_ids:
            hist_order_verified = False
            refusals.append("history_ghost_item")
            contradictions.append(f"history_ghost_items:{','.join(sorted(ghost_ids))}")
        if wrong_ver_ids:
            hist_order_verified = False
            refusals.append("history_version_mismatch")
            contradictions.append(f"history_wrong_version_events:{','.join(sorted(wrong_ver_ids))}")
        if unsealed_hist_count > 0:
            reasons.append("unsealed_history_events")
        if redundant_reapply:
            refusals.append("redundant_reapply_detected")
            contradictions.append("interrupted_update_reapplied_done_item")
    else:
        hist_order_verified = False
    earliest_applied_dt = min(applied_event_dts) if applied_event_dts else None

    if expected_history_event_ids is not None:
        if isinstance(expected_history_event_ids, (str, bytes)) or not isinstance(expected_history_event_ids, Sequence):
            raise ThreeWayUpdateFailure("type_error", "expected_history_event_ids must be a sequence of str")
        expected_set = {_check_clean_id(x, "expected_history_event_ids[]") for x in expected_history_event_ids}
        missing_evs = sorted(expected_set - set(seen_ev_ids.keys()))
        if missing_evs:
            refusals.append("history_truncated_or_dropped")
            contradictions.append(f"history_events_dropped:{','.join(missing_evs)}")

    # Declined versions check (declined version never re-offered; strictly newer version is a new offer).
    declined_blocked = False
    new_version_offer = False
    if declined_versions is not None:
        if isinstance(declined_versions, (str, bytes)) or not isinstance(declined_versions, Sequence):
            raise ThreeWayUpdateFailure("type_error", "declined_versions must be a sequence")
        max_decl_tuple: tuple[int, ...] | None = None
        for idx, raw_d in enumerate(declined_versions):
            d_rec, d_sealed = _normalize_declined(raw_d, idx)
            if not d_sealed:
                reasons.append("unsealed_declined_version")
            if as_of_dt is not None:
                d_dt = parse_iso_utc(d_rec["declined_at_utc"], f"declined_versions[{idx}].declined_at_utc")
                if (d_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise ThreeWayUpdateFailure("future_timestamp", f"declined_versions[{idx}].declined_at_utc exceeds as_of_utc")
            dv_tup = _version_tuple(d_rec["version"])
            if max_decl_tuple is None or dv_tup > max_decl_tuple:
                max_decl_tuple = dv_tup
            if eff_target_ver is not None and _version_tuple(eff_target_ver) == dv_tup:
                declined_blocked = True
        if declined_blocked:
            refusals.append("declined_version_not_reoffered")
            contradictions.append(f"declined_version_reoffered:{eff_target_ver}")
        elif eff_target_ver is not None and max_decl_tuple is not None and _version_tuple(eff_target_ver) > max_decl_tuple:
            new_version_offer = True

    # Version-scoped consent check (consent for one version never covers the next).
    consent_info: dict[str, Any] | None = None
    consent_sealed = False
    consent_valid = False
    is_stale = False
    if consent is not None:
        consent_info, consent_sealed = _normalize_consent(consent)
        if not consent_sealed:
            refusals.append("unsealed_consent")
        if as_of_dt is not None:
            c_app = parse_iso_utc(consent_info["approved_at_utc"], "consent.approved_at_utc")
            c_exp = parse_iso_utc(consent_info["expires_at_utc"], "consent.expires_at_utc")
            if (c_app - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise ThreeWayUpdateFailure("future_timestamp", "consent.approved_at_utc exceeds as_of_utc")
            if (c_exp - c_app).total_seconds() > eff_policy["max_consent_ttl_seconds"]:
                refusals.append("consent_ttl_exceeded")
            if (as_of_dt - c_app).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_record")
            if as_of_dt > c_exp:
                refusals.append("consent_expired")
        if eff_target_ver is not None and consent_info["consent_version"] != eff_target_ver:
            refusals.append("consent_version_mismatch")
            contradictions.append(f"consent_for_{consent_info['consent_version']}_replayed_on_{eff_target_ver}")
        elif earliest_applied_dt is not None and parse_iso_utc(consent_info["approved_at_utc"], "consent.approved_at_utc") > earliest_applied_dt:
            refusals.append("consent_recorded_after_applied")
            contradictions.append("consent_after_applied_event")
        elif eff_target_ver is not None and consent_sealed and "consent_expired" not in refusals and "consent_ttl_exceeded" not in refusals:
            consent_valid = True

    # Per-item three-way derivation.
    item_audits: list[dict[str, Any]] = []
    counts: dict[str, int] = {d: 0 for d in DECISIONS}
    unsealed_item_count = 0
    modifying_items: list[tuple[dict[str, Any], str]] = []
    added_item_ids: list[str] = []
    items_require_restart = False
    interrupted_resume = False

    for it, sealed in distinct_items:
        iid = it["item_id"]
        if not sealed:
            unsealed_item_count += 1
        decision, will_mod, local_pres, dis_stays_off, it_reasons = derive_three_way_decision(
            item_kind=it["item_kind"],
            base_digest=it["base_digest"],
            incoming_digest=it["incoming_digest"],
            local_digest=it["local_digest"],
            base_enabled=it["base_enabled"],
            incoming_enabled=it["incoming_enabled"],
            local_enabled=it["local_enabled"],
            requires_ask=it["requires_ask"],
        )
        resumed = bool(iid in applied_hist_ids and decision == "already_done")
        if resumed:
            interrupted_resume = True
            it_reasons = sorted(set(it_reasons + ["resumed_idempotent_already_done"]))
        if "disabled_unknown_kind_preserved" in it_reasons:
            contradictions.append(f"disabled_state_on_unknown_kind_preserved:{iid}")
        if it["declared_decision"] is not None:
            decl_norm = it["declared_decision"].lower().replace("-", "_")
            if decl_norm != decision:
                refusals.append("decision_contradicts_shape")
                contradictions.append(f"declared_decision_{decl_norm}_contradicts_{decision}:{iid}")
                if decision == "keep_local_and_merge" and decl_norm in ("install", "install_new", "delete_unmodified"):
                    refusals.append("overwrite_local_change_forbidden")
                if decision == "keep_deleted" and decl_norm in ("install", "install_new"):
                    refusals.append("resurrect_deleted_forbidden")
                if dis_stays_off and decl_norm == "install":
                    refusals.append("reenable_disabled_service_forbidden")
        counts[decision] += 1
        if will_mod:
            modifying_items.append((it, decision))
            if decision == "install_new":
                added_item_ids.append(iid)
            if it["requires_restart"]:
                items_require_restart = True
        item_audits.append(
            {
                "item_id": iid,
                "path_label": it["path_label"],
                "item_kind": it["item_kind"],
                "decision": decision,
                "declared_decision": it["declared_decision"],
                "will_modify": will_mod,
                "local_change_preserved": local_pres,
                "disabled_service_stays_off": dis_stays_off,
                "requires_restart": it["requires_restart"],
                "item_sealed": sealed,
                "resumed_from_history": resumed,
                "reasons": sorted(set(it_reasons)),
            }
        )

    if unsealed_item_count > 0:
        reasons.append("unsealed_items_present")
    if counts["ask"] > 0:
        reasons.append("items_require_ask")
    if hist_has_stopped:
        reasons.append("interrupted_stopped_with_state")
    if hist_has_pending_restart or items_require_restart:
        reasons.append("pending_restart_recorded_not_performed")

    # Version direction checks (anti-replay downgrade refusal; same-version differing digests -> ask/unknown).
    same_version_digest_mismatch = False
    if eff_base_ver is not None and eff_target_ver is not None:
        base_tup = _version_tuple(eff_base_ver)
        target_tup = _version_tuple(eff_target_ver)
        if target_tup < base_tup:
            refusals.append("downgrade_target_forbidden")
            contradictions.append(f"downgrade_target_{eff_target_ver}_below_base_{eff_base_ver}")
        elif target_tup == base_tup:
            for it, _sealed in distinct_items:
                if (
                    it["base_digest"] != it["incoming_digest"]
                    or it["local_digest"] != it["incoming_digest"]
                    or it["base_enabled"] != it["incoming_enabled"]
                    or it["local_enabled"] != it["incoming_enabled"]
                ):
                    same_version_digest_mismatch = True
                    break
            if same_version_digest_mismatch:
                reasons.append("same_version_digest_mismatch")
                contradictions.append(f"same_version_{eff_target_ver}_has_differing_digests")

    # Backup manifest verification (every modifying item + added items must be listed with matching pre-change digest).
    backup_info: dict[str, Any] | None = None
    backup_sealed = False
    backup_complete = False
    if backup_manifest is not None:
        backup_info, backup_sealed = _normalize_backup(backup_manifest)
        if not backup_sealed:
            reasons.append("unsealed_backup_manifest")
        if as_of_dt is not None:
            b_dt = parse_iso_utc(backup_info["created_at_utc"], "backup_manifest.created_at_utc")
            if (b_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise ThreeWayUpdateFailure("future_timestamp", "backup_manifest.created_at_utc exceeds as_of_utc")
            if (as_of_dt - b_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_record")
        missing_in_backup: list[str] = []
        digest_mismatch_in_backup: list[str] = []
        missing_added_in_backup: list[str] = []
        for it, dec in modifying_items:
            iid = it["item_id"]
            if iid not in backup_info["item_digests"]:
                missing_in_backup.append(iid)
            elif backup_info["item_digests"][iid] != it["local_digest"]:
                digest_mismatch_in_backup.append(iid)
            if dec == "install_new" and iid not in backup_info["added_items"]:
                missing_added_in_backup.append(iid)
        backup_after_applied = False
        if earliest_applied_dt is not None:
            b_dt_check = parse_iso_utc(backup_info["created_at_utc"], "backup_manifest.created_at_utc")
            if b_dt_check > earliest_applied_dt:
                backup_after_applied = True
                refusals.append("backup_recorded_after_applied")
                contradictions.append("backup_manifest_after_applied_event")
        if missing_in_backup or digest_mismatch_in_backup or missing_added_in_backup:
            refusals.append("backup_manifest_incomplete")
            if missing_in_backup:
                contradictions.append(f"backup_missing_changed_items:{','.join(sorted(missing_in_backup))}")
            if digest_mismatch_in_backup:
                contradictions.append(f"backup_digest_mismatch:{','.join(sorted(digest_mismatch_in_backup))}")
            if missing_added_in_backup:
                contradictions.append(f"backup_missing_added_items:{','.join(sorted(missing_added_in_backup))}")
        elif backup_sealed and not backup_after_applied and (eff_target_ver is None or backup_info["target_version"] == eff_target_ver):
            backup_complete = True
        elif backup_info["target_version"] != eff_target_ver:
            refusals.append("backup_version_mismatch")
    elif modifying_items:
        reasons.append("missing_backup_manifest")

    # Doctor before/after comparison; worsened, new-failing, unknown, and dropped checks named.
    doc_before_present = doctor_before is not None
    doc_after_present = doctor_after is not None
    worsened_checks: list[str] = []
    new_failing_checks: list[str] = []
    unknown_doctor_checks: list[str] = []
    dropped_checks: list[str] = []
    if doc_before_present:
        d_before = _normalize_doctor_list(doctor_before, "doctor_before", eff_policy["max_doctor_checks"])  # type: ignore[arg-type]
        if not d_before:
            doc_before_present = False
            reasons.append("empty_doctor_before")
    else:
        d_before = {}
        reasons.append("missing_doctor_before")
    if doc_after_present:
        d_after = _normalize_doctor_list(doctor_after, "doctor_after", eff_policy["max_doctor_checks"])  # type: ignore[arg-type]
        if not d_after:
            doc_after_present = False
            reasons.append("empty_doctor_after")
    else:
        d_after = {}
        reasons.append("missing_doctor_after")
    if doc_before_present and doc_after_present:
        unknown_doctor_checks = sorted(
            {cid for cid, st in d_before.items() if st == "unknown"}
            | {cid for cid, st in d_after.items() if st == "unknown"}
        )
        for cid in sorted(d_before.keys()):
            if cid not in d_after:
                dropped_checks.append(cid)
            elif _DOCTOR_RANK[d_after[cid]] > _DOCTOR_RANK[d_before[cid]]:
                worsened_checks.append(cid)
        for cid in sorted(d_after.keys()):
            if cid not in d_before and d_after[cid] == "fail":
                new_failing_checks.append(cid)
                worsened_checks.append(cid)
        worsened_checks = sorted(set(worsened_checks))
        if dropped_checks:
            refusals.append("dropped_doctor_check")
            contradictions.append(f"doctor_checks_dropped:{','.join(dropped_checks)}")
        if new_failing_checks:
            refusals.append("doctor_check_worsened")
            contradictions.append(f"doctor_checks_new_failing:{','.join(new_failing_checks)}")
        if worsened_checks:
            refusals.append("doctor_check_worsened")
            contradictions.append(f"doctor_checks_worsened:{','.join(worsened_checks)}")
        if unknown_doctor_checks:
            reasons.append("unknown_doctor_check")
            contradictions.append(f"doctor_checks_unknown:{','.join(unknown_doctor_checks)}")
    elif doc_before_present or doc_after_present:
        unknown_doctor_checks = sorted(
            {cid for cid, st in d_before.items() if st == "unknown"}
            | {cid for cid, st in d_after.items() if st == "unknown"}
        )
        if unknown_doctor_checks:
            reasons.append("unknown_doctor_check")
            contradictions.append(f"doctor_checks_unknown:{','.join(unknown_doctor_checks)}")

    # Modifying updates require consent when items will change.
    if modifying_items and consent_info is None:
        reasons.append("missing_consent_for_modification")

    pending_restart_req = bool(items_require_restart or hist_has_pending_restart)
    refusals_sorted = sorted(set(refusals))

    # Verdict strictly from shape (never caller labels).
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_fleet is None
        or eff_target_ver is None
        or as_of_dt is None
        or not distinct_items
    )
    has_preserved = bool(counts["keep_local_and_merge"] > 0 or counts["keep_deleted"] > 0)
    if refusals_sorted:
        verdict = "blocked_conflict"
        claim_blocked = True
        partial = True
    elif missing_core or is_stale or unsealed_item_count > 0 or unsealed_hist_count > 0 or dup_item_count > 0 or unknown_doctor_checks or same_version_digest_mismatch:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif modifying_items and (not backup_complete or not consent_valid or not doc_before_present or not doc_after_present):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif not doc_before_present or not doc_after_present:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif counts["ask"] > 0 or pending_restart_req or hist_has_stopped or has_preserved:
        verdict = "partial_preserved_pending"
        claim_blocked = True
        partial = True
    else:
        verdict = "complete_reconciled"
        claim_blocked = False
        partial = False

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "complete_reconciled":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    hist_summary = {
        "event_count": len(hist_events),
        "ordered_event_ids": [ev["event_id"] for ev, _ in hist_events],
        "kind_counts": hist_kind_counts,
        "unsealed_count": unsealed_hist_count,
        "order_trusted_over_timestamps": True,
        "has_stopped_with_state": hist_has_stopped,
        "has_pending_restart": hist_has_pending_restart,
    }

    denom = {
        "total_input_item_count": len(norm_items_all),
        "distinct_item_count": len(distinct_items),
        "duplicate_item_count": dup_item_count,
        "dropped_item_count": 0,
        "install_count": counts["install"],
        "install_new_count": counts["install_new"],
        "delete_unmodified_count": counts["delete_unmodified"],
        "already_done_count": counts["already_done"],
        "keep_local_and_merge_count": counts["keep_local_and_merge"],
        "keep_deleted_count": counts["keep_deleted"],
        "ask_count": counts["ask"],
        "modifying_item_count": len(modifying_items),
        "unsealed_item_count": unsealed_item_count,
        "history_event_count": len(hist_events),
        "unsealed_history_count": unsealed_hist_count,
        "history_gap_count": hist_gap_count,
        "history_ghost_item_count": hist_ghost_item_count,
        "history_wrong_version_count": hist_wrong_version_count,
        "worsened_doctor_check_count": len(worsened_checks),
        "new_failing_doctor_check_count": len(new_failing_checks),
        "unknown_doctor_check_count": len(unknown_doctor_checks),
        "dropped_doctor_check_count": len(dropped_checks),
        "backup_item_count": len(backup_info["item_digests"]) if backup_info is not None else 0,
        "backup_added_item_count": len(backup_info["added_items"]) if backup_info is not None else 0,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="three_way_update",
        candidate_verdict=verdict,
        records={"items": items, "history": history, "backup_manifest": backup_manifest},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "fleet_id": eff_fleet or "unknown",
        "target_version": eff_target_ver or "unknown",
        "base_version": eff_base_ver,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "local_change_wins": True,
        "overwrite_allowed": False,
        "reoffer_allowed": False,
        "cross_version_consent_allowed": False,
        "pending_restart_required": pending_restart_req,
        "restart_performed_in_session": False,
        "backup_manifest_present": backup_info is not None,
        "backup_manifest_complete": backup_complete,
        "backup_manifest_seal": backup_info["backup_seal"] if backup_info is not None else None,
        "consent_present": consent_info is not None,
        "consent_valid_for_version": consent_valid,
        "consent_seal": consent_info["consent_seal"] if consent_info is not None else None,
        "declined_version_blocked": declined_blocked,
        "new_version_offer": new_version_offer,
        "doctor_before_present": doc_before_present,
        "doctor_after_present": doc_after_present,
        "worsened_checks": worsened_checks,
        "new_failing_checks": new_failing_checks,
        "unknown_doctor_checks": unknown_doctor_checks,
        "dropped_doctor_checks": dropped_checks,
        "history_order_verified": hist_order_verified,
        "interrupted_resume_detected": interrupted_resume,
        "item_audits": item_audits,
        "history_summary": hist_summary,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "refusals": refusals_sorted,
        "reasons": sorted(set(reasons + refusals_sorted)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(THREE_WAY_UPDATE_LIMITATIONS),
        "manifest_parsed_never_executed": True,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """No-source cross-check of seal, policy, denominator, item audits, history, doctor, and invariants."""
    if not isinstance(report, Mapping):
        raise ThreeWayUpdateFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise ThreeWayUpdateFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise ThreeWayUpdateFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in (
        "absence_claimable",
        "fleet_wide_verified",
        "overwrite_allowed",
        "reoffer_allowed",
        "cross_version_consent_allowed",
        "restart_performed_in_session",
    ):
        if report[must_false] is not False:
            raise ThreeWayUpdateFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "local_change_wins",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise ThreeWayUpdateFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise ThreeWayUpdateFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise ThreeWayUpdateFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise ThreeWayUpdateFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise ThreeWayUpdateFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise ThreeWayUpdateFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise ThreeWayUpdateFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise ThreeWayUpdateFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise ThreeWayUpdateFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise ThreeWayUpdateFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in (
        "claim_blocked",
        "partial",
        "pending_restart_required",
        "backup_manifest_present",
        "backup_manifest_complete",
        "consent_present",
        "consent_valid_for_version",
        "declined_version_blocked",
        "new_version_offer",
        "doctor_before_present",
        "doctor_after_present",
        "history_order_verified",
        "interrupted_resume_detected",
        "label_contradicts_shape",
    ):
        if not isinstance(report[bf], bool):
            raise ThreeWayUpdateFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise ThreeWayUpdateFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "complete_reconciled" or "missing_surface" not in report["reasons"]:
            raise ThreeWayUpdateFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise ThreeWayUpdateFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise ThreeWayUpdateFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    if denom["dropped_item_count"] != 0:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "dropped_item_count must be 0")
    if denom["total_input_item_count"] != denom["distinct_item_count"] + denom["duplicate_item_count"]:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "total_input_item_count mismatch")

    audits = report["item_audits"]
    if not isinstance(audits, list) or len(audits) != denom["distinct_item_count"]:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "item_audits length mismatch")
    d_counts: dict[str, int] = {d: 0 for d in DECISIONS}
    d_mod = d_uns = 0
    for aa in audits:
        if not isinstance(aa, Mapping) or set(aa.keys()) != REQUIRED_ITEM_AUDIT_KEYS:
            raise ThreeWayUpdateFailure("missing_report_fields", "invalid item_audits entry")
        if aa["decision"] not in DECISIONS:
            raise ThreeWayUpdateFailure("rederivation_mismatch", f"invalid decision in audit: {aa['decision']!r}")
        d_counts[aa["decision"]] += 1
        if aa["will_modify"]:
            d_mod += 1
        if not aa["item_sealed"]:
            d_uns += 1

    for d_name in DECISIONS:
        key = f"{d_name}_count"
        if denom[key] != d_counts[d_name]:
            raise ThreeWayUpdateFailure("rederivation_mismatch", f"denominator.{key} ({denom[key]}) != audits ({d_counts[d_name]})")
    if denom["modifying_item_count"] != d_mod:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "modifying_item_count mismatch")
    if denom["unsealed_item_count"] != d_uns:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "unsealed_item_count mismatch")
    if denom["worsened_doctor_check_count"] != len(report["worsened_checks"]):
        raise ThreeWayUpdateFailure("rederivation_mismatch", "worsened_doctor_check_count mismatch")
    if denom["new_failing_doctor_check_count"] != len(report["new_failing_checks"]):
        raise ThreeWayUpdateFailure("rederivation_mismatch", "new_failing_doctor_check_count mismatch")
    if denom["unknown_doctor_check_count"] != len(report["unknown_doctor_checks"]):
        raise ThreeWayUpdateFailure("rederivation_mismatch", "unknown_doctor_check_count mismatch")
    if denom["dropped_doctor_check_count"] != len(report["dropped_doctor_checks"]):
        raise ThreeWayUpdateFailure("rederivation_mismatch", "dropped_doctor_check_count mismatch")

    hs = report["history_summary"]
    if not isinstance(hs, Mapping) or hs.get("event_count") != denom["history_event_count"]:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "history_summary.event_count mismatch")
    if hs.get("unsealed_count") != denom["unsealed_history_count"]:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "history_summary.unsealed_count mismatch")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise ThreeWayUpdateFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise ThreeWayUpdateFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict != "complete_reconciled":
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise ThreeWayUpdateFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")

    if verdict == "complete_reconciled":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["pending_restart_required"] is not False
            or report["worsened_checks"]
            or report["new_failing_checks"]
            or report["unknown_doctor_checks"]
            or report["dropped_doctor_checks"]
            or not report["doctor_before_present"]
            or not report["doctor_after_present"]
            or d_counts["ask"] > 0
            or d_counts["keep_local_and_merge"] > 0
            or d_counts["keep_deleted"] > 0
            or d_uns > 0
            or denom["unsealed_history_count"] > 0
            or denom["history_gap_count"] > 0
            or denom["history_ghost_item_count"] > 0
            or denom["history_wrong_version_count"] > 0
            or denom["distinct_item_count"] == 0
            or denom["duplicate_item_count"] > 0
            or (d_mod > 0 and (not report["backup_manifest_complete"] or not report["consent_valid_for_version"]))
        ):
            raise ThreeWayUpdateFailure("rederivation_mismatch", "complete_reconciled invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise ThreeWayUpdateFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_three_way_update(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    base_version: str | None = None,
    target_version: str | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    history: Sequence[Mapping[str, Any]] | None = None,
    backup_manifest: Mapping[str, Any] | None = None,
    declined_versions: Sequence[Mapping[str, Any]] | None = None,
    consent: Mapping[str, Any] | None = None,
    doctor_before: Sequence[Mapping[str, Any]] | None = None,
    doctor_after: Sequence[Mapping[str, Any]] | None = None,
    expected_history_event_ids: Sequence[str] | None = None,
    restart_performed_in_session: bool = False,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = items is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("fleet_id", fleet_id),
            ("target_version", target_version),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise ThreeWayUpdateFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_three_way_update(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        base_version=base_version,
        target_version=target_version,
        items=items,
        history=history,
        backup_manifest=backup_manifest,
        declined_versions=declined_versions,
        consent=consent,
        doctor_before=doctor_before,
        doctor_after=doctor_after,
        expected_history_event_ids=expected_history_event_ids,
        restart_performed_in_session=restart_performed_in_session,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise ThreeWayUpdateFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed report disagrees with re-derived verdicts/decisions/counts from source records",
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
            raise ThreeWayUpdateFailure("type_error", "verify_source must be a mapping")
        verify_three_way_update(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_three_way_update_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"three_way_update:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "twu_run_id", str(report["run_id"]))
    _add(subj, "twu_surface", str(report["surface"]))
    _add(subj, "twu_target_version", str(report["target_version"]))
    _add(subj, "twu_verdict", str(report["verdict"]))
    _add(subj, "twu_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "twu_partial", str(bool(report["partial"])).lower())
    _add(subj, "twu_local_change_wins", "true")
    _add(subj, "twu_overwrite_allowed", "false")
    _add(subj, "twu_pending_restart_required", str(bool(report["pending_restart_required"])).lower())
    _add(subj, "twu_restart_performed_in_session", "false")
    _add(subj, "twu_declined_version_blocked", str(bool(report["declined_version_blocked"])).lower())
    _add(subj, "twu_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"twu_{k}", str(d[k]))
    for r in report["refusals"]:
        _add(subj, "twu_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "twu_contradiction", str(c))
    _add(subj, "twu_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "twu_export_verification", export_verification)
    _add(subj, "twu_absence_claimable", "false")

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
        "target_version": report["target_version"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "pending_restart_required": report["pending_restart_required"],
        "restart_performed_in_session": False,
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_task_workspace(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="task_workspace", verify_source=verify_source)
    proj["local_change_wins"] = True
    proj["overwrite_allowed"] = False
    proj["backup_manifest_complete"] = report["backup_manifest_complete"]
    return proj


def project_to_sync_sequence(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="sync_sequence", verify_source=verify_source)
    proj["order_trusted_over_timestamps"] = True
    proj["declined_version_reoffer_allowed"] = False
    proj["interrupted_resume_detected"] = report["interrupted_resume_detected"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["unknown_digest_is_clean"] = False
    proj["cross_version_consent_allowed"] = False
    return proj
