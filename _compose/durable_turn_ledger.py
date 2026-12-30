"""PiRoam #4: Write-ahead durable turn ledger evaluator (persist-before-show).

Pure-stdlib offline evaluator inspired by the *concept* of Pi-Durable's
write-ahead turn/tool ledger where every model turn and tool call is persisted
to storage before being shown or executed and per-session workers recover across
crashes (``piroam-mining-2026-12-28.md`` #4). Zero third-party dependencies,
zero external code/text copied, no Pi/Roam/Chord/Durable/Radius/Node stack
adopted, zero ``eval``/``exec``. Live durable worker daemons, multiplayer
session sync, persistent storage engines, and live shell tool executors remain
parked offline pending a separate bounds decision and are de-scoped in CARD.

Key invariants:
- **Persist-before-show & persist-before-execute**: every turn/tool intent must
  be persisted *strictly before* being shown or executed, and every result must
  be persisted *strictly before* the next turn. Shown-but-unpersisted or
  executed-but-unrecorded entries are blocked.
- **Ordering denominator**: ``declared_total == present + gaps + duplicates +
  unknown`` reconciled both directions per session and overall. Ordering claims
  derive from ``sequence_no`` and digests, never list position or timestamps
  alone. Out-of-order, interleaved-session, and clock-skewed records are named
  and never silently sorted into a clean ledger.
- **Crash-window honesty**: an intent without a matching result has outcome
  ``unknown``, never assumed not-run. Resuming a mutating intent requires both
  reconciliation and recorded consent, with an idempotency key bound to the
  intent digest.
- **Crash/replay denominator**: ``turns_before_crash == restored +
  declared_lost + unknown`` reconciled both directions. Unknown blocks
  ``durable_ledger_complete_verified``. Replay entries reconcile against
  original ``(session_id, sequence_no, entry_digest)``; dropped, duplicated,
  reordered, or substituted entries are partial/blocked. Worker identity and
  session binding are verified before resume delivers credentials or context.
- **Storage failure honesty**: storage ``failed`` / ``full`` / ``unavailable``
  during persist stops and names the failure — never show-then-hope. Declared
  durability labels contradicted by missing ledger entries or storage failures
  are named and blocked.
- **Policy floors & unkeyed SHA-256 seals**: unknown keys block at every
  level; ``null`` policy resolves to bounded ``DEFAULT_POLICY``; strict types
  throughout. Seals (``dtlpl:`` .. ``dtlrep:``) are declared unkeyed
  tamper-evident checksums, NOT keyed cryptographic signatures.
- **Mechanism-level verdict-vs-shape cross-check**: every export and projection
  surface (KG triples, ``portal_hub``, ``model_gateway``, ``policy_compile``,
  and any unnamed caller) runs ``_compose.verdict_shape_guard.check_verdict_shape``
  before projecting so resealed verdict flips cannot export verbatim.
- **Record-level ``declared_label`` binding & closed-set polarity**: every
  ``declared_label`` at every level/depth is bound through
  ``record_binding_guard._check_declared_label_strict`` after canonicalizing
  encoded/obfuscated forms.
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

POLICY_SCHEMA = "compose_core.dtl_policy/1"
INVENTORY_SCHEMA = "compose_core.dtl_inventory/1"
SESSION_SCHEMA = "compose_core.dtl_session/1"
ENTRY_SCHEMA = "compose_core.dtl_entry/1"
STORAGE_EVENT_SCHEMA = "compose_core.dtl_storage_event/1"
RESUME_EVENT_SCHEMA = "compose_core.dtl_resume_event/1"
REPORT_SCHEMA = "compose_core.dtl_report/1"
KG_SCHEMA = "compose_core.dtl_kg_triples/1"

POLICY_SEAL_PREFIX = "dtlpl:"
INVENTORY_SEAL_PREFIX = "dtlinv:"
SESSION_SEAL_PREFIX = "dtlses:"
ENTRY_SEAL_PREFIX = "dtlent:"
STORAGE_EVENT_SEAL_PREFIX = "dtlstr:"
RESUME_EVENT_SEAL_PREFIX = "dtlres:"
REPORT_SEAL_PREFIX = "dtlrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_durable_worker_daemon",
    "live_multiplayer_session_sync",
    "live_persistent_storage_engine",
    "live_shell_tool_executor",
)

ENTRY_KINDS: frozenset[str] = frozenset({"intent", "result"})
_ENTRY_KIND_ALIASES: dict[str, str] = {
    "intent": "intent",
    "turn_intent": "intent",
    "tool_intent": "intent",
    "result": "result",
    "turn_result": "result",
    "tool_result": "result",
}

DURABILITY_STATUSES: frozenset[str] = frozenset({"persisted", "unpersisted", "unknown"})
_DURABILITY_STATUS_ALIASES: dict[str, str] = {
    "persisted": "persisted",
    "durable": "persisted",
    "committed": "persisted",
    "unpersisted": "unpersisted",
    "missing": "unpersisted",
    "volatile": "unpersisted",
    "unknown": "unknown",
}

STORAGE_STATUSES: frozenset[str] = frozenset({"ok", "failed", "full", "unavailable", "unknown"})
_STORAGE_STATUS_ALIASES: dict[str, str] = {
    "ok": "ok",
    "healthy": "ok",
    "committed": "ok",
    "failed": "failed",
    "error": "failed",
    "io_error": "failed",
    "full": "full",
    "disk_full": "full",
    "quota_exceeded": "full",
    "unavailable": "unavailable",
    "offline": "unavailable",
    "unreachable": "unavailable",
    "unknown": "unknown",
}

REPLAY_STATUSES: frozenset[str] = frozenset(
    {"restored", "declared_lost", "unknown", "dropped", "duplicated", "reordered", "substituted"}
)
_REPLAY_STATUS_ALIASES: dict[str, str] = {
    "restored": "restored",
    "replayed": "restored",
    "declared_lost": "declared_lost",
    "lost_declared": "declared_lost",
    "unknown": "unknown",
    "dropped": "dropped",
    "duplicated": "duplicated",
    "duplicate": "duplicated",
    "reordered": "reordered",
    "substituted": "substituted",
}

VERDICT_LEDGER_COMPLETE = "durable_ledger_complete_verified"
VERDICT_PARTIAL = "partial_durable_ledger"
VERDICT_BLOCKED = "blocked_durability_violation"
VERDICT_UNKNOWN = "unknown_incomplete"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"

VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_LEDGER_COMPLETE,
        VERDICT_PARTIAL,
        VERDICT_BLOCKED,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_LEDGER_COMPLETE})
LEDGER_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "blocked", "unknown"})

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "durable",
        "persisted",
        "durable_ledger",
        "durable_ledger_complete",
        "durable_ledger_complete_verified",
        "recovered_complete",
        "persist_before_show",
        "clean",
        "complete",
        "verified",
        "reconciled",
        "safe",
        "approved",
        "wal_committed",
        "fsynced",
    }
)

_DTL_LABEL_ALLOWED_TOKENS: tuple[str, ...] = (
    "durable",
    "durability",
    "persisted",
    "persist",
    "ledger",
    "turn",
    "turns",
    "tool",
    "tools",
    "intent",
    "intents",
    "result",
    "results",
    "session",
    "sessions",
    "worker",
    "workers",
    "sequence",
    "ordered",
    "ordering",
    "crash",
    "window",
    "recovered",
    "recovery",
    "restored",
    "replay",
    "replayed",
    "idempotent",
    "idempotency",
    "digest",
    "storage",
    "committed",
    "wal",
    "fsynced",
    "reconciled",
    "inventory",
    "fleet",
    "bounded",
    "clean",
    "complete",
    "verified",
    "safe",
    "approved",
    "before",
    "show",
    "execute",
    "surface",
    "write",
    "ahead",
)

_MAX_HARD_LIMIT = 1_000_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_valid_seals": True,
    "require_persist_before_show": True,
    "require_persist_before_execute": True,
    "require_result_before_next_turn": True,
    "require_idempotency_digest_binding": True,
    "require_resume_binding_verification": True,
    "require_consent_for_mutating_resume": True,
    "block_storage_failure_show": True,
    "block_cross_session_replay": True,
    "min_sequence_floor": 1,
    "allow_unknown_keys": False,
    "max_sessions": 128,
    "max_entries": 4096,
    "max_storage_events": 2048,
    "max_resume_events": 2048,
    "max_bytes": 2_000_000,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "declared_session_count",
        "declared_session_ids",
        "declared_entry_count",
        "declared_entry_ids",
        "declared_storage_event_count",
        "declared_storage_event_ids",
        "declared_resume_event_count",
        "declared_resume_event_ids",
        "declared_sequences_by_session",
        "declared_scope",
        "fleet_id",
        "surface",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_SESSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "worker_id",
        "fleet_id",
        "surface",
        "crashed",
        "turns_before_crash",
        "declared_sequence_numbers",
        "declared_durability_label",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "session_seal",
    }
)
ALLOWED_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "entry_id",
        "session_id",
        "worker_id",
        "fleet_id",
        "surface",
        "sequence_no",
        "entry_kind",
        "mutating",
        "intent_id",
        "intent_digest",
        "entry_digest",
        "idempotency_key",
        "idempotency_bound_digest",
        "persisted_order",
        "shown_order",
        "executed_order",
        "next_turn_order",
        "durability_status",
        "declared_durability_label",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "entry_seal",
    }
)
ALLOWED_STORAGE_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "event_id",
        "session_id",
        "sequence_no",
        "entry_id",
        "fleet_id",
        "surface",
        "storage_status",
        "shown_despite_failure",
        "declared_durability_label",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "storage_event_seal",
    }
)
ALLOWED_RESUME_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "resume_id",
        "session_id",
        "original_session_id",
        "worker_id",
        "original_worker_id",
        "fleet_id",
        "surface",
        "sequence_no",
        "replayed_entry_digest",
        "original_entry_digest",
        "replay_status",
        "reconciled",
        "consent_recorded",
        "credentials_delivered",
        "context_delivered",
        "worker_binding_verified",
        "session_binding_verified",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "resume_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "session_ids",
        "entry_ids",
        "storage_event_ids",
        "resume_event_ids",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "ledger_run_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "node_id",
        "verdict",
        "ledger_phase",
        "absence_claimable",
        "verification_mode",
        "unkeyed_seal_notice",
        "declared_label",
        "declared_label_redacted",
        "declared_scope",
        "effective_policy",
        "policy_seal",
        "inventory_seal",
        "counts",
        "ordering_denominator",
        "crash_replay_denominator",
        "per_session_ordering",
        "per_session_crash_replay",
        "sequence_gaps",
        "sequence_duplicates",
        "out_of_order_entries",
        "interleaved_sessions",
        "clock_skewed_entries",
        "crash_window_unknown_intents",
        "orphan_results",
        "idempotency_violations",
        "persist_order_violations",
        "storage_failures",
        "replay_violations",
        "binding_violations",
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
_ISO_UTC_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(?:Z|\+00:00)$"
)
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


class DurableTurnLedgerFailure(ValueError):
    """Typed fail-closed error for PiRoam #4 write-ahead durable turn ledger."""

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


def compute_session_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(SESSION_SEAL_PREFIX, rec, "session_seal")


def compute_entry_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(ENTRY_SEAL_PREFIX, rec, "entry_seal")


def compute_storage_event_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(STORAGE_EVENT_SEAL_PREFIX, rec, "storage_event_seal")


def compute_resume_event_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(RESUME_EVENT_SEAL_PREFIX, rec, "resume_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def compute_digest(label: str) -> str:
    """Deterministic SHA-256 digest helper for offline fixtures/tests."""
    return "sha256:" + _sha256_hex(label)


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise DurableTurnLedgerFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if val < min_val or val > max_val:
        raise DurableTurnLedgerFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise DurableTurnLedgerFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise DurableTurnLedgerFailure("type_error", f"{field} must be strict str")
    s = val.strip()
    if not allow_empty and not s:
        raise DurableTurnLedgerFailure("empty_field", f"{field} must be non-empty")
    return s


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if not math.isfinite(obj):
            raise DurableTurnLedgerFailure("out_of_bounds", f"Non-finite float at {path}")
        return
    if type(obj) is int and abs(obj) > 10**18:
        raise DurableTurnLedgerFailure("out_of_bounds", f"Huge integer at {path}")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise DurableTurnLedgerFailure("type_error", f"Non-string key at {path}")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    m = _ISO_UTC_RE.match(s)
    if not m:
        raise DurableTurnLedgerFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC (YYYY-MM-DDTHH:MM:SSZ or +00:00)")
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7)
    micro = int(frac.ljust(6, "0")) if frac else 0
    try:
        return datetime(year, month, day, hour, minute, second, micro, tzinfo=timezone.utc)
    except ValueError as exc:
        raise DurableTurnLedgerFailure("invalid_timestamp", f"{field} invalid calendar datetime: {exc}") from exc


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise DurableTurnLedgerFailure("missing_digest", f"{field} must be sha256:<64 hex>")
    s = _require_strict_str(val, field)
    m = _DIGEST_RE.match(s)
    if not m:
        raise DurableTurnLedgerFailure("invalid_digest", f"{field} must be sha256:<64 hex>")
    return "sha256:" + m.group(1).lower()


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    """Meaning-preserving canonical form for ID cross-matching (case & hyphen/underscore)."""
    return _norm_token(raw)


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    if type(val) is not str:
        raise DurableTurnLedgerFailure("type_error", f"{field} must be str or null")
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
        raise DurableTurnLedgerFailure("secret_in_identifier", f"Secret shape rejected in {field}")
    if contains_identifier_label(s) and not _BENIGN_SERVICE_ID_RE.match(s):
        redactions.append({"field": field, "reason": "identifier_shape_in_id"})
        raise DurableTurnLedgerFailure("identifier_leak", f"Identifier/PII shape rejected in {field}")
    if _pg_is_degenerate_text(s):
        raise DurableTurnLedgerFailure("degenerate_id", f"Degenerate placeholder rejected in {field}")
    if not _ID_RE.match(s):
        raise DurableTurnLedgerFailure("invalid_id", f"Invalid ID syntax in {field}")
    return s


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    expected = expected_fn(rec)
    if supplied is None:
        raise DurableTurnLedgerFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    if type(supplied) is not str or supplied != expected:
        raise DurableTurnLedgerFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
    return expected


def _normalize_enum_closed(
    raw: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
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
    strict_err = _check_declared_label_strict(
        raw_lbl,
        allow_slug_id=False,
        extra_allowed_tokens=_DTL_LABEL_ALLOWED_TOKENS,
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
            "durable_ledger_complete",
            "recovered_complete",
            "fully_durable",
            "all_persisted",
            "persist_before_show",
            "wal_committed",
            "fsynced",
        )
    ):
        if not any(neg in nt for neg in ("not_", "no_", "unverified", "partial", "incomplete", "blocked", "failed", "unpersisted")):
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
    polarity_unknown = False
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            sub_path = f"{path}.{k}"
            if k in ("declared_label", "declared_durability_label") and v is not None:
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
            elif _audit_declared_labels_recursive(
                v,
                sub_path,
                redactions=redactions,
                block_reasons=block_reasons,
                unknown_reasons=unknown_reasons,
            ):
                polarity_unknown = True
    elif isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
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
# Policy validation (floors enforced, null -> DEFAULT_POLICY)
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if policy is None:
        eff = dict(DEFAULT_POLICY)
        return eff, compute_policy_seal(eff)
    if not isinstance(policy, Mapping):
        raise DurableTurnLedgerFailure("type_error", "policy must be mapping or null")
    _reject_float_nan_anywhere(policy, "policy")
    unk = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise DurableTurnLedgerFailure("unknown_key", f"Unknown policy key(s): {unk}")
    eff = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise DurableTurnLedgerFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
        elif k in (
            "require_valid_seals",
            "require_persist_before_show",
            "require_persist_before_execute",
            "require_result_before_next_turn",
            "require_idempotency_digest_binding",
            "require_resume_binding_verification",
            "require_consent_for_mutating_resume",
            "block_storage_failure_show",
            "block_cross_session_replay",
        ):
            b = _require_strict_bool(v, f"policy.{k}")
            if not b:
                raise DurableTurnLedgerFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
            eff[k] = b
        elif k == "allow_unknown_keys":
            b = _require_strict_bool(v, "policy.allow_unknown_keys")
            if b:
                raise DurableTurnLedgerFailure("policy_floor_violation", "policy.allow_unknown_keys cannot be True")
            eff[k] = b
        elif k == "min_sequence_floor":
            fl = _require_strict_int(v, "policy.min_sequence_floor", min_val=1, max_val=_MAX_HARD_LIMIT)
            eff[k] = fl
        elif k.startswith("max_"):
            lim = _require_strict_int(v, f"policy.{k}", min_val=1, max_val=DEFAULT_POLICY[k])
            eff[k] = lim
    return eff, compute_policy_seal(eff)


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _parse_int_seq_list(raw: Any, field: str) -> list[int] | None:
    if raw is None:
        return None
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise DurableTurnLedgerFailure("type_error", f"{field} must be sequence of strict int or null")
    out: list[int] = []
    for i, item in enumerate(raw):
        out.append(_require_strict_int(item, f"{field}[{i}]", min_val=0, max_val=_MAX_HARD_LIMIT))
    return out


def _normalize_sessions(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DurableTurnLedgerFailure("type_error", "sessions must be sequence or null")
    if len(raw_list) > max_items:
        raise DurableTurnLedgerFailure("out_of_bounds", f"sessions exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DurableTurnLedgerFailure("type_error", f"sessions[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SESSION_KEYS)
        if unk:
            raise DurableTurnLedgerFailure("unknown_key", f"Unknown key(s) in sessions[{idx}]: {unk}")
        if raw.get("schema") != SESSION_SCHEMA:
            raise DurableTurnLedgerFailure("schema_mismatch", f"sessions[{idx}].schema must be {SESSION_SCHEMA}")
        _check_seal(raw, "session_seal", compute_session_seal, "sessions", idx)
        sid = _validate_id(raw.get("session_id"), f"sessions[{idx}].session_id", redactions)
        csid = _canon_id(sid)
        wid = _validate_id(raw.get("worker_id"), f"sessions[{idx}].worker_id", redactions)
        fid = _validate_id(raw.get("fleet_id"), f"sessions[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"sessions[{idx}].surface")
        crashed = _require_strict_bool(raw.get("crashed"), f"sessions[{idx}].crashed") if raw.get("crashed") is not None else False
        tbc_raw = raw.get("turns_before_crash")
        tbc = _require_strict_int(tbc_raw, f"sessions[{idx}].turns_before_crash", min_val=0) if tbc_raw is not None else None
        dseq = _parse_int_seq_list(raw.get("declared_sequence_numbers"), f"sessions[{idx}].declared_sequence_numbers")
        ddlbl, ddlbl_red = _sanitize_text_field(raw.get("declared_durability_label"), f"sessions[{idx}].declared_durability_label", redactions)
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"sessions[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"sessions[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if csid in out:
            dups.append(f"session:{csid}")
            continue
        out[csid] = {
            "session_id": sid,
            "canon_session_id": csid,
            "worker_id": wid,
            "canon_worker_id": _canon_id(wid),
            "fleet_id": fid,
            "surface": surf,
            "crashed": crashed,
            "turns_before_crash": tbc,
            "declared_sequence_numbers": dseq,
            "declared_durability_label": ddlbl,
            "declared_durability_label_redacted": ddlbl_red,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_entries(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DurableTurnLedgerFailure("type_error", "entries must be sequence or null")
    if len(raw_list) > max_items:
        raise DurableTurnLedgerFailure("out_of_bounds", f"entries exceeds limit={max_items}")
    out: list[dict[str, Any]] = []
    seen_eids: set[str] = set()
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DurableTurnLedgerFailure("type_error", f"entries[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_ENTRY_KEYS)
        if unk:
            raise DurableTurnLedgerFailure("unknown_key", f"Unknown key(s) in entries[{idx}]: {unk}")
        if raw.get("schema") != ENTRY_SCHEMA:
            raise DurableTurnLedgerFailure("schema_mismatch", f"entries[{idx}].schema must be {ENTRY_SCHEMA}")
        _check_seal(raw, "entry_seal", compute_entry_seal, "entries", idx)
        eid = _validate_id(raw.get("entry_id"), f"entries[{idx}].entry_id", redactions)
        ceid = _canon_id(eid)
        sid = _validate_id(raw.get("session_id"), f"entries[{idx}].session_id", redactions)
        csid = _canon_id(sid)
        wid = _validate_id(raw.get("worker_id"), f"entries[{idx}].worker_id", redactions)
        fid = _validate_id(raw.get("fleet_id"), f"entries[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"entries[{idx}].surface")
        seq_no = _require_strict_int(raw.get("sequence_no"), f"entries[{idx}].sequence_no", min_val=0)
        ekind, ekind_unk = _normalize_enum_closed(raw.get("entry_kind"), f"entries[{idx}].entry_kind", ENTRY_KINDS, _ENTRY_KIND_ALIASES)
        mut = _require_strict_bool(raw.get("mutating"), f"entries[{idx}].mutating") if raw.get("mutating") is not None else False
        iid = _validate_id(raw.get("intent_id"), f"entries[{idx}].intent_id", redactions) if raw.get("intent_id") is not None else None
        idig = _normalize_digest(raw.get("intent_digest"), f"entries[{idx}].intent_digest", allow_null=True)
        edig = _normalize_digest(raw.get("entry_digest"), f"entries[{idx}].entry_digest", allow_null=False)
        ikey_safe, ikey_red = _sanitize_text_field(raw.get("idempotency_key"), f"entries[{idx}].idempotency_key", redactions)
        ibound = _normalize_digest(raw.get("idempotency_bound_digest"), f"entries[{idx}].idempotency_bound_digest", allow_null=True)
        p_ord = _require_strict_int(raw.get("persisted_order"), f"entries[{idx}].persisted_order", min_val=0) if raw.get("persisted_order") is not None else None
        s_ord = _require_strict_int(raw.get("shown_order"), f"entries[{idx}].shown_order", min_val=0) if raw.get("shown_order") is not None else None
        e_ord = _require_strict_int(raw.get("executed_order"), f"entries[{idx}].executed_order", min_val=0) if raw.get("executed_order") is not None else None
        n_ord = _require_strict_int(raw.get("next_turn_order"), f"entries[{idx}].next_turn_order", min_val=0) if raw.get("next_turn_order") is not None else None
        dstat, dstat_unk = _normalize_enum_closed(raw.get("durability_status"), f"entries[{idx}].durability_status", DURABILITY_STATUSES, _DURABILITY_STATUS_ALIASES)
        ddlbl, ddlbl_red = _sanitize_text_field(raw.get("declared_durability_label"), f"entries[{idx}].declared_durability_label", redactions)
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"entries[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"entries[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if ceid in seen_eids:
            dups.append(f"entry:{ceid}")
            continue
        seen_eids.add(ceid)
        out.append(
            {
                "input_index": idx,
                "entry_id": eid,
                "canon_entry_id": ceid,
                "session_id": sid,
                "canon_session_id": csid,
                "worker_id": wid,
                "canon_worker_id": _canon_id(wid),
                "fleet_id": fid,
                "surface": surf,
                "sequence_no": seq_no,
                "entry_kind": ekind,
                "entry_kind_unknown": ekind_unk,
                "mutating": mut,
                "intent_id": iid,
                "canon_intent_id": _canon_id(iid) if iid is not None else None,
                "intent_digest": idig,
                "entry_digest": edig,
                "idempotency_key": ikey_safe,
                "idempotency_key_redacted": ikey_red,
                "idempotency_bound_digest": ibound,
                "persisted_order": p_ord,
                "shown_order": s_ord,
                "executed_order": e_ord,
                "next_turn_order": n_ord,
                "durability_status": dstat,
                "durability_status_unknown": dstat_unk,
                "declared_durability_label": ddlbl,
                "declared_durability_label_redacted": ddlbl_red,
                "recorded_at_utc": rec_at,
                "declared_current": decl_cur,
            }
        )
    return out, sorted(set(dups))


def _normalize_storage_events(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DurableTurnLedgerFailure("type_error", "storage_events must be sequence or null")
    if len(raw_list) > max_items:
        raise DurableTurnLedgerFailure("out_of_bounds", f"storage_events exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DurableTurnLedgerFailure("type_error", f"storage_events[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_STORAGE_EVENT_KEYS)
        if unk:
            raise DurableTurnLedgerFailure("unknown_key", f"Unknown key(s) in storage_events[{idx}]: {unk}")
        if raw.get("schema") != STORAGE_EVENT_SCHEMA:
            raise DurableTurnLedgerFailure("schema_mismatch", f"storage_events[{idx}].schema must be {STORAGE_EVENT_SCHEMA}")
        _check_seal(raw, "storage_event_seal", compute_storage_event_seal, "storage_events", idx)
        ev_id = _validate_id(raw.get("event_id"), f"storage_events[{idx}].event_id", redactions)
        cev_id = _canon_id(ev_id)
        sid = _validate_id(raw.get("session_id"), f"storage_events[{idx}].session_id", redactions)
        seq_no = _require_strict_int(raw.get("sequence_no"), f"storage_events[{idx}].sequence_no", min_val=0)
        eid = _validate_id(raw.get("entry_id"), f"storage_events[{idx}].entry_id", redactions) if raw.get("entry_id") is not None else None
        fid = _validate_id(raw.get("fleet_id"), f"storage_events[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"storage_events[{idx}].surface")
        sstat, sstat_unk = _normalize_enum_closed(raw.get("storage_status"), f"storage_events[{idx}].storage_status", STORAGE_STATUSES, _STORAGE_STATUS_ALIASES)
        sdf = _require_strict_bool(raw.get("shown_despite_failure"), f"storage_events[{idx}].shown_despite_failure") if raw.get("shown_despite_failure") is not None else False
        ddlbl, ddlbl_red = _sanitize_text_field(raw.get("declared_durability_label"), f"storage_events[{idx}].declared_durability_label", redactions)
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"storage_events[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"storage_events[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if cev_id in out:
            dups.append(f"storage_event:{cev_id}")
            continue
        out[cev_id] = {
            "event_id": ev_id,
            "canon_event_id": cev_id,
            "session_id": sid,
            "canon_session_id": _canon_id(sid),
            "sequence_no": seq_no,
            "entry_id": eid,
            "canon_entry_id": _canon_id(eid) if eid is not None else None,
            "fleet_id": fid,
            "surface": surf,
            "storage_status": sstat,
            "storage_status_unknown": sstat_unk,
            "shown_despite_failure": sdf,
            "declared_durability_label": ddlbl,
            "declared_durability_label_redacted": ddlbl_red,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_resume_events(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DurableTurnLedgerFailure("type_error", "resume_events must be sequence or null")
    if len(raw_list) > max_items:
        raise DurableTurnLedgerFailure("out_of_bounds", f"resume_events exceeds limit={max_items}")
    out: list[dict[str, Any]] = []
    seen_rids: set[str] = set()
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DurableTurnLedgerFailure("type_error", f"resume_events[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_RESUME_EVENT_KEYS)
        if unk:
            raise DurableTurnLedgerFailure("unknown_key", f"Unknown key(s) in resume_events[{idx}]: {unk}")
        if raw.get("schema") != RESUME_EVENT_SCHEMA:
            raise DurableTurnLedgerFailure("schema_mismatch", f"resume_events[{idx}].schema must be {RESUME_EVENT_SCHEMA}")
        _check_seal(raw, "resume_seal", compute_resume_event_seal, "resume_events", idx)
        rid = _validate_id(raw.get("resume_id"), f"resume_events[{idx}].resume_id", redactions)
        crid = _canon_id(rid)
        sid = _validate_id(raw.get("session_id"), f"resume_events[{idx}].session_id", redactions)
        osid = _validate_id(raw.get("original_session_id"), f"resume_events[{idx}].original_session_id", redactions)
        wid = _validate_id(raw.get("worker_id"), f"resume_events[{idx}].worker_id", redactions)
        owid = _validate_id(raw.get("original_worker_id"), f"resume_events[{idx}].original_worker_id", redactions)
        fid = _validate_id(raw.get("fleet_id"), f"resume_events[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"resume_events[{idx}].surface")
        seq_no = _require_strict_int(raw.get("sequence_no"), f"resume_events[{idx}].sequence_no", min_val=0)
        rep_dig = _normalize_digest(raw.get("replayed_entry_digest"), f"resume_events[{idx}].replayed_entry_digest", allow_null=True)
        orig_dig = _normalize_digest(raw.get("original_entry_digest"), f"resume_events[{idx}].original_entry_digest", allow_null=True)
        rstat, rstat_unk = _normalize_enum_closed(raw.get("replay_status"), f"resume_events[{idx}].replay_status", REPLAY_STATUSES, _REPLAY_STATUS_ALIASES)
        reconciled = _require_strict_bool(raw.get("reconciled"), f"resume_events[{idx}].reconciled") if raw.get("reconciled") is not None else False
        consent = _require_strict_bool(raw.get("consent_recorded"), f"resume_events[{idx}].consent_recorded") if raw.get("consent_recorded") is not None else False
        cred_del = _require_strict_bool(raw.get("credentials_delivered"), f"resume_events[{idx}].credentials_delivered") if raw.get("credentials_delivered") is not None else False
        ctx_del = _require_strict_bool(raw.get("context_delivered"), f"resume_events[{idx}].context_delivered") if raw.get("context_delivered") is not None else False
        wb_ver = _require_strict_bool(raw.get("worker_binding_verified"), f"resume_events[{idx}].worker_binding_verified") if raw.get("worker_binding_verified") is not None else False
        sb_ver = _require_strict_bool(raw.get("session_binding_verified"), f"resume_events[{idx}].session_binding_verified") if raw.get("session_binding_verified") is not None else False
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"resume_events[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"resume_events[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if crid in seen_rids:
            dups.append(f"resume:{crid}")
            continue
        seen_rids.add(crid)
        out.append(
            {
                "input_index": idx,
                "resume_id": rid,
                "canon_resume_id": crid,
                "session_id": sid,
                "canon_session_id": _canon_id(sid),
                "original_session_id": osid,
                "canon_original_session_id": _canon_id(osid),
                "worker_id": wid,
                "canon_worker_id": _canon_id(wid),
                "original_worker_id": owid,
                "canon_original_worker_id": _canon_id(owid),
                "fleet_id": fid,
                "surface": surf,
                "sequence_no": seq_no,
                "replayed_entry_digest": rep_dig,
                "original_entry_digest": orig_dig,
                "replay_status": rstat,
                "replay_status_unknown": rstat_unk,
                "reconciled": reconciled,
                "consent_recorded": consent,
                "credentials_delivered": cred_del,
                "context_delivered": ctx_del,
                "worker_binding_verified": wb_ver,
                "session_binding_verified": sb_ver,
                "recorded_at_utc": rec_at,
                "declared_current": decl_cur,
            }
        )
    return out, sorted(set(dups))


# ---------------------------------------------------------------------------
# Inventory reconciliation
# ---------------------------------------------------------------------------


def _reconcile_inventory(
    *,
    inventory: Mapping[str, Any] | None,
    reference_inventory: Mapping[str, Any] | None,
    sessions: Mapping[str, Mapping[str, Any]],
    entries: Sequence[Mapping[str, Any]],
    storage_events: Mapping[str, Mapping[str, Any]],
    resume_events: Sequence[Mapping[str, Any]],
    declared_scope: str | None,
    redactions: list[dict[str, str]],
) -> tuple[str | None, list[str], list[str], list[str], list[str], dict[str, set[int]]]:
    unknown_r: list[str] = []
    block_r: list[str] = []
    out_of_inv: list[str] = []
    contradictions: list[str] = []
    declared_seqs_by_session: dict[str, set[int]] = {}

    present_sessions = set(sessions.keys())
    present_entries = {e["canon_entry_id"] for e in entries}
    present_storage = set(storage_events.keys())
    present_resumes = {r["canon_resume_id"] for r in resume_events}

    if inventory is None:
        unknown_r.append("absent_inventory")
        if isinstance(declared_scope, str) and is_fleet_whole_scope(declared_scope) and (not present_sessions or not present_entries):
            unknown_r.append("whole_scope_label_with_zero_denominator")
        return None, unknown_r, block_r, out_of_inv, contradictions, declared_seqs_by_session

    if not isinstance(inventory, Mapping):
        raise DurableTurnLedgerFailure("type_error", "inventory must be mapping or null")
    unk_keys = sorted(set(inventory.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk_keys:
        raise DurableTurnLedgerFailure("unknown_key", f"Unknown inventory key(s): {unk_keys}")
    if inventory.get("schema") != INVENTORY_SCHEMA:
        raise DurableTurnLedgerFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    inv_seal = _check_seal(inventory, "inventory_seal", compute_inventory_seal, "inventory", 0)

    count_checks = (
        ("declared_session_count", len(present_sessions), True),
        ("declared_entry_count", len(present_entries), True),
        ("declared_storage_event_count", len(present_storage), False),
        ("declared_resume_event_count", len(present_resumes), False),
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

    def _parse_id_set(raw: Any, field: str) -> set[str] | None:
        if raw is None:
            unknown_r.append(f"absent_{field}")
            return None
        if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
            raise DurableTurnLedgerFailure("type_error", f"inventory.{field} must be sequence or null")
        return {_canon_id(_validate_id(x, f"inventory.{field}[{i}]", redactions)) for i, x in enumerate(raw)}

    ds = _parse_id_set(inventory.get("declared_session_ids"), "declared_session_ids")
    de = _parse_id_set(inventory.get("declared_entry_ids"), "declared_entry_ids")
    dst = _parse_id_set(inventory.get("declared_storage_event_ids"), "declared_storage_event_ids")
    dre = _parse_id_set(inventory.get("declared_resume_event_ids"), "declared_resume_event_ids")

    for key, dset, pset in (
        ("sessions", ds, present_sessions),
        ("entries", de, present_entries),
        ("storage_events", dst, present_storage),
        ("resume_events", dre, present_resumes),
    ):
        if dset is None:
            continue
        missing_ids = sorted(dset - pset)
        extra_ids = sorted(pset - dset)
        if missing_ids:
            unknown_r.append(f"missing_inventory_items:{key}:{len(missing_ids)}")
        if extra_ids:
            for eid in extra_ids:
                out_of_inv.append(f"{key}:{eid}")
            block_r.append(f"out_of_inventory_items:{key}:{len(extra_ids)}")

    raw_sbs = inventory.get("declared_sequences_by_session")
    if raw_sbs is not None:
        if not isinstance(raw_sbs, Mapping):
            raise DurableTurnLedgerFailure("type_error", "inventory.declared_sequences_by_session must be mapping or null")
        for s_key, s_vals in raw_sbs.items():
            cs_key = _canon_id(_validate_id(s_key, "inventory.declared_sequences_by_session.key", redactions))
            parsed = _parse_int_seq_list(s_vals, f"inventory.declared_sequences_by_session[{s_key}]")
            if parsed is None:
                unknown_r.append(f"absent_declared_sequences:{cs_key}")
            else:
                declared_seqs_by_session[cs_key] = set(parsed)

    # Reference inventory detects inventory-weakening (dropping sessions/entries to shrink denominator)
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise DurableTurnLedgerFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REF_INVENTORY_KEYS)
        if unk_ref:
            raise DurableTurnLedgerFailure("unknown_key", f"Unknown reference_inventory key(s): {unk_ref}")
        for rfield, actual_set in (
            ("session_ids", present_sessions),
            ("entry_ids", present_entries),
            ("storage_event_ids", present_storage),
            ("resume_event_ids", present_resumes),
        ):
            rvals = reference_inventory.get(rfield)
            if rvals is None:
                continue
            if isinstance(rvals, (str, bytes)) or not isinstance(rvals, Sequence):
                raise DurableTurnLedgerFailure("type_error", f"reference_inventory.{rfield} must be sequence")
            ref_set = {_canon_id(str(x).strip()) for x in rvals}
            dropped = sorted(ref_set - actual_set)
            if dropped:
                block_r.append(f"inventory_weakened_refused:{rfield}:dropped={len(dropped)}")

    eff_scope = declared_scope or inventory.get("declared_scope")
    if isinstance(eff_scope, str) and is_fleet_whole_scope(eff_scope):
        if not present_sessions or not present_entries:
            unknown_r.append("whole_scope_label_with_zero_denominator")
        if reference_inventory is not None:
            for rfield, actual_set in (("session_ids", present_sessions), ("entry_ids", present_entries)):
                rvals = reference_inventory.get(rfield)
                if not rvals:
                    continue
                ref_set = {_canon_id(str(x).strip()) for x in rvals}
                if ref_set > actual_set:
                    block_r.append("subset_presented_as_whole_scope_refused")
                    break

    return inv_seal, unknown_r, block_r, sorted(out_of_inv), contradictions, declared_seqs_by_session


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_durable_turn_ledger(
    *,
    ledger_run_id: str,
    surface: str = "generic_fixture",
    node_id: str = "dtl-default",
    fleet_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    sessions: Sequence[Mapping[str, Any]] | None = None,
    entries: Sequence[Mapping[str, Any]] | None = None,
    storage_events: Sequence[Mapping[str, Any]] | None = None,
    resume_events: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate offline write-ahead durable turn ledger invariants."""
    redactions: list[dict[str, str]] = []
    run_id = _validate_id(ledger_run_id, "ledger_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise DurableTurnLedgerFailure("invalid_surface", f"Unknown surface: {surf}")
    nid_root = _validate_id(node_id, "node_id", redactions)
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else None
    as_of_dt = (
        _parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_utc is not None
        else datetime(2026, 12, 30, 0, 0, 0, tzinfo=timezone.utc)
    )
    as_of_str = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    eff_policy, policy_seal = validate_policy(policy)
    seq_floor: int = eff_policy["min_sequence_floor"]
    safe_lbl, lbl_redacted = _sanitize_text_field(declared_label, "declared_label", redactions)
    safe_scope, _ = _sanitize_text_field(declared_scope, "declared_scope", redactions)

    for name, obj in (
        ("inventory", inventory),
        ("reference_inventory", reference_inventory),
        ("sessions", sessions),
        ("entries", entries),
        ("storage_events", storage_events),
        ("resume_events", resume_events),
    ):
        _reject_float_nan_anywhere(obj, name)

    norm_sessions, dup_ses = _normalize_sessions(sessions, max_items=eff_policy["max_sessions"], redactions=redactions)
    norm_entries, dup_ent = _normalize_entries(entries, max_items=eff_policy["max_entries"], redactions=redactions)
    norm_storage, dup_str = _normalize_storage_events(storage_events, max_items=eff_policy["max_storage_events"], redactions=redactions)
    norm_resumes, dup_res = _normalize_resume_events(resume_events, max_items=eff_policy["max_resume_events"], redactions=redactions)
    duplicate_items = sorted(set(dup_ses + dup_ent + dup_str + dup_res))

    inv_seal, inv_unk, inv_blk, out_of_inv, contradictions, decl_seqs_inv = _reconcile_inventory(
        inventory=inventory,
        reference_inventory=reference_inventory,
        sessions=norm_sessions,
        entries=norm_entries,
        storage_events=norm_storage,
        resume_events=norm_resumes,
        declared_scope=safe_scope,
        redactions=redactions,
    )

    block_reasons: list[str] = list(inv_blk)
    unknown_reasons: list[str] = list(inv_unk)
    partial_reasons: list[str] = []
    stale_records: list[str] = []
    sequence_gaps: list[str] = []
    sequence_duplicates: list[str] = []
    out_of_order_entries: list[str] = []
    interleaved_sessions: list[str] = []
    clock_skewed_entries: list[str] = []
    crash_window_unknown_intents: list[str] = []
    orphan_results: list[str] = []
    idempotency_violations: list[str] = []
    persist_order_violations: list[str] = []
    storage_failures: list[str] = []
    replay_violations: list[str] = []
    binding_violations: list[str] = []
    polarity_unknown = False

    if not norm_sessions:
        unknown_reasons.append("empty_sessions")
    if not norm_entries:
        unknown_reasons.append("empty_entries")
        if isinstance(safe_scope, str) and is_fleet_whole_scope(safe_scope):
            unknown_reasons.append("whole_scope_label_with_zero_denominator")
    if duplicate_items:
        unknown_reasons.append(f"duplicate_items:{len(duplicate_items)}")
    if lbl_redacted:
        block_reasons.append("identifier_or_secret_in_declared_label")

    # Record-level declared_label binding at EVERY level and depth!
    for col_name, col_obj in (
        ("inventory", inventory),
        ("sessions", sessions),
        ("entries", entries),
        ("storage_events", storage_events),
        ("resume_events", resume_events),
    ):
        if _audit_declared_labels_recursive(
            col_obj,
            col_name,
            redactions=redactions,
            block_reasons=block_reasons,
            unknown_reasons=unknown_reasons,
        ):
            polarity_unknown = True

    label_is_fav = _is_favourable_label(safe_lbl)
    if safe_lbl is not None and not lbl_redacted:
        pcls, prsn = _check_label_polarity(safe_lbl)
        if pcls == "unknown":
            polarity_unknown = True
            unknown_reasons.append(prsn)
        elif pcls == "contradict":
            block_reasons.append(prsn)

    # 1) Session-level checks
    for csid, srec in sorted(norm_sessions.items()):
        if srec["surface"] != surf:
            block_reasons.append(f"cross_surface_session_refused:{csid}")
        if eff_fleet is not None and srec["fleet_id"] is not None and srec["fleet_id"] != eff_fleet:
            block_reasons.append(f"cross_fleet_session_refused:{csid}")
        if srec["declared_current"] and srec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"session:{csid}")
            block_reasons.append(f"future_dated_session:{csid}")
        if not srec["declared_current"]:
            stale_records.append(f"session:{csid}")
            block_reasons.append(f"stale_session_presented_current:{csid}")
        if srec["crashed"] and srec["turns_before_crash"] is None:
            unknown_reasons.append(f"crashed_session_missing_turns_before_crash:{csid}")

    # 2) Input-order checks: detect interleaved sessions, out-of-order sequences, and clock skew
    #    (never silently sort into a clean ledger!)
    closed_sessions_seen: set[str] = set()
    prev_session: str | None = None
    last_seq_by_ses: dict[str, int] = {}
    last_ts_by_ses: dict[str, datetime] = {}
    entries_by_ses: dict[str, list[dict[str, Any]]] = {}
    entries_by_ses_seq: dict[tuple[str, int], list[dict[str, Any]]] = {}

    for erec in norm_entries:
        csid = erec["canon_session_id"]
        if prev_session is not None and csid != prev_session:
            if csid in closed_sessions_seen:
                interleaved_sessions.append(csid)
                block_reasons.append(f"interleaved_session_entries_refused:{csid}")
            closed_sessions_seen.add(prev_session)
        prev_session = csid

        if csid in last_seq_by_ses:
            if erec["sequence_no"] < last_seq_by_ses[csid]:
                out_of_order_entries.append(f"{csid}:seq={erec['sequence_no']}<prev={last_seq_by_ses[csid]}")
                block_reasons.append(f"out_of_order_sequence_refused:{csid}:{erec['canon_entry_id']}")
            elif erec["sequence_no"] > last_seq_by_ses[csid] and erec["recorded_at_utc"] < last_ts_by_ses[csid]:
                clock_skewed_entries.append(f"{csid}:seq={erec['sequence_no']}")
                partial_reasons.append(f"clock_skew_detected:{csid}:{erec['canon_entry_id']}")
        last_seq_by_ses[csid] = max(last_seq_by_ses.get(csid, erec["sequence_no"]), erec["sequence_no"])
        if csid not in last_ts_by_ses or erec["recorded_at_utc"] > last_ts_by_ses[csid]:
            last_ts_by_ses[csid] = erec["recorded_at_utc"]

        entries_by_ses.setdefault(csid, []).append(erec)
        entries_by_ses_seq.setdefault((csid, erec["sequence_no"]), []).append(erec)

    # 3) Per-entry persist-before-show, execute, result-before-next-turn, floor, idempotency, binding
    intents_by_ses_id: dict[tuple[str, str], dict[str, Any]] = {}
    results_by_ses_intent: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for erec in norm_entries:
        eid = erec["canon_entry_id"]
        csid = erec["canon_session_id"]
        seq_no = erec["sequence_no"]

        srec = norm_sessions.get(csid)
        if srec is None:
            unknown_reasons.append(f"entry_unknown_session:{eid}:{csid}")
        else:
            if erec["canon_worker_id"] != srec["canon_worker_id"]:
                binding_violations.append(f"entry_worker_mismatch:{eid}")
                block_reasons.append(f"entry_worker_session_mismatch:{eid}")
        if erec["surface"] != surf:
            block_reasons.append(f"cross_surface_entry_refused:{eid}")
        if eff_fleet is not None and erec["fleet_id"] is not None and erec["fleet_id"] != eff_fleet:
            block_reasons.append(f"cross_fleet_entry_refused:{eid}")
        if erec["declared_current"] and erec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"entry:{eid}")
            block_reasons.append(f"future_dated_entry:{eid}")
        if not erec["declared_current"]:
            stale_records.append(f"entry:{eid}")
            block_reasons.append(f"stale_entry_presented_current:{eid}")
        if seq_no < seq_floor:
            block_reasons.append(f"sequence_below_floor:{eid}:seq={seq_no}<floor={seq_floor}")
        if erec["entry_kind_unknown"]:
            unknown_reasons.append(f"unknown_entry_kind:{eid}")
        if erec["durability_status_unknown"] or erec["durability_status"] == "unknown":
            unknown_reasons.append(f"unknown_durability_status:{eid}")

        p_ord = erec["persisted_order"]
        s_ord = erec["shown_order"]
        e_ord = erec["executed_order"]
        n_ord = erec["next_turn_order"]
        is_persisted = erec["durability_status"] == "persisted" and p_ord is not None

        # Persist-before-show
        if s_ord is not None:
            if not is_persisted:
                persist_order_violations.append(f"shown_unpersisted:{eid}")
                block_reasons.append(f"shown_but_unpersisted_refused:{eid}")
            elif p_ord is not None and p_ord >= s_ord:
                persist_order_violations.append(f"shown_before_persisted:{eid}")
                block_reasons.append(f"shown_before_persisted_refused:{eid}")

        # Persist-before-execute
        if e_ord is not None:
            if not is_persisted:
                persist_order_violations.append(f"executed_unrecorded:{eid}")
                block_reasons.append(f"executed_but_unrecorded_refused:{eid}")
            elif p_ord is not None and p_ord >= e_ord:
                persist_order_violations.append(f"executed_before_persisted:{eid}")
                block_reasons.append(f"executed_before_persisted_refused:{eid}")

        # Unpersisted without show/execute is still a durability violation / contradiction
        if erec["durability_status"] == "unpersisted":
            if erec["declared_durability_label"] and _is_favourable_label(erec["declared_durability_label"]):
                contradictions.append(f"durability_label_contradicted_by_unpersisted_entry:{eid}")
            elif srec and srec["declared_durability_label"] and _is_favourable_label(srec["declared_durability_label"]):
                contradictions.append(f"session_durability_label_contradicted_by_unpersisted_entry:{eid}")
            if not (s_ord is not None or e_ord is not None):
                partial_reasons.append(f"unpersisted_entry:{eid}")

        # Result persisted before next turn
        if erec["entry_kind"] == "result":
            if n_ord is not None:
                if not is_persisted:
                    persist_order_violations.append(f"result_unpersisted_before_next_turn:{eid}")
                    block_reasons.append(f"result_unpersisted_before_next_turn_refused:{eid}")
                elif p_ord is not None and p_ord >= n_ord:
                    persist_order_violations.append(f"result_after_next_turn:{eid}")
                    block_reasons.append(f"result_after_next_turn_refused:{eid}")
            if erec["canon_intent_id"] is None:
                unknown_reasons.append(f"result_missing_intent_id:{eid}")
            else:
                results_by_ses_intent.setdefault((csid, erec["canon_intent_id"]), []).append(erec)
        elif erec["entry_kind"] == "intent":
            link_id = erec["canon_intent_id"] or eid
            intents_by_ses_id[(csid, link_id)] = erec
            if erec["mutating"]:
                ikey = erec["idempotency_key"]
                if erec["idempotency_key_redacted"]:
                    idempotency_violations.append(f"redacted_idempotency_key:{eid}")
                    block_reasons.append(f"idempotency_key_invalid:{eid}")
                elif ikey is None or _pg_is_degenerate_text(ikey):
                    idempotency_violations.append(f"missing_idempotency_key:{eid}")
                    block_reasons.append(f"mutating_intent_missing_idempotency_key:{eid}")
                if erec["intent_digest"] is None or erec["idempotency_bound_digest"] is None:
                    idempotency_violations.append(f"unbound_idempotency_digest:{eid}")
                    block_reasons.append(f"mutating_intent_idempotency_unbound:{eid}")
                elif erec["idempotency_bound_digest"] != erec["intent_digest"]:
                    idempotency_violations.append(f"idempotency_digest_mismatch:{eid}")
                    block_reasons.append(f"idempotency_digest_mismatch_refused:{eid}")

    # 3b) Ledger-wide idempotency key uniqueness: one canonical key must reconcile
    #     to exactly one intent digest and one session across all entries (catches
    #     non-adjacent, cross-session, and post-crash replay key reuse; same key +
    #     same digest + same session retry remains allowed as declared dedupe).
    idemp_key_records: dict[str, list[dict[str, Any]]] = {}
    for erec in norm_entries:
        ikey = erec["idempotency_key"]
        if ikey is not None and not erec["idempotency_key_redacted"] and not _pg_is_degenerate_text(ikey):
            idemp_key_records.setdefault(_canon_id(ikey), []).append(erec)
    for ckey, k_recs in sorted(idemp_key_records.items()):
        distinct_digests = {r["intent_digest"] for r in k_recs if r["intent_digest"] is not None}
        distinct_bound_digests = {
            r["idempotency_bound_digest"] for r in k_recs if r["idempotency_bound_digest"] is not None
        }
        has_missing_digest = any(r["intent_digest"] is None for r in k_recs)
        distinct_sessions = {r["canon_session_id"] for r in k_recs}
        if (
            len(distinct_digests) > 1
            or len(distinct_bound_digests) > 1
            or (distinct_digests and distinct_bound_digests and distinct_digests != distinct_bound_digests)
            or (has_missing_digest and (distinct_digests or distinct_bound_digests))
        ):
            idempotency_violations.append(f"idempotency_key_digest_conflict:{ckey}")
            block_reasons.append(f"idempotency_key_reused_across_digests:{ckey}")
        if len(distinct_sessions) > 1:
            idempotency_violations.append(f"idempotency_key_session_conflict:{ckey}")
            block_reasons.append(f"idempotency_key_reused_across_sessions:{ckey}")

    # 4) Crash-window honesty: intent without result = outcome unknown; orphan result = contradiction
    unresolved_intent_seqs: dict[tuple[str, int], dict[str, Any]] = {}
    for (csid, link_id), irec in sorted(intents_by_ses_id.items()):
        res_list = results_by_ses_intent.get((csid, link_id), [])
        if not res_list:
            crash_window_unknown_intents.append(f"{csid}:{irec['canon_entry_id']}")
            unknown_reasons.append(f"crash_window_intent_without_result:{csid}:{irec['canon_entry_id']}")
            unresolved_intent_seqs[(csid, irec["sequence_no"])] = irec
        else:
            for rrec in res_list:
                if irec["intent_digest"] is not None and rrec["intent_digest"] is not None:
                    if rrec["intent_digest"] != irec["intent_digest"]:
                        contradictions.append(f"result_intent_digest_mismatch:{csid}:{rrec['canon_entry_id']}")
                if rrec["sequence_no"] <= irec["sequence_no"]:
                    persist_order_violations.append(f"result_sequence_not_after_intent:{rrec['canon_entry_id']}")
                    block_reasons.append(f"intent_result_order_inverted_refused:{rrec['canon_entry_id']}")

    for (csid, link_id), res_list in sorted(results_by_ses_intent.items()):
        if (csid, link_id) not in intents_by_ses_id:
            for rrec in res_list:
                orphan_results.append(f"{csid}:{rrec['canon_entry_id']}")
                unknown_reasons.append(f"orphan_result_without_intent:{csid}:{rrec['canon_entry_id']}")

    # 5) Ordering denominator (per session & overall):
    #    declared_total == present + gaps + duplicates + unknown
    all_ses_keys = sorted(set(norm_sessions.keys()) | set(entries_by_ses.keys()) | set(decl_seqs_inv.keys()))
    per_session_ordering: dict[str, dict[str, Any]] = {}
    ord_total = 0
    ord_present = 0
    ord_gaps = 0
    ord_dups = 0
    ord_unknown = 0
    ord_extra = 0

    for csid in all_ses_keys:
        srec = norm_sessions.get(csid)
        ses_entries = entries_by_ses.get(csid, [])
        obs_seqs = {e["sequence_no"] for e in ses_entries}
        decl_set: set[int] | None = None
        if csid in decl_seqs_inv:
            decl_set = decl_seqs_inv[csid]
        elif srec is not None and srec["declared_sequence_numbers"] is not None:
            decl_set = set(srec["declared_sequence_numbers"])

        s_present = 0
        s_gaps = 0
        s_dups = 0
        s_unknown = 0
        s_extra = 0

        if decl_set is None:
            if not ses_entries:
                s_total = 0
                unknown_reasons.append(f"absent_sequence_declaration:{csid}")
            else:
                # Without declared sequence set, observed entries count in denominator; flag absent declaration
                unknown_reasons.append(f"absent_sequence_declaration:{csid}")
                for seq in sorted(obs_seqs):
                    bucket = entries_by_ses_seq.get((csid, seq), [])
                    if len(bucket) > 1:
                        s_dups += 1
                        sequence_duplicates.append(f"{csid}:seq={seq}:count={len(bucket)}")
                        block_reasons.append(f"sequence_duplicate_refused:{csid}:seq={seq}")
                    else:
                        s_unknown += 1
                s_total = len(obs_seqs)
        else:
            s_total = len(decl_set)
            if s_total == 0:
                unknown_reasons.append(f"zero_declared_sequence:{csid}")
            for seq in sorted(decl_set):
                bucket = entries_by_ses_seq.get((csid, seq), [])
                if not bucket:
                    s_gaps += 1
                    sequence_gaps.append(f"{csid}:seq={seq}")
                    unknown_reasons.append(f"sequence_gap:{csid}:seq={seq}")
                    if srec and srec["declared_durability_label"] and _is_favourable_label(srec["declared_durability_label"]):
                        contradictions.append(f"durability_label_contradicted_by_missing_entry:{csid}:seq={seq}")
                elif len(bucket) > 1:
                    s_dups += 1
                    sequence_duplicates.append(f"{csid}:seq={seq}:count={len(bucket)}")
                    block_reasons.append(f"sequence_duplicate_refused:{csid}:seq={seq}")
                else:
                    e0 = bucket[0]
                    if e0["durability_status_unknown"] or e0["durability_status"] == "unknown" or e0["entry_kind_unknown"]:
                        s_unknown += 1
                    else:
                        s_present += 1
            extra_seqs = sorted(obs_seqs - decl_set)
            for eseq in extra_seqs:
                s_extra += 1
                out_of_inv.append(f"sequence:{csid}:{eseq}")
                block_reasons.append(f"undeclared_sequence_entry_refused:{csid}:seq={eseq}")
            if s_extra > 0:
                contradictions.append(f"declared_vs_present_sequence_mismatch:{csid}:declared={s_total}:present={len(obs_seqs)}")

        per_session_ordering[csid] = {
            "declared_total": s_total,
            "present": s_present,
            "gaps": s_gaps,
            "duplicates": s_dups,
            "unknown": s_unknown,
            "extra_undeclared": s_extra,
            "reconciled": (s_present + s_gaps + s_dups + s_unknown) == s_total,
        }
        ord_total += s_total
        ord_present += s_present
        ord_gaps += s_gaps
        ord_dups += s_dups
        ord_unknown += s_unknown
        ord_extra += s_extra

    ordering_denom = {
        "declared_total": ord_total,
        "present": ord_present,
        "gaps": ord_gaps,
        "duplicates": ord_dups,
        "unknown": ord_unknown,
        "extra_undeclared": ord_extra,
        "reconciled": (ord_present + ord_gaps + ord_dups + ord_unknown) == ord_total,
    }

    # 6) Storage event checks (failure/full/unavailable = stop-and-name, never show-then-hope)
    for cev_id, st_rec in sorted(norm_storage.items()):
        if st_rec["surface"] != surf:
            block_reasons.append(f"cross_surface_storage_event_refused:{cev_id}")
        if eff_fleet is not None and st_rec["fleet_id"] is not None and st_rec["fleet_id"] != eff_fleet:
            block_reasons.append(f"cross_fleet_storage_event_refused:{cev_id}")
        if st_rec["declared_current"] and st_rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"storage_event:{cev_id}")
            block_reasons.append(f"future_dated_storage_event:{cev_id}")
        if not st_rec["declared_current"]:
            stale_records.append(f"storage_event:{cev_id}")
            block_reasons.append(f"stale_storage_event_presented_current:{cev_id}")
        if st_rec["storage_status_unknown"] or st_rec["storage_status"] == "unknown":
            unknown_reasons.append(f"storage_status_unknown:{cev_id}")
        elif st_rec["storage_status"] in ("failed", "full", "unavailable"):
            storage_failures.append(f"{cev_id}:{st_rec['storage_status']}")
            block_reasons.append(f"storage_persist_failure:{st_rec['storage_status']}:{cev_id}")
            if st_rec["shown_despite_failure"]:
                persist_order_violations.append(f"shown_despite_storage_failure:{cev_id}")
                block_reasons.append(f"show_then_hope_after_storage_failure_refused:{cev_id}")
            if st_rec["declared_durability_label"] and _is_favourable_label(st_rec["declared_durability_label"]):
                contradictions.append(f"durability_label_contradicted_by_storage_failure:{cev_id}")
            st_ses = norm_sessions.get(st_rec["canon_session_id"])
            if st_ses and st_ses["declared_durability_label"] and _is_favourable_label(st_ses["declared_durability_label"]):
                contradictions.append(f"session_durability_label_contradicted_by_storage_failure:{cev_id}")

    # 7) Crash/replay denominator & resume binding/dedupe/ordering checks
    resumes_by_ses: dict[str, list[dict[str, Any]]] = {}
    seen_resume_keys: set[tuple[str, int, str | None]] = set()
    prev_resume_seq_by_ses: dict[str, int] = {}

    for rrec in norm_resumes:
        rid = rrec["canon_resume_id"]
        csid = rrec["canon_session_id"]
        resumes_by_ses.setdefault(csid, []).append(rrec)

        if rrec["surface"] != surf:
            replay_violations.append(f"cross_surface_replay:{rid}")
            block_reasons.append(f"cross_surface_replay_refused:{rid}")
        if eff_fleet is not None and rrec["fleet_id"] is not None and rrec["fleet_id"] != eff_fleet:
            replay_violations.append(f"cross_fleet_replay:{rid}")
            block_reasons.append(f"cross_fleet_replay_refused:{rid}")
        if rrec["declared_current"] and rrec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"resume:{rid}")
            block_reasons.append(f"future_dated_resume:{rid}")
        if not rrec["declared_current"]:
            stale_records.append(f"resume:{rid}")
            block_reasons.append(f"stale_resume_presented_current:{rid}")
        if rrec["canon_original_session_id"] != csid:
            replay_violations.append(f"cross_session_replay:{rid}")
            block_reasons.append(f"cross_session_replay_refused:{rid}")

        srec = norm_sessions.get(csid)
        if srec is None:
            unknown_reasons.append(f"resume_unknown_session:{rid}:{csid}")
        elif rrec["canon_worker_id"] != srec["canon_worker_id"] or rrec["canon_original_worker_id"] != srec["canon_worker_id"]:
            binding_violations.append(f"resume_worker_mismatch:{rid}")
            block_reasons.append(f"resume_worker_identity_mismatch_refused:{rid}")
        if rrec["canon_worker_id"] != rrec["canon_original_worker_id"]:
            binding_violations.append(f"resume_worker_changed:{rid}")
            block_reasons.append(f"resume_worker_identity_mismatch_refused:{rid}")

        if (rrec["credentials_delivered"] or rrec["context_delivered"]) and not (
            rrec["worker_binding_verified"] and rrec["session_binding_verified"]
        ):
            binding_violations.append(f"delivered_before_binding_verified:{rid}")
            block_reasons.append(f"resume_delivered_before_binding_verified_refused:{rid}")

        # Duplicate delivery on resume (same session, sequence, digest)
        dkey = (csid, rrec["sequence_no"], rrec["replayed_entry_digest"])
        if dkey in seen_resume_keys or rrec["replay_status"] == "duplicated":
            replay_violations.append(f"duplicate_resume_delivery:{rid}")
            block_reasons.append(f"duplicate_delivery_on_resume_refused:{rid}")
        seen_resume_keys.add(dkey)

        # Replay ordering check
        if csid in prev_resume_seq_by_ses and rrec["sequence_no"] < prev_resume_seq_by_ses[csid]:
            replay_violations.append(f"replay_reordered:{rid}")
            block_reasons.append(f"replay_reordered_refused:{rid}")
        prev_resume_seq_by_ses[csid] = max(prev_resume_seq_by_ses.get(csid, rrec["sequence_no"]), rrec["sequence_no"])
        if rrec["replay_status"] == "reordered":
            replay_violations.append(f"replay_reordered:{rid}")
            block_reasons.append(f"replay_reordered_refused:{rid}")

        # Reconcile replayed digest against original entry digest
        orig_bucket = entries_by_ses_seq.get((csid, rrec["sequence_no"]), [])
        orig_entry = orig_bucket[0] if len(orig_bucket) == 1 else None
        if rrec["replay_status"] == "substituted":
            replay_violations.append(f"replay_substituted:{rid}")
            block_reasons.append(f"replay_substituted_refused:{rid}")
        elif rrec["replay_status"] == "dropped":
            replay_violations.append(f"replay_dropped:{rid}")
            partial_reasons.append(f"replay_dropped:{rid}")
        elif orig_entry is not None:
            if rrec["replayed_entry_digest"] is None or rrec["replayed_entry_digest"] != orig_entry["entry_digest"]:
                replay_violations.append(f"replay_digest_mismatch:{rid}")
                block_reasons.append(f"replay_substituted_refused:{rid}")
            if rrec["original_entry_digest"] is not None and rrec["original_entry_digest"] != orig_entry["entry_digest"]:
                contradictions.append(f"resume_original_digest_mismatch:{rid}")
        elif rrec["replayed_entry_digest"] is not None and rrec["original_entry_digest"] is not None and rrec["replayed_entry_digest"] != rrec["original_entry_digest"]:
            replay_violations.append(f"replay_digest_mismatch:{rid}")
            block_reasons.append(f"replay_substituted_refused:{rid}")

        # Mutating crash-window intent requires reconciliation AND consent on resume
        unres = unresolved_intent_seqs.get((csid, rrec["sequence_no"]))
        if unres is not None and unres["mutating"]:
            if not (rrec["reconciled"] and rrec["consent_recorded"]):
                replay_violations.append(f"mutating_resume_without_consent:{rid}")
                block_reasons.append(f"mutating_intent_resumed_without_reconciliation_or_consent:{rid}")

    per_session_crash_replay: dict[str, dict[str, Any]] = {}
    cr_total = 0
    cr_restored = 0
    cr_lost = 0
    cr_unknown = 0
    for csid in sorted(norm_sessions.keys()):
        srec = norm_sessions[csid]
        if not srec["crashed"]:
            continue
        tbc = srec["turns_before_crash"]
        r_list = resumes_by_ses.get(csid, [])
        if tbc is None:
            unknown_reasons.append(f"crash_denominator_absent:{csid}")
            per_session_crash_replay[csid] = {
                "turns_before_crash": 0,
                "restored": 0,
                "declared_lost": 0,
                "unknown": 0,
                "reconciled": False,
            }
            continue
        # Account for each replayed sequence uniquely (duplicates/violations already blocked)
        seq_status: dict[int, str] = {}
        for rrec in r_list:
            sq = rrec["sequence_no"]
            if rrec["replay_status_unknown"] or rrec["replay_status"] == "unknown":
                seq_status[sq] = "unknown"
            elif rrec["replay_status"] == "declared_lost":
                seq_status.setdefault(sq, "declared_lost")
            elif rrec["replay_status"] == "restored":
                seq_status.setdefault(sq, "restored")
            else:
                seq_status[sq] = "unknown"
        s_res = sum(1 for v in seq_status.values() if v == "restored")
        s_lost = sum(1 for v in seq_status.values() if v == "declared_lost")
        s_unk = sum(1 for v in seq_status.values() if v == "unknown")
        # Dropped turns (tbc > accounted) count as unknown in denominator!
        accounted = s_res + s_lost + s_unk
        if accounted < tbc:
            missing_cnt = tbc - accounted
            s_unk += missing_cnt
            unknown_reasons.append(f"crash_replay_missing_turns:{csid}:count={missing_cnt}")
        elif accounted > tbc:
            contradictions.append(f"crash_replay_exceeds_turns_before_crash:{csid}:declared={tbc}:accounted={accounted}")
        if s_unk > 0:
            unknown_reasons.append(f"crash_replay_unknown_turns:{csid}:count={s_unk}")
        if s_lost > 0:
            partial_reasons.append(f"crash_replay_declared_lost:{csid}:count={s_lost}")
        per_session_crash_replay[csid] = {
            "turns_before_crash": tbc,
            "restored": s_res,
            "declared_lost": s_lost,
            "unknown": s_unk,
            "reconciled": (s_res + s_lost + s_unk) == tbc,
        }
        cr_total += tbc
        cr_restored += s_res
        cr_lost += s_lost
        cr_unknown += s_unk

    crash_replay_denom = {
        "turns_before_crash": cr_total,
        "restored": cr_restored,
        "declared_lost": cr_lost,
        "unknown": cr_unknown,
        "reconciled": (cr_restored + cr_lost + cr_unknown) == cr_total,
    }

    if contradictions:
        block_reasons.append(f"contradictions:{len(set(contradictions))}")

    # Verdict precedence
    reasons: list[str] = []
    if block_reasons:
        verdict = VERDICT_BLOCKED
        ledger_phase = "blocked"
        reasons.extend(block_reasons)
        reasons.extend(partial_reasons)
        reasons.extend(unknown_reasons)
    elif polarity_unknown:
        verdict = VERDICT_UNKNOWN_POLARITY
        ledger_phase = "unknown"
        reasons.extend(unknown_reasons)
        reasons.extend(partial_reasons)
    elif unknown_reasons:
        verdict = VERDICT_UNKNOWN
        ledger_phase = "unknown"
        reasons.extend(unknown_reasons)
        reasons.extend(partial_reasons)
    elif partial_reasons:
        verdict = VERDICT_PARTIAL
        ledger_phase = "partial"
        reasons.extend(partial_reasons)
    elif (
        ordering_denom["reconciled"]
        and ordering_denom["declared_total"] >= 1
        and ordering_denom["gaps"] == 0
        and ordering_denom["duplicates"] == 0
        and ordering_denom["unknown"] == 0
        and ordering_denom["extra_undeclared"] == 0
        and crash_replay_denom["reconciled"]
        and crash_replay_denom["declared_lost"] == 0
        and crash_replay_denom["unknown"] == 0
        and not crash_window_unknown_intents
        and not orphan_results
        and not storage_failures
        and not persist_order_violations
        and not replay_violations
        and not binding_violations
        and not idempotency_violations
    ):
        verdict = VERDICT_LEDGER_COMPLETE
        ledger_phase = "reconciled"
    else:
        verdict = VERDICT_UNKNOWN
        ledger_phase = "unknown"
        reasons.append("unreconciled_ledger_state")

    if label_is_fav and verdict not in COMPLETE_VERDICTS:
        verdict = VERDICT_BLOCKED
        ledger_phase = "blocked"
        reasons.append("favourable_label_contradicts_shape_refused")

    if verdict in COMPLETE_VERDICTS:
        bind_payload = {
            "ledger_run_id": run_id,
            "surface": surf,
            "sessions": sorted(norm_sessions.keys()),
            "entries": sorted(e["canon_entry_id"] for e in norm_entries),
            "storage_events": sorted(norm_storage.keys()),
            "resume_events": sorted(r["canon_resume_id"] for r in norm_resumes),
        }
        digest = canonical_input_digest(bind_payload)
        rb_res = RecordBindingResult(
            surface="durable_turn_ledger",
            input_digest=digest,
            guard_version="1",
            ok=not (block_reasons or unknown_reasons or partial_reasons or redactions),
            has_block=bool(block_reasons or redactions),
            has_unknown=bool(unknown_reasons or partial_reasons),
            findings=(),
            checked_counts={
                "sessions": len(norm_sessions),
                "entries": len(norm_entries),
                "storage_events": len(norm_storage),
                "resume_events": len(norm_resumes),
            },
            declared_counts={
                "sessions": len(norm_sessions),
                "entries": len(norm_entries),
                "storage_events": len(norm_storage),
                "resume_events": len(norm_resumes),
            },
        )
        verdict, _ = _rbg_guard_complete(
            surface="durable_turn_ledger",
            candidate_verdict=verdict,
            complete_verdicts=COMPLETE_VERDICTS,
            binding_result=rb_res,
            expected_input_digest=digest,
            unknown_verdict=VERDICT_UNKNOWN,
            polarity_unknown_verdict=VERDICT_UNKNOWN_POLARITY,
            blocked_verdict=VERDICT_BLOCKED,
        )
        if verdict not in COMPLETE_VERDICTS:
            ledger_phase = "blocked" if verdict == VERDICT_BLOCKED else "unknown"

    counts = {
        "sessions_total": len(norm_sessions),
        "entries_total": len(norm_entries),
        "storage_events_total": len(norm_storage),
        "resume_events_total": len(norm_resumes),
        "ordering_declared_total": ordering_denom["declared_total"],
        "ordering_present": ordering_denom["present"],
        "ordering_gaps": ordering_denom["gaps"],
        "ordering_duplicates": ordering_denom["duplicates"],
        "ordering_unknown": ordering_denom["unknown"],
        "ordering_extra_undeclared": ordering_denom["extra_undeclared"],
        "crash_turns_before_crash": crash_replay_denom["turns_before_crash"],
        "crash_restored": crash_replay_denom["restored"],
        "crash_declared_lost": crash_replay_denom["declared_lost"],
        "crash_unknown": crash_replay_denom["unknown"],
        "sequence_gaps_count": len(set(sequence_gaps)),
        "sequence_duplicates_count": len(set(sequence_duplicates)),
        "out_of_order_entries_count": len(set(out_of_order_entries)),
        "interleaved_sessions_count": len(set(interleaved_sessions)),
        "clock_skewed_entries_count": len(set(clock_skewed_entries)),
        "crash_window_unknown_intents_count": len(set(crash_window_unknown_intents)),
        "orphan_results_count": len(set(orphan_results)),
        "idempotency_violations_count": len(set(idempotency_violations)),
        "persist_order_violations_count": len(set(persist_order_violations)),
        "storage_failures_count": len(set(storage_failures)),
        "replay_violations_count": len(set(replay_violations)),
        "binding_violations_count": len(set(binding_violations)),
        "contradictions_count": len(set(contradictions)),
        "stale_records_count": len(set(stale_records)),
        "out_of_inventory_count": len(out_of_inv),
        "duplicate_items_count": len(duplicate_items),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "ledger_run_id": run_id,
        "surface": surf,
        "fleet_id": eff_fleet,
        "as_of_utc": as_of_str,
        "node_id": nid_root,
        "verdict": verdict,
        "ledger_phase": ledger_phase,
        "absence_claimable": False,
        "verification_mode": "source_rederived",
        "unkeyed_seal_notice": "unkeyed_sha256_tamper_evident_not_keyed_signature",
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_redacted,
        "declared_scope": safe_scope,
        "effective_policy": eff_policy,
        "policy_seal": policy_seal,
        "inventory_seal": inv_seal,
        "counts": counts,
        "ordering_denominator": ordering_denom,
        "crash_replay_denominator": crash_replay_denom,
        "per_session_ordering": per_session_ordering,
        "per_session_crash_replay": per_session_crash_replay,
        "sequence_gaps": sorted(set(sequence_gaps)),
        "sequence_duplicates": sorted(set(sequence_duplicates)),
        "out_of_order_entries": sorted(set(out_of_order_entries)),
        "interleaved_sessions": sorted(set(interleaved_sessions)),
        "clock_skewed_entries": sorted(set(clock_skewed_entries)),
        "crash_window_unknown_intents": sorted(set(crash_window_unknown_intents)),
        "orphan_results": sorted(set(orphan_results)),
        "idempotency_violations": sorted(set(idempotency_violations)),
        "persist_order_violations": sorted(set(persist_order_violations)),
        "storage_failures": sorted(set(storage_failures)),
        "replay_violations": sorted(set(replay_violations)),
        "binding_violations": sorted(set(binding_violations)),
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
# Seal verification, verdict-shape cross-check, KG export & projections
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "sessions_total",
        "entries_total",
        "storage_events_total",
        "resume_events_total",
        "ordering_declared_total",
        "ordering_present",
        "ordering_gaps",
        "ordering_duplicates",
        "ordering_unknown",
        "ordering_extra_undeclared",
        "crash_turns_before_crash",
        "crash_restored",
        "crash_declared_lost",
        "crash_unknown",
        "sequence_gaps_count",
        "sequence_duplicates_count",
        "out_of_order_entries_count",
        "interleaved_sessions_count",
        "clock_skewed_entries_count",
        "crash_window_unknown_intents_count",
        "orphan_results_count",
        "idempotency_violations_count",
        "persist_order_violations_count",
        "storage_failures_count",
        "replay_violations_count",
        "binding_violations_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="ordering_denominator",
        total_key="declared_total",
        component_keys=("present", "gaps", "duplicates", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("gaps", "duplicates", "unknown", "extra_undeclared"),
    ),
    DenominatorSpec(
        section="crash_replay_denominator",
        total_key="turns_before_crash",
        component_keys=("restored", "declared_lost", "unknown"),
        require_zero_keys_when_complete=("declared_lost", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("ordering_declared_total", "ordering_denominator", "declared_total"),
    ("ordering_present", "ordering_denominator", "present"),
    ("ordering_gaps", "ordering_denominator", "gaps"),
    ("ordering_duplicates", "ordering_denominator", "duplicates"),
    ("ordering_unknown", "ordering_denominator", "unknown"),
    ("ordering_extra_undeclared", "ordering_denominator", "extra_undeclared"),
    ("crash_turns_before_crash", "crash_replay_denominator", "turns_before_crash"),
    ("crash_restored", "crash_replay_denominator", "restored"),
    ("crash_declared_lost", "crash_replay_denominator", "declared_lost"),
    ("crash_unknown", "crash_replay_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("sequence_gaps_count", "sequence_gaps"),
    ("sequence_duplicates_count", "sequence_duplicates"),
    ("out_of_order_entries_count", "out_of_order_entries"),
    ("interleaved_sessions_count", "interleaved_sessions"),
    ("clock_skewed_entries_count", "clock_skewed_entries"),
    ("crash_window_unknown_intents_count", "crash_window_unknown_intents"),
    ("orphan_results_count", "orphan_results"),
    ("idempotency_violations_count", "idempotency_violations"),
    ("persist_order_violations_count", "persist_order_violations"),
    ("storage_failures_count", "storage_failures"),
    ("replay_violations_count", "replay_violations"),
    ("binding_violations_count", "binding_violations"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("secret_redactions_count", "secret_redactions"),
)


def _cross_check_report_verdict_and_shape(report: Mapping[str, Any]) -> None:
    verdict = report.get("verdict")
    pso = report.get("per_session_ordering") if isinstance(report.get("per_session_ordering"), Mapping) else {}
    pscr = report.get("per_session_crash_replay") if isinstance(report.get("per_session_crash_replay"), Mapping) else {}
    decl_lbl = report.get("declared_label")
    counts = report.get("counts") if isinstance(report.get("counts"), Mapping) else {}

    complete_preds: list[tuple[str, bool]] = []
    if verdict in COMPLETE_VERDICTS:
        complete_preds.extend(
            [
                (
                    "per_session_ordering_reconciled",
                    bool(pso)
                    and all(
                        isinstance(v, Mapping)
                        and v.get("reconciled") is True
                        and v.get("gaps") == 0
                        and v.get("duplicates") == 0
                        and v.get("unknown") == 0
                        and v.get("extra_undeclared") == 0
                        for v in pso.values()
                    )
                    and sum(v.get("declared_total", 0) for v in pso.values()) == counts.get("ordering_declared_total"),
                ),
                (
                    "per_session_crash_replay_reconciled",
                    all(
                        isinstance(v, Mapping)
                        and v.get("reconciled") is True
                        and v.get("declared_lost") == 0
                        and v.get("unknown") == 0
                        for v in pscr.values()
                    )
                    and sum(v.get("turns_before_crash", 0) for v in pscr.values()) == counts.get("crash_turns_before_crash"),
                ),
                ("label_not_redacted", report.get("declared_label_redacted") is False),
            ]
        )
        if isinstance(decl_lbl, str) and decl_lbl.strip():
            pcls, _ = _check_label_polarity(decl_lbl)
            complete_preds.append(("declared_label_closed_affirmed", pcls == "clean"))

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="ledger_phase",
            allowed_phases=LEDGER_PHASES,
            allowed_complete_phases_by_verdict={VERDICT_LEDGER_COMPLETE: frozenset({"reconciled"})},
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset({"sessions_total", "entries_total", "ordering_declared_total"}),
            zero_required_counts_when_complete=frozenset(
                {
                    "ordering_gaps",
                    "ordering_duplicates",
                    "ordering_unknown",
                    "ordering_extra_undeclared",
                    "crash_declared_lost",
                    "crash_unknown",
                    "sequence_gaps_count",
                    "sequence_duplicates_count",
                    "out_of_order_entries_count",
                    "interleaved_sessions_count",
                    "clock_skewed_entries_count",
                    "crash_window_unknown_intents_count",
                    "orphan_results_count",
                    "idempotency_violations_count",
                    "persist_order_violations_count",
                    "storage_failures_count",
                    "replay_violations_count",
                    "binding_violations_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "reasons",
                    "sequence_gaps",
                    "sequence_duplicates",
                    "out_of_order_entries",
                    "interleaved_sessions",
                    "clock_skewed_entries",
                    "crash_window_unknown_intents",
                    "orphan_results",
                    "idempotency_violations",
                    "persist_order_violations",
                    "storage_failures",
                    "replay_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "secret_redactions",
                }
            ),
            require_non_null_when_complete=frozenset({"policy_seal", "inventory_seal"}),
            complete_predicates=complete_preds,
        )
    except VerdictShapeViolation as exc:
        raise DurableTurnLedgerFailure(exc.code, exc.reason) from exc


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-check verdict vs shape, and re-derive when source is given."""
    if not isinstance(report, Mapping):
        raise DurableTurnLedgerFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise DurableTurnLedgerFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise DurableTurnLedgerFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise DurableTurnLedgerFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise DurableTurnLedgerFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise DurableTurnLedgerFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise DurableTurnLedgerFailure("type_error", "source must be mapping or null")
        rederived = evaluate_durable_turn_ledger(**dict(source))
        if (
            rederived["report_seal"] != supplied_seal
            or rederived["verdict"] != report.get("verdict")
            or rederived["counts"] != report.get("counts")
        ):
            raise DurableTurnLedgerFailure("rederivation_mismatch", "report disagrees with source-rederived evaluation")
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


def export_dtl_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["ledger_run_id"]
    subj = f"dtl:{run_id}"
    counts = report["counts"]
    mode = ver["verification_mode"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "dtl:verdict", "object": report["verdict"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dtl:ledger_phase", "object": report["ledger_phase"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dtl:surface", "object": report["surface"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dtl:report_seal", "object": report["report_seal"], "absence_claimable": False, "verification_mode": mode},
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"dtl:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "ledger_run_id": run_id,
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
        "ledger_run_id": report["ledger_run_id"],
        "verdict": report["verdict"],
        "ledger_phase": report["ledger_phase"],
        "counts": dict(report["counts"]),
        "ordering_denominator": dict(report["ordering_denominator"]),
        "crash_replay_denominator": dict(report["crash_replay_denominator"]),
        "per_session_ordering": dict(report["per_session_ordering"]),
        "per_session_crash_replay": dict(report["per_session_crash_replay"]),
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
        "ledger_run_id": report["ledger_run_id"],
        "verdict": report["verdict"],
        "sequence_gaps": list(report["sequence_gaps"]),
        "sequence_duplicates": list(report["sequence_duplicates"]),
        "out_of_order_entries": list(report["out_of_order_entries"]),
        "interleaved_sessions": list(report["interleaved_sessions"]),
        "clock_skewed_entries": list(report["clock_skewed_entries"]),
        "crash_window_unknown_intents": list(report["crash_window_unknown_intents"]),
        "persist_order_violations": list(report["persist_order_violations"]),
        "storage_failures": list(report["storage_failures"]),
        "replay_violations": list(report["replay_violations"]),
        "binding_violations": list(report["binding_violations"]),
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
        and c["ordering_gaps"] == 0
        and c["ordering_duplicates"] == 0
        and c["ordering_unknown"] == 0
        and c["ordering_extra_undeclared"] == 0
        and c["crash_declared_lost"] == 0
        and c["crash_unknown"] == 0
        and c["crash_window_unknown_intents_count"] == 0
        and c["orphan_results_count"] == 0
        and c["idempotency_violations_count"] == 0
        and c["persist_order_violations_count"] == 0
        and c["storage_failures_count"] == 0
        and c["replay_violations_count"] == 0
        and c["binding_violations_count"] == 0
        and c["contradictions_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "ledger_run_id": report["ledger_run_id"],
        "verdict": report["verdict"],
        "policy_gate_pass": policy_safe,
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }
