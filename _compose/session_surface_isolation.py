"""Pure-stdlib private session surface isolation with reclaim window (t3os #4).

Original stdlib implementation inspired by the *concept* of per-session
isolated GUI/browser surfaces with a bounded reclaim window
(``t3os-mining-2026-12-27.md`` #4 — no code copied, no VNC/X11/browser/external
toolchain or dependency adopted, manifests parsed as inert JSON data and never
executed):
- Headless-by-default: sessions have NO display/surface until explicitly
  requested (``surface_requested=true``). A headless shell carrying a display
  token refuses fail-closed (``headless_shell_inherited_display``).
- Surface allocation as sealed data (``ssia:``): binds ``session_id``, optional
  ``parent_session_id``, ``surface_id``, ``display_token``, ``profile_id``, and
  ``profile_digest``. Two sessions NEVER share a surface, profile, or logged-in
  browser silently; a second requester must be refused or explicitly queued
  within ``max_waiting_surfaces``.
- Child/nested sessions NEVER inherit a parent's surface, profile ID, or
  profile digest (each child requires its own isolated surface and profile).
- View-only is the default grant; control grant is explicit
  (``explicit_takeover=true``), time-boxed (``<= max_control_grant_seconds``),
  and recorded (``ssig:``). Expired control grants revert automatically to
  ``view_only``. Attempting a control action without a live control grant is
  refused (``view_only_grant_cannot_control``).
- Bounded reclaim window: an ended session's surface is held for at most
  ``reclaim_window_seconds`` (floored ``[60, 1800]``; 30 minutes max) and
  bounded waiting count (``<= max_waiting_surfaces``) for **same-session
  reclaim only**. Reclaim by another session is refused; profile digest
  mismatch on reclaim is refused/unknown (never merged); expiry tears down
  profile and logins with a sealed teardown record (``ssit:``). A held surface
  past expiry or still holding login state names a contradiction and blocks.
- Surface absence reads ``unknown_incomplete`` unless a sealed, non-expired
  allocation ledger proof (``ssil:``) establishes zero active/waiting surfaces.
- Favourable labels (``isolated``/``private``/``clean``/``verified``/``safe``/
  ``full``/``latest``/``headless``/``view_only``/...) are overridden by shape
  with contradictions named.
- Shared token-normalized scope checks (``_compose.scope_tokens``) contradict
  subset-as-whole claims without false-positiving on ``totality``/``subtotal``/
  ``subset_sample``.
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, NaN/Infinity, negative/zero/huge ints (``10**400``), and wrong
  timestamp/id types.
- Unkeyed SHA-256 seals (``ssip:``/``ssia:``/``ssig:``/``ssit:``/``ssil:``/
  ``ssie:``) are tamper-evident checksums, not keyed signatures. Source
  re-derivation rejects even fully consistent re-seals when source records
  are supplied.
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

POLICY_SCHEMA = "session_surface_isolation.policy/1"
ALLOCATION_SCHEMA = "session_surface_isolation.allocation/1"
GRANT_SCHEMA = "session_surface_isolation.grant/1"
TEARDOWN_SCHEMA = "session_surface_isolation.teardown/1"
LEDGER_PROOF_SCHEMA = "session_surface_isolation.ledger_proof/1"
EVALUATION_SCHEMA = "session_surface_isolation.evaluation/1"
KG_TRIPLES_SCHEMA = "session_surface_isolation.kg_triples/1"

POLICY_SEAL_PREFIX = "ssip:"
ALLOC_SEAL_PREFIX = "ssia:"
GRANT_SEAL_PREFIX = "ssig:"
TEARDOWN_SEAL_PREFIX = "ssit:"
LEDGER_SEAL_PREFIX = "ssil:"
EVAL_SEAL_PREFIX = "ssie:"

WIRED_SURFACES: tuple[str, ...] = (
    "confinement",
    "steering_inbox",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_vnc_server",
    "live_x11_display_manager",
    "live_browser_profile_launcher",
    "live_input_event_injector",
)

ALLOCATION_STATES: frozenset[str] = frozenset(
    {
        "headless",
        "active",
        "queued",
        "ended_reclaimable",
        "reclaimed",
        "torn_down",
        "unknown",
    }
)
GRANT_MODES: frozenset[str] = frozenset({"view_only", "control", "unknown"})
VERDICTS: frozenset[str] = frozenset(
    {
        "isolated_verified",
        "partial_pending_reclaim",
        "unknown_incomplete",
        "blocked_isolation_breach",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "isolated",
        "private",
        "sandboxed",
        "contained",
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "complete",
        "valid",
        "ok",
        "optimal",
        "headless",
        "exclusive",
    }
)

SESSION_SURFACE_ISOLATION_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (ssip:/ssia:/ssig:/ssit:/ssil:/ssie:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Allocation records, profile digests, grant records, teardown records, and allocation ledger proofs are provenance claims, not live X11/VNC/browser process attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; empty allocation lists read unknown_incomplete unless a sealed allocation ledger proof establishes zero active/waiting surfaces.",
    "Pure-stdlib offline isolation model/probe only (manifests parsed, never executed); live_vnc_server, live_x11_display_manager, live_browser_profile_launcher, and live_input_event_injector are de-scoped pending a separate GUI/bounds decision.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "reclaim_window_seconds is bounded to [60, 1800] (1 to 30 minutes), max_control_grant_seconds to [60, 3600], max_active_surfaces to [1, 128], max_waiting_surfaces to [1, 64], and max_record_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^ssip:[0-9a-f]{64}$")
_ALLOC_SEAL_RX = re.compile(r"^ssia:[0-9a-f]{64}$")
_GRANT_SEAL_RX = re.compile(r"^ssig:[0-9a-f]{64}$")
_TEARDOWN_SEAL_RX = re.compile(r"^ssit:[0-9a-f]{64}$")
_LEDGER_SEAL_RX = re.compile(r"^ssil:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^ssie:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_AGE_FLOOR = 60
MAX_AGE_CEILING = 604_800
MAX_RECLAIM_FLOOR = 60
MAX_RECLAIM_CEILING = 1_800  # 30 minutes hard ceiling
MAX_CONTROL_GRANT_FLOOR = 60
MAX_CONTROL_GRANT_CEILING = 3_600
MAX_ACTIVE_CEILING = 128
MAX_WAITING_CEILING = 64

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_shared_surface",
    "allow_shared_profile",
    "allow_child_inherit_parent_surface",
    "allow_implicit_control_grant",
    "allow_cross_session_reclaim",
    "allow_expired_surface_hold",
    "allow_headless_display_inherit",
    "allow_profile_merge",
    "allow_unknown_as_isolated",
    "allow_subset_as_whole",
    "skip_allocation_seal",
    "skip_grant_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_shared_surface": False,
    "allow_shared_profile": False,
    "allow_child_inherit_parent_surface": False,
    "allow_implicit_control_grant": False,
    "allow_cross_session_reclaim": False,
    "allow_expired_surface_hold": False,
    "allow_headless_display_inherit": False,
    "allow_profile_merge": False,
    "allow_unknown_as_isolated": False,
    "allow_subset_as_whole": False,
    "skip_allocation_seal": False,
    "skip_grant_seal": False,
    "trust_label": False,
    "max_active_surfaces": 8,
    "max_waiting_surfaces": 4,
    "reclaim_window_seconds": 1_800,
    "max_control_grant_seconds": 900,
    "max_record_age_seconds": 604_800,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_ALLOC_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "allocation_id",
        "session_id",
        "parent_session_id",
        "surface_requested",
        "state",
        "surface_id",
        "display_token",
        "profile_id",
        "profile_digest",
        "login_state_present",
        "created_at_utc",
        "ended_at_utc",
        "reclaim_expires_at_utc",
        "reclaim_requested_by_session_id",
        "reclaim_profile_digest",
        "control_action_attempted",
        "allocation_seal",
    }
)
ALLOWED_ALLOC_INPUT_KEYS: frozenset[str] = REQUIRED_ALLOC_KEYS | frozenset({"declared_label", "note"})

REQUIRED_GRANT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "grant_id",
        "session_id",
        "surface_id",
        "holder_label",
        "mode",
        "explicit_takeover",
        "granted_at_utc",
        "expires_at_utc",
        "grant_seal",
    }
)
ALLOWED_GRANT_INPUT_KEYS: frozenset[str] = REQUIRED_GRANT_KEYS

REQUIRED_TEARDOWN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "teardown_id",
        "allocation_id",
        "session_id",
        "surface_id",
        "profile_digest",
        "profile_torn_down",
        "logins_cleared",
        "torn_down_at_utc",
        "teardown_seal",
    }
)
ALLOWED_TEARDOWN_INPUT_KEYS: frozenset[str] = REQUIRED_TEARDOWN_KEYS

REQUIRED_LEDGER_PROOF_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "ledger_id",
        "fleet_id",
        "active_surface_count",
        "waiting_surface_count",
        "recorded_at_utc",
        "expires_at_utc",
        "ledger_seal",
    }
)
ALLOWED_LEDGER_PROOF_INPUT_KEYS: frozenset[str] = REQUIRED_LEDGER_PROOF_KEYS

REQUIRED_ALLOC_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "allocation_id",
        "session_id",
        "parent_session_id",
        "surface_id",
        "profile_id",
        "surface_requested",
        "state",
        "effective_grant_mode",
        "control_reverted_to_view_only",
        "reclaim_status",
        "teardown_recorded",
        "login_state_present",
        "allocation_sealed",
        "flags",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "total_input_allocation_count",
        "distinct_allocation_count",
        "duplicate_allocation_count",
        "dropped_allocation_count",
        "headless_count",
        "active_count",
        "queued_count",
        "ended_reclaimable_count",
        "reclaimed_count",
        "torn_down_count",
        "unknown_state_count",
        "unsealed_allocation_count",
        "grant_count",
        "unsealed_grant_count",
        "expired_control_reverted_count",
        "teardown_count",
        "unsealed_teardown_count",
        "shared_surface_violation_count",
        "shared_display_violation_count",
        "shared_profile_violation_count",
        "child_inheritance_violation_count",
        "expired_held_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "headless_by_default",
        "default_grant_mode",
        "shared_surface_allowed",
        "profile_merge_allowed",
        "cross_session_reclaim_allowed",
        "child_inheritance_allowed",
        "ledger_proof_present",
        "ledger_proof_valid",
        "ledger_proof_seal",
        "waiting_count_overflow",
        "active_cap_exceeded",
        "allocation_audits",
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


class SessionSurfaceIsolationFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise SessionSurfaceIsolationFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise SessionSurfaceIsolationFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SessionSurfaceIsolationFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise SessionSurfaceIsolationFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise SessionSurfaceIsolationFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise SessionSurfaceIsolationFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except SessionSurfaceIsolationFailure:
        raise
    except Exception as exc:
        raise SessionSurfaceIsolationFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise SessionSurfaceIsolationFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise SessionSurfaceIsolationFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise SessionSurfaceIsolationFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise SessionSurfaceIsolationFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise SessionSurfaceIsolationFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_clean_id_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_text_req(val: Any, field: str, *, max_len: int = 128) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise SessionSurfaceIsolationFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise SessionSurfaceIsolationFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 128) -> str | None:
    if val is None:
        return None
    return _check_text_req(val, field, max_len=max_len)


def _check_digest_or_unknown(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise SessionSurfaceIsolationFailure("type_error", f"{field} must be sha256 digest str, 'unknown', or null")
    if val == "unknown":
        return "unknown"
    if not _DIGEST_RX.match(val):
        raise SessionSurfaceIsolationFailure("invalid_digest", f"{field} must be 'sha256:<64 hex>', 'unknown', or null")
    return val


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise SessionSurfaceIsolationFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SessionSurfaceIsolationFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_allocation_seal(alloc: Mapping[str, Any]) -> str:
    body = {k: v for k, v in alloc.items() if k != "allocation_seal"}
    return f"{ALLOC_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_grant_seal(grant: Mapping[str, Any]) -> str:
    body = {k: v for k, v in grant.items() if k != "grant_seal"}
    return f"{GRANT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_teardown_seal(td: Mapping[str, Any]) -> str:
    body = {k: v for k, v in td.items() if k != "teardown_seal"}
    return f"{TEARDOWN_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_ledger_seal(proof: Mapping[str, Any]) -> str:
    body = {k: v for k, v in proof.items() if k != "ledger_seal"}
    return f"{LEDGER_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves to bounded DEFAULT_POLICY (never weaker)."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise SessionSurfaceIsolationFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise SessionSurfaceIsolationFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise SessionSurfaceIsolationFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise SessionSurfaceIsolationFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_active_surfaces":
            if v is None:
                raise SessionSurfaceIsolationFailure("null_policy_field", "policy.max_active_surfaces cannot be null")
            out[k] = _require_strict_int(v, "policy.max_active_surfaces", lo=1, hi=MAX_ACTIVE_CEILING)
        elif k == "max_waiting_surfaces":
            if v is None:
                raise SessionSurfaceIsolationFailure("null_policy_field", "policy.max_waiting_surfaces cannot be null")
            out[k] = _require_strict_int(v, "policy.max_waiting_surfaces", lo=1, hi=MAX_WAITING_CEILING)
        elif k == "reclaim_window_seconds":
            if v is None:
                raise SessionSurfaceIsolationFailure("null_policy_field", "policy.reclaim_window_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.reclaim_window_seconds", lo=MAX_RECLAIM_FLOOR, hi=MAX_RECLAIM_CEILING)
        elif k == "max_control_grant_seconds":
            if v is None:
                raise SessionSurfaceIsolationFailure("null_policy_field", "policy.max_control_grant_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_control_grant_seconds", lo=MAX_CONTROL_GRANT_FLOOR, hi=MAX_CONTROL_GRANT_CEILING)
        elif k == "max_record_age_seconds":
            if v is None:
                raise SessionSurfaceIsolationFailure("null_policy_field", "policy.max_record_age_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_record_age_seconds", lo=MAX_AGE_FLOOR, hi=MAX_AGE_CEILING)
    return out


def build_surface_allocation(
    *,
    allocation_id: str,
    session_id: str,
    created_at_utc: str,
    surface_requested: bool = False,
    state: str = "headless",
    parent_session_id: str | None = None,
    surface_id: str | None = None,
    display_token: str | None = None,
    profile_id: str | None = None,
    profile_digest: str | None = None,
    login_state_present: bool = False,
    ended_at_utc: str | None = None,
    reclaim_expires_at_utc: str | None = None,
    reclaim_requested_by_session_id: str | None = None,
    reclaim_profile_digest: str | None = None,
    control_action_attempted: bool = False,
    declared_label: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Build and seal an inert session surface allocation record."""
    parse_iso_utc(created_at_utc, "allocation.created_at_utc")
    if ended_at_utc is not None:
        parse_iso_utc(ended_at_utc, "allocation.ended_at_utc")
    if reclaim_expires_at_utc is not None:
        parse_iso_utc(reclaim_expires_at_utc, "allocation.reclaim_expires_at_utc")
    st_raw = _check_text_req(state, "allocation.state", max_len=32).lower()
    st_norm = st_raw if st_raw in ALLOCATION_STATES else "unknown"
    alloc: dict[str, Any] = {
        "schema": ALLOCATION_SCHEMA,
        "allocation_id": _check_clean_id(allocation_id, "allocation.allocation_id"),
        "session_id": _check_clean_id(session_id, "allocation.session_id"),
        "parent_session_id": _check_clean_id_opt(parent_session_id, "allocation.parent_session_id"),
        "surface_requested": _require_strict_bool(surface_requested, "allocation.surface_requested"),
        "state": st_norm,
        "surface_id": _check_clean_id_opt(surface_id, "allocation.surface_id"),
        "display_token": _check_clean_id_opt(display_token, "allocation.display_token"),
        "profile_id": _check_clean_id_opt(profile_id, "allocation.profile_id"),
        "profile_digest": _check_digest_or_unknown(profile_digest, "allocation.profile_digest"),
        "login_state_present": _require_strict_bool(login_state_present, "allocation.login_state_present"),
        "created_at_utc": created_at_utc,
        "ended_at_utc": ended_at_utc,
        "reclaim_expires_at_utc": reclaim_expires_at_utc,
        "reclaim_requested_by_session_id": _check_clean_id_opt(
            reclaim_requested_by_session_id, "allocation.reclaim_requested_by_session_id"
        ),
        "reclaim_profile_digest": _check_digest_or_unknown(reclaim_profile_digest, "allocation.reclaim_profile_digest"),
        "control_action_attempted": _require_strict_bool(control_action_attempted, "allocation.control_action_attempted"),
    }
    if declared_label is not None:
        alloc["declared_label"] = _check_text_req(declared_label, "allocation.declared_label", max_len=128)
    if note is not None:
        alloc["note"] = _check_text_req(note, "allocation.note", max_len=256)
    alloc["allocation_seal"] = compute_allocation_seal(alloc)
    return alloc


def build_surface_grant(
    *,
    grant_id: str,
    session_id: str,
    surface_id: str,
    holder_label: str,
    mode: str = "view_only",
    explicit_takeover: bool = False,
    granted_at_utc: str,
    expires_at_utc: str,
) -> dict[str, Any]:
    """Build and seal a view-only or explicit time-boxed control grant record."""
    g_dt = parse_iso_utc(granted_at_utc, "grant.granted_at_utc")
    e_dt = parse_iso_utc(expires_at_utc, "grant.expires_at_utc")
    if e_dt < g_dt:
        raise SessionSurfaceIsolationFailure("invalid_expiry", "grant.expires_at_utc cannot precede granted_at_utc")
    m_raw = _check_text_req(mode, "grant.mode", max_len=32).lower()
    m_norm = m_raw if m_raw in GRANT_MODES else "unknown"
    grant: dict[str, Any] = {
        "schema": GRANT_SCHEMA,
        "grant_id": _check_clean_id(grant_id, "grant.grant_id"),
        "session_id": _check_clean_id(session_id, "grant.session_id"),
        "surface_id": _check_clean_id(surface_id, "grant.surface_id"),
        "holder_label": _check_clean_id(holder_label, "grant.holder_label"),
        "mode": m_norm,
        "explicit_takeover": _require_strict_bool(explicit_takeover, "grant.explicit_takeover"),
        "granted_at_utc": granted_at_utc,
        "expires_at_utc": expires_at_utc,
    }
    grant["grant_seal"] = compute_grant_seal(grant)
    return grant


def build_teardown_record(
    *,
    teardown_id: str,
    allocation_id: str,
    session_id: str,
    surface_id: str,
    profile_digest: str | None,
    profile_torn_down: bool,
    logins_cleared: bool,
    torn_down_at_utc: str,
) -> dict[str, Any]:
    """Build and seal a surface/profile/login teardown record."""
    parse_iso_utc(torn_down_at_utc, "teardown.torn_down_at_utc")
    td: dict[str, Any] = {
        "schema": TEARDOWN_SCHEMA,
        "teardown_id": _check_clean_id(teardown_id, "teardown.teardown_id"),
        "allocation_id": _check_clean_id(allocation_id, "teardown.allocation_id"),
        "session_id": _check_clean_id(session_id, "teardown.session_id"),
        "surface_id": _check_clean_id(surface_id, "teardown.surface_id"),
        "profile_digest": _check_digest_or_unknown(profile_digest, "teardown.profile_digest"),
        "profile_torn_down": _require_strict_bool(profile_torn_down, "teardown.profile_torn_down"),
        "logins_cleared": _require_strict_bool(logins_cleared, "teardown.logins_cleared"),
        "torn_down_at_utc": torn_down_at_utc,
    }
    td["teardown_seal"] = compute_teardown_seal(td)
    return td


def build_allocation_ledger_proof(
    *,
    ledger_id: str,
    fleet_id: str,
    active_surface_count: int,
    waiting_surface_count: int,
    recorded_at_utc: str,
    expires_at_utc: str,
) -> dict[str, Any]:
    """Build and seal an allocation ledger proof establishing surface counts (incl. proven empty)."""
    r_dt = parse_iso_utc(recorded_at_utc, "ledger_proof.recorded_at_utc")
    e_dt = parse_iso_utc(expires_at_utc, "ledger_proof.expires_at_utc")
    if e_dt < r_dt:
        raise SessionSurfaceIsolationFailure("invalid_expiry", "ledger_proof.expires_at_utc cannot precede recorded_at_utc")
    proof: dict[str, Any] = {
        "schema": LEDGER_PROOF_SCHEMA,
        "ledger_id": _check_clean_id(ledger_id, "ledger_proof.ledger_id"),
        "fleet_id": _check_clean_id(fleet_id, "ledger_proof.fleet_id"),
        "active_surface_count": _require_strict_int(active_surface_count, "ledger_proof.active_surface_count", lo=0, hi=MAX_ACTIVE_CEILING),
        "waiting_surface_count": _require_strict_int(waiting_surface_count, "ledger_proof.waiting_surface_count", lo=0, hi=MAX_WAITING_CEILING),
        "recorded_at_utc": recorded_at_utc,
        "expires_at_utc": expires_at_utc,
    }
    proof["ledger_seal"] = compute_ledger_seal(proof)
    return proof


def _normalize_allocation(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise SessionSurfaceIsolationFailure("type_error", f"allocations[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_ALLOC_INPUT_KEYS)
    if unknown:
        raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown key(s) in allocations[{idx}]: {unknown}")
    missing = sorted((REQUIRED_ALLOC_KEYS - {"allocation_seal"}) - set(raw.keys()))
    if missing:
        raise SessionSurfaceIsolationFailure("missing_field", f"allocations[{idx}] missing field(s): {missing}")
    if raw["schema"] != ALLOCATION_SCHEMA:
        raise SessionSurfaceIsolationFailure("invalid_schema", f"allocations[{idx}].schema must be {ALLOCATION_SCHEMA!r}")
    parse_iso_utc(raw["created_at_utc"], f"allocations[{idx}].created_at_utc")
    if raw["ended_at_utc"] is not None:
        parse_iso_utc(raw["ended_at_utc"], f"allocations[{idx}].ended_at_utc")
    if raw["reclaim_expires_at_utc"] is not None:
        parse_iso_utc(raw["reclaim_expires_at_utc"], f"allocations[{idx}].reclaim_expires_at_utc")
    st_raw = _check_text_req(raw["state"], f"allocations[{idx}].state", max_len=32).lower() if raw["state"] is not None else "unknown"
    st_norm = st_raw if st_raw in ALLOCATION_STATES else "unknown"
    seal = raw.get("allocation_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _ALLOC_SEAL_RX.match(seal):
            raise SessionSurfaceIsolationFailure("invalid_allocation_seal", f"allocations[{idx}].allocation_seal malformed")
        if compute_allocation_seal(raw) != seal:
            raise SessionSurfaceIsolationFailure("forged_allocation_seal", f"allocations[{idx}].allocation_seal mismatch")
        sealed = True
    return (
        {
            "allocation_id": _check_clean_id(raw["allocation_id"], f"allocations[{idx}].allocation_id"),
            "session_id": _check_clean_id(raw["session_id"], f"allocations[{idx}].session_id"),
            "parent_session_id": _check_clean_id_opt(raw["parent_session_id"], f"allocations[{idx}].parent_session_id"),
            "surface_requested": _require_strict_bool(raw["surface_requested"], f"allocations[{idx}].surface_requested"),
            "state": st_norm,
            "surface_id": _check_clean_id_opt(raw["surface_id"], f"allocations[{idx}].surface_id"),
            "display_token": _check_clean_id_opt(raw["display_token"], f"allocations[{idx}].display_token"),
            "profile_id": _check_clean_id_opt(raw["profile_id"], f"allocations[{idx}].profile_id"),
            "profile_digest": _check_digest_or_unknown(raw["profile_digest"], f"allocations[{idx}].profile_digest"),
            "login_state_present": _require_strict_bool(raw["login_state_present"], f"allocations[{idx}].login_state_present"),
            "created_at_utc": raw["created_at_utc"],
            "ended_at_utc": raw["ended_at_utc"],
            "reclaim_expires_at_utc": raw["reclaim_expires_at_utc"],
            "reclaim_requested_by_session_id": _check_clean_id_opt(
                raw["reclaim_requested_by_session_id"], f"allocations[{idx}].reclaim_requested_by_session_id"
            ),
            "reclaim_profile_digest": _check_digest_or_unknown(
                raw["reclaim_profile_digest"], f"allocations[{idx}].reclaim_profile_digest"
            ),
            "control_action_attempted": _require_strict_bool(
                raw["control_action_attempted"], f"allocations[{idx}].control_action_attempted"
            ),
            "declared_label": _check_text_opt(raw.get("declared_label"), f"allocations[{idx}].declared_label", max_len=128),
            "allocation_seal": seal,
        },
        sealed,
    )


def _alloc_payload_key(a: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        a["session_id"],
        a["parent_session_id"],
        a["surface_requested"],
        a["state"],
        a["surface_id"],
        a["display_token"],
        a["profile_id"],
        a["profile_digest"],
        a["login_state_present"],
        a["created_at_utc"],
        a["ended_at_utc"],
        a["reclaim_expires_at_utc"],
        a["reclaim_requested_by_session_id"],
        a["reclaim_profile_digest"],
        a["control_action_attempted"],
        a["declared_label"],
    )


def _normalize_grant(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise SessionSurfaceIsolationFailure("type_error", f"grants[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_GRANT_INPUT_KEYS)
    if unknown:
        raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown key(s) in grants[{idx}]: {unknown}")
    missing = sorted((REQUIRED_GRANT_KEYS - {"grant_seal"}) - set(raw.keys()))
    if missing:
        raise SessionSurfaceIsolationFailure("missing_field", f"grants[{idx}] missing field(s): {missing}")
    if raw["schema"] != GRANT_SCHEMA:
        raise SessionSurfaceIsolationFailure("invalid_schema", f"grants[{idx}].schema must be {GRANT_SCHEMA!r}")
    g_dt = parse_iso_utc(raw["granted_at_utc"], f"grants[{idx}].granted_at_utc")
    e_dt = parse_iso_utc(raw["expires_at_utc"], f"grants[{idx}].expires_at_utc")
    if e_dt < g_dt:
        raise SessionSurfaceIsolationFailure("invalid_expiry", f"grants[{idx}].expires_at_utc cannot precede granted_at_utc")
    m_raw = _check_text_req(raw["mode"], f"grants[{idx}].mode", max_len=32).lower() if raw["mode"] is not None else "unknown"
    m_norm = m_raw if m_raw in GRANT_MODES else "unknown"
    seal = raw.get("grant_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _GRANT_SEAL_RX.match(seal):
            raise SessionSurfaceIsolationFailure("invalid_grant_seal", f"grants[{idx}].grant_seal malformed")
        if compute_grant_seal(raw) != seal:
            raise SessionSurfaceIsolationFailure("forged_grant_seal", f"grants[{idx}].grant_seal mismatch")
        sealed = True
    return (
        {
            "grant_id": _check_clean_id(raw["grant_id"], f"grants[{idx}].grant_id"),
            "session_id": _check_clean_id(raw["session_id"], f"grants[{idx}].session_id"),
            "surface_id": _check_clean_id(raw["surface_id"], f"grants[{idx}].surface_id"),
            "holder_label": _check_clean_id(raw["holder_label"], f"grants[{idx}].holder_label"),
            "mode": m_norm,
            "explicit_takeover": _require_strict_bool(raw["explicit_takeover"], f"grants[{idx}].explicit_takeover"),
            "granted_at_utc": raw["granted_at_utc"],
            "expires_at_utc": raw["expires_at_utc"],
            "grant_seal": seal,
        },
        sealed,
    )


def _normalize_teardown(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise SessionSurfaceIsolationFailure("type_error", f"teardowns[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_TEARDOWN_INPUT_KEYS)
    if unknown:
        raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown key(s) in teardowns[{idx}]: {unknown}")
    missing = sorted((REQUIRED_TEARDOWN_KEYS - {"teardown_seal"}) - set(raw.keys()))
    if missing:
        raise SessionSurfaceIsolationFailure("missing_field", f"teardowns[{idx}] missing field(s): {missing}")
    if raw["schema"] != TEARDOWN_SCHEMA:
        raise SessionSurfaceIsolationFailure("invalid_schema", f"teardowns[{idx}].schema must be {TEARDOWN_SCHEMA!r}")
    parse_iso_utc(raw["torn_down_at_utc"], f"teardowns[{idx}].torn_down_at_utc")
    seal = raw.get("teardown_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _TEARDOWN_SEAL_RX.match(seal):
            raise SessionSurfaceIsolationFailure("invalid_teardown_seal", f"teardowns[{idx}].teardown_seal malformed")
        if compute_teardown_seal(raw) != seal:
            raise SessionSurfaceIsolationFailure("forged_teardown_seal", f"teardowns[{idx}].teardown_seal mismatch")
        sealed = True
    return (
        {
            "teardown_id": _check_clean_id(raw["teardown_id"], f"teardowns[{idx}].teardown_id"),
            "allocation_id": _check_clean_id(raw["allocation_id"], f"teardowns[{idx}].allocation_id"),
            "session_id": _check_clean_id(raw["session_id"], f"teardowns[{idx}].session_id"),
            "surface_id": _check_clean_id(raw["surface_id"], f"teardowns[{idx}].surface_id"),
            "profile_digest": _check_digest_or_unknown(raw["profile_digest"], f"teardowns[{idx}].profile_digest"),
            "profile_torn_down": _require_strict_bool(raw["profile_torn_down"], f"teardowns[{idx}].profile_torn_down"),
            "logins_cleared": _require_strict_bool(raw["logins_cleared"], f"teardowns[{idx}].logins_cleared"),
            "torn_down_at_utc": raw["torn_down_at_utc"],
            "teardown_seal": seal,
        },
        sealed,
    )


def _normalize_ledger_proof(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise SessionSurfaceIsolationFailure("type_error", "ledger_proof must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_LEDGER_PROOF_INPUT_KEYS)
    if unknown:
        raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown key(s) in ledger_proof: {unknown}")
    missing = sorted((REQUIRED_LEDGER_PROOF_KEYS - {"ledger_seal"}) - set(raw.keys()))
    if missing:
        raise SessionSurfaceIsolationFailure("missing_field", f"ledger_proof missing field(s): {missing}")
    if raw["schema"] != LEDGER_PROOF_SCHEMA:
        raise SessionSurfaceIsolationFailure("invalid_schema", f"ledger_proof.schema must be {LEDGER_PROOF_SCHEMA!r}")
    r_dt = parse_iso_utc(raw["recorded_at_utc"], "ledger_proof.recorded_at_utc")
    e_dt = parse_iso_utc(raw["expires_at_utc"], "ledger_proof.expires_at_utc")
    if e_dt < r_dt:
        raise SessionSurfaceIsolationFailure("invalid_expiry", "ledger_proof.expires_at_utc cannot precede recorded_at_utc")
    seal = raw.get("ledger_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _LEDGER_SEAL_RX.match(seal):
            raise SessionSurfaceIsolationFailure("invalid_ledger_seal", "ledger_proof.ledger_seal malformed")
        if compute_ledger_seal(raw) != seal:
            raise SessionSurfaceIsolationFailure("forged_ledger_seal", "ledger_proof.ledger_seal mismatch")
        sealed = True
    return (
        {
            "ledger_id": _check_clean_id(raw["ledger_id"], "ledger_proof.ledger_id"),
            "fleet_id": _check_clean_id(raw["fleet_id"], "ledger_proof.fleet_id"),
            "active_surface_count": _require_strict_int(raw["active_surface_count"], "ledger_proof.active_surface_count", lo=0, hi=MAX_ACTIVE_CEILING),
            "waiting_surface_count": _require_strict_int(raw["waiting_surface_count"], "ledger_proof.waiting_surface_count", lo=0, hi=MAX_WAITING_CEILING),
            "recorded_at_utc": raw["recorded_at_utc"],
            "expires_at_utc": raw["expires_at_utc"],
            "ledger_seal": seal,
        },
        sealed,
    )


def evaluate_session_surface_isolation(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = "fleet-gov-1",
    allocations: Sequence[Mapping[str, Any]] | None = None,
    grants: Sequence[Mapping[str, Any]] | None = None,
    teardowns: Sequence[Mapping[str, Any]] | None = None,
    ledger_proof: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate private session surface isolation, grants, reclaim windows, and teardowns."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise SessionSurfaceIsolationFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise SessionSurfaceIsolationFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise SessionSurfaceIsolationFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_fleet is None:
        reasons.append("missing_fleet_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    if is_fleet_whole_scope(eff_scope):
        refusals.append("subset_presented_as_fleet_whole")
        contradictions.append("subset_presented_as_fleet_whole")

    # Normalize & deduplicate allocations deterministically.
    norm_allocs_all: list[tuple[dict[str, Any], bool]] = []
    if allocations is not None:
        if isinstance(allocations, (str, bytes)) or not isinstance(allocations, Sequence):
            raise SessionSurfaceIsolationFailure("type_error", "allocations must be a sequence")
        for idx, raw_a in enumerate(allocations):
            norm_allocs_all.append(_normalize_allocation(raw_a, idx))
    else:
        reasons.append("missing_allocations")

    seen_allocs: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_alloc_count = 0
    for al, sealed in sorted(norm_allocs_all, key=lambda pair: (pair[0]["allocation_id"], 0 if pair[1] else 1)):
        aid = al["allocation_id"]
        if aid in seen_allocs:
            if _alloc_payload_key(seen_allocs[aid][0]) != _alloc_payload_key(al):
                raise SessionSurfaceIsolationFailure("duplicate_allocation_conflict", f"Duplicate allocation_id {aid!r} conflicts")
            dup_alloc_count += 1
        else:
            seen_allocs[aid] = (al, sealed)
    if dup_alloc_count > 0:
        reasons.append("duplicate_allocations_present")
    distinct_allocs = [seen_allocs[aid] for aid in sorted(seen_allocs.keys())]

    # Normalize grants (sorted deterministically by grant_id).
    norm_grants: list[tuple[dict[str, Any], bool]] = []
    unsealed_grant_count = 0
    grants_by_session_surface: dict[tuple[str, str], list[tuple[dict[str, Any], bool]]] = {}
    if grants is not None:
        if isinstance(grants, (str, bytes)) or not isinstance(grants, Sequence):
            raise SessionSurfaceIsolationFailure("type_error", "grants must be a sequence")
        seen_gids: set[str] = set()
        for idx, raw_g in enumerate(grants):
            gr, sealed = _normalize_grant(raw_g, idx)
            if gr["grant_id"] in seen_gids:
                raise SessionSurfaceIsolationFailure("duplicate_grant_id", f"Duplicate grant_id: {gr['grant_id']!r}")
            seen_gids.add(gr["grant_id"])
            if as_of_dt is not None:
                g_dt = parse_iso_utc(gr["granted_at_utc"], f"grants[{idx}].granted_at_utc")
                if (g_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise SessionSurfaceIsolationFailure("future_timestamp", f"grants[{idx}].granted_at_utc exceeds as_of_utc")
            norm_grants.append((gr, sealed))
        norm_grants.sort(key=lambda pair: pair[0]["grant_id"])
        for gr, sealed in norm_grants:
            if not sealed:
                unsealed_grant_count += 1
            grants_by_session_surface.setdefault((gr["session_id"], gr["surface_id"]), []).append((gr, sealed))
        if unsealed_grant_count > 0:
            reasons.append("unsealed_grants_present")

    # Normalize teardowns (sorted deterministically by teardown_id).
    norm_teardowns: list[tuple[dict[str, Any], bool]] = []
    unsealed_teardown_count = 0
    teardowns_by_alloc: dict[str, tuple[dict[str, Any], bool]] = {}
    if teardowns is not None:
        if isinstance(teardowns, (str, bytes)) or not isinstance(teardowns, Sequence):
            raise SessionSurfaceIsolationFailure("type_error", "teardowns must be a sequence")
        seen_tids: set[str] = set()
        for idx, raw_t in enumerate(teardowns):
            td, sealed = _normalize_teardown(raw_t, idx)
            if td["teardown_id"] in seen_tids:
                raise SessionSurfaceIsolationFailure("duplicate_teardown_id", f"Duplicate teardown_id: {td['teardown_id']!r}")
            seen_tids.add(td["teardown_id"])
            if as_of_dt is not None:
                t_dt = parse_iso_utc(td["torn_down_at_utc"], f"teardowns[{idx}].torn_down_at_utc")
                if (t_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise SessionSurfaceIsolationFailure("future_timestamp", f"teardowns[{idx}].torn_down_at_utc exceeds as_of_utc")
            norm_teardowns.append((td, sealed))
        norm_teardowns.sort(key=lambda pair: pair[0]["teardown_id"])
        for td, sealed in norm_teardowns:
            if not sealed:
                unsealed_teardown_count += 1
            if td["allocation_id"] in teardowns_by_alloc:
                raise SessionSurfaceIsolationFailure("duplicate_teardown_for_allocation", f"Duplicate teardown for allocation {td['allocation_id']!r}")
            teardowns_by_alloc[td["allocation_id"]] = (td, sealed)
        if unsealed_teardown_count > 0:
            reasons.append("unsealed_teardowns_present")

    # Normalize ledger proof (required to prove empty allocation absence).
    ledger_info: dict[str, Any] | None = None
    ledger_sealed = False
    ledger_valid = False
    is_stale = False
    if ledger_proof is not None:
        ledger_info, ledger_sealed = _normalize_ledger_proof(ledger_proof)
        if not ledger_sealed:
            reasons.append("unsealed_ledger_proof")
        if eff_fleet is not None and ledger_info["fleet_id"] != eff_fleet:
            refusals.append("ledger_fleet_mismatch")
            contradictions.append(f"ledger_fleet_{ledger_info['fleet_id']}_mismatch_{eff_fleet}")
        if as_of_dt is not None:
            l_rec = parse_iso_utc(ledger_info["recorded_at_utc"], "ledger_proof.recorded_at_utc")
            l_exp = parse_iso_utc(ledger_info["expires_at_utc"], "ledger_proof.expires_at_utc")
            if (l_rec - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise SessionSurfaceIsolationFailure("future_timestamp", "ledger_proof.recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - l_rec).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_record")
            if as_of_dt > l_exp:
                reasons.append("ledger_proof_expired")
            elif ledger_sealed and "ledger_fleet_mismatch" not in refusals and not is_stale:
                ledger_valid = True

    # Cross-session collision tracking maps.
    active_sessions_by_surface: dict[str, set[str]] = {}
    live_sessions_by_display_token: dict[str, set[str]] = {}
    live_sessions_by_profile_id: dict[str, set[str]] = {}
    live_sessions_by_profile_digest: dict[str, set[str]] = {}
    surface_by_session: dict[str, set[str]] = {}
    display_token_by_session: dict[str, set[str]] = {}
    profile_id_by_session: dict[str, set[str]] = {}
    profile_digest_by_session: dict[str, set[str]] = {}
    alloc_by_id: dict[str, dict[str, Any]] = {}
    existing_session_surfaces: set[tuple[str, str]] = set()

    for al, _sealed in distinct_allocs:
        alloc_by_id[al["allocation_id"]] = al
        sid = al["session_id"]
        st = al["state"]
        if al["surface_id"] is not None:
            existing_session_surfaces.add((sid, al["surface_id"]))
            surface_by_session.setdefault(sid, set()).add(al["surface_id"])
            if st in ("active", "reclaimed", "ended_reclaimable"):
                active_sessions_by_surface.setdefault(al["surface_id"], set()).add(sid)
        if al["display_token"] is not None:
            dt_key = al["display_token"].lower()
            display_token_by_session.setdefault(sid, set()).add(dt_key)
            if st in ("active", "reclaimed", "ended_reclaimable", "queued"):
                live_sessions_by_display_token.setdefault(dt_key, set()).add(sid)
        if al["profile_id"] is not None:
            profile_id_by_session.setdefault(sid, set()).add(al["profile_id"])
            if st in ("active", "reclaimed", "ended_reclaimable", "queued"):
                live_sessions_by_profile_id.setdefault(al["profile_id"], set()).add(sid)
        if al["profile_digest"] is not None and al["profile_digest"] != "unknown":
            profile_digest_by_session.setdefault(sid, set()).add(al["profile_digest"])
            if st in ("active", "reclaimed", "ended_reclaimable", "queued"):
                live_sessions_by_profile_digest.setdefault(al["profile_digest"], set()).add(sid)

    shared_surfaces = {sf for sf, sids in active_sessions_by_surface.items() if len(sids) > 1}
    shared_display_tokens = {dt for dt, sids in live_sessions_by_display_token.items() if len(sids) > 1}
    shared_profile_ids = {pid for pid, sids in live_sessions_by_profile_id.items() if len(sids) > 1}
    shared_profile_digests = {dig for dig, sids in live_sessions_by_profile_digest.items() if len(sids) > 1}

    # Global grant binding & single live control holder checks.
    live_control_holders_by_surface: dict[str, set[str]] = {}
    for gr, g_sealed in norm_grants:
        if (gr["session_id"], gr["surface_id"]) not in existing_session_surfaces:
            refusals.append("grant_unbound_session_or_surface")
            contradictions.append(f"grant_unbound:{gr['grant_id']}:{gr['session_id']}:{gr['surface_id']}")
        if gr["mode"] == "control" and gr["explicit_takeover"] and g_sealed:
            g_dt = parse_iso_utc(gr["granted_at_utc"], "grant.granted_at_utc")
            e_dt = parse_iso_utc(gr["expires_at_utc"], "grant.expires_at_utc")
            if (e_dt - g_dt).total_seconds() <= eff_policy["max_control_grant_seconds"] and (as_of_dt is None or as_of_dt <= e_dt):
                live_control_holders_by_surface.setdefault(gr["surface_id"], set()).add(gr["holder_label"])
    multi_holder_surfaces = {sf for sf, holders in live_control_holders_by_surface.items() if len(holders) > 1}
    for sf in sorted(multi_holder_surfaces):
        refusals.append("multiple_live_control_holders")
        contradictions.append(f"multiple_live_control_holders:{sf}:{','.join(sorted(live_control_holders_by_surface[sf]))}")

    # Global teardown binding checks (ghost allocation, non-ended allocation, profile digest mismatch).
    for td, _td_sealed in norm_teardowns:
        target = alloc_by_id.get(td["allocation_id"])
        if target is None:
            refusals.append("teardown_ghost_allocation")
            contradictions.append(f"teardown_ghost_allocation:{td['teardown_id']}:{td['allocation_id']}")
            continue
        if target["state"] not in ("ended_reclaimable", "torn_down"):
            refusals.append("teardown_on_non_ended_allocation")
            contradictions.append(f"teardown_on_{target['state']}_allocation:{td['teardown_id']}:{td['allocation_id']}")
        if target["profile_digest"] is not None and td["profile_digest"] != target["profile_digest"]:
            refusals.append("teardown_profile_digest_mismatch")
            contradictions.append(f"teardown_profile_digest_mismatch:{td['teardown_id']}:{td['allocation_id']}")

    # Per-allocation audits.
    state_counts: dict[str, int] = {st: 0 for st in ALLOCATION_STATES}
    unsealed_alloc_count = 0
    expired_control_reverted_count = 0
    shared_surface_violation_count = 0
    shared_display_violation_count = 0
    shared_profile_violation_count = 0
    child_inheritance_violation_count = 0
    expired_held_count = 0
    pending_reclaim_or_queued = False
    unknown_alloc_issue = False
    alloc_audits: list[dict[str, Any]] = []

    for al, sealed in distinct_allocs:
        aid = al["allocation_id"]
        sid = al["session_id"]
        parent_sid = al["parent_session_id"]
        surf_id = al["surface_id"]
        disp_tok = al["display_token"]
        prof_id = al["profile_id"]
        prof_dig = al["profile_digest"]
        st = al["state"]
        flags: list[str] = []

        if not sealed:
            unsealed_alloc_count += 1
            flags.append("unsealed_allocation")
        state_counts[st] += 1

        if as_of_dt is not None:
            c_dt = parse_iso_utc(al["created_at_utc"], "allocation.created_at_utc")
            if (c_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise SessionSurfaceIsolationFailure("future_timestamp", f"allocation {aid!r} created_at_utc exceeds as_of_utc")
            if (as_of_dt - c_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_record")

        # Headless-by-default invariant: no surface, no profile, no login state, no display.
        if not al["surface_requested"] or st == "headless":
            hd_parts: list[str] = []
            if disp_tok is not None:
                hd_parts.append("display_token")
            if surf_id is not None:
                hd_parts.append("surface_id")
            if prof_id is not None:
                hd_parts.append("profile_id")
            if prof_dig is not None:
                hd_parts.append("profile_digest")
            if al["login_state_present"]:
                hd_parts.append("login_state_present")
            if hd_parts:
                refusals.append("headless_shell_inherited_display")
                contradictions.append(f"headless_shape_violation:{aid}:{','.join(hd_parts)}")
                flags.append("headless_shell_inherited_display")
            elif not al["surface_requested"] and st not in ("headless", "torn_down"):
                unknown_alloc_issue = True
                reasons.append("unrequested_non_headless_state")
                flags.append("unrequested_non_headless_state")
            elif st == "headless" and al["surface_requested"]:
                unknown_alloc_issue = True
                reasons.append("requested_but_headless_state")
                flags.append("requested_but_headless_state")
        else:
            if st in ("active", "reclaimed") and (surf_id is None or prof_id is None or prof_dig is None or prof_dig == "unknown"):
                unknown_alloc_issue = True
                reasons.append("incomplete_surface_identity")
                flags.append("incomplete_surface_identity")

        if st == "unknown":
            unknown_alloc_issue = True
            reasons.append("unknown_allocation_state")
            flags.append("unknown_allocation_state")

        if st == "queued":
            pending_reclaim_or_queued = True
            flags.append("queued_waiting")

        # Shared surface / display / profile across sessions.
        if surf_id is not None and surf_id in shared_surfaces and st in ("active", "reclaimed", "ended_reclaimable"):
            shared_surface_violation_count += 1
            refusals.append("shared_surface_across_sessions")
            contradictions.append(f"shared_surface:{surf_id}:{aid}")
            flags.append("shared_surface_across_sessions")
        if disp_tok is not None and disp_tok.lower() in shared_display_tokens and st in ("active", "reclaimed", "ended_reclaimable", "queued"):
            shared_display_violation_count += 1
            refusals.append("shared_display_across_sessions")
            contradictions.append(f"shared_display:{disp_tok}:{aid}")
            flags.append("shared_display_across_sessions")
        if (
            (prof_id is not None and prof_id in shared_profile_ids)
            or (prof_dig is not None and prof_dig != "unknown" and prof_dig in shared_profile_digests)
        ) and st in ("active", "reclaimed", "ended_reclaimable", "queued"):
            shared_profile_violation_count += 1
            refusals.append("shared_profile_across_sessions")
            contradictions.append(f"shared_profile:{aid}")
            flags.append("shared_profile_across_sessions")

        # Nested/child session must never inherit parent's surface, display, or profile.
        if parent_sid is not None:
            inherited = False
            if surf_id is not None and surf_id in surface_by_session.get(parent_sid, set()):
                inherited = True
                refusals.append("child_inherited_parent_surface")
                contradictions.append(f"child_{sid}_inherited_parent_{parent_sid}_surface:{surf_id}")
                flags.append("child_inherited_parent_surface")
            if disp_tok is not None and disp_tok.lower() in display_token_by_session.get(parent_sid, set()):
                inherited = True
                refusals.append("child_inherited_parent_display")
                contradictions.append(f"child_{sid}_inherited_parent_{parent_sid}_display:{disp_tok}")
                flags.append("child_inherited_parent_display")
            if (prof_id is not None and prof_id in profile_id_by_session.get(parent_sid, set())) or (
                prof_dig is not None and prof_dig != "unknown" and prof_dig in profile_digest_by_session.get(parent_sid, set())
            ):
                inherited = True
                refusals.append("child_inherited_parent_profile")
                contradictions.append(f"child_{sid}_inherited_parent_{parent_sid}_profile")
                flags.append("child_inherited_parent_profile")
            if inherited:
                child_inheritance_violation_count += 1

        # Grant evaluation (default view_only; explicit time-boxed control; expired reverts to view_only).
        effective_grant_mode = "view_only"
        control_reverted = False
        if surf_id is not None:
            rel_grants = grants_by_session_surface.get((sid, surf_id), [])
            for gr, g_sealed in rel_grants:
                if gr["mode"] == "unknown":
                    unknown_alloc_issue = True
                    reasons.append("unknown_grant_mode")
                    flags.append("unknown_grant_mode")
                    continue
                if gr["mode"] == "control":
                    if not gr["explicit_takeover"]:
                        refusals.append("implicit_control_grant_forbidden")
                        contradictions.append(f"control_grant_without_explicit_takeover:{gr['grant_id']}")
                        flags.append("implicit_control_grant_forbidden")
                        continue
                    g_dt = parse_iso_utc(gr["granted_at_utc"], "grant.granted_at_utc")
                    e_dt = parse_iso_utc(gr["expires_at_utc"], "grant.expires_at_utc")
                    if (e_dt - g_dt).total_seconds() > eff_policy["max_control_grant_seconds"]:
                        refusals.append("control_grant_ttl_exceeded")
                        contradictions.append(f"control_grant_ttl_exceeded:{gr['grant_id']}")
                        flags.append("control_grant_ttl_exceeded")
                        continue
                    if as_of_dt is not None and as_of_dt > e_dt:
                        control_reverted = True
                        expired_control_reverted_count += 1
                        pending_reclaim_or_queued = True
                        flags.append("control_grant_expired_reverted_to_view_only")
                    elif g_sealed:
                        effective_grant_mode = "control"
                    else:
                        unknown_alloc_issue = True
                        flags.append("unsealed_control_grant_ignored")
            if surf_id in multi_holder_surfaces:
                if effective_grant_mode == "control":
                    effective_grant_mode = "unknown"
                flags.append("multiple_live_control_holders")

        if al["control_action_attempted"] and effective_grant_mode != "control":
            refusals.append("view_only_grant_cannot_control")
            contradictions.append(f"control_attempted_under_{effective_grant_mode}:{aid}")
            flags.append("view_only_grant_cannot_control")

        # Teardown lookup.
        td_pair = teardowns_by_alloc.get(aid)
        td_ok = False
        if td_pair is not None:
            td, td_sealed = td_pair
            if st not in ("ended_reclaimable", "torn_down"):
                flags.append("teardown_on_non_ended_allocation")
            if td["session_id"] != sid or (surf_id is not None and td["surface_id"] != surf_id):
                refusals.append("teardown_binding_mismatch")
                contradictions.append(f"teardown_binding_mismatch:{td['teardown_id']}")
                flags.append("teardown_binding_mismatch")
            elif prof_dig is not None and td["profile_digest"] != prof_dig:
                flags.append("teardown_profile_digest_mismatch")
            elif prof_dig in (None, "unknown") or td["profile_digest"] in (None, "unknown"):
                unknown_alloc_issue = True
                reasons.append("teardown_profile_digest_unknown")
                flags.append("teardown_profile_digest_unknown")
            elif st in ("ended_reclaimable", "torn_down") and td_sealed and td["profile_torn_down"] and td["logins_cleared"]:
                td_ok = True
            elif not td["profile_torn_down"] or not td["logins_cleared"]:
                refusals.append("incomplete_teardown_logins_retained")
                contradictions.append(f"incomplete_teardown:{td['teardown_id']}")
                flags.append("incomplete_teardown_logins_retained")

        # Reclaim window & expiry lifecycle.
        reclaim_status = "none"
        if st == "ended_reclaimable":
            reclaim_status = "pending_reclaim"
            if al["ended_at_utc"] is None or al["reclaim_expires_at_utc"] is None:
                unknown_alloc_issue = True
                reasons.append("missing_reclaim_window_bounds")
                flags.append("missing_reclaim_window_bounds")
            else:
                end_dt = parse_iso_utc(al["ended_at_utc"], "allocation.ended_at_utc")
                rexp_dt = parse_iso_utc(al["reclaim_expires_at_utc"], "allocation.reclaim_expires_at_utc")
                if rexp_dt < end_dt:
                    raise SessionSurfaceIsolationFailure("invalid_expiry", f"allocation {aid!r} reclaim_expires_at_utc precedes ended_at_utc")
                if (rexp_dt - end_dt).total_seconds() > eff_policy["reclaim_window_seconds"]:
                    refusals.append("reclaim_window_exceeded")
                    contradictions.append(f"reclaim_window_exceeds_policy:{aid}")
                    flags.append("reclaim_window_exceeded")
                if as_of_dt is not None and as_of_dt > rexp_dt:
                    reclaim_status = "expired_not_torn_down"
                    expired_held_count += 1
                    refusals.append("expired_surface_still_held")
                    contradictions.append(f"expired_surface_still_held:{aid}")
                    flags.append("expired_surface_still_held")
                    if al["login_state_present"]:
                        refusals.append("expired_surface_holding_logins")
                        contradictions.append(f"expired_surface_holding_logins:{aid}")
                        flags.append("expired_surface_holding_logins")
                else:
                    pending_reclaim_or_queued = True
                    flags.append("reclaim_window_active")

            if al["reclaim_requested_by_session_id"] is not None:
                if al["reclaim_requested_by_session_id"] != sid:
                    reclaim_status = "refused_wrong_session"
                    refusals.append("reclaim_wrong_session_forbidden")
                    contradictions.append(f"reclaim_by_wrong_session:{al['reclaim_requested_by_session_id']}_on_{sid}")
                    flags.append("reclaim_wrong_session_forbidden")
                elif al["reclaim_profile_digest"] is not None and al["reclaim_profile_digest"] != prof_dig:
                    reclaim_status = "refused_profile_digest_mismatch"
                    unknown_alloc_issue = True
                    reasons.append("profile_digest_mismatch_on_reclaim")
                    contradictions.append(f"profile_digest_mismatch_on_reclaim:{aid}")
                    flags.append("profile_digest_mismatch_on_reclaim")

        elif st == "reclaimed":
            reclaim_status = "reclaimed_same_session"
            if al["reclaim_requested_by_session_id"] is not None and al["reclaim_requested_by_session_id"] != sid:
                reclaim_status = "refused_wrong_session"
                refusals.append("reclaim_wrong_session_forbidden")
                contradictions.append(f"reclaim_by_wrong_session:{al['reclaim_requested_by_session_id']}_on_{sid}")
                flags.append("reclaim_wrong_session_forbidden")
            if al["reclaim_profile_digest"] is None or al["reclaim_profile_digest"] == "unknown" or al["reclaim_profile_digest"] != prof_dig:
                reclaim_status = "refused_profile_digest_mismatch"
                unknown_alloc_issue = True
                reasons.append("profile_digest_mismatch_on_reclaim")
                contradictions.append(f"profile_digest_mismatch_on_reclaim:{aid}")
                flags.append("profile_digest_mismatch_on_reclaim")
            if al["ended_at_utc"] is not None and al["reclaim_expires_at_utc"] is not None:
                end_dt = parse_iso_utc(al["ended_at_utc"], "allocation.ended_at_utc")
                rexp_dt = parse_iso_utc(al["reclaim_expires_at_utc"], "allocation.reclaim_expires_at_utc")
                if (rexp_dt - end_dt).total_seconds() > eff_policy["reclaim_window_seconds"]:
                    refusals.append("reclaim_window_exceeded")
                    contradictions.append(f"reclaim_window_exceeds_policy:{aid}")
                    flags.append("reclaim_window_exceeded")

        elif st == "torn_down":
            reclaim_status = "torn_down" if td_ok else "teardown_missing"
            if al["login_state_present"]:
                refusals.append("expired_surface_holding_logins")
                contradictions.append(f"torn_down_surface_holding_logins:{aid}")
                flags.append("expired_surface_holding_logins")
            if not td_ok:
                unknown_alloc_issue = True
                reasons.append("missing_teardown_record")
                flags.append("missing_teardown_record")

        # Per-allocation favourable label contradiction.
        a_lbl = al["declared_label"]
        if a_lbl is not None and _norm_key(a_lbl) in FAVOURABLE_LABELS and (
            "shared_surface_across_sessions" in flags
            or "shared_display_across_sessions" in flags
            or "shared_profile_across_sessions" in flags
            or "child_inherited_parent_surface" in flags
            or "child_inherited_parent_display" in flags
            or "child_inherited_parent_profile" in flags
            or "headless_shell_inherited_display" in flags
            or "multiple_live_control_holders" in flags
            or "teardown_on_non_ended_allocation" in flags
            or "teardown_profile_digest_mismatch" in flags
            or "expired_surface_holding_logins" in flags
            or "expired_surface_still_held" in flags
        ):
            contradictions.append(f"allocation_label_{_norm_key(a_lbl)}_contradicts_shape:{aid}")

        alloc_audits.append(
            {
                "allocation_id": aid,
                "session_id": sid,
                "parent_session_id": parent_sid,
                "surface_id": surf_id,
                "profile_id": prof_id,
                "surface_requested": al["surface_requested"],
                "state": st,
                "effective_grant_mode": effective_grant_mode,
                "control_reverted_to_view_only": control_reverted,
                "reclaim_status": reclaim_status,
                "teardown_recorded": td_ok,
                "login_state_present": al["login_state_present"],
                "allocation_sealed": sealed,
                "flags": sorted(set(flags)),
            }
        )

    # Active and waiting caps.
    active_total = state_counts["active"] + state_counts["reclaimed"]
    waiting_total = state_counts["queued"] + state_counts["ended_reclaimable"]
    active_cap_exceeded = active_total > eff_policy["max_active_surfaces"]
    waiting_count_overflow = waiting_total > eff_policy["max_waiting_surfaces"]
    if active_cap_exceeded:
        refusals.append("active_surface_cap_exceeded")
        contradictions.append(f"active_surface_cap_exceeded:{active_total}_gt_{eff_policy['max_active_surfaces']}")
    if waiting_count_overflow:
        refusals.append("waiting_count_overflow")
        contradictions.append(f"waiting_count_overflow:{waiting_total}_gt_{eff_policy['max_waiting_surfaces']}")

    # Cross-check ledger proof counts if supplied against non-empty allocations.
    if ledger_info is not None and allocations is not None and distinct_allocs:
        if ledger_info["active_surface_count"] != active_total or ledger_info["waiting_surface_count"] != waiting_total:
            refusals.append("ledger_count_mismatch")
            contradictions.append("ledger_proof_counts_disagree_with_allocations")

    # Empty allocations absence rule: unproven without a sealed, non-expired ledger proof showing zero.
    empty_proven_by_ledger = False
    if allocations is not None and not distinct_allocs:
        if ledger_valid and ledger_info is not None and ledger_info["active_surface_count"] == 0 and ledger_info["waiting_surface_count"] == 0:
            empty_proven_by_ledger = True
        else:
            reasons.append("absence_unproven_without_ledger")

    if unsealed_alloc_count > 0:
        reasons.append("unsealed_allocations_present")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_fleet is None or as_of_dt is None or allocations is None

    if refusals_sorted:
        verdict = "blocked_isolation_breach"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or is_stale
        or unsealed_alloc_count > 0
        or unsealed_grant_count > 0
        or unsealed_teardown_count > 0
        or dup_alloc_count > 0
        or unknown_alloc_issue
        or (not distinct_allocs and not empty_proven_by_ledger)
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif pending_reclaim_or_queued:
        verdict = "partial_pending_reclaim"
        claim_blocked = True
        partial = True
    else:
        verdict = "isolated_verified"
        claim_blocked = False
        partial = False

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "isolated_verified":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    denom = {
        "total_input_allocation_count": len(norm_allocs_all),
        "distinct_allocation_count": len(distinct_allocs),
        "duplicate_allocation_count": dup_alloc_count,
        "dropped_allocation_count": 0,
        "headless_count": state_counts["headless"],
        "active_count": state_counts["active"],
        "queued_count": state_counts["queued"],
        "ended_reclaimable_count": state_counts["ended_reclaimable"],
        "reclaimed_count": state_counts["reclaimed"],
        "torn_down_count": state_counts["torn_down"],
        "unknown_state_count": state_counts["unknown"],
        "unsealed_allocation_count": unsealed_alloc_count,
        "grant_count": len(norm_grants),
        "unsealed_grant_count": unsealed_grant_count,
        "expired_control_reverted_count": expired_control_reverted_count,
        "teardown_count": len(norm_teardowns),
        "unsealed_teardown_count": unsealed_teardown_count,
        "shared_surface_violation_count": shared_surface_violation_count,
        "shared_display_violation_count": shared_display_violation_count,
        "shared_profile_violation_count": shared_profile_violation_count,
        "child_inheritance_violation_count": child_inheritance_violation_count,
        "expired_held_count": expired_held_count,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="session_surface_isolation",
        candidate_verdict=verdict,
        records={"allocations": allocations, "grants": grants, "teardowns": teardowns, "ledger_proof": ledger_proof},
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
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "headless_by_default": True,
        "default_grant_mode": "view_only",
        "shared_surface_allowed": False,
        "profile_merge_allowed": False,
        "cross_session_reclaim_allowed": False,
        "child_inheritance_allowed": False,
        "ledger_proof_present": ledger_info is not None,
        "ledger_proof_valid": ledger_valid,
        "ledger_proof_seal": ledger_info["ledger_seal"] if ledger_info is not None else None,
        "waiting_count_overflow": waiting_count_overflow,
        "active_cap_exceeded": active_cap_exceeded,
        "allocation_audits": alloc_audits,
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
        "limitations": list(SESSION_SURFACE_ISOLATION_LIMITATIONS),
        "manifest_parsed_never_executed": True,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise SessionSurfaceIsolationFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise SessionSurfaceIsolationFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise SessionSurfaceIsolationFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in (
        "absence_claimable",
        "fleet_wide_verified",
        "shared_surface_allowed",
        "profile_merge_allowed",
        "cross_session_reclaim_allowed",
        "child_inheritance_allowed",
    ):
        if report[must_false] is not False:
            raise SessionSurfaceIsolationFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "headless_by_default",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise SessionSurfaceIsolationFailure("invariant_violation", f"report.{must_true} must be strictly true")
    if report["default_grant_mode"] != "view_only":
        raise SessionSurfaceIsolationFailure("invariant_violation", "report.default_grant_mode must be 'view_only'")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise SessionSurfaceIsolationFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise SessionSurfaceIsolationFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise SessionSurfaceIsolationFailure("null_policy_field", "report.policy cannot be null")
    validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(report["policy"]):
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise SessionSurfaceIsolationFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise SessionSurfaceIsolationFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise SessionSurfaceIsolationFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise SessionSurfaceIsolationFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise SessionSurfaceIsolationFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in (
        "claim_blocked",
        "partial",
        "ledger_proof_present",
        "ledger_proof_valid",
        "waiting_count_overflow",
        "active_cap_exceeded",
        "label_contradicts_shape",
    ):
        if not isinstance(report[bf], bool):
            raise SessionSurfaceIsolationFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise SessionSurfaceIsolationFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "isolated_verified" or "missing_surface" not in report["reasons"]:
            raise SessionSurfaceIsolationFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise SessionSurfaceIsolationFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise SessionSurfaceIsolationFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    if denom["dropped_allocation_count"] != 0:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "dropped_allocation_count must be 0")
    if denom["total_input_allocation_count"] != denom["distinct_allocation_count"] + denom["duplicate_allocation_count"]:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "total_input_allocation_count mismatch")

    audits = report["allocation_audits"]
    if not isinstance(audits, list) or len(audits) != denom["distinct_allocation_count"]:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "allocation_audits length mismatch")
    st_counts: dict[str, int] = {st: 0 for st in ALLOCATION_STATES}
    d_uns = d_rev = d_ss = d_sd = d_sp = d_ci = d_exp = 0
    for aa in audits:
        if not isinstance(aa, Mapping) or set(aa.keys()) != REQUIRED_ALLOC_AUDIT_KEYS:
            raise SessionSurfaceIsolationFailure("missing_report_fields", "invalid allocation_audits entry")
        if aa["state"] not in ALLOCATION_STATES:
            raise SessionSurfaceIsolationFailure("rederivation_mismatch", f"invalid state in audit: {aa['state']!r}")
        st_counts[aa["state"]] += 1
        if not aa["allocation_sealed"]:
            d_uns += 1
        if aa["control_reverted_to_view_only"]:
            d_rev += 1
        fl = aa["flags"]
        if "shared_surface_across_sessions" in fl:
            d_ss += 1
        if "shared_display_across_sessions" in fl:
            d_sd += 1
        if "shared_profile_across_sessions" in fl:
            d_sp += 1
        if "child_inherited_parent_surface" in fl or "child_inherited_parent_display" in fl or "child_inherited_parent_profile" in fl:
            d_ci += 1
        if "expired_surface_still_held" in fl:
            d_exp += 1

    for st_key, dk in (
        ("headless", "headless_count"),
        ("active", "active_count"),
        ("queued", "queued_count"),
        ("ended_reclaimable", "ended_reclaimable_count"),
        ("reclaimed", "reclaimed_count"),
        ("torn_down", "torn_down_count"),
        ("unknown", "unknown_state_count"),
    ):
        if denom[dk] != st_counts[st_key]:
            raise SessionSurfaceIsolationFailure("rederivation_mismatch", f"denominator.{dk} mismatch")
    if denom["unsealed_allocation_count"] != d_uns:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "unsealed_allocation_count mismatch")
    if denom["expired_control_reverted_count"] != d_rev:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "expired_control_reverted_count mismatch")
    if denom["shared_surface_violation_count"] != d_ss:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "shared_surface_violation_count mismatch")
    if denom["shared_display_violation_count"] != d_sd:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "shared_display_violation_count mismatch")
    if denom["shared_profile_violation_count"] != d_sp:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "shared_profile_violation_count mismatch")
    if denom["child_inheritance_violation_count"] != d_ci:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "child_inheritance_violation_count mismatch")
    if denom["expired_held_count"] != d_exp:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "expired_held_count mismatch")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict != "isolated_verified":
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise SessionSurfaceIsolationFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")

    if verdict == "isolated_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["waiting_count_overflow"] is not False
            or report["active_cap_exceeded"] is not False
            or st_counts["queued"] > 0
            or st_counts["ended_reclaimable"] > 0
            or st_counts["unknown"] > 0
            or d_uns > 0
            or d_rev > 0
            or denom["unsealed_grant_count"] > 0
            or denom["unsealed_teardown_count"] > 0
            or denom["duplicate_allocation_count"] > 0
            or (denom["distinct_allocation_count"] == 0 and not report["ledger_proof_valid"])
        ):
            raise SessionSurfaceIsolationFailure("rederivation_mismatch", "isolated_verified invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise SessionSurfaceIsolationFailure("rederivation_mismatch", f"non-verified verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_session_surface_isolation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    allocations: Sequence[Mapping[str, Any]] | None = None,
    grants: Sequence[Mapping[str, Any]] | None = None,
    teardowns: Sequence[Mapping[str, Any]] | None = None,
    ledger_proof: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = allocations is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("fleet_id", fleet_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise SessionSurfaceIsolationFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_session_surface_isolation(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        allocations=allocations,
        grants=grants,
        teardowns=teardowns,
        ledger_proof=ledger_proof,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise SessionSurfaceIsolationFailure(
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
            raise SessionSurfaceIsolationFailure("type_error", "verify_source must be a mapping")
        verify_session_surface_isolation(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_session_surface_isolation_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"session_surface_isolation:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "ssi_run_id", str(report["run_id"]))
    _add(subj, "ssi_surface", str(report["surface"]))
    _add(subj, "ssi_verdict", str(report["verdict"]))
    _add(subj, "ssi_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "ssi_partial", str(bool(report["partial"])).lower())
    _add(subj, "ssi_headless_by_default", "true")
    _add(subj, "ssi_default_grant_mode", "view_only")
    _add(subj, "ssi_shared_surface_allowed", "false")
    _add(subj, "ssi_profile_merge_allowed", "false")
    _add(subj, "ssi_cross_session_reclaim_allowed", "false")
    _add(subj, "ssi_child_inheritance_allowed", "false")
    _add(subj, "ssi_waiting_count_overflow", str(bool(report["waiting_count_overflow"])).lower())
    _add(subj, "ssi_active_cap_exceeded", str(bool(report["active_cap_exceeded"])).lower())
    _add(subj, "ssi_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"ssi_{k}", str(d[k]))
    for r in report["refusals"]:
        _add(subj, "ssi_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "ssi_contradiction", str(c))
    _add(subj, "ssi_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "ssi_export_verification", export_verification)
    _add(subj, "ssi_absence_claimable", "false")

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
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "headless_by_default": True,
        "default_grant_mode": "view_only",
        "waiting_count_overflow": report["waiting_count_overflow"],
        "active_cap_exceeded": report["active_cap_exceeded"],
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_confinement(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="confinement", verify_source=verify_source)
    proj["shared_surface_allowed"] = False
    proj["profile_merge_allowed"] = False
    proj["child_inheritance_allowed"] = False
    return proj


def project_to_steering_inbox(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="steering_inbox", verify_source=verify_source)
    proj["explicit_takeover_required"] = True
    proj["expired_control_reverted_count"] = report["denominator"]["expired_control_reverted_count"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["reclaim_window_seconds"] = report["policy"]["reclaim_window_seconds"]
    proj["max_waiting_surfaces"] = report["policy"]["max_waiting_surfaces"]
    return proj
