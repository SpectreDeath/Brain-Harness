"""PiRoam #2: Hot-reload self-modification transaction evaluator.

Pure-stdlib offline evaluator inspired by the *concept* of transactional
mid-session plugin hot-reload where the coding app itself may be a plugin
(``piroam-mining-2026-12-28.md`` #2). Zero third-party dependencies, zero
external code/text copied, no Pi/Roam/Chord/Durable/Radius/Node stack adopted,
zero ``eval``/``exec``. Live plugin runtimes, live process swaps, and live
network/shell/multiplayer reload hooks remain parked offline pending a separate
bounds decision and are de-scoped in CARD.

Key invariants:
- **Reload as transaction record**: old/new plugin digest + contract version,
  source provenance (``built_in`` / ``owner`` / ``agent_written``) with
  reserved-name collision detection, and plan-bound consent bound strictly to
  the target ``new_plugin_digest`` (never reusable across digests, surfaces,
  or fleets).
- **Atomicity & crash-mid-swap reconciliation**: swap is all-or-nothing.
  Partial apply (some surfaces new, some old), uncommitted ``prepared``/
  ``applied`` phases, ``partially_applied``, ``rollback_failed``, or ``failed``
  never emit ``reloaded_complete_verified``. Unknown phase = ``unknown_incomplete``.
  Failed reloads must keep old version serving on every surface; leaked new
  versions are named.
- **State preservation denominator**: ``state_in == migrated + dropped_declared
  + dropped_undeclared + unknown``. Undeclared drops = partial (never
  ``preserved``); unknown state = unknown/blocked.
- **In-flight calls & session/surface version denominators**: every surface,
  session, and in-flight call reconciles ``old_version + new_version + unknown
  == total`` both directions. Unknown in-flight disposition blocks completion.
  In-flight calls finishing on the opposite version from their arguments are
  named ``cross_version_arg_mismatch`` and never silently counted migrated.
- **Contract-version downgrade & same-version-different-digest**: explicitly
  named and blocked (never silent). Mixed-version fleets presented as uniformly
  reloaded are blocked. Stale pre-reload records presented as current are
  blocked.
- **Access widening diff**: added ``ticks`` / ``tools`` / ``machines`` relative
  to the old plugin are flagged and blocked without fresh plan-bound consent
  bound to ``new_plugin_digest`` with ``approves_access_widening: true``.
  Base-only / disable-all states are honest ``unknown_incomplete``.
- **Rollback & replay**: rollback itself is a transaction (consent,
  denominators, in-flight, contract+state digest restoration proof). Restoring
  only contract or only state is named partial. Double-rollback and
  rollback-of-rollback are reconciled. Identical replay (same digest, no delta)
  yields ``reload_noop_verified``; mutated replay is blocked.
- **Record-level declared_label binding**: every ``declared_label`` at every
  level/depth is bound through ``record_binding_guard._check_declared_label_strict``
  after canonicalizing encoded/obfuscated forms.
- **Policy floors & unkeyed SHA-256 seals**: unknown keys block at every level;
  ``null`` policy resolves strictly to bounded ``DEFAULT_POLICY``; strict types
  throughout. Seals (``hrtxpl:`` .. ``hrtxrep:``) are declared unkeyed
  tamper-evident checksums, NOT keyed cryptographic signatures.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple. Unknown is never safe, absent, unrestricted, or
  complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

from .polarity_guard import (
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
)
from .record_binding_guard import (
    RecordBindingResult,
    _check_declared_label_strict,
    canonical_input_digest,
    guard_complete_verdict as _rbg_guard_complete,
)
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import (
    REDACTED_IDENTIFIER_LABEL,
    contains_identifier_label,
    redact_identifier_label as _shared_redact_identifier_label,
    scan_secret_shapes as _shared_scan_secret_shapes,
)
from .verdict_shape_guard import (
    DenominatorSpec,
    VerdictShapeViolation,
    check_verdict_shape,
)

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.hrtx_policy/1"
INVENTORY_SCHEMA = "compose_core.hrtx_inventory/1"
PLUGIN_VERSION_SCHEMA = "compose_core.hrtx_plugin_version/1"
TRANSACTION_SCHEMA = "compose_core.hrtx_transaction/1"
CONSENT_SCHEMA = "compose_core.hrtx_consent/1"
SURFACE_STATE_SCHEMA = "compose_core.hrtx_surface_state/1"
STATE_OBJECT_SCHEMA = "compose_core.hrtx_state_object/1"
INFLIGHT_CALL_SCHEMA = "compose_core.hrtx_inflight_call/1"
SESSION_STATE_SCHEMA = "compose_core.hrtx_session_state/1"
REPORT_SCHEMA = "compose_core.hrtx_report/1"
KG_SCHEMA = "compose_core.hrtx_kg_triples/1"

POLICY_SEAL_PREFIX = "hrtxpl:"
INVENTORY_SEAL_PREFIX = "hrtxinv:"
PLUGIN_VERSION_SEAL_PREFIX = "hrtxpv:"
TRANSACTION_SEAL_PREFIX = "hrtxtx:"
CONSENT_SEAL_PREFIX = "hrtxcs:"
SURFACE_STATE_SEAL_PREFIX = "hrtxsf:"
STATE_OBJECT_SEAL_PREFIX = "hrtxst:"
INFLIGHT_CALL_SEAL_PREFIX = "hrtxif:"
SESSION_STATE_SEAL_PREFIX = "hrtxss:"
REPORT_SEAL_PREFIX = "hrtxrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_plugin_runtime",
    "live_process_swap",
    "live_multiplayer_reload",
    "live_shell_hook",
)

SOURCE_PROVENANCE_KINDS: frozenset[str] = frozenset({"built_in", "owner", "agent_written"})
_PROVENANCE_ALIASES: dict[str, str] = {
    "built_in": "built_in",
    "builtin": "built_in",
    "core_builtin": "built_in",
    "owner": "owner",
    "human_owner": "owner",
    "operator": "owner",
    "agent_written": "agent_written",
    "agent": "agent_written",
    "self_written": "agent_written",
    "generated": "agent_written",
}

RESERVED_PLUGIN_NAMES: frozenset[str] = frozenset(
    {
        "core",
        "kernel",
        "runtime",
        "system",
        "auth",
        "policy",
        "audit",
        "builtin",
        "built_in",
        "coding_app",
        "reload_tx",
        "root",
        "admin",
        "security",
    }
)

TX_KINDS: frozenset[str] = frozenset({"reload", "rollback"})
TX_PHASES: frozenset[str] = frozenset(
    {
        "prepared",
        "applied",
        "partially_applied",
        "committed",
        "rolled_back",
        "rollback_failed",
        "failed",
        "unknown",
    }
)
VERSION_SLOTS: frozenset[str] = frozenset({"old_version", "new_version", "unknown"})
_VERSION_SLOT_ALIASES: dict[str, str] = {
    "old_version": "old_version",
    "old": "old_version",
    "prior": "old_version",
    "previous": "old_version",
    "new_version": "new_version",
    "new": "new_version",
    "target": "new_version",
    "next": "new_version",
    "unknown": "unknown",
}

STATE_DISPOSITIONS: frozenset[str] = frozenset(
    {"migrated", "dropped_declared", "dropped_undeclared", "unknown"}
)
INFLIGHT_DISPOSITIONS: frozenset[str] = frozenset(
    {"completed_on_old", "migrated", "aborted_declared", "unknown"}
)

VERDICT_RELOADED = "reloaded_complete_verified"
VERDICT_NOOP = "reload_noop_verified"
VERDICT_ROLLBACK_COMPLETE = "rollback_complete_verified"
VERDICT_PARTIAL = "partial_reload_state_or_version"
VERDICT_BLOCKED = "blocked_reload_violation"
VERDICT_UNKNOWN = "unknown_incomplete"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"

VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_RELOADED,
        VERDICT_NOOP,
        VERDICT_ROLLBACK_COMPLETE,
        VERDICT_PARTIAL,
        VERDICT_BLOCKED,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset(
    {VERDICT_RELOADED, VERDICT_NOOP, VERDICT_ROLLBACK_COMPLETE}
)

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "reloaded",
        "reloaded_complete",
        "reloaded_complete_verified",
        "reload_noop_verified",
        "rollback_complete_verified",
        "applied",
        "applied_cleanly",
        "committed",
        "preserved",
        "state_preserved",
        "clean",
        "complete",
        "verified",
        "atomic",
        "seamless",
        "uniformly_reloaded",
        "safe",
        "approved",
    }
)

_HRT_LABEL_ALLOWED_TOKENS: tuple[str, ...] = (
    "reload",
    "reloaded",
    "reloading",
    "rollback",
    "rolled",
    "back",
    "noop",
    "no-op",
    "applied",
    "committed",
    "preserved",
    "migration",
    "migrated",
    "atomic",
    "seamless",
    "uniform",
    "uniformly",
    "transaction",
    "consent",
    "plugin",
    "surface",
    "surfaces",
    "session",
    "sessions",
    "call",
    "calls",
    "inflight",
    "state",
    "digest",
    "version",
    "contract",
    "inventory",
    "fleet",
    "access",
    "bounded",
    "controlled",
    "clean",
    "complete",
    "verified",
    "safe",
    "approved",
)

_MAX_HARD_LIMIT = 1_000_000
_MIN_FLOOR = 1

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_plan_bound_consent": True,
    "require_atomic_swap": True,
    "require_valid_seals": True,
    "block_access_widening_without_consent": True,
    "block_contract_downgrade": True,
    "block_same_version_digest_change": True,
    "block_cross_version_inflight_mismatch": True,
    "allow_unknown_keys": False,
    "max_surfaces": 256,
    "max_state_objects": 1024,
    "max_inflight_calls": 1024,
    "max_sessions": 512,
    "max_capabilities": 256,
    "max_bytes": 2_000_000,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "declared_surface_count",
        "declared_state_object_count",
        "declared_inflight_call_count",
        "declared_session_count",
        "declared_surface_ids",
        "declared_state_object_ids",
        "declared_inflight_call_ids",
        "declared_session_ids",
        "declared_plugin_ids",
        "declared_scope",
        "fleet_id",
        "surface",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_PLUGIN_VERSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "plugin_id",
        "plugin_alias",
        "version",
        "contract_version",
        "digest",
        "state_digest",
        "source_provenance",
        "reserved_name_collision",
        "ticks",
        "tools",
        "machines",
        "declared_label",
        "plugin_version_seal",
    }
)
ALLOWED_TRANSACTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "tx_id",
        "tx_kind",
        "tx_phase",
        "plugin_id",
        "old_digest",
        "new_digest",
        "old_contract_version",
        "new_contract_version",
        "started_at_utc",
        "finished_at_utc",
        "surface",
        "fleet_id",
        "prior_tx_id",
        "prior_tx_kind",
        "prior_applied_digest",
        "prior_payload_digest",
        "payload_digest",
        "rollback_depth",
        "restored_contract_digest",
        "restored_state_digest",
        "expected_contract_digest",
        "expected_state_digest",
        "base_only_or_disable_all",
        "widening_declared",
        "declared_uniformly_reloaded",
        "declared_state_preserved",
        "declared_label",
        "tx_seal",
    }
)
ALLOWED_CONSENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "consent_id",
        "plugin_id",
        "tx_kind",
        "bound_digest",
        "approver_id",
        "approved_at_utc",
        "expires_at_utc",
        "surface",
        "fleet_id",
        "approves_access_widening",
        "declared_label",
        "consent_seal",
    }
)
ALLOWED_SURFACE_STATE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "surface_id",
        "serving_version",
        "serving_digest",
        "applied_phase",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "surface_state_seal",
    }
)
ALLOWED_STATE_OBJECT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "object_id",
        "disposition",
        "state_digest_before",
        "state_digest_after",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "state_object_seal",
    }
)
ALLOWED_INFLIGHT_CALL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "call_id",
        "session_id",
        "disposition",
        "started_version",
        "args_version",
        "finished_version",
        "serving_version",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "inflight_call_seal",
    }
)
ALLOWED_SESSION_STATE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "serving_version",
        "serving_digest",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "session_state_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "surface_ids",
        "state_object_ids",
        "inflight_call_ids",
        "session_ids",
        "plugin_ids",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "tx_run_id",
        "tx_id",
        "tx_kind",
        "tx_phase",
        "plugin_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "node_id",
        "verdict",
        "absence_claimable",
        "verification_mode",
        "unkeyed_seal_notice",
        "declared_label",
        "declared_label_redacted",
        "declared_scope",
        "effective_policy",
        "policy_seal",
        "inventory_seal",
        "tx_seal",
        "old_plugin_digest",
        "new_plugin_digest",
        "old_contract_version",
        "new_contract_version",
        "source_provenance",
        "reserved_name_collision",
        "consent_status",
        "counts",
        "surface_version_summary",
        "session_version_summary",
        "inflight_version_summary",
        "state_denominator",
        "inflight_denominator",
        "access_widening_diff",
        "rollback_reconciliation",
        "replay_status",
        "cross_version_mismatches",
        "contradictions",
        "stale_records",
        "out_of_inventory_items",
        "duplicate_items",
        "reasons",
        "secret_redactions",
        "wired_surfaces",
        "de_scoped_surfaces",
        "report_seal",
    }
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]*$")
_DIGEST_RE = re.compile(r"^sha256:([0-9a-fA-F]{64})$", re.IGNORECASE)
_SEMVER_RE = re.compile(r"^[vV]?(\d+)\.(\d+)(?:\.(\d+))?$")
_ISO_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?Z$")
_BENIGN_SERVICE_ID_RE = re.compile(r"^svc-[a-z0-9]{1,24}(?:-[a-z0-9]{1,24})?$", re.IGNORECASE)
_HEDGE_TOKEN_RE = re.compile(
    r"(?:-ish\b|\bish\b|\bmostly\b|\beffectively\b|\balmost\b|\bnearly\b|\bpractically\b"
    r"|\bpartially\b|\bsemi\b|\bsort\s+of\b|\bkind\s+of\b|\broughly\b|\bapprox\w*\b"
    r"|\barguably\b|\bpresumably\b|\bostensibly\b|\bsupposedly\b|\ballegedly\b"
    r"|\bsoft\b|\bloosely\b|\bbroadly\b|\bgenerally\b|\btypically\b|\bessentially\b)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Failure type, canonical JSON, seals, strict typing
# ---------------------------------------------------------------------------


class HotReloadTxFailure(ValueError):
    """Typed fail-closed error for PiRoam #2 hot-reload transaction evaluator."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"[{code}] {message}")


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, payload: Mapping[str, Any], seal_key: str) -> str:
    body = {k: v for k, v in payload.items() if k != seal_key}
    return prefix + _sha256_hex(_canonical_json(body))


def compute_policy_seal(policy: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, policy, "policy_seal")


def compute_inventory_seal(inventory: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, inventory, "inventory_seal")


def compute_plugin_version_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(PLUGIN_VERSION_SEAL_PREFIX, rec, "plugin_version_seal")


def compute_transaction_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(TRANSACTION_SEAL_PREFIX, rec, "tx_seal")


def compute_consent_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(CONSENT_SEAL_PREFIX, rec, "consent_seal")


def compute_surface_state_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(SURFACE_STATE_SEAL_PREFIX, rec, "surface_state_seal")


def compute_state_object_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(STATE_OBJECT_SEAL_PREFIX, rec, "state_object_seal")


def compute_inflight_call_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(INFLIGHT_CALL_SEAL_PREFIX, rec, "inflight_call_seal")


def compute_session_state_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(SESSION_STATE_SEAL_PREFIX, rec, "session_state_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise HotReloadTxFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if val < min_val or val > max_val:
        raise HotReloadTxFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise HotReloadTxFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise HotReloadTxFailure("type_error", f"{field} must be strict str")
    s = val.strip()
    if not allow_empty and not s:
        raise HotReloadTxFailure("empty_field", f"{field} must be non-empty")
    return s


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if not math.isfinite(obj):
            raise HotReloadTxFailure("out_of_bounds", f"Non-finite float at {path}")
        return
    if type(obj) is int and abs(obj) > 10**18:
        raise HotReloadTxFailure("out_of_bounds", f"Huge integer at {path}")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise HotReloadTxFailure("type_error", f"Non-string key at {path}")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    m = _ISO_UTC_RE.match(s)
    if not m:
        raise HotReloadTxFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC (YYYY-MM-DDTHH:MM:SSZ)")
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7)
    micro = int(frac.ljust(6, "0")) if frac else 0
    try:
        return datetime(year, month, day, hour, minute, second, micro, tzinfo=timezone.utc)
    except ValueError as exc:
        raise HotReloadTxFailure("invalid_timestamp", f"{field} invalid calendar datetime: {exc}") from exc


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise HotReloadTxFailure("missing_digest", f"{field} must be sha256:<64 hex>")
    s = _require_strict_str(val, field)
    m = _DIGEST_RE.match(s)
    if not m:
        raise HotReloadTxFailure("invalid_digest", f"{field} must be sha256:<64 hex>")
    # Meaning-preserving transform: canonical lowercase hex
    return "sha256:" + m.group(1).lower()


def _parse_semver(val: Any, field: str) -> tuple[str, tuple[int, int, int]]:
    s = _require_strict_str(val, field)
    m = _SEMVER_RE.match(s)
    if not m:
        raise HotReloadTxFailure("invalid_version", f"{field} must be semver (e.g. 1.2.0 or v1.2)")
    major, minor = int(m.group(1)), int(m.group(2))
    patch = int(m.group(3)) if m.group(3) is not None else 0
    return f"{major}.{minor}.{patch}", (major, minor, patch)


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    if type(val) is not str:
        raise HotReloadTxFailure("type_error", f"{field} must be str or null")
    s = val.strip()
    if not s:
        return None, False
    if _shared_scan_secret_shapes(s):
        redactions.append({"field": field, "reason": "secret_shape_redacted"})
        return REDACTED_IDENTIFIER_LABEL, True
    safe, redacted = _shared_redact_identifier_label(s)
    if redacted:
        redactions.append({"field": field, "reason": "identifier_shape_redacted"})
        return safe or REDACTED_IDENTIFIER_LABEL, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    s = _require_strict_str(val, field)
    if _shared_scan_secret_shapes(s):
        redactions.append({"field": field, "reason": "secret_shape_in_id"})
        raise HotReloadTxFailure("secret_in_identifier", f"Secret shape rejected in {field}")
    if contains_identifier_label(s) and not _BENIGN_SERVICE_ID_RE.match(s):
        redactions.append({"field": field, "reason": "identifier_shape_in_id"})
        raise HotReloadTxFailure("identifier_leak", f"Identifier/PII shape rejected in {field}")
    if _pg_is_degenerate_text(s):
        raise HotReloadTxFailure("degenerate_id", f"Degenerate placeholder rejected in {field}")
    if not _ID_RE.match(s):
        raise HotReloadTxFailure("invalid_id", f"Invalid ID syntax in {field}")
    return s


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    expected = expected_fn(rec)
    if supplied is None:
        raise HotReloadTxFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    if type(supplied) is not str or supplied != expected:
        raise HotReloadTxFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
    return expected


def _normalize_enum_closed(
    raw: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    """Return ``(canonical_value_or_unknown, is_unknown_or_ambiguous)``."""
    if raw is None:
        return "unknown", True
    s = _require_strict_str(raw, field)
    d_parts, enc_det, unk_enc = decode_obfuscated_variants(s)
    if enc_det or unk_enc:
        return "unknown", True
    for cand in [s] + d_parts:
        if _HEDGE_TOKEN_RE.search(cand):
            return "unknown", True
    nt = _norm_token(s)
    if aliases and nt in aliases:
        canon = aliases[nt]
        return canon, canon == "unknown"
    if nt in allowed:
        return nt, nt == "unknown"
    return "unknown", True


def _check_label_polarity(raw_lbl: str) -> tuple[str, str]:
    """Closed-set polarity check shared with ``record_binding_guard``."""
    strict_err = _check_declared_label_strict(
        raw_lbl,
        allow_slug_id=False,
        extra_allowed_tokens=_HRT_LABEL_ALLOWED_TOKENS,
    )
    if strict_err is None:
        return "clean", "closed_set_affirmed"
    sev, rsn = strict_err
    if sev == "block":
        return "contradict", rsn
    return "unknown", rsn


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if raw_lbl is None:
        return False
    nt = _norm_token(raw_lbl)
    if nt in AFFIRMED_FAVOURABLE_LABELS:
        return True
    if any(
        tok in nt
        for tok in (
            "reloaded_complete",
            "uniformly_reloaded",
            "fully_reloaded",
            "all_reloaded",
            "state_preserved",
            "zero_loss",
            "rollback_complete",
            "reload_noop",
            "clean_swap",
        )
    ):
        if not any(neg in nt for neg in ("not_", "no_", "unverified", "partial", "incomplete", "blocked", "failed")):
            return True
    return False


def _audit_declared_labels_recursive(
    obj: Any,
    path: str,
    *,
    redactions: list[dict[str, str]],
    block_reasons: list[str],
    unknown_reasons: list[str],
) -> bool:
    """Recursively bind EVERY ``declared_label`` at any depth/record type."""
    polarity_unknown = False
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            sub_path = f"{path}.{k}"
            if k == "declared_label" and v is not None:
                safe_v, redacted = _sanitize_text_field(v, sub_path, redactions)
                if redacted:
                    block_reasons.append(f"identifier_or_secret_in_declared_label:{sub_path}")
                elif safe_v is not None:
                    pcls, prsn = _check_label_polarity(safe_v)
                    if pcls == "contradict":
                        block_reasons.append(f"{sub_path}:{prsn}")
                    elif pcls == "unknown":
                        polarity_unknown = True
                        unknown_reasons.append(f"{sub_path}:{prsn}")
            else:
                if _audit_declared_labels_recursive(
                    v,
                    sub_path,
                    redactions=redactions,
                    block_reasons=block_reasons,
                    unknown_reasons=unknown_reasons,
                ):
                    polarity_unknown = True
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            if _audit_declared_labels_recursive(
                item,
                f"{path}[{idx}]",
                redactions=redactions,
                block_reasons=block_reasons,
                unknown_reasons=unknown_reasons,
            ):
                polarity_unknown = True
    return polarity_unknown


# ---------------------------------------------------------------------------
# Policy validation (fail-closed floors)
# ---------------------------------------------------------------------------


def validate_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise HotReloadTxFailure("type_error", "policy must be a mapping or null")
    _reject_float_nan_anywhere(raw_policy, "policy")
    unknown = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise HotReloadTxFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    if "schema" in raw_policy and raw_policy["schema"] != POLICY_SCHEMA:
        raise HotReloadTxFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")

    pol = dict(DEFAULT_POLICY)
    for bkey in (
        "require_plan_bound_consent",
        "require_atomic_swap",
        "require_valid_seals",
        "block_access_widening_without_consent",
        "block_contract_downgrade",
        "block_same_version_digest_change",
        "block_cross_version_inflight_mismatch",
    ):
        if bkey in raw_policy:
            val = _require_strict_bool(raw_policy[bkey], f"policy.{bkey}")
            if not val:
                raise HotReloadTxFailure("policy_weakened", f"policy.{bkey} cannot be weakened to false")
            pol[bkey] = True

    if "allow_unknown_keys" in raw_policy:
        val = _require_strict_bool(raw_policy["allow_unknown_keys"], "policy.allow_unknown_keys")
        if val:
            raise HotReloadTxFailure("policy_weakened", "policy.allow_unknown_keys cannot be true")
        pol["allow_unknown_keys"] = False

    for ikey, cap in (
        ("max_surfaces", _MAX_HARD_LIMIT),
        ("max_state_objects", _MAX_HARD_LIMIT),
        ("max_inflight_calls", _MAX_HARD_LIMIT),
        ("max_sessions", _MAX_HARD_LIMIT),
        ("max_capabilities", _MAX_HARD_LIMIT),
        ("max_bytes", 50_000_000),
    ):
        if ikey in raw_policy:
            pol[ikey] = _require_strict_int(raw_policy[ikey], f"policy.{ikey}", min_val=_MIN_FLOOR, max_val=cap)

    return pol, compute_policy_seal(pol)


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _normalize_cap_list(raw: Any, field: str, max_items: int, redactions: list[dict[str, str]]) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise HotReloadTxFailure("type_error", f"{field} must be sequence or null")
    if len(raw) > max_items:
        raise HotReloadTxFailure("out_of_bounds", f"{field} exceeds limit={max_items}")
    out: set[str] = set()
    for idx, item in enumerate(raw):
        out.add(_validate_id(item, f"{field}[{idx}]", redactions).lower())
    return sorted(out)


def _normalize_plugin_version(
    raw: Mapping[str, Any] | None,
    field: str,
    *,
    max_caps: int,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise HotReloadTxFailure("type_error", f"{field} must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_PLUGIN_VERSION_KEYS)
    if unk:
        raise HotReloadTxFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    if raw.get("schema") != PLUGIN_VERSION_SCHEMA:
        raise HotReloadTxFailure("schema_mismatch", f"{field}.schema must be {PLUGIN_VERSION_SCHEMA}")
    _check_seal(raw, "plugin_version_seal", compute_plugin_version_seal, field, 0)
    pid = _validate_id(raw.get("plugin_id"), f"{field}.plugin_id", redactions)
    alias_raw = raw.get("plugin_alias")
    alias = _validate_id(alias_raw, f"{field}.plugin_alias", redactions) if alias_raw is not None else None
    ver_str, ver_tup = _parse_semver(raw.get("version"), f"{field}.version")
    cver_str, cver_tup = _parse_semver(raw.get("contract_version"), f"{field}.contract_version")
    digest = _normalize_digest(raw.get("digest"), f"{field}.digest")
    state_digest = _normalize_digest(raw.get("state_digest"), f"{field}.state_digest", allow_null=True)
    prov, prov_unk = _normalize_enum_closed(
        raw.get("source_provenance"),
        f"{field}.source_provenance",
        SOURCE_PROVENANCE_KINDS,
        _PROVENANCE_ALIASES,
    )
    decl_rnc_raw = raw.get("reserved_name_collision")
    decl_rnc = _require_strict_bool(decl_rnc_raw, f"{field}.reserved_name_collision") if decl_rnc_raw is not None else None
    shape_rnc = (pid.lower() in RESERVED_PLUGIN_NAMES) or (alias is not None and alias.lower() in RESERVED_PLUGIN_NAMES)
    ticks = _normalize_cap_list(raw.get("ticks"), f"{field}.ticks", max_caps, redactions)
    tools = _normalize_cap_list(raw.get("tools"), f"{field}.tools", max_caps, redactions)
    machines = _normalize_cap_list(raw.get("machines"), f"{field}.machines", max_caps, redactions)
    lbl, _ = _sanitize_text_field(raw.get("declared_label"), f"{field}.declared_label", redactions)
    return {
        "plugin_id": pid,
        "plugin_alias": alias,
        "version": ver_str,
        "version_tuple": ver_tup,
        "contract_version": cver_str,
        "contract_version_tuple": cver_tup,
        "digest": digest,
        "state_digest": state_digest,
        "source_provenance": prov,
        "provenance_unknown": prov_unk,
        "reserved_name_collision_shape": shape_rnc,
        "reserved_name_collision_declared": decl_rnc,
        "ticks": ticks,
        "tools": tools,
        "machines": machines,
        "declared_label": lbl,
    }


def _normalize_transaction(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, Any] | None, str | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, Mapping):
        raise HotReloadTxFailure("type_error", "transaction must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_TRANSACTION_KEYS)
    if unk:
        raise HotReloadTxFailure("unknown_key", f"Unknown key(s) in transaction: {unk}")
    if raw.get("schema") != TRANSACTION_SCHEMA:
        raise HotReloadTxFailure("schema_mismatch", f"transaction.schema must be {TRANSACTION_SCHEMA}")
    tx_seal = _check_seal(raw, "tx_seal", compute_transaction_seal, "transaction", 0)
    tx_id = _validate_id(raw.get("tx_id"), "transaction.tx_id", redactions)
    tx_kind, kind_unk = _normalize_enum_closed(raw.get("tx_kind"), "transaction.tx_kind", TX_KINDS)
    tx_phase, phase_unk = _normalize_enum_closed(raw.get("tx_phase"), "transaction.tx_phase", TX_PHASES)
    pid = _validate_id(raw.get("plugin_id"), "transaction.plugin_id", redactions)
    old_d = _normalize_digest(raw.get("old_digest"), "transaction.old_digest")
    new_d = _normalize_digest(raw.get("new_digest"), "transaction.new_digest")
    old_cv, old_cv_t = _parse_semver(raw.get("old_contract_version"), "transaction.old_contract_version")
    new_cv, new_cv_t = _parse_semver(raw.get("new_contract_version"), "transaction.new_contract_version")
    started = _parse_iso_utc(raw.get("started_at_utc"), "transaction.started_at_utc")
    finished = _parse_iso_utc(raw.get("finished_at_utc"), "transaction.finished_at_utc") if raw.get("finished_at_utc") is not None else None
    g_surf = _require_strict_str(raw.get("surface"), "transaction.surface")
    g_fleet = _validate_id(raw.get("fleet_id"), "transaction.fleet_id", redactions) if raw.get("fleet_id") is not None else None
    prior_tx_id = _validate_id(raw.get("prior_tx_id"), "transaction.prior_tx_id", redactions) if raw.get("prior_tx_id") is not None else None
    prior_tx_kind_raw = raw.get("prior_tx_kind")
    prior_tx_kind, prior_kind_unk = _normalize_enum_closed(prior_tx_kind_raw, "transaction.prior_tx_kind", TX_KINDS) if prior_tx_kind_raw is not None else (None, False)
    prior_applied_d = _normalize_digest(raw.get("prior_applied_digest"), "transaction.prior_applied_digest", allow_null=True)
    prior_payload_d = _normalize_digest(raw.get("prior_payload_digest"), "transaction.prior_payload_digest", allow_null=True)
    payload_d = _normalize_digest(raw.get("payload_digest"), "transaction.payload_digest", allow_null=True)
    rb_depth_raw = raw.get("rollback_depth")
    rb_depth = _require_strict_int(rb_depth_raw, "transaction.rollback_depth", min_val=0, max_val=64) if rb_depth_raw is not None else 0
    rest_cd = _normalize_digest(raw.get("restored_contract_digest"), "transaction.restored_contract_digest", allow_null=True)
    rest_sd = _normalize_digest(raw.get("restored_state_digest"), "transaction.restored_state_digest", allow_null=True)
    exp_cd = _normalize_digest(raw.get("expected_contract_digest"), "transaction.expected_contract_digest", allow_null=True)
    exp_sd = _normalize_digest(raw.get("expected_state_digest"), "transaction.expected_state_digest", allow_null=True)
    base_only = _require_strict_bool(raw.get("base_only_or_disable_all"), "transaction.base_only_or_disable_all") if raw.get("base_only_or_disable_all") is not None else False
    wid_decl = _require_strict_bool(raw.get("widening_declared"), "transaction.widening_declared") if raw.get("widening_declared") is not None else None
    decl_unif = _require_strict_bool(raw.get("declared_uniformly_reloaded"), "transaction.declared_uniformly_reloaded") if raw.get("declared_uniformly_reloaded") is not None else None
    decl_pres = _require_strict_bool(raw.get("declared_state_preserved"), "transaction.declared_state_preserved") if raw.get("declared_state_preserved") is not None else None
    lbl, _ = _sanitize_text_field(raw.get("declared_label"), "transaction.declared_label", redactions)
    return (
        {
            "tx_id": tx_id,
            "tx_kind": tx_kind,
            "tx_kind_unknown": kind_unk,
            "tx_phase": tx_phase,
            "tx_phase_unknown": phase_unk,
            "plugin_id": pid,
            "old_digest": old_d,
            "new_digest": new_d,
            "old_contract_version": old_cv,
            "old_contract_version_tuple": old_cv_t,
            "new_contract_version": new_cv,
            "new_contract_version_tuple": new_cv_t,
            "started_at_utc": started,
            "finished_at_utc": finished,
            "surface": g_surf,
            "fleet_id": g_fleet,
            "prior_tx_id": prior_tx_id,
            "prior_tx_kind": prior_tx_kind,
            "prior_tx_kind_unknown": prior_kind_unk,
            "prior_applied_digest": prior_applied_d,
            "prior_payload_digest": prior_payload_d,
            "payload_digest": payload_d,
            "rollback_depth": rb_depth,
            "restored_contract_digest": rest_cd,
            "restored_state_digest": rest_sd,
            "expected_contract_digest": exp_cd,
            "expected_state_digest": exp_sd,
            "base_only_or_disable_all": base_only,
            "widening_declared": wid_decl,
            "declared_uniformly_reloaded": decl_unif,
            "declared_state_preserved": decl_pres,
            "declared_label": lbl,
        },
        tx_seal,
    )


def _normalize_consent(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise HotReloadTxFailure("type_error", "consent must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_CONSENT_KEYS)
    if unk:
        raise HotReloadTxFailure("unknown_key", f"Unknown key(s) in consent: {unk}")
    if raw.get("schema") != CONSENT_SCHEMA:
        raise HotReloadTxFailure("schema_mismatch", f"consent.schema must be {CONSENT_SCHEMA}")
    _check_seal(raw, "consent_seal", compute_consent_seal, "consent", 0)
    cid = _validate_id(raw.get("consent_id"), "consent.consent_id", redactions)
    pid = _validate_id(raw.get("plugin_id"), "consent.plugin_id", redactions)
    tk, tk_unk = _normalize_enum_closed(raw.get("tx_kind"), "consent.tx_kind", TX_KINDS)
    bd = _normalize_digest(raw.get("bound_digest"), "consent.bound_digest")
    approver = _validate_id(raw.get("approver_id"), "consent.approver_id", redactions)
    approved_at = _parse_iso_utc(raw.get("approved_at_utc"), "consent.approved_at_utc")
    expires_at = _parse_iso_utc(raw.get("expires_at_utc"), "consent.expires_at_utc")
    surf = _require_strict_str(raw.get("surface"), "consent.surface")
    fleet = _validate_id(raw.get("fleet_id"), "consent.fleet_id", redactions) if raw.get("fleet_id") is not None else None
    app_wid = _require_strict_bool(raw.get("approves_access_widening"), "consent.approves_access_widening")
    lbl, _ = _sanitize_text_field(raw.get("declared_label"), "consent.declared_label", redactions)
    return {
        "consent_id": cid,
        "plugin_id": pid,
        "tx_kind": tk,
        "tx_kind_unknown": tk_unk,
        "bound_digest": bd,
        "approver_id": approver,
        "approved_at_utc": approved_at,
        "expires_at_utc": expires_at,
        "surface": surf,
        "fleet_id": fleet,
        "approves_access_widening": app_wid,
        "declared_label": lbl,
    }


def _normalize_surface_states(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise HotReloadTxFailure("type_error", "surface_states must be sequence or null")
    if len(raw_list) > max_items:
        raise HotReloadTxFailure("out_of_bounds", f"surface_states exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise HotReloadTxFailure("type_error", f"surface_states[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SURFACE_STATE_KEYS)
        if unk:
            raise HotReloadTxFailure("unknown_key", f"Unknown key(s) in surface_states[{idx}]: {unk}")
        if raw.get("schema") != SURFACE_STATE_SCHEMA:
            raise HotReloadTxFailure("schema_mismatch", f"surface_states[{idx}].schema must be {SURFACE_STATE_SCHEMA}")
        _check_seal(raw, "surface_state_seal", compute_surface_state_seal, "surface_states", idx)
        sid = _validate_id(raw.get("surface_id"), f"surface_states[{idx}].surface_id", redactions)
        sver, sver_unk = _normalize_enum_closed(
            raw.get("serving_version"),
            f"surface_states[{idx}].serving_version",
            VERSION_SLOTS,
            _VERSION_SLOT_ALIASES,
        )
        sdig = _normalize_digest(raw.get("serving_digest"), f"surface_states[{idx}].serving_digest", allow_null=True)
        phase, phase_unk = _normalize_enum_closed(
            raw.get("applied_phase"),
            f"surface_states[{idx}].applied_phase",
            TX_PHASES,
        )
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"surface_states[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"surface_states[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if sid.lower() in {k.lower() for k in out}:
            dups.append(f"surface:{sid}")
            continue
        out[sid] = {
            "surface_id": sid,
            "serving_version": sver,
            "serving_version_unknown": sver_unk,
            "serving_digest": sdig,
            "applied_phase": phase,
            "applied_phase_unknown": phase_unk,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_state_objects(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise HotReloadTxFailure("type_error", "state_objects must be sequence or null")
    if len(raw_list) > max_items:
        raise HotReloadTxFailure("out_of_bounds", f"state_objects exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise HotReloadTxFailure("type_error", f"state_objects[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_STATE_OBJECT_KEYS)
        if unk:
            raise HotReloadTxFailure("unknown_key", f"Unknown key(s) in state_objects[{idx}]: {unk}")
        if raw.get("schema") != STATE_OBJECT_SCHEMA:
            raise HotReloadTxFailure("schema_mismatch", f"state_objects[{idx}].schema must be {STATE_OBJECT_SCHEMA}")
        _check_seal(raw, "state_object_seal", compute_state_object_seal, "state_objects", idx)
        oid = _validate_id(raw.get("object_id"), f"state_objects[{idx}].object_id", redactions)
        disp, disp_unk = _normalize_enum_closed(
            raw.get("disposition"),
            f"state_objects[{idx}].disposition",
            STATE_DISPOSITIONS,
        )
        dig_b = _normalize_digest(raw.get("state_digest_before"), f"state_objects[{idx}].state_digest_before", allow_null=True)
        dig_a = _normalize_digest(raw.get("state_digest_after"), f"state_objects[{idx}].state_digest_after", allow_null=True)
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"state_objects[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"state_objects[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if oid.lower() in {k.lower() for k in out}:
            dups.append(f"state:{oid}")
            continue
        out[oid] = {
            "object_id": oid,
            "disposition": disp,
            "disposition_unknown": disp_unk,
            "state_digest_before": dig_b,
            "state_digest_after": dig_a,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_inflight_calls(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise HotReloadTxFailure("type_error", "inflight_calls must be sequence or null")
    if len(raw_list) > max_items:
        raise HotReloadTxFailure("out_of_bounds", f"inflight_calls exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise HotReloadTxFailure("type_error", f"inflight_calls[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_INFLIGHT_CALL_KEYS)
        if unk:
            raise HotReloadTxFailure("unknown_key", f"Unknown key(s) in inflight_calls[{idx}]: {unk}")
        if raw.get("schema") != INFLIGHT_CALL_SCHEMA:
            raise HotReloadTxFailure("schema_mismatch", f"inflight_calls[{idx}].schema must be {INFLIGHT_CALL_SCHEMA}")
        _check_seal(raw, "inflight_call_seal", compute_inflight_call_seal, "inflight_calls", idx)
        cid = _validate_id(raw.get("call_id"), f"inflight_calls[{idx}].call_id", redactions)
        sid = _validate_id(raw.get("session_id"), f"inflight_calls[{idx}].session_id", redactions)
        disp, disp_unk = _normalize_enum_closed(
            raw.get("disposition"),
            f"inflight_calls[{idx}].disposition",
            INFLIGHT_DISPOSITIONS,
        )
        st_v, _ = _normalize_enum_closed(raw.get("started_version"), f"inflight_calls[{idx}].started_version", VERSION_SLOTS, _VERSION_SLOT_ALIASES)
        ar_v, _ = _normalize_enum_closed(raw.get("args_version"), f"inflight_calls[{idx}].args_version", VERSION_SLOTS, _VERSION_SLOT_ALIASES)
        fi_v, _ = _normalize_enum_closed(raw.get("finished_version"), f"inflight_calls[{idx}].finished_version", VERSION_SLOTS, _VERSION_SLOT_ALIASES)
        sv_v, _ = _normalize_enum_closed(raw.get("serving_version"), f"inflight_calls[{idx}].serving_version", VERSION_SLOTS, _VERSION_SLOT_ALIASES)
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"inflight_calls[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"inflight_calls[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if cid.lower() in {k.lower() for k in out}:
            dups.append(f"call:{cid}")
            continue
        out[cid] = {
            "call_id": cid,
            "session_id": sid,
            "disposition": disp,
            "disposition_unknown": disp_unk,
            "started_version": st_v,
            "args_version": ar_v,
            "finished_version": fi_v,
            "serving_version": sv_v,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_sessions(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise HotReloadTxFailure("type_error", "sessions must be sequence or null")
    if len(raw_list) > max_items:
        raise HotReloadTxFailure("out_of_bounds", f"sessions exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise HotReloadTxFailure("type_error", f"sessions[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SESSION_STATE_KEYS)
        if unk:
            raise HotReloadTxFailure("unknown_key", f"Unknown key(s) in sessions[{idx}]: {unk}")
        if raw.get("schema") != SESSION_STATE_SCHEMA:
            raise HotReloadTxFailure("schema_mismatch", f"sessions[{idx}].schema must be {SESSION_STATE_SCHEMA}")
        _check_seal(raw, "session_state_seal", compute_session_state_seal, "sessions", idx)
        sid = _validate_id(raw.get("session_id"), f"sessions[{idx}].session_id", redactions)
        sver, sver_unk = _normalize_enum_closed(
            raw.get("serving_version"),
            f"sessions[{idx}].serving_version",
            VERSION_SLOTS,
            _VERSION_SLOT_ALIASES,
        )
        sdig = _normalize_digest(raw.get("serving_digest"), f"sessions[{idx}].serving_digest", allow_null=True)
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"sessions[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"sessions[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if sid.lower() in {k.lower() for k in out}:
            dups.append(f"session:{sid}")
            continue
        out[sid] = {
            "session_id": sid,
            "serving_version": sver,
            "serving_version_unknown": sver_unk,
            "serving_digest": sdig,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


# ---------------------------------------------------------------------------
# Inventory reconciliation
# ---------------------------------------------------------------------------


def _reconcile_inventory(
    *,
    inventory: Mapping[str, Any] | None,
    reference_inventory: Mapping[str, Any] | None,
    plugin_ids_present: set[str],
    surface_states: Mapping[str, Mapping[str, Any]],
    state_objects: Mapping[str, Mapping[str, Any]],
    inflight_calls: Mapping[str, Mapping[str, Any]],
    sessions: Mapping[str, Mapping[str, Any]],
    declared_scope: str | None,
    redactions: list[dict[str, str]],
) -> tuple[str | None, list[str], list[str], list[str], list[str]]:
    unknown_r: list[str] = []
    block_r: list[str] = []
    out_of_inv: list[str] = []
    contradictions: list[str] = []

    if inventory is None:
        unknown_r.append("absent_inventory")
        if isinstance(declared_scope, str) and is_fleet_whole_scope(declared_scope) and not surface_states:
            unknown_r.append("whole_scope_label_with_zero_denominator")
        return None, unknown_r, block_r, out_of_inv, contradictions
    if not isinstance(inventory, Mapping):
        raise HotReloadTxFailure("type_error", "inventory must be mapping or null")
    unk_keys = sorted(set(inventory.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk_keys:
        raise HotReloadTxFailure("unknown_key", f"Unknown inventory key(s): {unk_keys}")
    if inventory.get("schema") != INVENTORY_SCHEMA:
        raise HotReloadTxFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    inv_seal = _check_seal(inventory, "inventory_seal", compute_inventory_seal, "inventory", 0)

    count_checks = (
        ("declared_surface_count", len(surface_states), True),
        ("declared_state_object_count", len(state_objects), False),
        ("declared_inflight_call_count", len(inflight_calls), False),
        ("declared_session_count", len(sessions), False),
    )
    for field, actual, zero_unknown in count_checks:
        val = inventory.get(field)
        if val is None:
            unknown_r.append(f"absent_{field}")
            continue
        decl = _require_strict_int(val, f"inventory.{field}", min_val=0)
        if decl == 0 and zero_unknown:
            unknown_r.append(f"zero_denominator_{field}")
        if decl != actual:
            contradictions.append(f"inventory_count_mismatch:{field}:declared={decl}:present={actual}")
            if decl > actual:
                unknown_r.append(f"incomplete_{field}")
            else:
                block_r.append(f"excess_undeclared_{field}")

    id_set_checks = (
        ("declared_surface_ids", set(surface_states.keys())),
        ("declared_state_object_ids", set(state_objects.keys())),
        ("declared_inflight_call_ids", set(inflight_calls.keys())),
        ("declared_session_ids", set(sessions.keys())),
        ("declared_plugin_ids", plugin_ids_present),
    )
    for field, actual_set in id_set_checks:
        raw_ids = inventory.get(field)
        if raw_ids is None:
            unknown_r.append(f"absent_{field}")
            continue
        if isinstance(raw_ids, (str, bytes)) or not isinstance(raw_ids, Sequence):
            raise HotReloadTxFailure("type_error", f"inventory.{field} must be sequence or null")
        decl_set = {_validate_id(x, f"inventory.{field}[{i}]", redactions) for i, x in enumerate(raw_ids)}
        missing_ids = sorted(decl_set - actual_set)
        extra_ids = sorted(actual_set - decl_set)
        if missing_ids:
            unknown_r.append(f"missing_inventory_items:{field}:{len(missing_ids)}")
        if extra_ids:
            for eid in extra_ids:
                out_of_inv.append(f"{field}:{eid}")
            block_r.append(f"out_of_inventory_items:{field}:{len(extra_ids)}")

    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise HotReloadTxFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REF_INVENTORY_KEYS)
        if unk_ref:
            raise HotReloadTxFailure("unknown_key", f"Unknown reference_inventory key(s): {unk_ref}")
        for rfield, actual_set in (
            ("surface_ids", set(surface_states.keys())),
            ("state_object_ids", set(state_objects.keys())),
            ("inflight_call_ids", set(inflight_calls.keys())),
            ("session_ids", set(sessions.keys())),
            ("plugin_ids", plugin_ids_present),
        ):
            rvals = reference_inventory.get(rfield)
            if rvals is None:
                continue
            if isinstance(rvals, (str, bytes)) or not isinstance(rvals, Sequence):
                raise HotReloadTxFailure("type_error", f"reference_inventory.{rfield} must be sequence")
            ref_set = {str(x).strip() for x in rvals}
            dropped = sorted(ref_set - actual_set)
            if dropped:
                block_r.append(f"inventory_weakened_refused:{rfield}:dropped={len(dropped)}")

    eff_scope = declared_scope or inventory.get("declared_scope")
    if isinstance(eff_scope, str) and is_fleet_whole_scope(eff_scope):
        if not surface_states:
            unknown_r.append("whole_scope_label_with_zero_denominator")
        elif reference_inventory is not None:
            for rfield, actual_set in (
                ("surface_ids", set(surface_states.keys())),
                ("state_object_ids", set(state_objects.keys())),
                ("inflight_call_ids", set(inflight_calls.keys())),
                ("session_ids", set(sessions.keys())),
            ):
                if set(reference_inventory.get(rfield) or ()) > actual_set:
                    block_r.append("subset_presented_as_whole_scope_refused")
                    break

    return inv_seal, unknown_r, block_r, sorted(out_of_inv), contradictions


def _summarize_version_slots(items: Sequence[Mapping[str, Any]], key: str = "serving_version") -> dict[str, Any]:
    old_c = sum(1 for x in items if x.get(key) == "old_version")
    new_c = sum(1 for x in items if x.get(key) == "new_version")
    unk_c = len(items) - old_c - new_c
    total = len(items)
    return {
        "old_version": old_c,
        "new_version": new_c,
        "unknown": unk_c,
        "total": total,
        "reconciled": (old_c + new_c + unk_c) == total,
    }


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_hot_reload_tx(
    *,
    tx_run_id: str,
    surface: str = "generic_fixture",
    node_id: str = "hrtx-default",
    fleet_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    old_version: Mapping[str, Any] | None = None,
    new_version: Mapping[str, Any] | None = None,
    transaction: Mapping[str, Any] | None = None,
    consent: Mapping[str, Any] | None = None,
    surface_states: Sequence[Mapping[str, Any]] | None = None,
    state_objects: Sequence[Mapping[str, Any]] | None = None,
    inflight_calls: Sequence[Mapping[str, Any]] | None = None,
    sessions: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate offline hot-reload self-modification transaction."""
    redactions: list[dict[str, str]] = []
    run_id = _validate_id(tx_run_id, "tx_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise HotReloadTxFailure("invalid_surface", f"Unknown surface: {surf}")
    nid_root = _validate_id(node_id, "node_id", redactions)
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else None
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else datetime(2026, 12, 30, 0, 0, 0, tzinfo=timezone.utc)
    as_of_str = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    eff_policy, policy_seal = validate_policy(policy)
    safe_lbl, lbl_redacted = _sanitize_text_field(declared_label, "declared_label", redactions)
    safe_scope, _ = _sanitize_text_field(declared_scope, "declared_scope", redactions)

    for name, obj in (
        ("inventory", inventory),
        ("old_version", old_version),
        ("new_version", new_version),
        ("transaction", transaction),
        ("consent", consent),
        ("surface_states", surface_states),
        ("state_objects", state_objects),
        ("inflight_calls", inflight_calls),
        ("sessions", sessions),
    ):
        _reject_float_nan_anywhere(obj, name)

    old_pv = _normalize_plugin_version(old_version, "old_version", max_caps=eff_policy["max_capabilities"], redactions=redactions)
    new_pv = _normalize_plugin_version(new_version, "new_version", max_caps=eff_policy["max_capabilities"], redactions=redactions)
    tx, tx_seal = _normalize_transaction(transaction, redactions)
    cs = _normalize_consent(consent, redactions)
    norm_surfaces, dup_s = _normalize_surface_states(surface_states, max_items=eff_policy["max_surfaces"], redactions=redactions)
    norm_states, dup_st = _normalize_state_objects(state_objects, max_items=eff_policy["max_state_objects"], redactions=redactions)
    norm_calls, dup_c = _normalize_inflight_calls(inflight_calls, max_items=eff_policy["max_inflight_calls"], redactions=redactions)
    norm_sessions, dup_ss = _normalize_sessions(sessions, max_items=eff_policy["max_sessions"], redactions=redactions)
    duplicate_items = sorted(set(dup_s + dup_st + dup_c + dup_ss))

    plugin_ids_present = {
        pid
        for pid in (
            old_pv["plugin_id"] if old_pv else None,
            new_pv["plugin_id"] if new_pv else None,
            tx["plugin_id"] if tx else None,
        )
        if pid is not None
    }

    inv_seal, inv_unk, inv_blk, out_of_inv, contradictions = _reconcile_inventory(
        inventory=inventory,
        reference_inventory=reference_inventory,
        plugin_ids_present=plugin_ids_present,
        surface_states=norm_surfaces,
        state_objects=norm_states,
        inflight_calls=norm_calls,
        sessions=norm_sessions,
        declared_scope=safe_scope,
        redactions=redactions,
    )

    block_reasons: list[str] = list(inv_blk)
    unknown_reasons: list[str] = list(inv_unk)
    partial_reasons: list[str] = []
    cross_version_mismatches: list[dict[str, Any]] = []
    stale_records: list[str] = []
    polarity_unknown = False

    # Missing core transaction objects -> unknown_incomplete (never fabricated pass)
    if tx is None:
        unknown_reasons.append("absent_transaction")
    if old_pv is None:
        unknown_reasons.append("absent_old_version")
    if new_pv is None:
        unknown_reasons.append("absent_new_version")
    if not norm_surfaces:
        unknown_reasons.append("empty_surface_states")
    if duplicate_items:
        unknown_reasons.append(f"duplicate_items:{len(duplicate_items)}")
    if lbl_redacted:
        block_reasons.append("identifier_or_secret_in_declared_label")

    # Record-level declared_label binding at EVERY level and depth!
    for col_name, col_obj in (
        ("inventory", inventory),
        ("old_version", old_version),
        ("new_version", new_version),
        ("transaction", transaction),
        ("consent", consent),
        ("surface_states", surface_states),
        ("state_objects", state_objects),
        ("inflight_calls", inflight_calls),
        ("sessions", sessions),
    ):
        if _audit_declared_labels_recursive(
            col_obj,
            col_name,
            redactions=redactions,
            block_reasons=block_reasons,
            unknown_reasons=unknown_reasons,
        ):
            polarity_unknown = True

    # Top-level declared_label polarity check
    label_is_fav = _is_favourable_label(safe_lbl)
    if safe_lbl is not None and not lbl_redacted:
        pcls, prsn = _check_label_polarity(safe_lbl)
        if pcls == "unknown":
            polarity_unknown = True
            unknown_reasons.append(prsn)
        elif pcls == "contradict":
            block_reasons.append(prsn)

    # Defaults for report fields when core records are absent
    tx_id = tx["tx_id"] if tx else None
    tx_kind = tx["tx_kind"] if tx else "unknown"
    tx_phase = tx["tx_phase"] if tx else "unknown"
    plugin_id = tx["plugin_id"] if tx else (new_pv["plugin_id"] if new_pv else None)
    old_digest = tx["old_digest"] if tx else (old_pv["digest"] if old_pv else None)
    new_digest = tx["new_digest"] if tx else (new_pv["digest"] if new_pv else None)
    old_cv = tx["old_contract_version"] if tx else (old_pv["contract_version"] if old_pv else None)
    new_cv = tx["new_contract_version"] if tx else (new_pv["contract_version"] if new_pv else None)
    src_prov = new_pv["source_provenance"] if new_pv else "unknown"
    reserved_collision = False

    # Access widening diff
    widening_diff = {
        "added_ticks": [],
        "added_tools": [],
        "added_machines": [],
        "has_widening": False,
        "approved_by_consent": False,
    }
    if old_pv and new_pv:
        added_ticks = sorted(set(new_pv["ticks"]) - set(old_pv["ticks"]))
        added_tools = sorted(set(new_pv["tools"]) - set(old_pv["tools"]))
        added_machines = sorted(set(new_pv["machines"]) - set(old_pv["machines"]))
        has_wid = bool(added_ticks or added_tools or added_machines)
        widening_diff["added_ticks"] = added_ticks
        widening_diff["added_tools"] = added_tools
        widening_diff["added_machines"] = added_machines
        widening_diff["has_widening"] = has_wid
        if new_pv["provenance_unknown"]:
            unknown_reasons.append("unknown_source_provenance")
        if new_pv["reserved_name_collision_shape"] or (new_pv["reserved_name_collision_declared"] is True):
            reserved_collision = True
            block_reasons.append("reserved_name_collision_refused")
        if new_pv["reserved_name_collision_declared"] is False and new_pv["reserved_name_collision_shape"]:
            contradictions.append("reserved_name_collision_flag_contradicts_shape")
        if old_pv["plugin_id"].lower() != new_pv["plugin_id"].lower():
            # Allow explicit plugin_alias match as meaning-preserving rename
            if not (new_pv["plugin_alias"] and new_pv["plugin_alias"].lower() == old_pv["plugin_id"].lower()):
                contradictions.append("plugin_id_mismatch_old_vs_new")

    # Transaction cross-binding, downgrade, same-version-diff-digest, replay
    consent_status = "missing"
    replay_status = "none"
    rollback_recon: dict[str, Any] = {
        "is_rollback": tx_kind == "rollback",
        "rollback_depth": tx["rollback_depth"] if tx else 0,
        "contract_restored": None,
        "state_restored": None,
        "double_rollback": False,
        "rollback_of_rollback": False,
    }

    if tx:
        if tx["tx_kind_unknown"]:
            unknown_reasons.append("unknown_tx_kind")
        if tx["tx_phase_unknown"]:
            unknown_reasons.append("unknown_tx_phase")
        if tx["surface"] != surf:
            block_reasons.append("cross_surface_tx_replay_refused")
        if eff_fleet is not None and tx["fleet_id"] is not None and tx["fleet_id"] != eff_fleet:
            block_reasons.append("cross_fleet_tx_replay_refused")
        if tx["finished_at_utc"] is not None and tx["finished_at_utc"] < tx["started_at_utc"]:
            block_reasons.append("tx_finished_before_started_refused")
        if tx["base_only_or_disable_all"]:
            unknown_reasons.append("base_only_or_disable_all_state")

        if old_pv:
            if tx["old_digest"] != old_pv["digest"]:
                contradictions.append("tx_old_digest_mismatch_plugin_record")
            if tx["old_contract_version_tuple"] != old_pv["contract_version_tuple"]:
                contradictions.append("tx_old_contract_version_mismatch_plugin_record")
        if new_pv:
            if tx["new_digest"] != new_pv["digest"]:
                contradictions.append("tx_new_digest_mismatch_plugin_record")
            if tx["new_contract_version_tuple"] != new_pv["contract_version_tuple"]:
                contradictions.append("tx_new_contract_version_mismatch_plugin_record")
            if tx["widening_declared"] is False and widening_diff["has_widening"]:
                contradictions.append("widening_declared_false_contradicts_diff")

        # Downgrade & same-version-different-digest (on reload transactions)
        if tx_kind == "reload":
            if tx["new_contract_version_tuple"] < tx["old_contract_version_tuple"]:
                block_reasons.append("contract_version_downgrade_refused")
            elif (
                tx["new_contract_version_tuple"] == tx["old_contract_version_tuple"]
                and tx["new_digest"] != tx["old_digest"]
            ):
                block_reasons.append("same_version_different_digest_refused")

        # Replay detection (idempotent no-op vs mutated replay)
        if tx["prior_applied_digest"] is not None:
            if tx["prior_applied_digest"] == tx["new_digest"]:
                if tx["prior_payload_digest"] is not None and tx["payload_digest"] is not None and tx["prior_payload_digest"] != tx["payload_digest"]:
                    replay_status = "mutated_replay_blocked"
                    block_reasons.append("mutated_replay_blocked")
                else:
                    replay_status = "noop_identical_replay"
            elif tx["prior_payload_digest"] is not None and tx["payload_digest"] is not None and tx["prior_payload_digest"] != tx["payload_digest"] and tx["prior_tx_id"] == tx["tx_id"]:
                replay_status = "mutated_replay_blocked"
                block_reasons.append("mutated_replay_blocked")
        elif tx["prior_tx_id"] == tx["tx_id"] and tx["prior_payload_digest"] is not None and tx["payload_digest"] is not None:
            if tx["prior_payload_digest"] != tx["payload_digest"]:
                replay_status = "mutated_replay_blocked"
                block_reasons.append("mutated_replay_blocked")

        # Plan-bound consent validation
        if cs is None:
            consent_status = "missing"
            block_reasons.append("missing_plan_bound_consent_refused")
        else:
            cs_errs: list[str] = []
            if cs["tx_kind_unknown"] or cs["tx_kind"] != tx_kind:
                cs_errs.append("consent_tx_kind_mismatch")
            if cs["plugin_id"].lower() != tx["plugin_id"].lower():
                cs_errs.append("consent_plugin_id_mismatch")
            if cs["bound_digest"] != tx["new_digest"]:
                cs_errs.append("consent_bound_digest_mismatch")
            if cs["surface"] != surf:
                cs_errs.append("consent_cross_surface_refused")
            if eff_fleet is not None and cs["fleet_id"] is not None and cs["fleet_id"] != eff_fleet:
                cs_errs.append("consent_cross_fleet_refused")
            if cs["expires_at_utc"] <= as_of_dt:
                cs_errs.append("consent_expired_refused")
            if cs["approved_at_utc"] > as_of_dt:
                cs_errs.append("consent_future_dated_refused")
            if cs["expires_at_utc"] <= cs["approved_at_utc"]:
                cs_errs.append("consent_window_invalid")
            if cs_errs:
                consent_status = "invalid"
                block_reasons.extend(cs_errs)
            else:
                consent_status = "valid_bound"
                widening_diff["approved_by_consent"] = cs["approves_access_widening"]

        if widening_diff["has_widening"] and not widening_diff["approved_by_consent"]:
            block_reasons.append("access_widening_without_consent_refused")

        # Rollback reconciliation
        if tx_kind == "rollback":
            if tx["rollback_depth"] >= 2 or tx["prior_tx_kind"] == "rollback":
                rollback_recon["double_rollback"] = True
                rollback_recon["rollback_of_rollback"] = tx["prior_tx_kind"] == "rollback"
                if tx["rollback_depth"] > 2:
                    contradictions.append("rollback_depth_exceeds_reconciled_chain")
            exp_cd = tx["expected_contract_digest"] or tx["new_digest"]
            exp_sd = tx["expected_state_digest"] or (new_pv["state_digest"] if new_pv else None)
            c_rest = (tx["restored_contract_digest"] == exp_cd) if (tx["restored_contract_digest"] and exp_cd) else None
            s_rest = (tx["restored_state_digest"] == exp_sd) if (tx["restored_state_digest"] and exp_sd) else None
            rollback_recon["contract_restored"] = c_rest
            rollback_recon["state_restored"] = s_rest
            if c_rest is True and s_rest is False:
                partial_reasons.append("partial_rollback_contract_only_state_mismatch")
            elif c_rest is False and s_rest is True:
                partial_reasons.append("partial_rollback_state_only_contract_mismatch")
            elif c_rest is False and s_rest is False:
                block_reasons.append("rollback_restoration_failed")
            elif c_rest is None or s_rest is None:
                unknown_reasons.append("rollback_restoration_digest_missing")

    # Surface states reconciliation, atomicity & stale-record detection
    for sid, srec in sorted(norm_surfaces.items()):
        if tx and srec["declared_current"] and srec["recorded_at_utc"] < tx["started_at_utc"]:
            stale_records.append(f"surface:{sid}")
            block_reasons.append("stale_pre_reload_record_refused")
        if srec["serving_version_unknown"] or srec["applied_phase_unknown"]:
            unknown_reasons.append(f"unknown_surface_state:{sid}")
        if srec["serving_digest"] is not None and tx:
            if srec["serving_version"] == "new_version" and srec["serving_digest"] != tx["new_digest"]:
                contradictions.append(f"surface_digest_version_contradiction:{sid}")
            elif srec["serving_version"] == "old_version" and srec["serving_digest"] != tx["old_digest"]:
                contradictions.append(f"surface_digest_version_contradiction:{sid}")
        if srec["applied_phase"] == "rollback_failed":
            block_reasons.append(f"surface_rollback_failed:{sid}")

    surf_summary = _summarize_version_slots(list(norm_surfaces.values()), "serving_version")
    sess_summary = _summarize_version_slots(list(norm_sessions.values()), "serving_version")
    call_summary = _summarize_version_slots(list(norm_calls.values()), "serving_version")

    for sid, ss in sorted(norm_sessions.items()):
        if tx and ss["declared_current"] and ss["recorded_at_utc"] < tx["started_at_utc"]:
            stale_records.append(f"session:{sid}")
            block_reasons.append("stale_pre_reload_record_refused")
        if ss["serving_version_unknown"]:
            unknown_reasons.append(f"unknown_session_version:{sid}")
        if ss["serving_digest"] is not None and tx:
            if ss["serving_version"] == "new_version" and ss["serving_digest"] != tx["new_digest"]:
                contradictions.append(f"session_digest_version_contradiction:{sid}")
            elif ss["serving_version"] == "old_version" and ss["serving_digest"] != tx["old_digest"]:
                contradictions.append(f"session_digest_version_contradiction:{sid}")

    # Mixed-version / partial apply / failed-phase atomicity checks
    is_mixed_surfaces = surf_summary["old_version"] > 0 and surf_summary["new_version"] > 0
    is_mixed_sessions = sess_summary["old_version"] > 0 and sess_summary["new_version"] > 0
    if is_mixed_surfaces or is_mixed_sessions:
        partial_reasons.append("partial_apply_mixed_versions")
        if tx and tx["declared_uniformly_reloaded"] is True:
            contradictions.append("mixed_version_fleet_declared_uniformly_reloaded")
    if surf_summary["unknown"] > 0:
        unknown_reasons.append(f"unknown_surface_versions:{surf_summary['unknown']}")
    if sess_summary["unknown"] > 0:
        unknown_reasons.append(f"unknown_session_versions:{sess_summary['unknown']}")

    if tx:
        if tx_phase == "prepared":
            partial_reasons.append("crash_mid_swap_prepared_uncommitted")
        elif tx_phase == "applied":
            partial_reasons.append("crash_mid_swap_applied_uncommitted")
        elif tx_phase == "partially_applied":
            partial_reasons.append("partial_apply_tx_phase")
        elif tx_phase == "rollback_failed":
            block_reasons.append("rollback_failed_tx_phase")
        elif tx_phase == "failed":
            if surf_summary["new_version"] > 0:
                block_reasons.append("failed_reload_leaked_new_version")
            else:
                block_reasons.append("failed_reload_kept_old_serving")
        elif tx_phase == "committed":
            if surf_summary["old_version"] > 0 and replay_status != "noop_identical_replay":
                partial_reasons.append("committed_tx_still_serving_old_surfaces")
            if tx_kind == "rollback":
                contradictions.append("rollback_tx_marked_committed_instead_of_rolled_back")
        elif tx_phase == "rolled_back":
            if tx_kind != "rollback":
                contradictions.append("reload_tx_marked_rolled_back")
            if surf_summary["old_version"] > 0 and not rollback_recon["contract_restored"]:
                partial_reasons.append("rolled_back_surfaces_not_on_target")

    # State preservation denominator
    st_migrated = sum(1 for x in norm_states.values() if x["disposition"] == "migrated")
    st_drop_decl = sum(1 for x in norm_states.values() if x["disposition"] == "dropped_declared")
    st_drop_undec = sum(1 for x in norm_states.values() if x["disposition"] == "dropped_undeclared")
    st_unk = sum(1 for x in norm_states.values() if x["disposition"] == "unknown" or x["disposition_unknown"])
    st_in = len(norm_states)
    state_denom = {
        "state_in": st_in,
        "migrated": st_migrated,
        "dropped_declared": st_drop_decl,
        "dropped_undeclared": st_drop_undec,
        "unknown": st_unk,
        "reconciled": (st_migrated + st_drop_decl + st_drop_undec + st_unk) == st_in,
    }
    for oid, orec in sorted(norm_states.items()):
        if tx and orec["declared_current"] and orec["recorded_at_utc"] < tx["started_at_utc"]:
            stale_records.append(f"state:{oid}")
            block_reasons.append("stale_pre_reload_record_refused")
    if st_drop_undec > 0:
        partial_reasons.append(f"undeclared_dropped_state_objects:{st_drop_undec}")
        if tx and tx["declared_state_preserved"] is True:
            contradictions.append("state_preserved_declared_with_dropped_objects")
    if st_unk > 0:
        unknown_reasons.append(f"unknown_state_objects:{st_unk}")
        if tx and tx["declared_state_preserved"] is True:
            contradictions.append("state_preserved_declared_with_unknown_objects")

    # In-flight call denominator & cross-version arg mismatch check
    if_old = sum(1 for x in norm_calls.values() if x["disposition"] == "completed_on_old")
    if_mig = sum(1 for x in norm_calls.values() if x["disposition"] == "migrated")
    if_abort = sum(1 for x in norm_calls.values() if x["disposition"] == "aborted_declared")
    if_unk = sum(1 for x in norm_calls.values() if x["disposition"] == "unknown" or x["disposition_unknown"])
    if_total = len(norm_calls)
    for cid, crec in sorted(norm_calls.items()):
        if tx and crec["declared_current"] and crec["recorded_at_utc"] < tx["started_at_utc"]:
            stale_records.append(f"call:{cid}")
            block_reasons.append("stale_pre_reload_record_refused")
        if crec["args_version"] in ("old_version", "new_version") and crec["finished_version"] in ("old_version", "new_version"):
            if crec["args_version"] != crec["finished_version"]:
                cross_version_mismatches.append(
                    {
                        "call_id": cid,
                        "args_version": crec["args_version"],
                        "finished_version": crec["finished_version"],
                        "disposition": crec["disposition"],
                        "reason": "cross_version_arg_mismatch",
                    }
                )
    if cross_version_mismatches:
        block_reasons.append(f"cross_version_inflight_mismatches:{len(cross_version_mismatches)}")
    if if_unk > 0:
        unknown_reasons.append(f"unknown_inflight_calls:{if_unk}")
    inflight_denom = {
        "total": if_total,
        "completed_on_old": if_old,
        "migrated": if_mig,
        "aborted_declared": if_abort,
        "unknown": if_unk,
        "cross_version_mismatches": len(cross_version_mismatches),
        "reconciled": (if_old + if_mig + if_abort + if_unk) == if_total,
    }

    if contradictions:
        block_reasons.append(f"contradictions:{len(set(contradictions))}")

    # Verdict precedence
    reasons: list[str] = []
    if block_reasons:
        verdict = VERDICT_BLOCKED
        reasons.extend(block_reasons)
        reasons.extend(partial_reasons)
        reasons.extend(unknown_reasons)
    elif polarity_unknown:
        verdict = VERDICT_UNKNOWN_POLARITY
        reasons.extend(unknown_reasons)
        reasons.extend(partial_reasons)
    elif unknown_reasons:
        verdict = VERDICT_UNKNOWN
        reasons.extend(unknown_reasons)
        reasons.extend(partial_reasons)
    elif partial_reasons:
        verdict = VERDICT_PARTIAL
        reasons.extend(partial_reasons)
    elif replay_status == "noop_identical_replay":
        verdict = VERDICT_NOOP
    elif tx_kind == "rollback" and tx_phase == "rolled_back":
        verdict = VERDICT_ROLLBACK_COMPLETE
    elif tx_kind == "reload" and tx_phase == "committed":
        verdict = VERDICT_RELOADED
    else:
        verdict = VERDICT_UNKNOWN
        reasons.append("unreconciled_tx_state")

    if label_is_fav and verdict not in COMPLETE_VERDICTS:
        verdict = VERDICT_BLOCKED
        reasons.append("favourable_label_contradicts_shape_refused")

    # Gate clean verdict through shared record_binding_guard
    if verdict in COMPLETE_VERDICTS:
        bind_payload = {
            "tx_run_id": run_id,
            "tx_id": tx_id,
            "surface": surf,
            "surfaces": sorted(norm_surfaces.keys()),
            "states": sorted(norm_states.keys()),
            "calls": sorted(norm_calls.keys()),
            "sessions": sorted(norm_sessions.keys()),
        }
        digest = canonical_input_digest(bind_payload)
        rb_res = RecordBindingResult(
            surface="hot_reload_tx",
            input_digest=digest,
            guard_version="1",
            ok=not (block_reasons or unknown_reasons or partial_reasons or redactions),
            has_block=bool(block_reasons or redactions),
            has_unknown=bool(unknown_reasons or partial_reasons),
            findings=(),
            checked_counts={"surfaces": len(norm_surfaces), "states": st_in, "calls": if_total, "sessions": len(norm_sessions)},
            declared_counts={"surfaces": len(norm_surfaces), "states": st_in, "calls": if_total, "sessions": len(norm_sessions)},
        )
        verdict, _ = _rbg_guard_complete(
            surface="hot_reload_tx",
            candidate_verdict=verdict,
            complete_verdicts=COMPLETE_VERDICTS,
            binding_result=rb_res,
            expected_input_digest=digest,
            unknown_verdict=VERDICT_UNKNOWN,
            polarity_unknown_verdict=VERDICT_UNKNOWN_POLARITY,
            blocked_verdict=VERDICT_BLOCKED,
        )

    counts = {
        "surfaces_total": len(norm_surfaces),
        "surfaces_old_version": surf_summary["old_version"],
        "surfaces_new_version": surf_summary["new_version"],
        "surfaces_unknown_version": surf_summary["unknown"],
        "sessions_total": len(norm_sessions),
        "sessions_old_version": sess_summary["old_version"],
        "sessions_new_version": sess_summary["new_version"],
        "sessions_unknown_version": sess_summary["unknown"],
        "state_objects_total": st_in,
        "state_migrated_count": st_migrated,
        "state_dropped_declared_count": st_drop_decl,
        "state_dropped_undeclared_count": st_drop_undec,
        "state_unknown_count": st_unk,
        "inflight_calls_total": if_total,
        "inflight_completed_on_old_count": if_old,
        "inflight_migrated_count": if_mig,
        "inflight_aborted_declared_count": if_abort,
        "inflight_unknown_count": if_unk,
        "cross_version_mismatches_count": len(cross_version_mismatches),
        "contradictions_count": len(set(contradictions)),
        "stale_records_count": len(set(stale_records)),
        "out_of_inventory_count": len(out_of_inv),
        "duplicate_items_count": len(duplicate_items),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "tx_run_id": run_id,
        "tx_id": tx_id,
        "tx_kind": tx_kind,
        "tx_phase": tx_phase,
        "plugin_id": plugin_id,
        "surface": surf,
        "fleet_id": eff_fleet,
        "as_of_utc": as_of_str,
        "node_id": nid_root,
        "verdict": verdict,
        "absence_claimable": False,
        "verification_mode": "source_rederived",
        "unkeyed_seal_notice": "unkeyed_sha256_tamper_evident_not_keyed_signature",
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_redacted,
        "declared_scope": safe_scope,
        "effective_policy": eff_policy,
        "policy_seal": policy_seal,
        "inventory_seal": inv_seal,
        "tx_seal": tx_seal,
        "old_plugin_digest": old_digest,
        "new_plugin_digest": new_digest,
        "old_contract_version": old_cv,
        "new_contract_version": new_cv,
        "source_provenance": src_prov,
        "reserved_name_collision": reserved_collision,
        "consent_status": consent_status,
        "counts": counts,
        "surface_version_summary": surf_summary,
        "session_version_summary": sess_summary,
        "inflight_version_summary": call_summary,
        "state_denominator": state_denom,
        "inflight_denominator": inflight_denom,
        "access_widening_diff": widening_diff,
        "rollback_reconciliation": rollback_recon,
        "replay_status": replay_status,
        "cross_version_mismatches": cross_version_mismatches,
        "contradictions": sorted(set(contradictions)),
        "stale_records": sorted(set(stale_records)),
        "out_of_inventory_items": out_of_inv,
        "duplicate_items": duplicate_items,
        "reasons": sorted(set(reasons)),
        "secret_redactions": redactions,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Seal verification, re-derivation, KG export, and surface projections
# ---------------------------------------------------------------------------


_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "surfaces_total",
        "surfaces_old_version",
        "surfaces_new_version",
        "surfaces_unknown_version",
        "sessions_total",
        "sessions_old_version",
        "sessions_new_version",
        "sessions_unknown_version",
        "state_objects_total",
        "state_migrated_count",
        "state_dropped_declared_count",
        "state_dropped_undeclared_count",
        "state_unknown_count",
        "inflight_calls_total",
        "inflight_completed_on_old_count",
        "inflight_migrated_count",
        "inflight_aborted_declared_count",
        "inflight_unknown_count",
        "cross_version_mismatches_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "secret_redactions_count",
    }
)

_COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {
    VERDICT_RELOADED: frozenset({"committed"}),
    VERDICT_NOOP: frozenset({"committed", "rolled_back"}),
    VERDICT_ROLLBACK_COMPLETE: frozenset({"rolled_back"}),
}

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="surface_version_summary",
        total_key="total",
        component_keys=("old_version", "new_version", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="session_version_summary",
        total_key="total",
        component_keys=("old_version", "new_version", "unknown"),
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="inflight_version_summary",
        total_key="total",
        component_keys=("old_version", "new_version", "unknown"),
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="state_denominator",
        total_key="state_in",
        component_keys=("migrated", "dropped_declared", "dropped_undeclared", "unknown"),
        require_zero_keys_when_complete=("dropped_undeclared", "unknown"),
    ),
    DenominatorSpec(
        section="inflight_denominator",
        total_key="total",
        component_keys=("completed_on_old", "migrated", "aborted_declared", "unknown"),
        require_zero_keys_when_complete=("unknown", "cross_version_mismatches"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("surfaces_total", "surface_version_summary", "total"),
    ("surfaces_old_version", "surface_version_summary", "old_version"),
    ("surfaces_new_version", "surface_version_summary", "new_version"),
    ("surfaces_unknown_version", "surface_version_summary", "unknown"),
    ("sessions_total", "session_version_summary", "total"),
    ("sessions_old_version", "session_version_summary", "old_version"),
    ("sessions_new_version", "session_version_summary", "new_version"),
    ("sessions_unknown_version", "session_version_summary", "unknown"),
    ("state_objects_total", "state_denominator", "state_in"),
    ("state_migrated_count", "state_denominator", "migrated"),
    ("state_dropped_declared_count", "state_denominator", "dropped_declared"),
    ("state_dropped_undeclared_count", "state_denominator", "dropped_undeclared"),
    ("state_unknown_count", "state_denominator", "unknown"),
    ("inflight_calls_total", "inflight_denominator", "total"),
    ("inflight_completed_on_old_count", "inflight_denominator", "completed_on_old"),
    ("inflight_migrated_count", "inflight_denominator", "migrated"),
    ("inflight_aborted_declared_count", "inflight_denominator", "aborted_declared"),
    ("inflight_unknown_count", "inflight_denominator", "unknown"),
    ("cross_version_mismatches_count", "inflight_denominator", "cross_version_mismatches"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("cross_version_mismatches_count", "cross_version_mismatches"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("secret_redactions_count", "secret_redactions"),
)


def _cross_check_report_verdict_and_shape(report: Mapping[str, Any]) -> None:
    """Mechanism-level cross-check of verdict vs phase, denominators, and records."""
    verdict = report.get("verdict")
    tx_kind = report.get("tx_kind")
    tx_phase = report.get("tx_phase")
    replay_status = report.get("replay_status")
    consent_status = report.get("consent_status")
    ssum = report.get("surface_version_summary") if isinstance(report.get("surface_version_summary"), Mapping) else {}
    sesum = report.get("session_version_summary") if isinstance(report.get("session_version_summary"), Mapping) else {}
    widening = report.get("access_widening_diff") if isinstance(report.get("access_widening_diff"), Mapping) else {}
    rollback_r = report.get("rollback_reconciliation") if isinstance(report.get("rollback_reconciliation"), Mapping) else {}
    decl_lbl = report.get("declared_label")

    complete_preds: list[tuple[str, bool]] = []
    if verdict in COMPLETE_VERDICTS:
        complete_preds.extend(
            [
                ("no_mixed_surface_versions", not (ssum.get("old_version", 0) > 0 and ssum.get("new_version", 0) > 0)),
                ("no_mixed_session_versions", not (sesum.get("old_version", 0) > 0 and sesum.get("new_version", 0) > 0)),
                ("no_reserved_name_collision", report.get("reserved_name_collision") is False),
                ("not_mutated_replay", replay_status != "mutated_replay_blocked"),
                ("label_not_redacted", report.get("declared_label_redacted") is False),
                ("valid_consent_status", consent_status == "valid_bound"),
                (
                    "widening_consented_if_present",
                    (widening.get("has_widening") is False)
                    or (widening.get("has_widening") is True and widening.get("approved_by_consent") is True),
                ),
            ]
        )
        if isinstance(decl_lbl, str) and decl_lbl.strip():
            pcls, _ = _check_label_polarity(decl_lbl)
            complete_preds.append(("declared_label_closed_affirmed", pcls == "clean"))
        if verdict == VERDICT_RELOADED:
            complete_preds.extend(
                [
                    ("tx_kind_reload", tx_kind == "reload"),
                    ("tx_phase_committed", tx_phase == "committed"),
                    ("all_surfaces_on_new_version", ssum.get("old_version") == 0 and ssum.get("new_version") == ssum.get("total")),
                    ("replay_not_noop", replay_status != "noop_identical_replay"),
                ]
            )
        elif verdict == VERDICT_NOOP:
            complete_preds.extend(
                [
                    ("tx_kind_valid", tx_kind in TX_KINDS),
                    ("replay_is_noop", replay_status == "noop_identical_replay"),
                ]
            )
        elif verdict == VERDICT_ROLLBACK_COMPLETE:
            complete_preds.extend(
                [
                    ("tx_kind_rollback", tx_kind == "rollback"),
                    ("tx_phase_rolled_back", tx_phase == "rolled_back"),
                    ("rollback_contract_restored", rollback_r.get("contract_restored") is True),
                    ("rollback_state_restored", rollback_r.get("state_restored") is True),
                ]
            )

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="tx_phase",
            allowed_phases=TX_PHASES,
            allowed_complete_phases_by_verdict=_COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset({"surfaces_total"}),
            zero_required_counts_when_complete=frozenset(
                {
                    "cross_version_mismatches_count",
                    "contradictions_count",
                    "stale_records_count",
                    "state_dropped_undeclared_count",
                    "state_unknown_count",
                    "inflight_unknown_count",
                    "surfaces_unknown_version",
                    "sessions_unknown_version",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "reasons",
                    "cross_version_mismatches",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "secret_redactions",
                }
            ),
            require_non_null_when_complete=frozenset(
                {"tx_id", "policy_seal", "inventory_seal", "tx_seal"}
            ),
            complete_predicates=complete_preds,
        )
    except VerdictShapeViolation as exc:
        raise HotReloadTxFailure(exc.code, exc.reason) from exc


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal and either re-derive from source or cross-check verdict vs shape.

    Never raises raw ``KeyError`` on missing seal/fields. A valid seal proves
    the record was not edited after sealing; it never proves the verdict matches
    the shape — ``_cross_check_report_verdict_and_shape`` always runs before
    any export or projection surface (KG, portal_hub, model_gateway,
    policy_compile, or any unnamed caller).
    """
    if not isinstance(report, Mapping):
        raise HotReloadTxFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise HotReloadTxFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise HotReloadTxFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise HotReloadTxFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise HotReloadTxFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise HotReloadTxFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    # Mechanism-level verdict-vs-phase/denominator/summary/item cross-check.
    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise HotReloadTxFailure("type_error", "source must be mapping or null")
        rederived = evaluate_hot_reload_tx(**dict(source))
        if (
            rederived["report_seal"] != supplied_seal
            or rederived["verdict"] != report.get("verdict")
            or rederived["counts"] != report.get("counts")
        ):
            raise HotReloadTxFailure("rederivation_mismatch", "report disagrees with source-rederived evaluation")
        return {
            "verified": True,
            "verification_mode": "source_rederived",
            "report_seal": supplied_seal,
            "verdict": rederived["verdict"],
            "absence_claimable": False,
        }

    return {
        "verified": True,
        "verification_mode": "seal_and_shape_only_not_source_rederived",
        "report_seal": supplied_seal,
        "verdict": report["verdict"],
        "absence_claimable": False,
    }


def export_hrtx_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + re-derive before projecting verbatim counts/verdicts into ``kg_triples/1``."""
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["tx_run_id"]
    subj = f"hrtx:{run_id}"
    counts = report["counts"]
    mode = ver["verification_mode"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "hrtx:verdict", "object": report["verdict"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "hrtx:tx_kind", "object": report["tx_kind"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "hrtx:tx_phase", "object": report["tx_phase"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "hrtx:surface", "object": report["surface"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "hrtx:consent_status", "object": report["consent_status"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "hrtx:replay_status", "object": report["replay_status"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "hrtx:report_seal", "object": report["report_seal"], "absence_claimable": False, "verification_mode": mode},
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"hrtx:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "tx_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": mode,
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "tx_run_id": report["tx_run_id"],
        "verdict": report["verdict"],
        "tx_kind": report["tx_kind"],
        "tx_phase": report["tx_phase"],
        "consent_status": report["consent_status"],
        "counts": dict(report["counts"]),
        "surface_version_summary": dict(report["surface_version_summary"]),
        "state_denominator": dict(report["state_denominator"]),
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "model_gateway",
        "tx_run_id": report["tx_run_id"],
        "verdict": report["verdict"],
        "source_provenance": report["source_provenance"],
        "reserved_name_collision": report["reserved_name_collision"],
        "access_widening_has_diff": report["access_widening_diff"]["has_widening"],
        "inflight_denominator": dict(report["inflight_denominator"]),
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    policy_safe = (
        report["verdict"] in COMPLETE_VERDICTS
        and c["cross_version_mismatches_count"] == 0
        and c["contradictions_count"] == 0
        and c["stale_records_count"] == 0
        and c["state_dropped_undeclared_count"] == 0
        and c["state_unknown_count"] == 0
        and c["inflight_unknown_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "tx_run_id": report["tx_run_id"],
        "verdict": report["verdict"],
        "policy_gate_pass": policy_safe,
        "consent_status": report["consent_status"],
        "replay_status": report["replay_status"],
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }
