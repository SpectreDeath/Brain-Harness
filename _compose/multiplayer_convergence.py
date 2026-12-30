"""PiRoam #6: Multiplayer convergence and filtered-view completeness evaluator.

Pure-stdlib offline evaluator inspired by the *concept* of Pi Roam's shared live
sessions ("everyone watching sees the same thing live, each keeps own UI control,
mentions resolve to people/things"; ``piroam-mining-2026-12-28.md`` #6). Zero
third-party dependencies, zero external code/text copied, no
Pi/Roam/Chord/Durable/Radius/Node stack adopted, zero ``eval``/``exec``. Live
multiplayer transports, room presence sockets, CRDT sync engines, and live
mention directories remain parked offline pending a separate bounds decision and
are de-scoped in CARD.

Key invariants:
- **Replica denominator**: ``declared_participants == converged + lagging +
  stale + unknown``, reconciled both directions against per-replica records.
  Stale/lagging viewers are labelled ``stale``/``lagging``, never ``live``;
  convergence is derived only when digests match at a named sequence — a
  supplied ``converged`` label or count is never trusted.
- **Sequence denominator**: ``declared_total == present + gaps + duplicates +
  unknown`` reconciled both directions. Gaps are named, never silently skipped
  to claim convergence; duplicates are blocked/deduped by id+digest.
- **Concurrent edits & conflict denominator**: concurrent divergent edits on the
  same target retain both versions, declare a resolution rule, and name the
  loser. Silent last-writer-wins is ``blocked``. Conflict counts reconcile both
  directions against per-conflict and per-edit records.
- **Filtered-view completeness & existence-hiding**: ``visible + hidden +
  unknown == declared_room_total`` reconciled both directions; hidden count is
  declared-or-unknown, never zero-by-default. Subset presented as whole room/
  session/fleet is ``blocked`` (scope synonyms incl. concatenated forms).
  Filtered-out items are never confirmable through counts, ordering, errors, or
  mention resolution.
- **Mention resolution denominator**: ``declared_mentions == resolved_to_one +
  ambiguous + unknown + hidden``, reconciled both directions. Ghost targets are
  ``unknown`` (never dropped); hidden targets return a uniform existence-hiding
  response.
- **Presence honesty**: ``joined/idle/left/stale/unknown`` derived strictly from
  heartbeat age against ``max_staleness_seconds``. Guest presence without bound
  identity is labelled ``guest``, never a named person. Hidden/private
  participants do not leak through viewer presence counts.
- **Zero-item / zero-participant denominator**: unknown under *every* scope
  label (bounded included) — completeness over nothing is never complete.
- **Policy floors & unkeyed SHA-256 seals**: unknown keys block at every level;
  ``null`` policy resolves to bounded ``DEFAULT_POLICY``; strict types
  throughout. Seals (``mpcpl:`` .. ``mpcrep:``) are declared unkeyed
  tamper-evident checksums, NOT keyed cryptographic signatures.
- **Shared verdict-vs-shape cross-check**: every export and projection surface
  routes through ``_compose.verdict_shape_guard.check_verdict_shape`` so
  resealed verdict flips cannot export verbatim. No module-local weaker guard.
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
from .record_binding_guard import _check_declared_label_strict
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

POLICY_SCHEMA = "compose_core.mpc_policy/1"
INVENTORY_SCHEMA = "compose_core.mpc_inventory/1"
PARTICIPANT_SCHEMA = "compose_core.mpc_participant/1"
REPLICA_SCHEMA = "compose_core.mpc_replica/1"
OPERATION_SCHEMA = "compose_core.mpc_operation/1"
CONFLICT_SCHEMA = "compose_core.mpc_conflict/1"
VIEW_SCHEMA = "compose_core.mpc_view/1"
MENTION_SCHEMA = "compose_core.mpc_mention/1"
PRESENCE_SCHEMA = "compose_core.mpc_presence/1"
REPORT_SCHEMA = "compose_core.mpc_report/1"
KG_SCHEMA = "compose_core.mpc_kg_triples/1"

POLICY_SEAL_PREFIX = "mpcpl:"
INVENTORY_SEAL_PREFIX = "mpcinv:"
PARTICIPANT_SEAL_PREFIX = "mpcprt:"
REPLICA_SEAL_PREFIX = "mpcrpl:"
OPERATION_SEAL_PREFIX = "mpcop:"
CONFLICT_SEAL_PREFIX = "mpccnf:"
VIEW_SEAL_PREFIX = "mpcvw:"
MENTION_SEAL_PREFIX = "mpcmnt:"
PRESENCE_SEAL_PREFIX = "mpcprs:"
REPORT_SEAL_PREFIX = "mpcrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_multiplayer_transport",
    "live_room_presence_socket",
    "live_crdt_sync_engine",
    "live_mention_directory_service",
)

# Uniform existence-hiding constants (identical for missing, hidden, and private targets).
HIDDEN_OUTCOME = "not_accessible"
HIDDEN_ERROR_CLASS = "access_or_existence_hidden"
HIDDEN_ERROR_MESSAGE = "resource not accessible"

PARTICIPANT_KINDS: frozenset[str] = frozenset({"person", "agent", "guest"})
_PARTICIPANT_KIND_ALIASES: dict[str, str] = {
    "person": "person",
    "human": "person",
    "user": "person",
    "agent": "agent",
    "bot": "agent",
    "guest": "guest",
    "anonymous": "guest",
    "anon": "guest",
}

VISIBILITIES: frozenset[str] = frozenset({"visible", "hidden", "private"})
_VISIBILITY_ALIASES: dict[str, str] = {
    "visible": "visible",
    "shared": "visible",
    "public": "visible",
    "hidden": "hidden",
    "filtered": "hidden",
    "private": "private",
    "isolated": "private",
}

REPLICA_KINDS: frozenset[str] = frozenset({"viewer", "editor", "observer", "mirror"})
_REPLICA_KIND_ALIASES: dict[str, str] = {
    "viewer": "viewer",
    "view": "viewer",
    "editor": "editor",
    "edit": "editor",
    "observer": "observer",
    "mirror": "mirror",
}

REPLICA_CLAIMED_STATES: frozenset[str] = frozenset({"converged", "lagging", "stale", "live", "unknown"})
_REPLICA_STATE_ALIASES: dict[str, str] = {
    "converged": "converged",
    "in_sync": "converged",
    "synced": "converged",
    "live": "live",
    "current": "live",
    "lagging": "lagging",
    "behind": "lagging",
    "stale": "stale",
    "outdated": "stale",
    "unknown": "unknown",
}

OPERATION_KINDS: frozenset[str] = frozenset({"create", "update", "delete", "noop", "sync"})
_OPERATION_KIND_ALIASES: dict[str, str] = {
    "create": "create",
    "insert": "create",
    "add": "create",
    "update": "update",
    "edit": "update",
    "modify": "update",
    "delete": "delete",
    "remove": "delete",
    "noop": "noop",
    "sync": "sync",
}

CONFLICT_RESOLUTION_RULES: frozenset[str] = frozenset(
    {"declared_lww_with_loser", "manual_merge", "crdt_deterministic", "owner_precedence"}
)
CONFLICT_CLAIMED_STATES: frozenset[str] = frozenset({"resolved", "unresolved", "unknown"})

MENTION_KINDS: frozenset[str] = frozenset({"person", "thing"})
_MENTION_KIND_ALIASES: dict[str, str] = {
    "person": "person",
    "people": "person",
    "participant": "person",
    "thing": "thing",
    "item": "thing",
    "object": "thing",
}
MENTION_CLAIMED_STATES: frozenset[str] = frozenset({"resolved", "ambiguous", "unknown", "hidden"})
MENTION_VISIBILITIES: frozenset[str] = frozenset({"visible", "hidden", "private", "missing", "unknown"})

VIEW_SCOPES: frozenset[str] = frozenset(
    {
        "filtered_view",
        "scoped_view",
        "bounded_view",
        "partial_view",
        "whole_room",
    }
)
_VIEW_SCOPE_ALIASES: dict[str, str] = {
    "filtered": "filtered_view",
    "filtered_view": "filtered_view",
    "scoped": "scoped_view",
    "scoped_view": "scoped_view",
    "bounded": "bounded_view",
    "bounded_view": "bounded_view",
    "partial": "partial_view",
    "partial_view": "partial_view",
    "whole_room": "whole_room",
    "full_room": "whole_room",
    "entire_room": "whole_room",
    "all_room": "whole_room",
}

PRESENCE_STATES: frozenset[str] = frozenset({"joined", "idle", "left", "stale", "unknown"})
_PRESENCE_STATE_ALIASES: dict[str, str] = {
    "joined": "joined",
    "present": "joined",
    "live": "joined",
    "online": "joined",
    "active": "joined",
    "idle": "idle",
    "away": "idle",
    "left": "left",
    "offline": "left",
    "disconnected": "left",
    "stale": "stale",
    "expired": "stale",
    "unknown": "unknown",
}

VERDICT_COMPLETE = "multiplayer_convergence_complete_verified"
VERDICT_PARTIAL = "partial_multiplayer_convergence"
VERDICT_BLOCKED = "blocked_convergence_violation"
VERDICT_UNKNOWN = "unknown_incomplete"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"

VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_COMPLETE,
        VERDICT_PARTIAL,
        VERDICT_BLOCKED,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_COMPLETE})
CONVERGENCE_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "blocked", "unknown"})

# Closed extra tokens allowed ONLY alongside record_binding_guard._check_declared_label_strict.
_DOMAIN_LABEL_TOKENS: tuple[str, ...] = (
    "multiplayer",
    "convergence",
    "converged",
    "replica",
    "replicas",
    "sequence",
    "sequences",
    "operation",
    "operations",
    "conflict",
    "conflicts",
    "filtered",
    "view",
    "views",
    "mention",
    "mentions",
    "presence",
    "heartbeat",
    "participant",
    "participants",
    "room",
    "rooms",
    "session",
    "sessions",
    "live",
    "guest",
    "guests",
    "bound",
    "bounded",
    "reconciled",
    "sync",
    "synced",
    "case",
    "fleet",
    "clean",
    "complete",
    "verified",
    "resolved",
    "visible",
    "scoped",
)

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "multiplayer_convergence_complete_verified",
        "multiplayer_convergence_verified",
        "convergence_verified",
        "converged",
        "all_converged",
        "live",
        "all_live",
        "room_live",
        "whole_room_verified",
        "complete",
        "complete_verified",
        "clean",
        "verified",
        "synced",
        "in_sync",
    }
)

_MAX_HARD_LIMIT = 100_000
_MAX_SEQ_INT = 10**12
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all)(?:room|session|fleet|view|participants|replicas|operations|mentions|presence|dataset|scope|universe|board|channel)(?:view|scope|set|list)?$"
)
_GENERIC_GUEST_IDENTITY_RE = re.compile(r"^(?:guest|anon|anonymous)(?:[_\-][a-z0-9]+)*$", re.IGNORECASE)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_participants": 1024,
    "max_replicas": 1024,
    "max_operations": 4096,
    "max_conflicts": 1024,
    "max_views": 1024,
    "max_mentions": 2048,
    "max_presence_events": 2048,
    "max_lag_sequences": 0,
    "max_staleness_seconds": 300,
    "idle_threshold_seconds": 60,
    "require_explicit_conflict_resolution": True,
    "require_existence_hiding": True,
    "require_strict_inventory": True,
}

_POLICY_BOOL_FLOORS: tuple[str, ...] = (
    "require_explicit_conflict_resolution",
    "require_existence_hiding",
    "require_strict_inventory",
)
_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_participants": (1, _MAX_HARD_LIMIT),
    "max_replicas": (1, _MAX_HARD_LIMIT),
    "max_operations": (1, _MAX_HARD_LIMIT),
    "max_conflicts": (1, _MAX_HARD_LIMIT),
    "max_views": (1, _MAX_HARD_LIMIT),
    "max_mentions": (1, _MAX_HARD_LIMIT),
    "max_presence_events": (1, _MAX_HARD_LIMIT),
    "max_lag_sequences": (0, _MAX_HARD_LIMIT),
    "max_staleness_seconds": (1, 86400 * 365),
    "idle_threshold_seconds": (0, 86400 * 365),
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_participant_ids",
        "declared_participant_count",
        "declared_replica_ids",
        "declared_replica_count",
        "declared_operation_ids",
        "declared_operation_count",
        "declared_sequence_numbers",
        "declared_conflict_ids",
        "declared_conflict_count",
        "declared_view_ids",
        "declared_view_count",
        "declared_item_ids",
        "declared_item_count",
        "declared_mention_ids",
        "declared_mention_count",
        "declared_presence_ids",
        "declared_presence_count",
        "target_seq",
        "target_digest",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "participant_ids",
        "replica_ids",
        "operation_ids",
        "sequence_numbers",
        "conflict_ids",
        "view_ids",
        "item_ids",
        "mention_ids",
        "presence_ids",
    }
)
ALLOWED_PARTICIPANT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "participant_id",
        "participant_kind",
        "identity_bound",
        "visibility",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "participant_seal",
    }
)
ALLOWED_REPLICA_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "replica_id",
        "participant_id",
        "replica_kind",
        "last_seen_seq",
        "state_digest",
        "target_seq",
        "target_digest",
        "heartbeat_at_utc",
        "claimed_status",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "replica_seal",
    }
)
ALLOWED_OPERATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "operation_id",
        "sequence_no",
        "author_id",
        "target_item_id",
        "operation_kind",
        "operation_digest",
        "state_digest_after",
        "base_seq",
        "parent_operation_id",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "operation_seal",
    }
)
ALLOWED_CONFLICT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "conflict_id",
        "target_item_id",
        "operation_a_id",
        "operation_b_id",
        "version_a_digest",
        "version_b_digest",
        "resolution_rule",
        "winner_operation_id",
        "loser_operation_id",
        "retained_both_versions",
        "claimed_resolution_status",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "conflict_seal",
    }
)
ALLOWED_VIEW_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "view_id",
        "viewer_participant_id",
        "view_scope",
        "visible_item_ids",
        "hidden_count_declared",
        "hidden_item_ids_leaked",
        "unknown_count_declared",
        "declared_room_total",
        "presented_as_whole_room",
        "reported_visible_presence_count",
        "error_message",
        "order_hint",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "view_seal",
    }
)
ALLOWED_MENTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "mention_id",
        "source_participant_id",
        "mention_kind",
        "mention_token",
        "candidate_target_ids",
        "claimed_resolution_status",
        "target_visibility",
        "error_class",
        "error_message",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "mention_seal",
    }
)
ALLOWED_PRESENCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "presence_id",
        "participant_id",
        "heartbeat_at_utc",
        "claimed_state",
        "identity_label",
        "reported_in_count",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "presence_seal",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "convergence_run_id",
        "convergence_phase",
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
        "target_seq",
        "target_digest",
        "room_converged",
        "counts",
        "replica_denominator",
        "sequence_denominator",
        "conflict_denominator",
        "filtered_view_denominator",
        "mention_denominator",
        "presence_denominator",
        "replica_records",
        "operation_records",
        "conflict_records",
        "view_records",
        "mention_records",
        "presence_records",
        "replica_violations",
        "sequence_violations",
        "conflict_violations",
        "view_violations",
        "mention_violations",
        "presence_violations",
        "existence_hiding_leaks",
        "binding_violations",
        "contradictions",
        "stale_records",
        "out_of_inventory_items",
        "duplicate_items",
        "ghost_records",
        "unknown_kinds",
        "inventory_weakening",
        "reasons",
        "secret_redactions",
        "wired_surfaces",
        "de_scoped_surfaces",
        "offline_records_only",
        "report_seal",
    }
)


class MultiplayerConvergenceFailure(ValueError):
    """Typed failure for malformed, forged, out-of-bounds, or contradictory MPC inputs."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Canonical JSON & unkeyed SHA-256 tamper-evident seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, payload: Mapping[str, Any], seal_key: str) -> str:
    body = {k: v for k, v in payload.items() if k != seal_key}
    return prefix + _sha256_hex(_canonical_json(body))


def compute_policy_seal(policy: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, policy, "policy_seal")


def compute_inventory_seal(inv: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, inv, "inventory_seal")


def compute_participant_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(PARTICIPANT_SEAL_PREFIX, rec, "participant_seal")


def compute_replica_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(REPLICA_SEAL_PREFIX, rec, "replica_seal")


def compute_operation_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(OPERATION_SEAL_PREFIX, rec, "operation_seal")


def compute_conflict_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(CONFLICT_SEAL_PREFIX, rec, "conflict_seal")


def compute_view_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(VIEW_SEAL_PREFIX, rec, "view_seal")


def compute_mention_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(MENTION_SEAL_PREFIX, rec, "mention_seal")


def compute_presence_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(PRESENCE_SEAL_PREFIX, rec, "presence_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def compute_digest(label: str) -> str:
    """Helper producing a canonical ``sha256:<64-hex>`` digest for offline records."""
    return "sha256:" + _sha256_hex(label)


# ---------------------------------------------------------------------------
# Strict typing, sanitization, canonicalization, polarity
# ---------------------------------------------------------------------------


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise MultiplayerConvergenceFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < min_val or val > max_val:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"{field} out of bounds [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise MultiplayerConvergenceFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise MultiplayerConvergenceFailure("type_error", f"{field} must be strict str, got {type(val).__name__}")
    s = val.strip()
    if not allow_empty and not s:
        raise MultiplayerConvergenceFailure("empty_field", f"{field} must be non-empty")
    return s


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool) or obj is None or type(obj) in (int, str):
        if type(obj) is int and abs(obj) > 10**18:
            raise MultiplayerConvergenceFailure("out_of_bounds", f"{path} exceeds integer magnitude bound")
        return
    if type(obj) is float:
        if math.isnan(obj) or math.isinf(obj):
            raise MultiplayerConvergenceFailure("invalid_number", f"{path} contains NaN/Infinity")
        raise MultiplayerConvergenceFailure("type_error", f"{path} float refused; strict int required")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise MultiplayerConvergenceFailure("type_error", f"{path} has non-str key")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
        return
    if isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")
        return
    raise MultiplayerConvergenceFailure("type_error", f"{path} unsupported type {type(obj).__name__}")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise MultiplayerConvergenceFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise MultiplayerConvergenceFailure("invalid_timestamp", f"{field} invalid timestamp") from exc
    if dt.tzinfo is None:
        raise MultiplayerConvergenceFailure("invalid_timestamp", f"{field} missing UTC tzinfo")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise MultiplayerConvergenceFailure("missing_field", f"{field} is required")
    s = _require_strict_str(val, field).lower()
    m = _SHA256_RE.match(s)
    if m:
        return "sha256:" + m.group(1)
    if _HEX64_RE.match(s):
        return "sha256:" + s
    raise MultiplayerConvergenceFailure("invalid_digest", f"{field} must be sha256:<64-hex> or <64-hex>")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-.:/]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    """Meaning-preserving canonical form for ID cross-matching (case & separator variants)."""
    return _norm_token(raw)


def _is_whole_scope_claim(raw_scope: str | None) -> bool:
    if not raw_scope:
        return False
    if is_fleet_whole_scope(raw_scope):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_empty: bool = False,
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    if type(val) is not str:
        raise MultiplayerConvergenceFailure("type_error", f"{field} must be strict str or null")
    s = val.strip()
    if not s:
        if allow_empty:
            return "", False
        return None, False
    secret_classes = _shared_scan_secret_shapes(s)
    if secret_classes:
        redactions.append({"field": field, "reason": "secret_shape:" + ",".join(secret_classes)})
        return REDACTED_IDENTIFIER_LABEL, True
    if contains_identifier_label(s):
        safe, _ = _shared_redact_identifier_label(s)
        redactions.append({"field": field, "reason": "identifier_label"})
        return safe, True
    _decoded, _enc_det, unk_enc = decode_obfuscated_variants(s)
    if unk_enc:
        redactions.append({"field": field, "reason": "undecodable_obfuscation"})
        return REDACTED_IDENTIFIER_LABEL, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    s = _require_strict_str(val, field)
    secret_classes = _shared_scan_secret_shapes(s)
    if secret_classes:
        redactions.append({"field": field, "reason": "secret_shape:" + ",".join(secret_classes)})
        raise MultiplayerConvergenceFailure("secret_in_identifier", f"{field} contains secret shape")
    # Allow benign svc-* service identifiers; refuse emails/IPs/paths/hostnames.
    if contains_identifier_label(s) and not re.match(r"^svc-[a-z0-9][a-z0-9\-]{0,31}$", s.lower()):
        redactions.append({"field": field, "reason": "identifier_label"})
        raise MultiplayerConvergenceFailure("identifier_in_id", f"{field} contains identifier shape")
    if _pg_is_degenerate_text(s):
        raise MultiplayerConvergenceFailure("degenerate_id", f"{field} is degenerate")
    return s


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    if type(supplied) is not str or not supplied.strip():
        raise MultiplayerConvergenceFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    expected = expected_fn(rec)
    if supplied != expected:
        raise MultiplayerConvergenceFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
    return supplied


def _normalize_enum_closed(
    val: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    s = _require_strict_str(val, field)
    tok = _norm_token(s)
    if tok in allowed:
        return tok, False
    if aliases is not None and tok in aliases:
        return aliases[tok], False
    return "unknown", True


def _check_label_polarity(raw_lbl: str) -> tuple[str, str]:
    """Closed-set polarity check via shared record_binding_guard after canonicalizing encodings."""
    res = _check_declared_label_strict(raw_lbl, allow_slug_id=True, extra_allowed_tokens=_DOMAIN_LABEL_TOKENS)
    if res is None:
        return "clean", "closed_affirmed"
    sev, rsn = res
    if sev == "block":
        return "block", rsn
    return "unknown", rsn


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if not raw_lbl:
        return False
    tok = _norm_token(raw_lbl)
    if tok in AFFIRMED_FAVOURABLE_LABELS:
        return True
    pcls, _ = _check_label_polarity(raw_lbl)
    if pcls != "clean":
        return False
    compact = re.sub(r"[^a-z0-9]", "", tok)
    return compact in {re.sub(r"[^a-z0-9]", "", x) for x in AFFIRMED_FAVOURABLE_LABELS}


def _audit_declared_labels_recursive(
    obj: Any,
    path: str,
    block_reasons: list[str],
    unknown_reasons: list[str],
    redactions: list[dict[str, str]],
) -> bool:
    """Recursively bind every ``declared_label`` at any position/depth/encoding."""
    polarity_unk = False
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            sub_path = f"{path}.{k}"
            if k == "declared_label" and v is not None:
                if type(v) is not str:
                    block_reasons.append(f"non_string_declared_label:{sub_path}")
                    continue
                s = v.strip()
                if not s:
                    block_reasons.append(f"empty_declared_label:{sub_path}")
                    continue
                if _shared_scan_secret_shapes(s):
                    redactions.append({"field": sub_path, "reason": "secret_shape"})
                    block_reasons.append(f"secret_in_declared_label:{sub_path}")
                    continue
                if contains_identifier_label(s):
                    redactions.append({"field": sub_path, "reason": "identifier_label"})
                    block_reasons.append(f"identifier_in_declared_label:{sub_path}")
                    continue
                decoded, enc_detected, unk_enc = decode_obfuscated_variants(s)
                if unk_enc:
                    polarity_unk = True
                    unknown_reasons.append(f"obfuscated_declared_label:{sub_path}")
                    continue
                candidates = [s] + decoded
                label_failed = False
                for cand in candidates:
                    if _shared_scan_secret_shapes(cand):
                        redactions.append({"field": sub_path, "reason": "encoded_secret_shape"})
                        block_reasons.append(f"secret_in_declared_label:{sub_path}")
                        label_failed = True
                        break
                    pcls, rsn = _check_label_polarity(cand)
                    if pcls == "block":
                        block_reasons.append(f"declared_label_blocked:{sub_path}:{rsn}")
                        label_failed = True
                        break
                    if pcls != "clean":
                        polarity_unk = True
                        unknown_reasons.append(f"declared_label_unknown_polarity:{sub_path}:{rsn}")
                        label_failed = True
                        break
                if not label_failed and enc_detected:
                    polarity_unk = True
                    unknown_reasons.append(f"encoded_declared_label_refused:{sub_path}")
            else:
                if _audit_declared_labels_recursive(v, sub_path, block_reasons, unknown_reasons, redactions):
                    polarity_unk = True
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            if _audit_declared_labels_recursive(item, f"{path}[{idx}]", block_reasons, unknown_reasons, redactions):
                polarity_unk = True
    return polarity_unk


def _parse_id_list(
    raw: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
    max_len: int = _MAX_HARD_LIMIT,
) -> list[str] | None:
    if raw is None:
        if allow_null:
            return None
        raise MultiplayerConvergenceFailure("missing_field", f"{field} is required")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise MultiplayerConvergenceFailure("type_error", f"{field} must be a sequence")
    if len(raw) > max_len:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"{field} exceeds max_len={max_len}")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(raw)]


def _parse_seq_list(
    raw: Any,
    field: str,
    *,
    allow_null: bool = True,
    max_len: int = _MAX_HARD_LIMIT,
) -> list[int] | None:
    if raw is None:
        if allow_null:
            return None
        raise MultiplayerConvergenceFailure("missing_field", f"{field} is required")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise MultiplayerConvergenceFailure("type_error", f"{field} must be a sequence")
    if len(raw) > max_len:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"{field} exceeds max_len={max_len}")
    return [_require_strict_int(item, f"{field}[{i}]", min_val=0, max_val=_MAX_SEQ_INT) for i, item in enumerate(raw)]


# ---------------------------------------------------------------------------
# Policy validation
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    """Validate policy with strict types, no unknown keys, and non-weakening floors."""
    if policy is None:
        eff = dict(DEFAULT_POLICY)
        return eff, compute_policy_seal(eff)
    if not isinstance(policy, Mapping):
        raise MultiplayerConvergenceFailure("type_error", "policy must be mapping or null")
    _reject_float_nan_anywhere(policy, "policy")
    unk = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise MultiplayerConvergenceFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    eff = dict(DEFAULT_POLICY)
    for k, (lo, hi) in _POLICY_INT_BOUNDS.items():
        if k in policy:
            eff[k] = _require_strict_int(policy[k], f"policy.{k}", min_val=lo, max_val=hi)
    if eff["idle_threshold_seconds"] > eff["max_staleness_seconds"]:
        raise MultiplayerConvergenceFailure(
            "out_of_bounds", "policy.idle_threshold_seconds cannot exceed max_staleness_seconds"
        )
    for bk in _POLICY_BOOL_FLOORS:
        if bk in policy:
            bval = _require_strict_bool(policy[bk], f"policy.{bk}")
            if not bval:
                raise MultiplayerConvergenceFailure(
                    "weakened_policy_floor", f"policy.{bk} cannot be weakened below True"
                )
            eff[bk] = bval
    eff["schema"] = POLICY_SCHEMA
    return eff, compute_policy_seal(eff)


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, Any] | None, str | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, Mapping):
        raise MultiplayerConvergenceFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise MultiplayerConvergenceFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    inv_seal = _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory", 0)
    safe_scope, _ = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), "inventory.declared_label", redactions)
    tseq = (
        _require_strict_int(raw.get("target_seq"), "inventory.target_seq", min_val=0, max_val=_MAX_SEQ_INT)
        if raw.get("target_seq") is not None
        else None
    )
    tdig = _normalize_digest(raw.get("target_digest"), "inventory.target_digest", allow_null=True)
    out = {
        "declared_scope": safe_scope,
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_red,
        "target_seq": tseq,
        "target_digest": tdig,
        "declared_sequence_numbers": _parse_seq_list(
            raw.get("declared_sequence_numbers"), "inventory.declared_sequence_numbers"
        ),
    }
    for prefix in (
        "participant",
        "replica",
        "operation",
        "conflict",
        "view",
        "item",
        "mention",
        "presence",
    ):
        ids_key = f"declared_{prefix}_ids"
        cnt_key = f"declared_{prefix}_count"
        out[ids_key] = _parse_id_list(raw.get(ids_key), f"inventory.{ids_key}", redactions)
        out[cnt_key] = (
            _require_strict_int(raw.get(cnt_key), f"inventory.{cnt_key}", min_val=0)
            if raw.get(cnt_key) is not None
            else None
        )
    return out, inv_seal


def _normalize_ref_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, set[Any]] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise MultiplayerConvergenceFailure("type_error", "reference_inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_REF_INVENTORY_KEYS)
    if unk:
        raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk}")
    out: dict[str, set[Any]] = {}
    for k, v in raw.items():
        if v is None:
            continue
        if k == "sequence_numbers":
            out[k] = set(_parse_seq_list(v, f"reference_inventory.{k}", allow_null=False) or [])
        else:
            ids = _parse_id_list(v, f"reference_inventory.{k}", redactions, allow_null=False) or []
            out[k] = {_canon_id(x) for x in ids}
    return out


def _normalize_participants(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MultiplayerConvergenceFailure("type_error", "participants must be sequence or null")
    if len(raw_list) > max_items:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"participants exceeds max_participants={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MultiplayerConvergenceFailure("type_error", f"participants[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PARTICIPANT_KEYS)
        if unk:
            raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in participants[{idx}]: {unk}")
        if raw.get("schema") != PARTICIPANT_SCHEMA:
            raise MultiplayerConvergenceFailure(
                "schema_mismatch", f"participants[{idx}].schema must be {PARTICIPANT_SCHEMA}"
            )
        _check_seal(raw, "participant_seal", compute_participant_seal, "participants", idx)
        pid = _validate_id(raw.get("participant_id"), f"participants[{idx}].participant_id", redactions)
        pkind, pkind_unk = _normalize_enum_closed(
            raw.get("participant_kind"),
            f"participants[{idx}].participant_kind",
            PARTICIPANT_KINDS,
            _PARTICIPANT_KIND_ALIASES,
        )
        id_bound = _require_strict_bool(raw.get("identity_bound", True), f"participants[{idx}].identity_bound")
        vis, vis_unk = _normalize_enum_closed(
            raw.get("visibility", "visible"),
            f"participants[{idx}].visibility",
            VISIBILITIES,
            _VISIBILITY_ALIASES,
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"participants[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"participants[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"participants[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"participants[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"participants[{idx}].declared_label", redactions
        )
        cpid = _canon_id(pid)
        if cpid in seen:
            dups.append(f"duplicate_participant:{pid}")
            continue
        seen.add(cpid)
        out.append(
            {
                "participant_id": pid,
                "canon_id": cpid,
                "participant_kind": pkind,
                "participant_kind_unknown": pkind_unk,
                "identity_bound": id_bound,
                "visibility": vis,
                "visibility_unknown": vis_unk,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_replicas(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MultiplayerConvergenceFailure("type_error", "replicas must be sequence or null")
    if len(raw_list) > max_items:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"replicas exceeds max_replicas={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MultiplayerConvergenceFailure("type_error", f"replicas[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_REPLICA_KEYS)
        if unk:
            raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in replicas[{idx}]: {unk}")
        if raw.get("schema") != REPLICA_SCHEMA:
            raise MultiplayerConvergenceFailure("schema_mismatch", f"replicas[{idx}].schema must be {REPLICA_SCHEMA}")
        _check_seal(raw, "replica_seal", compute_replica_seal, "replicas", idx)
        rid = _validate_id(raw.get("replica_id"), f"replicas[{idx}].replica_id", redactions)
        pid = _validate_id(raw.get("participant_id"), f"replicas[{idx}].participant_id", redactions)
        rkind, rkind_unk = _normalize_enum_closed(
            raw.get("replica_kind"),
            f"replicas[{idx}].replica_kind",
            REPLICA_KINDS,
            _REPLICA_KIND_ALIASES,
        )
        lseq = (
            _require_strict_int(raw.get("last_seen_seq"), f"replicas[{idx}].last_seen_seq", min_val=0, max_val=_MAX_SEQ_INT)
            if raw.get("last_seen_seq") is not None
            else None
        )
        sdig = _normalize_digest(raw.get("state_digest"), f"replicas[{idx}].state_digest", allow_null=True)
        tseq = (
            _require_strict_int(raw.get("target_seq"), f"replicas[{idx}].target_seq", min_val=0, max_val=_MAX_SEQ_INT)
            if raw.get("target_seq") is not None
            else None
        )
        tdig = _normalize_digest(raw.get("target_digest"), f"replicas[{idx}].target_digest", allow_null=True)
        hb_dt = (
            _parse_iso_utc(raw.get("heartbeat_at_utc"), f"replicas[{idx}].heartbeat_at_utc")
            if raw.get("heartbeat_at_utc") is not None
            else None
        )
        claimed_raw = raw.get("claimed_status")
        if claimed_raw is not None:
            c_stat, c_unk = _normalize_enum_closed(
                claimed_raw, f"replicas[{idx}].claimed_status", REPLICA_CLAIMED_STATES, _REPLICA_STATE_ALIASES
            )
            claimed_stat = "unknown" if c_unk else c_stat
        else:
            claimed_stat = None
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"replicas[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"replicas[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"replicas[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"replicas[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"replicas[{idx}].declared_label", redactions)
        crid = _canon_id(rid)
        if crid in seen:
            dups.append(f"duplicate_replica:{rid}")
            continue
        seen.add(crid)
        out.append(
            {
                "replica_id": rid,
                "canon_id": crid,
                "participant_id": pid,
                "participant_canon_id": _canon_id(pid),
                "replica_kind": rkind,
                "replica_kind_unknown": rkind_unk,
                "last_seen_seq": lseq,
                "state_digest": sdig,
                "target_seq": tseq,
                "target_digest": tdig,
                "heartbeat_at_utc": hb_dt,
                "claimed_status": claimed_stat,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_operations(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MultiplayerConvergenceFailure("type_error", "operations must be sequence or null")
    if len(raw_list) > max_items:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"operations exceeds max_operations={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    seen_seq_dig: set[tuple[int, str]] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MultiplayerConvergenceFailure("type_error", f"operations[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_OPERATION_KEYS)
        if unk:
            raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in operations[{idx}]: {unk}")
        if raw.get("schema") != OPERATION_SCHEMA:
            raise MultiplayerConvergenceFailure("schema_mismatch", f"operations[{idx}].schema must be {OPERATION_SCHEMA}")
        _check_seal(raw, "operation_seal", compute_operation_seal, "operations", idx)
        oid = _validate_id(raw.get("operation_id"), f"operations[{idx}].operation_id", redactions)
        seq_no = _require_strict_int(
            raw.get("sequence_no"), f"operations[{idx}].sequence_no", min_val=0, max_val=_MAX_SEQ_INT
        )
        aid = _validate_id(raw.get("author_id"), f"operations[{idx}].author_id", redactions)
        tid = _validate_id(raw.get("target_item_id"), f"operations[{idx}].target_item_id", redactions)
        okind, okind_unk = _normalize_enum_closed(
            raw.get("operation_kind"),
            f"operations[{idx}].operation_kind",
            OPERATION_KINDS,
            _OPERATION_KIND_ALIASES,
        )
        odig = _normalize_digest(raw.get("operation_digest"), f"operations[{idx}].operation_digest", allow_null=False)
        after_dig = _normalize_digest(raw.get("state_digest_after"), f"operations[{idx}].state_digest_after", allow_null=True)
        base_seq = (
            _require_strict_int(raw.get("base_seq"), f"operations[{idx}].base_seq", min_val=0, max_val=_MAX_SEQ_INT)
            if raw.get("base_seq") is not None
            else None
        )
        parent_oid = (
            _validate_id(raw.get("parent_operation_id"), f"operations[{idx}].parent_operation_id", redactions)
            if raw.get("parent_operation_id") is not None
            else None
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"operations[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"operations[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"operations[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"operations[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"operations[{idx}].declared_label", redactions
        )
        coid = _canon_id(oid)
        if coid in seen_ids:
            dups.append(f"duplicate_operation_id:{oid}")
            continue
        assert odig is not None
        if (seq_no, odig) in seen_seq_dig:
            dups.append(f"duplicate_operation_seq_digest:{seq_no}:{oid}")
            continue
        seen_ids.add(coid)
        seen_seq_dig.add((seq_no, odig))
        out.append(
            {
                "operation_id": oid,
                "canon_id": coid,
                "sequence_no": seq_no,
                "author_id": aid,
                "author_canon_id": _canon_id(aid),
                "target_item_id": tid,
                "target_item_canon_id": _canon_id(tid),
                "operation_kind": okind,
                "operation_kind_unknown": okind_unk,
                "operation_digest": odig,
                "state_digest_after": after_dig,
                "base_seq": base_seq,
                "parent_operation_id": parent_oid,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_conflicts(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MultiplayerConvergenceFailure("type_error", "conflicts must be sequence or null")
    if len(raw_list) > max_items:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"conflicts exceeds max_conflicts={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MultiplayerConvergenceFailure("type_error", f"conflicts[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CONFLICT_KEYS)
        if unk:
            raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in conflicts[{idx}]: {unk}")
        if raw.get("schema") != CONFLICT_SCHEMA:
            raise MultiplayerConvergenceFailure("schema_mismatch", f"conflicts[{idx}].schema must be {CONFLICT_SCHEMA}")
        _check_seal(raw, "conflict_seal", compute_conflict_seal, "conflicts", idx)
        cid = _validate_id(raw.get("conflict_id"), f"conflicts[{idx}].conflict_id", redactions)
        tid = _validate_id(raw.get("target_item_id"), f"conflicts[{idx}].target_item_id", redactions)
        opa = _validate_id(raw.get("operation_a_id"), f"conflicts[{idx}].operation_a_id", redactions)
        opb = _validate_id(raw.get("operation_b_id"), f"conflicts[{idx}].operation_b_id", redactions)
        va = _normalize_digest(raw.get("version_a_digest"), f"conflicts[{idx}].version_a_digest", allow_null=True)
        vb = _normalize_digest(raw.get("version_b_digest"), f"conflicts[{idx}].version_b_digest", allow_null=True)
        rule_raw = raw.get("resolution_rule")
        if rule_raw is not None:
            rrule, rrule_unk = _normalize_enum_closed(
                rule_raw, f"conflicts[{idx}].resolution_rule", CONFLICT_RESOLUTION_RULES
            )
        else:
            rrule, rrule_unk = None, False
        winner = (
            _validate_id(raw.get("winner_operation_id"), f"conflicts[{idx}].winner_operation_id", redactions)
            if raw.get("winner_operation_id") is not None
            else None
        )
        loser = (
            _validate_id(raw.get("loser_operation_id"), f"conflicts[{idx}].loser_operation_id", redactions)
            if raw.get("loser_operation_id") is not None
            else None
        )
        retained = _require_strict_bool(
            raw.get("retained_both_versions", False), f"conflicts[{idx}].retained_both_versions"
        )
        c_raw = raw.get("claimed_resolution_status")
        if c_raw is not None:
            cstat, cunk = _normalize_enum_closed(
                c_raw, f"conflicts[{idx}].claimed_resolution_status", CONFLICT_CLAIMED_STATES
            )
            claimed_status = "unknown" if cunk else cstat
        else:
            claimed_status = None
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"conflicts[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"conflicts[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"conflicts[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"conflicts[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"conflicts[{idx}].declared_label", redactions
        )
        ccid = _canon_id(cid)
        if ccid in seen:
            dups.append(f"duplicate_conflict:{cid}")
            continue
        seen.add(ccid)
        out.append(
            {
                "conflict_id": cid,
                "canon_id": ccid,
                "target_item_id": tid,
                "target_item_canon_id": _canon_id(tid),
                "operation_a_id": opa,
                "operation_a_canon_id": _canon_id(opa),
                "operation_b_id": opb,
                "operation_b_canon_id": _canon_id(opb),
                "version_a_digest": va,
                "version_b_digest": vb,
                "resolution_rule": rrule,
                "resolution_rule_unknown": rrule_unk,
                "winner_operation_id": winner,
                "winner_canon_id": _canon_id(winner) if winner else None,
                "loser_operation_id": loser,
                "loser_canon_id": _canon_id(loser) if loser else None,
                "retained_both_versions": retained,
                "claimed_resolution_status": claimed_status,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_views(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MultiplayerConvergenceFailure("type_error", "views must be sequence or null")
    if len(raw_list) > max_items:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"views exceeds max_views={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MultiplayerConvergenceFailure("type_error", f"views[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_VIEW_KEYS)
        if unk:
            raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in views[{idx}]: {unk}")
        if raw.get("schema") != VIEW_SCHEMA:
            raise MultiplayerConvergenceFailure("schema_mismatch", f"views[{idx}].schema must be {VIEW_SCHEMA}")
        _check_seal(raw, "view_seal", compute_view_seal, "views", idx)
        vid = _validate_id(raw.get("view_id"), f"views[{idx}].view_id", redactions)
        vpid = _validate_id(raw.get("viewer_participant_id"), f"views[{idx}].viewer_participant_id", redactions)
        vscope_raw, vscope_red = _sanitize_text_field(raw.get("view_scope"), f"views[{idx}].view_scope", redactions)
        vscope_whole_raw = bool(vscope_raw and not vscope_red and _is_whole_scope_claim(vscope_raw))
        if vscope_raw is None or vscope_red:
            vscope: str | None = "unknown" if vscope_red else None
            vscope_unk = True
        else:
            vscope, vscope_unk = _normalize_enum_closed(
                vscope_raw, f"views[{idx}].view_scope", VIEW_SCOPES, _VIEW_SCOPE_ALIASES
            )
        vis_ids = _parse_id_list(raw.get("visible_item_ids"), f"views[{idx}].visible_item_ids", redactions, allow_null=True)
        hid_leaked = _parse_id_list(
            raw.get("hidden_item_ids_leaked"), f"views[{idx}].hidden_item_ids_leaked", redactions, allow_null=True
        )
        hid_decl = (
            _require_strict_int(raw.get("hidden_count_declared"), f"views[{idx}].hidden_count_declared", min_val=0)
            if raw.get("hidden_count_declared") is not None
            else None
        )
        unk_decl = (
            _require_strict_int(raw.get("unknown_count_declared"), f"views[{idx}].unknown_count_declared", min_val=0)
            if raw.get("unknown_count_declared") is not None
            else None
        )
        room_tot = (
            _require_strict_int(raw.get("declared_room_total"), f"views[{idx}].declared_room_total", min_val=0)
            if raw.get("declared_room_total") is not None
            else None
        )
        as_whole = _require_strict_bool(
            raw.get("presented_as_whole_room", False), f"views[{idx}].presented_as_whole_room"
        )
        rep_vis_pres = (
            _require_strict_int(
                raw.get("reported_visible_presence_count"),
                f"views[{idx}].reported_visible_presence_count",
                min_val=0,
            )
            if raw.get("reported_visible_presence_count") is not None
            else None
        )
        err_msg, err_red = _sanitize_text_field(raw.get("error_message"), f"views[{idx}].error_message", redactions)
        ord_hint, ord_red = _sanitize_text_field(raw.get("order_hint"), f"views[{idx}].order_hint", redactions)
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"views[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"views[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"views[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"views[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"views[{idx}].declared_label", redactions)
        cvid = _canon_id(vid)
        if cvid in seen:
            dups.append(f"duplicate_view:{vid}")
            continue
        seen.add(cvid)
        out.append(
            {
                "view_id": vid,
                "canon_id": cvid,
                "viewer_participant_id": vpid,
                "viewer_canon_id": _canon_id(vpid),
                "view_scope": vscope,
                "view_scope_raw": vscope_raw,
                "view_scope_unknown": vscope_unk,
                "view_scope_whole_raw": vscope_whole_raw,
                "visible_item_ids": vis_ids,
                "hidden_item_ids_leaked": hid_leaked or [],
                "hidden_count_declared": hid_decl,
                "unknown_count_declared": unk_decl,
                "declared_room_total": room_tot,
                "presented_as_whole_room": as_whole,
                "reported_visible_presence_count": rep_vis_pres,
                "error_message": err_msg,
                "error_message_redacted": err_red,
                "order_hint": ord_hint,
                "order_hint_redacted": ord_red,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_mentions(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MultiplayerConvergenceFailure("type_error", "mentions must be sequence or null")
    if len(raw_list) > max_items:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"mentions exceeds max_mentions={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MultiplayerConvergenceFailure("type_error", f"mentions[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_MENTION_KEYS)
        if unk:
            raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in mentions[{idx}]: {unk}")
        if raw.get("schema") != MENTION_SCHEMA:
            raise MultiplayerConvergenceFailure("schema_mismatch", f"mentions[{idx}].schema must be {MENTION_SCHEMA}")
        _check_seal(raw, "mention_seal", compute_mention_seal, "mentions", idx)
        mid = _validate_id(raw.get("mention_id"), f"mentions[{idx}].mention_id", redactions)
        spid = _validate_id(raw.get("source_participant_id"), f"mentions[{idx}].source_participant_id", redactions)
        mkind, mkind_unk = _normalize_enum_closed(
            raw.get("mention_kind"), f"mentions[{idx}].mention_kind", MENTION_KINDS, _MENTION_KIND_ALIASES
        )
        mtok, mtok_red = _sanitize_text_field(raw.get("mention_token"), f"mentions[{idx}].mention_token", redactions)
        cands = _parse_id_list(
            raw.get("candidate_target_ids"), f"mentions[{idx}].candidate_target_ids", redactions, allow_null=True
        )
        c_raw = raw.get("claimed_resolution_status")
        if c_raw is not None:
            cstat, cunk = _normalize_enum_closed(
                c_raw, f"mentions[{idx}].claimed_resolution_status", MENTION_CLAIMED_STATES
            )
            claimed_status = "unknown" if cunk else cstat
        else:
            claimed_status = None
        tv_raw = raw.get("target_visibility")
        if tv_raw is not None:
            tvis, tvis_unk = _normalize_enum_closed(
                tv_raw, f"mentions[{idx}].target_visibility", MENTION_VISIBILITIES, _VISIBILITY_ALIASES
            )
            if tvis_unk:
                tvis = "unknown"
        else:
            tvis = None
        err_cls, _ = _sanitize_text_field(raw.get("error_class"), f"mentions[{idx}].error_class", redactions)
        err_msg, _ = _sanitize_text_field(raw.get("error_message"), f"mentions[{idx}].error_message", redactions)
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"mentions[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"mentions[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"mentions[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"mentions[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"mentions[{idx}].declared_label", redactions
        )
        cmid = _canon_id(mid)
        if cmid in seen:
            dups.append(f"duplicate_mention:{mid}")
            continue
        seen.add(cmid)
        out.append(
            {
                "mention_id": mid,
                "canon_id": cmid,
                "source_participant_id": spid,
                "source_canon_id": _canon_id(spid),
                "mention_kind": mkind,
                "mention_kind_unknown": mkind_unk,
                "mention_token": mtok,
                "mention_token_redacted": mtok_red,
                "candidate_target_ids": cands,
                "claimed_resolution_status": claimed_status,
                "target_visibility": tvis,
                "error_class": err_cls,
                "error_message": err_msg,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_presence(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MultiplayerConvergenceFailure("type_error", "presence must be sequence or null")
    if len(raw_list) > max_items:
        raise MultiplayerConvergenceFailure("out_of_bounds", f"presence exceeds max_presence_events={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_by_id: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MultiplayerConvergenceFailure("type_error", f"presence[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PRESENCE_KEYS)
        if unk:
            raise MultiplayerConvergenceFailure("unknown_key", f"Unknown key(s) in presence[{idx}]: {unk}")
        if raw.get("schema") != PRESENCE_SCHEMA:
            raise MultiplayerConvergenceFailure("schema_mismatch", f"presence[{idx}].schema must be {PRESENCE_SCHEMA}")
        _check_seal(raw, "presence_seal", compute_presence_seal, "presence", idx)
        prid = _validate_id(raw.get("presence_id"), f"presence[{idx}].presence_id", redactions)
        pid = _validate_id(raw.get("participant_id"), f"presence[{idx}].participant_id", redactions)
        hb_dt = (
            _parse_iso_utc(raw.get("heartbeat_at_utc"), f"presence[{idx}].heartbeat_at_utc")
            if raw.get("heartbeat_at_utc") is not None
            else None
        )
        cs_raw = raw.get("claimed_state")
        if cs_raw is not None:
            cstat, cunk = _normalize_enum_closed(
                cs_raw, f"presence[{idx}].claimed_state", PRESENCE_STATES, _PRESENCE_STATE_ALIASES
            )
            claimed_state = "unknown" if cunk else cstat
        else:
            claimed_state = None
        id_lbl, id_lbl_red = _sanitize_text_field(
            raw.get("identity_label"), f"presence[{idx}].identity_label", redactions
        )
        rep_in_cnt = _require_strict_bool(
            raw.get("reported_in_count", True), f"presence[{idx}].reported_in_count"
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"presence[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"presence[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"presence[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"presence[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"presence[{idx}].declared_label", redactions
        )
        cprid = _canon_id(prid)
        rec_sig = (
            _canon_id(pid),
            hb_dt.isoformat() if hb_dt is not None else None,
            claimed_state,
            id_lbl,
            rep_in_cnt,
            fleet_id,
            surf,
            rec_dt.isoformat(),
            current,
            safe_lbl,
        )
        if cprid in seen_by_id:
            if seen_by_id[cprid] != rec_sig:
                dups.append(f"contradictory_duplicate_presence:{prid}")
            # Exact duplicate (identical in every reconciled field) deduplicates cleanly without changing counts.
            continue
        seen_by_id[cprid] = rec_sig
        out.append(
            {
                "presence_id": prid,
                "canon_id": cprid,
                "participant_id": pid,
                "participant_canon_id": _canon_id(pid),
                "heartbeat_at_utc": hb_dt,
                "claimed_state": claimed_state,
                "identity_label": id_lbl,
                "identity_label_redacted": id_lbl_red,
                "reported_in_count": rep_in_cnt,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def evaluate_multiplayer_convergence(
    *,
    convergence_run_id: str | None = None,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-a",
    node_id: str = "mpc-hub-a",
    as_of_utc: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    participants: Sequence[Mapping[str, Any]] | None = None,
    replicas: Sequence[Mapping[str, Any]] | None = None,
    operations: Sequence[Mapping[str, Any]] | None = None,
    conflicts: Sequence[Mapping[str, Any]] | None = None,
    views: Sequence[Mapping[str, Any]] | None = None,
    mentions: Sequence[Mapping[str, Any]] | None = None,
    presence: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate offline PiRoam #6 multiplayer convergence & filtered-view completeness."""
    redactions: list[dict[str, str]] = []
    block_reasons: list[str] = []
    unknown_reasons: list[str] = []
    partial_reasons: list[str] = []

    _reject_float_nan_anywhere(
        {
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "participants": participants,
            "replicas": replicas,
            "operations": operations,
            "conflicts": conflicts,
            "views": views,
            "mentions": mentions,
            "presence": presence,
            "policy": policy,
        },
        "input",
    )

    eff_policy, policy_seal = validate_policy(policy)
    run_id = _validate_id(convergence_run_id, "convergence_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise MultiplayerConvergenceFailure("unknown_surface", f"Unknown surface {surf!r}")
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions)
    nid_root = _validate_id(node_id, "node_id", redactions)
    if as_of_utc is None:
        raise MultiplayerConvergenceFailure("missing_field", "as_of_utc is required")
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc")
    as_of_str = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)
    safe_scope, _ = _sanitize_text_field(declared_scope, "declared_scope", redactions)

    # Recursive closed-set polarity binding of every declared_label across all inputs.
    polarity_unknown = False
    for sec_name, sec_obj in (
        ("declared_label", {"declared_label": declared_label} if declared_label is not None else {}),
        ("inventory", inventory),
        ("participants", participants),
        ("replicas", replicas),
        ("operations", operations),
        ("conflicts", conflicts),
        ("views", views),
        ("mentions", mentions),
        ("presence", presence),
    ):
        if _audit_declared_labels_recursive(sec_obj, sec_name, block_reasons, unknown_reasons, redactions):
            polarity_unknown = True

    inv_dict, inv_seal = _normalize_inventory(inventory, redactions)
    ref_inv_dict = _normalize_ref_inventory(reference_inventory, redactions)

    norm_participants, dup_p = _normalize_participants(
        participants, max_items=eff_policy["max_participants"], redactions=redactions
    )
    norm_replicas, dup_r = _normalize_replicas(
        replicas, max_items=eff_policy["max_replicas"], redactions=redactions
    )
    norm_operations, dup_o = _normalize_operations(
        operations, max_items=eff_policy["max_operations"], redactions=redactions
    )
    norm_conflicts, dup_c = _normalize_conflicts(
        conflicts, max_items=eff_policy["max_conflicts"], redactions=redactions
    )
    norm_views, dup_v = _normalize_views(
        views, max_items=eff_policy["max_views"], redactions=redactions
    )
    norm_mentions, dup_m = _normalize_mentions(
        mentions, max_items=eff_policy["max_mentions"], redactions=redactions
    )
    norm_presence, dup_pr = _normalize_presence(
        presence, max_items=eff_policy["max_presence_events"], redactions=redactions
    )

    replica_violations: list[str] = []
    sequence_violations: list[str] = []
    conflict_violations: list[str] = []
    view_violations: list[str] = []
    mention_violations: list[str] = []
    presence_violations: list[str] = []
    existence_hiding_leaks: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = []
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = sorted(set(dup_p + dup_r + dup_o + dup_c + dup_v + dup_m + dup_pr))
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []

    def _check_binding_and_freshness(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(eff_fleet):
            binding_violations.append(f"cross_fleet_replay:{kind}:{rid}")
        if _canon_id(rec["surface"]) != _canon_id(surf):
            binding_violations.append(f"cross_surface_replay:{kind}:{rid}")
        if rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_timestamp:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_record:{kind}:{rid}")

    participant_by_canon = {p["canon_id"]: p for p in norm_participants}
    operation_by_canon = {o["canon_id"]: o for o in norm_operations}

    for p in norm_participants:
        _check_binding_and_freshness(p, "participants", p["participant_id"])
        if p["participant_kind_unknown"]:
            unknown_kinds.append(f"unknown_participant_kind:{p['participant_id']}")
        if p["visibility_unknown"]:
            unknown_kinds.append(f"unknown_participant_visibility:{p['participant_id']}")
        if p["participant_kind"] in ("person", "agent") and not p["identity_bound"]:
            contradictions.append(f"unbound_named_participant:{p['participant_id']}")
    for r in norm_replicas:
        _check_binding_and_freshness(r, "replicas", r["replica_id"])
        if r["replica_kind_unknown"]:
            unknown_kinds.append(f"unknown_replica_kind:{r['replica_id']}")
    for o in norm_operations:
        _check_binding_and_freshness(o, "operations", o["operation_id"])
        if o["operation_kind_unknown"]:
            unknown_kinds.append(f"unknown_operation_kind:{o['operation_id']}")
    for c in norm_conflicts:
        _check_binding_and_freshness(c, "conflicts", c["conflict_id"])
        if c["resolution_rule_unknown"]:
            unknown_kinds.append(f"unknown_conflict_rule:{c['conflict_id']}")
    for v in norm_views:
        _check_binding_and_freshness(v, "views", v["view_id"])
    for m in norm_mentions:
        _check_binding_and_freshness(m, "mentions", m["mention_id"])
        if m["mention_kind_unknown"]:
            unknown_kinds.append(f"unknown_mention_kind:{m['mention_id']}")
    for pr in norm_presence:
        _check_binding_and_freshness(pr, "presence", pr["presence_id"])

    # Inventory reconciliation & weakening checks
    effective_scope = safe_scope or (inv_dict["declared_scope"] if inv_dict else None)
    whole_scope_claimed = bool(effective_scope and _is_whole_scope_claim(effective_scope))
    declared_item_universe: set[str] = set()
    declared_seqs_set: set[int] | None = None

    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            unknown_reasons.append("whole_scope_without_inventory")
    else:
        declared_seqs_set = (
            set(inv_dict["declared_sequence_numbers"])
            if inv_dict["declared_sequence_numbers"] is not None
            else None
        )
        if inv_dict["declared_item_ids"] is not None:
            declared_item_universe = {_canon_id(x) for x in inv_dict["declared_item_ids"]}
            if len(declared_item_universe) != len(inv_dict["declared_item_ids"]):
                duplicate_items.append("duplicate_in_inventory:declared_item_ids")
            if inv_dict["declared_item_count"] is None:
                unknown_reasons.append("incomplete_inventory:declared_item_count")
            elif inv_dict["declared_item_count"] != len(declared_item_universe):
                contradictions.append("inventory_count_mismatch:declared_item_count")
        else:
            unknown_reasons.append("incomplete_inventory:declared_item_ids")

        if declared_seqs_set is None:
            unknown_reasons.append("incomplete_inventory:declared_sequence_numbers")
        elif len(declared_seqs_set) != len(inv_dict["declared_sequence_numbers"]):
            duplicate_items.append("duplicate_in_inventory:declared_sequence_numbers")

        id_map_checks = (
            ("participant_ids", "declared_participant_ids", "declared_participant_count", set(participant_by_canon.keys())),
            ("replica_ids", "declared_replica_ids", "declared_replica_count", {r["canon_id"] for r in norm_replicas}),
            ("operation_ids", "declared_operation_ids", "declared_operation_count", set(operation_by_canon.keys())),
            ("conflict_ids", "declared_conflict_ids", "declared_conflict_count", {c["canon_id"] for c in norm_conflicts}),
            ("view_ids", "declared_view_ids", "declared_view_count", {v["canon_id"] for v in norm_views}),
            ("mention_ids", "declared_mention_ids", "declared_mention_count", {m["canon_id"] for m in norm_mentions}),
            ("presence_ids", "declared_presence_ids", "declared_presence_count", {pr["canon_id"] for pr in norm_presence}),
        )
        for ref_key, ids_key, cnt_key, present_set in id_map_checks:
            decl_ids = inv_dict[ids_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is None or decl_cnt is None:
                unknown_reasons.append(f"incomplete_inventory:{ids_key}")
                continue
            decl_set = {_canon_id(x) for x in decl_ids}
            if len(decl_set) != len(decl_ids):
                duplicate_items.append(f"duplicate_in_inventory:{ids_key}")
            if decl_cnt != len(decl_set):
                contradictions.append(f"inventory_count_mismatch:{cnt_key}")
            for mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"missing_declared:{ref_key}:{mid}")
                unknown_reasons.append(f"missing_declared:{ref_key}:{mid}")
            for eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"extra_undeclared:{ref_key}:{eid}")
                unknown_reasons.append(f"extra_undeclared:{ref_key}:{eid}")
            if ref_inv_dict is not None and ref_key in ref_inv_dict:
                for dr in sorted(ref_inv_dict[ref_key] - decl_set):
                    inventory_weakening.append(f"dropped_from_reference_inventory:{ref_key}:{dr}")

        if ref_inv_dict is not None:
            if "item_ids" in ref_inv_dict:
                for dr in sorted(ref_inv_dict["item_ids"] - declared_item_universe):
                    inventory_weakening.append(f"dropped_from_reference_inventory:item_ids:{dr}")
            if "sequence_numbers" in ref_inv_dict and declared_seqs_set is not None:
                for dr in sorted(ref_inv_dict["sequence_numbers"] - declared_seqs_set):
                    inventory_weakening.append(f"dropped_from_reference_inventory:sequence_numbers:{dr}")

        if whole_scope_claimed:
            if ref_inv_dict is not None:
                for ref_key, _ids_key, _cnt_key, present_set in id_map_checks:
                    if ref_key in ref_inv_dict and not ref_inv_dict[ref_key].issubset(present_set):
                        block_reasons.append(f"subset_presented_as_whole_scope:{ref_key}")
                if "item_ids" in ref_inv_dict and not ref_inv_dict["item_ids"].issubset(declared_item_universe):
                    block_reasons.append("subset_presented_as_whole_scope:item_ids")
            if duplicate_items or out_of_inventory_items:
                block_reasons.append("subset_or_mismatch_with_whole_scope_label")

    # Zero-item / zero-participant denominator is unknown under EVERY scope label (bounded included).
    if not norm_participants:
        unknown_reasons.append("zero_participant_denominator")
    if inv_dict is None or not declared_item_universe:
        unknown_reasons.append("zero_item_denominator")
    if not norm_operations or not declared_seqs_set:
        unknown_reasons.append("zero_sequence_denominator")

    # Derive canonical target sequence & digest from inventory (if declared)
    target_seq: int | None = inv_dict["target_seq"] if inv_dict is not None else None
    target_digest: str | None = inv_dict["target_digest"] if inv_dict is not None else None

    # ------------------------------------------------------------------
    # 1) Replica denominator (declared_participants == converged + lagging + stale + unknown)
    # ------------------------------------------------------------------
    replicas_by_participant: dict[str, list[dict[str, Any]]] = {}
    replica_records: list[dict[str, Any]] = []
    for r in sorted(norm_replicas, key=lambda x: x["canon_id"]):
        pid_c = r["participant_canon_id"]
        if pid_c not in participant_by_canon:
            ghost_records.append(f"ghost_replica_participant:{r['replica_id']}:{r['participant_id']}")
        eff_tseq = target_seq if target_seq is not None else r["target_seq"]
        eff_tdig = target_digest if target_digest is not None else r["target_digest"]
        hb_age: int | None = None
        if r["heartbeat_at_utc"] is not None:
            delta_s = (as_of_dt - r["heartbeat_at_utc"]).total_seconds()
            if delta_s < 0:
                stale_records.append(f"future_heartbeat:replica:{r['replica_id']}")
            else:
                hb_age = int(delta_s)

        derived_state = "unknown"
        if r["replica_kind_unknown"] or r["last_seen_seq"] is None or r["state_digest"] is None or r["heartbeat_at_utc"] is None:
            derived_state = "unknown"
        elif hb_age is None or hb_age > eff_policy["max_staleness_seconds"]:
            derived_state = "stale"
        elif eff_tseq is None or eff_tdig is None:
            derived_state = "unknown"
            unknown_reasons.append(f"missing_target_seq_or_digest:{r['replica_id']}")
        elif not r["declared_current"]:
            derived_state = "stale"
        else:
            lag = eff_tseq - r["last_seen_seq"]
            if lag < 0:
                derived_state = "unknown"
                contradictions.append(f"replica_ahead_of_target_seq:{r['replica_id']}")
            elif lag > eff_policy["max_lag_sequences"]:
                derived_state = "lagging"
            elif r["state_digest"] != eff_tdig:
                derived_state = "lagging"
                contradictions.append(f"replica_digest_mismatch_at_seq:{r['replica_id']}")
            else:
                derived_state = "converged"

        if r["claimed_status"] in ("converged", "live") and derived_state != "converged":
            contradictions.append(
                f"replica_claimed_{r['claimed_status']}_actual_{derived_state}:{r['replica_id']}"
            )
            replica_violations.append(
                f"stale_or_lagging_claimed_{r['claimed_status']}:{r['replica_id']}"
            )
        elif r["claimed_status"] in ("lagging", "stale") and derived_state == "converged":
            contradictions.append(
                f"replica_claimed_{r['claimed_status']}_actual_converged:{r['replica_id']}"
            )

        rec_out = {
            "replica_id": r["replica_id"],
            "participant_id": r["participant_id"],
            "replica_kind": r["replica_kind"],
            "last_seen_seq": r["last_seen_seq"],
            "state_digest": r["state_digest"],
            "target_seq": eff_tseq,
            "target_digest": eff_tdig,
            "heartbeat_age_seconds": hb_age,
            "claimed_status": r["claimed_status"],
            "derived_status": derived_state,
            "absence_claimable": False,
        }
        replica_records.append(rec_out)
        replicas_by_participant.setdefault(pid_c, []).append(rec_out)

    rep_conv = rep_lag = rep_stale = rep_unk = 0
    _rep_rank = {"unknown": 3, "stale": 2, "lagging": 1, "converged": 0}
    for p in sorted(norm_participants, key=lambda x: x["canon_id"]):
        p_reps = replicas_by_participant.get(p["canon_id"], [])
        if not p_reps:
            rep_unk += 1
            unknown_reasons.append(f"participant_missing_replica:{p['participant_id']}")
        else:
            worst = max(p_reps, key=lambda x: _rep_rank[x["derived_status"]])["derived_status"]
            if worst == "converged":
                rep_conv += 1
            elif worst == "lagging":
                rep_lag += 1
            elif worst == "stale":
                rep_stale += 1
            else:
                rep_unk += 1

    rep_total = len(norm_participants)
    replica_denominator = {
        "declared_participants": rep_total,
        "converged": rep_conv,
        "lagging": rep_lag,
        "stale": rep_stale,
        "unknown": rep_unk,
        "reconciled": (rep_conv + rep_lag + rep_stale + rep_unk) == rep_total,
    }
    room_converged = bool(
        rep_total >= 1
        and rep_conv == rep_total
        and rep_lag == 0
        and rep_stale == 0
        and rep_unk == 0
        and target_seq is not None
        and target_digest is not None
    )

    # ------------------------------------------------------------------
    # 2) Sequence denominator (derived from sequence range, never inventory-shrink)
    # ------------------------------------------------------------------
    ops_by_seq: dict[int, list[dict[str, Any]]] = {}
    operation_records: list[dict[str, Any]] = []
    for o in sorted(norm_operations, key=lambda x: (x["sequence_no"], x["canon_id"])):
        if o["author_canon_id"] not in participant_by_canon:
            ghost_records.append(f"ghost_operation_author:{o['operation_id']}:{o['author_id']}")
        if declared_item_universe and o["target_item_canon_id"] not in declared_item_universe:
            ghost_records.append(f"ghost_operation_target:{o['operation_id']}:{o['target_item_id']}")
        if o["parent_operation_id"] is not None and _canon_id(o["parent_operation_id"]) not in operation_by_canon:
            ghost_records.append(f"ghost_parent_operation:{o['operation_id']}:{o['parent_operation_id']}")
        ops_by_seq.setdefault(o["sequence_no"], []).append(o)
        operation_records.append(
            {
                "operation_id": o["operation_id"],
                "sequence_no": o["sequence_no"],
                "author_id": o["author_id"],
                "target_item_id": o["target_item_id"],
                "operation_kind": o["operation_kind"],
                "operation_digest": o["operation_digest"],
                "base_seq": o["base_seq"],
                "absence_claimable": False,
            }
        )

    dup_ops_count = len([d for d in dup_o])
    seq_present = seq_gaps = seq_dups = seq_unk = 0
    op_seqs_set = set(ops_by_seq.keys())
    has_seq_bounds = bool(declared_seqs_set) or (target_seq is not None and target_seq > 0) or bool(op_seqs_set)
    if declared_seqs_set is not None and has_seq_bounds:
        range_start = 0 if (0 in op_seqs_set or 0 in declared_seqs_set) else 1
        candidates_end: list[int] = []
        if declared_seqs_set:
            candidates_end.append(max(declared_seqs_set))
        if target_seq is not None and target_seq >= range_start:
            candidates_end.append(target_seq)
        if not candidates_end and op_seqs_set:
            candidates_end.append(max(op_seqs_set))
        range_end = max(candidates_end) if candidates_end else range_start
        range_len = range_end - range_start + 1
        if range_len > eff_policy["max_operations"]:
            in_range_ops = [s for s in op_seqs_set if range_start <= s <= range_end]
            seq_present = len(in_range_ops)
            seq_gaps = max(0, range_len - seq_present)
            seq_total = range_len
            sequence_violations.append("sequence_range_exceeds_policy_limit")
            unknown_reasons.append("sequence_range_exceeds_policy_limit")
        else:
            expected_seqs = set(range(range_start, range_end + 1))
            for omitted_seq in sorted(expected_seqs - declared_seqs_set):
                sequence_violations.append(f"inventory_omits_in_range_sequence:{omitted_seq}")
                inventory_weakening.append(f"inventory_omits_in_range_sequence:{omitted_seq}")
            for seq_no in sorted(expected_seqs):
                s_ops = ops_by_seq.get(seq_no, [])
                if not s_ops:
                    seq_gaps += 1
                    sequence_violations.append(f"sequence_gap:{seq_no}")
                    partial_reasons.append(f"sequence_gap:{seq_no}")
                elif len(s_ops) == 1:
                    if s_ops[0]["operation_kind_unknown"]:
                        seq_unk += 1
                    else:
                        seq_present += 1
                else:
                    digs = {op["operation_digest"] for op in s_ops}
                    if len(digs) > 1:
                        seq_unk += 1
                        contradictions.append(f"divergent_digest_at_sequence:{seq_no}")
                    else:
                        seq_dups += 1
                        duplicate_items.append(f"duplicate_sequence_entry:{seq_no}")
            for extra_seq in sorted(op_seqs_set - expected_seqs):
                out_of_inventory_items.append(f"extra_undeclared_sequence:{extra_seq}")
                unknown_reasons.append(f"extra_undeclared_sequence:{extra_seq}")
            seq_total = len(expected_seqs)

        # Bind final operation state_digest_after to declared room target_digest.
        if target_seq is not None and target_digest is not None:
            final_ops = ops_by_seq.get(target_seq, [])
            if final_ops:
                for fop in final_ops:
                    if fop["state_digest_after"] is None:
                        unknown_reasons.append(f"final_op_missing_state_digest_after:{fop['operation_id']}")
                    elif fop["state_digest_after"] != target_digest:
                        contradictions.append(f"final_op_digest_mismatch_target:{fop['operation_id']}")
            elif op_seqs_set:
                max_op_seq = max(op_seqs_set)
                for fop in ops_by_seq.get(max_op_seq, []):
                    if fop["state_digest_after"] is not None and fop["state_digest_after"] != target_digest:
                        contradictions.append(f"final_op_digest_mismatch_target:{fop['operation_id']}")
    elif declared_seqs_set is not None:
        seq_total = 0
    else:
        seq_total = len(ops_by_seq)
        seq_unk = seq_total

    seq_dups_total = seq_dups
    sequence_denominator = {
        "declared_total": seq_total,
        "present": seq_present,
        "gaps": seq_gaps,
        "duplicates": seq_dups_total,
        "unknown": seq_unk,
        "reconciled": (seq_present + seq_gaps + seq_dups_total + seq_unk) == seq_total,
    }

    # ------------------------------------------------------------------
    # 3) Concurrent edits & conflict denominator
    # ------------------------------------------------------------------
    # Detect concurrent divergent edits on the same target sharing the same base_seq (or sequence_no).
    detected_pairs: dict[frozenset[str], tuple[dict[str, Any], dict[str, Any]]] = {}
    by_target_base: dict[tuple[str, int], list[dict[str, Any]]] = {}
    by_target_seq: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for o in norm_operations:
        if o["base_seq"] is not None:
            by_target_base.setdefault((o["target_item_canon_id"], o["base_seq"]), []).append(o)
        by_target_seq.setdefault((o["target_item_canon_id"], o["sequence_no"]), []).append(o)

    for bucket in (by_target_base, by_target_seq):
        for group in bucket.values():
            if len(group) < 2:
                continue
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    oa, ob = group[i], group[j]
                    if oa["operation_digest"] != ob["operation_digest"]:
                        key = frozenset({oa["canon_id"], ob["canon_id"]})
                        detected_pairs[key] = (oa, ob)

    conflict_pairs_covered: set[frozenset[str]] = set()
    conflict_records: list[dict[str, Any]] = []
    cnf_resolved = cnf_unresolved = cnf_unk = 0

    for c in sorted(norm_conflicts, key=lambda x: x["canon_id"]):
        cid = c["conflict_id"]
        oa = operation_by_canon.get(c["operation_a_canon_id"])
        ob = operation_by_canon.get(c["operation_b_canon_id"])
        pair_key = frozenset({c["operation_a_canon_id"], c["operation_b_canon_id"]})
        conflict_pairs_covered.add(pair_key)

        if declared_item_universe and c["target_item_canon_id"] not in declared_item_universe:
            ghost_records.append(f"ghost_conflict_target:{cid}:{c['target_item_id']}")

        c_status = "unknown"
        if oa is None or ob is None or c["operation_a_canon_id"] == c["operation_b_canon_id"]:
            c_status = "unknown"
            unknown_reasons.append(f"conflict_missing_or_identical_ops:{cid}")
        elif c["resolution_rule_unknown"]:
            c_status = "unknown"
            unknown_reasons.append(f"conflict_unknown_rule:{cid}")
        elif (
            c["target_item_canon_id"] != oa["target_item_canon_id"]
            or c["target_item_canon_id"] != ob["target_item_canon_id"]
        ):
            c_status = "unknown"
            binding_violations.append(f"conflict_target_mismatch:{cid}")
        else:
            digest_ok = (
                c["version_a_digest"] is not None
                and c["version_b_digest"] is not None
                and c["version_a_digest"] == oa["operation_digest"]
                and c["version_b_digest"] == ob["operation_digest"]
            )
            winner_ok = (
                c["winner_canon_id"] is not None
                and c["loser_canon_id"] is not None
                and c["winner_canon_id"] != c["loser_canon_id"]
                and {c["winner_canon_id"], c["loser_canon_id"]} == pair_key
            )
            if not c["retained_both_versions"] or not digest_ok:
                c_status = "unresolved"
                conflict_violations.append(f"conflict_versions_not_retained:{cid}")
            elif c["resolution_rule"] is None or not winner_ok:
                c_status = "unresolved"
                conflict_violations.append(f"conflict_missing_rule_or_loser:{cid}")
            else:
                c_status = "resolved"

        if c["claimed_resolution_status"] == "resolved" and c_status != "resolved":
            contradictions.append(f"conflict_claimed_resolved_actual_{c_status}:{cid}")
        elif c["claimed_resolution_status"] == "unresolved" and c_status == "resolved":
            contradictions.append(f"conflict_claimed_unresolved_actual_resolved:{cid}")

        if c_status == "resolved":
            cnf_resolved += 1
        elif c_status == "unresolved":
            cnf_unresolved += 1
        else:
            cnf_unk += 1

        conflict_records.append(
            {
                "conflict_id": cid,
                "target_item_id": c["target_item_id"],
                "operation_a_id": c["operation_a_id"],
                "operation_b_id": c["operation_b_id"],
                "resolution_rule": c["resolution_rule"],
                "winner_operation_id": c["winner_operation_id"],
                "loser_operation_id": c["loser_operation_id"],
                "retained_both_versions": c["retained_both_versions"],
                "derived_status": c_status,
                "absence_claimable": False,
            }
        )

    # Unrecorded concurrent divergent edits = silent last-writer-wins (blocked!).
    for pair_key, (oa, ob) in sorted(detected_pairs.items(), key=lambda kv: tuple(sorted(kv[0]))):
        if pair_key not in conflict_pairs_covered:
            conflict_violations.append(f"silent_lww_unrecorded_conflict:{oa['operation_id']}:{ob['operation_id']}")
            cnf_unresolved += 1

    cnf_total = cnf_resolved + cnf_unresolved + cnf_unk
    conflict_denominator = {
        "declared_total": cnf_total,
        "resolved": cnf_resolved,
        "unresolved": cnf_unresolved,
        "unknown": cnf_unk,
        "reconciled": (cnf_resolved + cnf_unresolved + cnf_unk) == cnf_total,
    }

    # ------------------------------------------------------------------
    # 4) Filtered-view completeness & existence-hiding
    # ------------------------------------------------------------------
    hidden_participants = {p["canon_id"] for p in norm_participants if p["visibility"] in ("hidden", "private")}
    visible_participants_count = sum(1 for p in norm_participants if p["visibility"] == "visible")

    vw_total = vw_vis = vw_hid = vw_unk = 0
    view_records: list[dict[str, Any]] = []
    if not norm_views:
        unknown_reasons.append("no_views_declared")

    for v in sorted(norm_views, key=lambda x: x["canon_id"]):
        vid = v["view_id"]
        if v["viewer_canon_id"] not in participant_by_canon:
            ghost_records.append(f"ghost_view_participant:{vid}:{v['viewer_participant_id']}")
        if v["view_scope_unknown"]:
            unknown_kinds.append(f"unknown_view_scope:{vid}")
        eff_room_tot = len(declared_item_universe) if inv_dict is not None and declared_item_universe else v["declared_room_total"]
        if v["declared_room_total"] is not None and declared_item_universe and v["declared_room_total"] != len(declared_item_universe):
            contradictions.append(f"view_declared_room_total_mismatch:{vid}")

        vis_list = v["visible_item_ids"]
        v_vis_set = {_canon_id(x) for x in (vis_list or [])}
        if vis_list is not None and len(v_vis_set) != len(vis_list):
            duplicate_items.append(f"duplicate_visible_item_in_view:{vid}")
        if declared_item_universe and v_vis_set - declared_item_universe:
            for extra in sorted(v_vis_set - declared_item_universe):
                out_of_inventory_items.append(f"view_unknown_item:{vid}:{extra}")
            v_vis_in_univ = len(v_vis_set & declared_item_universe)
        else:
            v_vis_in_univ = len(v_vis_set)

        if v["hidden_item_ids_leaked"]:
            existence_hiding_leaks.append(f"view_leaks_hidden_item_ids:{vid}")
        if v["error_message"] and v["error_message"] != HIDDEN_ERROR_MESSAGE:
            existence_hiding_leaks.append(f"view_nonuniform_error_message:{vid}")
        if v["order_hint"]:
            existence_hiding_leaks.append(f"view_order_hint_existence_leak:{vid}")
        if v["reported_visible_presence_count"] is not None:
            if v["reported_visible_presence_count"] > visible_participants_count and hidden_participants:
                existence_hiding_leaks.append(f"hidden_participant_presence_count_leak:{vid}")
            elif v["reported_visible_presence_count"] != visible_participants_count:
                contradictions.append(f"view_presence_count_mismatch:{vid}")

        if eff_room_tot is None or eff_room_tot == 0 or vis_list is None:
            v_status = "unknown"
            v_hid = 0
            v_unk = eff_room_tot if eff_room_tot is not None else 0
            v_tot = v_vis_in_univ + v_hid + v_unk
            unknown_reasons.append(f"view_incomplete_or_zero_room:{vid}")
        else:
            remaining = max(0, eff_room_tot - v_vis_in_univ)
            if v["hidden_count_declared"] is None:
                if remaining > 0:
                    # Filtered view with unknown hidden count = unknown/partial (never zero-by-default!).
                    v_hid = 0
                    v_unk = remaining
                    v_status = "unknown"
                    unknown_reasons.append(f"filtered_view_hidden_count_unknown:{vid}")
                else:
                    v_hid = 0
                    v_unk = v["unknown_count_declared"] or 0
                    v_status = "complete" if v_unk == 0 else "unknown"
            else:
                v_hid = v["hidden_count_declared"]
                v_unk = v["unknown_count_declared"] if v["unknown_count_declared"] is not None else max(0, remaining - v_hid)
                if v_vis_in_univ + v_hid + v_unk != eff_room_tot:
                    contradictions.append(f"view_denominator_mismatch:{vid}")
                    v_status = "unknown"
                    v_unk = max(v_unk, abs(eff_room_tot - v_vis_in_univ - v_hid))
                elif v_unk > 0:
                    v_status = "unknown"
                    unknown_reasons.append(f"filtered_view_has_unknown_items:{vid}")
                else:
                    v_status = "complete"
            v_tot = v_vis_in_univ + v_hid + v_unk

            is_subset = v_vis_in_univ < eff_room_tot or v_hid > 0 or v_unk > 0
            scope_claims_whole = bool(
                v["view_scope"] == "whole_room"
                or v["view_scope_whole_raw"]
                or (v["view_scope"] and _is_whole_scope_claim(v["view_scope"]))
            )
            if (v["presented_as_whole_room"] or scope_claims_whole) and is_subset:
                view_violations.append(f"filtered_subset_presented_as_whole_room:{vid}")
            if v["view_scope_unknown"] and v_status == "complete":
                v_status = "unknown"
                unknown_reasons.append(f"view_scope_unknown:{vid}")

        vw_total += v_tot
        vw_vis += v_vis_in_univ
        vw_hid += v_hid
        vw_unk += v_unk
        view_records.append(
            {
                "view_id": vid,
                "viewer_participant_id": v["viewer_participant_id"],
                "view_scope": v["view_scope"],
                "labelled_filtered": bool(v_hid > 0 or v_unk > 0 or (eff_room_tot is not None and v_vis_in_univ < eff_room_tot)),
                "room_total": v_tot,
                "visible": v_vis_in_univ,
                "hidden": v_hid,
                "unknown": v_unk,
                "derived_status": v_status,
                "absence_claimable": False,
            }
        )

    filtered_view_denominator = {
        "declared_room_total": vw_total,
        "visible": vw_vis,
        "hidden": vw_hid,
        "unknown": vw_unk,
        "reconciled": (vw_vis + vw_hid + vw_unk) == vw_total,
    }

    # ------------------------------------------------------------------
    # 5) Mention resolution denominator (declared == resolved_to_one + ambiguous + unknown + hidden)
    # ------------------------------------------------------------------
    mnt_resolved = mnt_ambig = mnt_unk = mnt_hidden = 0
    mention_records: list[dict[str, Any]] = []
    for m in sorted(norm_mentions, key=lambda x: x["canon_id"]):
        mid = m["mention_id"]
        if m["source_canon_id"] not in participant_by_canon:
            ghost_records.append(f"ghost_mention_source:{mid}:{m['source_participant_id']}")
        cands = m["candidate_target_ids"]
        tvis = m["target_visibility"]
        derived_res = "unknown"
        resp_outcome: str | None = None
        resp_err_cls: str | None = None
        resp_err_msg: str | None = None

        if m["mention_kind_unknown"] or cands is None:
            derived_res = "unknown"
        elif tvis in ("hidden", "private"):
            derived_res = "hidden"
            resp_outcome = HIDDEN_OUTCOME
            resp_err_cls = HIDDEN_ERROR_CLASS
            resp_err_msg = HIDDEN_ERROR_MESSAGE
            if m["error_class"] is not None and m["error_class"] != HIDDEN_ERROR_CLASS:
                existence_hiding_leaks.append(f"mention_hidden_error_class_leak:{mid}")
            if m["error_message"] is not None and m["error_message"] != HIDDEN_ERROR_MESSAGE:
                existence_hiding_leaks.append(f"mention_hidden_error_message_leak:{mid}")
            if m["claimed_resolution_status"] == "resolved":
                existence_hiding_leaks.append(f"mention_hidden_confirmed_resolved:{mid}")
        elif len(cands) == 0:
            derived_res = "unknown"
            resp_outcome = HIDDEN_OUTCOME
            resp_err_cls = HIDDEN_ERROR_CLASS
            resp_err_msg = HIDDEN_ERROR_MESSAGE
            unknown_reasons.append(f"ghost_mention_target:{mid}")
        elif len(cands) >= 2:
            derived_res = "ambiguous"
            partial_reasons.append(f"ambiguous_mention_target:{mid}")
        else:
            tc = _canon_id(cands[0])
            tok_raw = m["mention_token"]
            tok_red = m["mention_token_redacted"]
            if not tok_red:
                if tok_raw is None:
                    binding_violations.append(f"mention_token_missing:{mid}")
                else:
                    tok_clean = _canon_id(tok_raw.lstrip("@"))
                    if tok_clean != tc:
                        binding_violations.append(f"mention_token_candidate_mismatch:{mid}")
            if m["mention_kind"] == "person":
                t_obj = participant_by_canon.get(tc)
                if t_obj is None:
                    derived_res = "unknown"
                    unknown_reasons.append(f"ghost_mention_person:{mid}:{cands[0]}")
                elif t_obj["visibility"] in ("hidden", "private"):
                    derived_res = "hidden"
                    resp_outcome = HIDDEN_OUTCOME
                    resp_err_cls = HIDDEN_ERROR_CLASS
                    resp_err_msg = HIDDEN_ERROR_MESSAGE
                    if m["claimed_resolution_status"] == "resolved":
                        existence_hiding_leaks.append(f"mention_hidden_person_confirmed:{mid}")
                else:
                    derived_res = "resolved_to_one"
            else:
                if tc not in declared_item_universe:
                    derived_res = "unknown"
                    unknown_reasons.append(f"ghost_mention_thing:{mid}:{cands[0]}")
                else:
                    derived_res = "resolved_to_one"

        if m["claimed_resolution_status"] is not None:
            expected_claim = "resolved" if derived_res == "resolved_to_one" else derived_res
            if m["claimed_resolution_status"] != expected_claim:
                contradictions.append(
                    f"mention_claim_mismatch:{mid}:claimed={m['claimed_resolution_status']}:actual={expected_claim}"
                )

        if derived_res == "resolved_to_one":
            mnt_resolved += 1
        elif derived_res == "ambiguous":
            mnt_ambig += 1
        elif derived_res == "hidden":
            mnt_hidden += 1
        else:
            mnt_unk += 1

        mention_records.append(
            {
                "mention_id": mid,
                "source_participant_id": m["source_participant_id"],
                "mention_kind": m["mention_kind"],
                "derived_status": derived_res,
                "response_outcome": resp_outcome,
                "error_class": resp_err_cls,
                "error_message": resp_err_msg,
                "absence_claimable": False,
            }
        )

    mnt_total = len(norm_mentions)
    mention_denominator = {
        "declared_mentions": mnt_total,
        "resolved_to_one": mnt_resolved,
        "ambiguous": mnt_ambig,
        "unknown": mnt_unk,
        "hidden": mnt_hidden,
        "reconciled": (mnt_resolved + mnt_ambig + mnt_unk + mnt_hidden) == mnt_total,
    }

    # ------------------------------------------------------------------
    # 6) Presence honesty (declared_participants == joined + idle + left + stale + unknown)
    # ------------------------------------------------------------------
    for _dup_tag in dup_pr:
        if _dup_tag.startswith("contradictory_duplicate_presence:"):
            presence_violations.append(_dup_tag)
            contradictions.append(_dup_tag)

    raw_presence_by_participant: dict[str, list[tuple[dict[str, Any], tuple[Any, ...]]]] = {}
    for pr in sorted(norm_presence, key=lambda x: x["canon_id"]):
        prid = pr["presence_id"]
        pid_c = pr["participant_canon_id"]
        p_obj = participant_by_canon.get(pid_c)
        if p_obj is None:
            ghost_records.append(f"ghost_presence_participant:{prid}:{pr['participant_id']}")

        hb_age_p: int | None = None
        if pr["heartbeat_at_utc"] is not None:
            delta_s = (as_of_dt - pr["heartbeat_at_utc"]).total_seconds()
            if delta_s < 0:
                stale_records.append(f"future_heartbeat:presence:{prid}")
            else:
                hb_age_p = int(delta_s)

        derived_pstate = "unknown"
        if pr["heartbeat_at_utc"] is None or hb_age_p is None:
            derived_pstate = "unknown"
        elif pr["claimed_state"] == "left":
            derived_pstate = "left"
        elif hb_age_p > eff_policy["max_staleness_seconds"]:
            derived_pstate = "stale"
        elif not pr["declared_current"]:
            derived_pstate = "stale"
        elif hb_age_p > eff_policy["idle_threshold_seconds"]:
            derived_pstate = "idle"
        else:
            derived_pstate = "joined"

        if pr["claimed_state"] == "joined" and derived_pstate in ("stale", "unknown"):
            contradictions.append(f"presence_stale_claimed_present:{prid}")
            presence_violations.append(f"stale_presence_claimed_present:{prid}")
        elif pr["claimed_state"] == "left" and derived_pstate == "joined":
            contradictions.append(f"presence_left_claimed_joined:{prid}")
        elif pr["claimed_state"] == "joined" and derived_pstate == "left":
            contradictions.append(f"presence_joined_claimed_left:{prid}")

        eff_id_class = "unknown"
        if p_obj is not None:
            if p_obj["participant_kind"] == "guest" or not p_obj["identity_bound"]:
                eff_id_class = "guest"
                if pr["identity_label"] is not None and not _GENERIC_GUEST_IDENTITY_RE.match(pr["identity_label"]):
                    presence_violations.append(f"guest_claimed_named_person:{prid}")
            else:
                eff_id_class = p_obj["participant_kind"]
            if p_obj["visibility"] in ("hidden", "private") and pr["reported_in_count"]:
                existence_hiding_leaks.append(f"hidden_participant_in_presence_count:{prid}")

        rec_p = {
            "presence_id": prid,
            "participant_id": pr["participant_id"],
            "heartbeat_age_seconds": hb_age_p,
            "claimed_state": pr["claimed_state"],
            "derived_state": derived_pstate,
            "identity_class": eff_id_class,
            "absence_claimable": False,
        }
        reconciled_sig = (
            pid_c,
            pr["heartbeat_at_utc"].isoformat() if pr["heartbeat_at_utc"] is not None else None,
            pr["claimed_state"],
            derived_pstate,
            pr["identity_label"],
            eff_id_class,
            pr["reported_in_count"],
            pr["declared_current"],
            pr["fleet_id"],
            pr["surface"],
            pr["recorded_at_utc"].isoformat(),
            pr["declared_label"],
        )
        raw_presence_by_participant.setdefault(pid_c, []).append((rec_p, reconciled_sig))

    # Reconcile per participant: identical records dedupe without changing counts;
    # any differing duplicate (including contradictory states, three-way duplicates,
    # alias/id variants, or hidden participant duplicates) is named and blocked.
    presence_by_participant: dict[str, list[dict[str, Any]]] = {}
    presence_records: list[dict[str, Any]] = []
    contradictory_presence_participants: set[str] = set()
    for pid_c, entries in sorted(raw_presence_by_participant.items()):
        sigs = {sig for _rec, sig in entries}
        rep_rec = entries[0][0]
        if len(entries) > 1:
            if len(sigs) == 1:
                # Identical in every reconciled field -> deduplicate cleanly to one record without padding counts.
                presence_records.append(rep_rec)
                presence_by_participant[pid_c] = [rep_rec]
            else:
                contradictory_presence_participants.add(pid_c)
                label_pid = rep_rec["participant_id"]
                duplicate_items.append(f"duplicate_presence_for_participant:{label_pid}")
                presence_violations.append(f"duplicate_contradictory_presence:{label_pid}")
                contradictions.append(f"duplicate_contradictory_presence:{label_pid}")
                for rec_p, _sig in entries:
                    bad_rec = dict(rec_p)
                    bad_rec["derived_state"] = "unknown"
                    presence_records.append(bad_rec)
                    presence_by_participant.setdefault(pid_c, []).append(bad_rec)
        else:
            presence_records.append(rep_rec)
            presence_by_participant[pid_c] = [rep_rec]

    prs_joined = prs_idle = prs_left = prs_stale = prs_unk = 0
    for p in sorted(norm_participants, key=lambda x: x["canon_id"]):
        pid_c = p["canon_id"]
        p_prs = presence_by_participant.get(pid_c, [])
        if not p_prs:
            prs_unk += 1
            unknown_reasons.append(f"participant_missing_presence:{p['participant_id']}")
        elif pid_c in contradictory_presence_participants or len(p_prs) > 1:
            prs_unk += 1
        else:
            st = p_prs[0]["derived_state"]
            if st == "joined":
                prs_joined += 1
            elif st == "idle":
                prs_idle += 1
            elif st == "left":
                prs_left += 1
            elif st == "stale":
                prs_stale += 1
            else:
                prs_unk += 1

    presence_denominator = {
        "declared_participants": rep_total,
        "joined": prs_joined,
        "idle": prs_idle,
        "left": prs_left,
        "stale": prs_stale,
        "unknown": prs_unk,
        "reconciled": (prs_joined + prs_idle + prs_left + prs_stale + prs_unk) == rep_total,
    }

    # Secret-shaped or home-path/identifier labels anywhere in a record demote the verdict;
    # redaction alone is never a pass.
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate lists deterministically
    replica_violations = sorted(set(replica_violations))
    sequence_violations = sorted(set(sequence_violations))
    conflict_violations = sorted(set(conflict_violations))
    view_violations = sorted(set(view_violations))
    mention_violations = sorted(set(mention_violations))
    presence_violations = sorted(set(presence_violations))
    existence_hiding_leaks = sorted(set(existence_hiding_leaks))
    binding_violations = sorted(set(binding_violations))
    contradictions = sorted(set(contradictions))
    stale_records = sorted(set(stale_records))
    out_of_inventory_items = sorted(set(out_of_inventory_items))
    duplicate_items = sorted(set(duplicate_items))
    ghost_records = sorted(set(ghost_records))
    unknown_kinds = sorted(set(unknown_kinds))
    inventory_weakening = sorted(set(inventory_weakening))

    # Favourable label vs contradictory shape check
    if safe_lbl is not None and _is_favourable_label(safe_lbl):
        if (
            replica_violations
            or conflict_violations
            or view_violations
            or mention_violations
            or presence_violations
            or existence_hiding_leaks
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
            or block_reasons
        ):
            contradictions = sorted(set(contradictions + ["favourable_label_contradicts_violations"]))
        elif (
            unknown_reasons
            or partial_reasons
            or sequence_violations
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or rep_lag > 0
            or rep_stale > 0
            or rep_unk > 0
            or seq_gaps > 0
            or seq_unk > 0
            or vw_unk > 0
            or mnt_unk > 0
            or mnt_ambig > 0
            or prs_stale > 0
            or prs_unk > 0
        ):
            unknown_reasons.append("favourable_label_with_non_complete_state")

    # Determine verdict strictly from shape (shape always governs!)
    has_block = bool(
        block_reasons
        or replica_violations
        or conflict_violations
        or view_violations
        or mention_violations
        or presence_violations
        or existence_hiding_leaks
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
        or dup_ops_count > 0
    )
    has_unknown = bool(
        unknown_reasons
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or rep_unk > 0
        or seq_unk > 0
        or cnf_unk > 0
        or vw_unk > 0
        or mnt_unk > 0
        or prs_unk > 0
        or prs_stale > 0
        or rep_stale > 0
        or not replica_denominator["reconciled"]
        or not sequence_denominator["reconciled"]
        or not conflict_denominator["reconciled"]
        or not filtered_view_denominator["reconciled"]
        or not mention_denominator["reconciled"]
        or not presence_denominator["reconciled"]
        or not norm_participants
        or not norm_views
        or not norm_operations
    )
    has_partial = bool(
        partial_reasons
        or sequence_violations
        or rep_lag > 0
        or seq_gaps > 0
        or seq_dups_total > 0
        or cnf_unresolved > 0
        or mnt_ambig > 0
    )

    reasons: list[str] = sorted(
        set(
            block_reasons
            + replica_violations
            + sequence_violations
            + conflict_violations
            + view_violations
            + mention_violations
            + presence_violations
            + existence_hiding_leaks
            + binding_violations
            + contradictions
            + stale_records
            + out_of_inventory_items
            + duplicate_items
            + ghost_records
            + unknown_kinds
            + inventory_weakening
            + unknown_reasons
            + partial_reasons
        )
    )

    if has_block:
        verdict = VERDICT_BLOCKED
        phase = "blocked"
    elif polarity_unknown:
        verdict = VERDICT_UNKNOWN_POLARITY
        phase = "unknown"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_COMPLETE
        phase = "reconciled"

    counts = {
        "participants_total": len(norm_participants),
        "replicas_total": len(norm_replicas),
        "operations_total": len(norm_operations),
        "conflicts_total": cnf_total,
        "views_total": len(norm_views),
        "mentions_total": len(norm_mentions),
        "presence_total": len(presence_records),
        "replica_converged": rep_conv,
        "replica_lagging": rep_lag,
        "replica_stale": rep_stale,
        "replica_unknown": rep_unk,
        "sequence_declared_total": seq_total,
        "sequence_present": seq_present,
        "sequence_gaps": seq_gaps,
        "sequence_duplicates": seq_dups_total,
        "sequence_unknown": seq_unk,
        "conflict_resolved": cnf_resolved,
        "conflict_unresolved": cnf_unresolved,
        "conflict_unknown": cnf_unk,
        "view_room_total": vw_total,
        "view_visible": vw_vis,
        "view_hidden": vw_hid,
        "view_unknown": vw_unk,
        "mention_resolved_to_one": mnt_resolved,
        "mention_ambiguous": mnt_ambig,
        "mention_unknown": mnt_unk,
        "mention_hidden": mnt_hidden,
        "presence_joined": prs_joined,
        "presence_idle": prs_idle,
        "presence_left": prs_left,
        "presence_stale": prs_stale,
        "presence_unknown": prs_unk,
        "replica_violations_count": len(replica_violations),
        "sequence_violations_count": len(sequence_violations),
        "conflict_violations_count": len(conflict_violations),
        "view_violations_count": len(view_violations),
        "mention_violations_count": len(mention_violations),
        "presence_violations_count": len(presence_violations),
        "existence_hiding_leaks_count": len(existence_hiding_leaks),
        "binding_violations_count": len(binding_violations),
        "contradictions_count": len(contradictions),
        "stale_records_count": len(stale_records),
        "out_of_inventory_count": len(out_of_inventory_items),
        "duplicate_items_count": len(duplicate_items),
        "ghost_records_count": len(ghost_records),
        "unknown_kinds_count": len(unknown_kinds),
        "inventory_weakening_count": len(inventory_weakening),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "convergence_run_id": run_id,
        "convergence_phase": phase,
        "surface": surf,
        "fleet_id": eff_fleet,
        "as_of_utc": as_of_str,
        "node_id": nid_root,
        "verdict": verdict,
        "absence_claimable": False,
        "verification_mode": "source_rederived",
        "unkeyed_seal_notice": "unkeyed_sha256_tamper_evident_not_keyed_signature",
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_red,
        "declared_scope": safe_scope,
        "effective_policy": eff_policy,
        "policy_seal": policy_seal,
        "inventory_seal": inv_seal,
        "target_seq": target_seq,
        "target_digest": target_digest,
        "room_converged": room_converged,
        "counts": counts,
        "replica_denominator": replica_denominator,
        "sequence_denominator": sequence_denominator,
        "conflict_denominator": conflict_denominator,
        "filtered_view_denominator": filtered_view_denominator,
        "mention_denominator": mention_denominator,
        "presence_denominator": presence_denominator,
        "replica_records": replica_records,
        "operation_records": operation_records,
        "conflict_records": conflict_records,
        "view_records": view_records,
        "mention_records": mention_records,
        "presence_records": presence_records,
        "replica_violations": replica_violations,
        "sequence_violations": sequence_violations,
        "conflict_violations": conflict_violations,
        "view_violations": view_violations,
        "mention_violations": mention_violations,
        "presence_violations": presence_violations,
        "existence_hiding_leaks": existence_hiding_leaks,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "ghost_records": ghost_records,
        "unknown_kinds": unknown_kinds,
        "inventory_weakening": inventory_weakening,
        "reasons": reasons,
        "secret_redactions": redactions,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "offline_records_only": True,
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Shared verdict-vs-shape cross-check (NO module-local weaker cross-check!)
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "participants_total",
        "replicas_total",
        "operations_total",
        "conflicts_total",
        "views_total",
        "mentions_total",
        "presence_total",
        "replica_converged",
        "replica_lagging",
        "replica_stale",
        "replica_unknown",
        "sequence_declared_total",
        "sequence_present",
        "sequence_gaps",
        "sequence_duplicates",
        "sequence_unknown",
        "conflict_resolved",
        "conflict_unresolved",
        "conflict_unknown",
        "view_room_total",
        "view_visible",
        "view_hidden",
        "view_unknown",
        "mention_resolved_to_one",
        "mention_ambiguous",
        "mention_unknown",
        "mention_hidden",
        "presence_joined",
        "presence_idle",
        "presence_left",
        "presence_stale",
        "presence_unknown",
        "replica_violations_count",
        "sequence_violations_count",
        "conflict_violations_count",
        "view_violations_count",
        "mention_violations_count",
        "presence_violations_count",
        "existence_hiding_leaks_count",
        "binding_violations_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "ghost_records_count",
        "unknown_kinds_count",
        "inventory_weakening_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="replica_denominator",
        total_key="declared_participants",
        component_keys=("converged", "lagging", "stale", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("lagging", "stale", "unknown"),
    ),
    DenominatorSpec(
        section="sequence_denominator",
        total_key="declared_total",
        component_keys=("present", "gaps", "duplicates", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("gaps", "duplicates", "unknown"),
    ),
    DenominatorSpec(
        section="conflict_denominator",
        total_key="declared_total",
        component_keys=("resolved", "unresolved", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("unresolved", "unknown"),
    ),
    DenominatorSpec(
        section="filtered_view_denominator",
        total_key="declared_room_total",
        component_keys=("visible", "hidden", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="mention_denominator",
        total_key="declared_mentions",
        component_keys=("resolved_to_one", "ambiguous", "unknown", "hidden"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("ambiguous", "unknown"),
    ),
    DenominatorSpec(
        section="presence_denominator",
        total_key="declared_participants",
        component_keys=("joined", "idle", "left", "stale", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("stale", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("participants_total", "replica_denominator", "declared_participants"),
    ("replica_converged", "replica_denominator", "converged"),
    ("replica_lagging", "replica_denominator", "lagging"),
    ("replica_stale", "replica_denominator", "stale"),
    ("replica_unknown", "replica_denominator", "unknown"),
    ("sequence_declared_total", "sequence_denominator", "declared_total"),
    ("sequence_present", "sequence_denominator", "present"),
    ("sequence_gaps", "sequence_denominator", "gaps"),
    ("sequence_duplicates", "sequence_denominator", "duplicates"),
    ("sequence_unknown", "sequence_denominator", "unknown"),
    ("conflicts_total", "conflict_denominator", "declared_total"),
    ("conflict_resolved", "conflict_denominator", "resolved"),
    ("conflict_unresolved", "conflict_denominator", "unresolved"),
    ("conflict_unknown", "conflict_denominator", "unknown"),
    ("view_room_total", "filtered_view_denominator", "declared_room_total"),
    ("view_visible", "filtered_view_denominator", "visible"),
    ("view_hidden", "filtered_view_denominator", "hidden"),
    ("view_unknown", "filtered_view_denominator", "unknown"),
    ("mentions_total", "mention_denominator", "declared_mentions"),
    ("mention_resolved_to_one", "mention_denominator", "resolved_to_one"),
    ("mention_ambiguous", "mention_denominator", "ambiguous"),
    ("mention_unknown", "mention_denominator", "unknown"),
    ("mention_hidden", "mention_denominator", "hidden"),
    ("presence_joined", "presence_denominator", "joined"),
    ("presence_idle", "presence_denominator", "idle"),
    ("presence_left", "presence_denominator", "left"),
    ("presence_stale", "presence_denominator", "stale"),
    ("presence_unknown", "presence_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("replicas_total", "replica_records"),
    ("operations_total", "operation_records"),
    ("views_total", "view_records"),
    ("mentions_total", "mention_records"),
    ("presence_total", "presence_records"),
    ("replica_violations_count", "replica_violations"),
    ("sequence_violations_count", "sequence_violations"),
    ("conflict_violations_count", "conflict_violations"),
    ("view_violations_count", "view_violations"),
    ("mention_violations_count", "mention_violations"),
    ("presence_violations_count", "presence_violations"),
    ("existence_hiding_leaks_count", "existence_hiding_leaks"),
    ("binding_violations_count", "binding_violations"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("ghost_records_count", "ghost_records"),
    ("unknown_kinds_count", "unknown_kinds"),
    ("inventory_weakening_count", "inventory_weakening"),
    ("secret_redactions_count", "secret_redactions"),
)


def _cross_check_report_verdict_and_shape(report: Mapping[str, Any]) -> None:
    """Reconcile report verdict vs phase, denominators, and per-item records via shared guard."""
    complete_preds: list[tuple[str, bool]] = []
    if report.get("verdict") in COMPLETE_VERDICTS:
        decl_lbl = report.get("declared_label")
        complete_preds.extend(
            [
                ("room_converged_true", report.get("room_converged") is True),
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
            phase_key="convergence_phase",
            allowed_phases=CONVERGENCE_PHASES,
            allowed_complete_phases_by_verdict={VERDICT_COMPLETE: frozenset({"reconciled"})},
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {"participants_total", "replicas_total", "operations_total", "views_total", "sequence_declared_total"}
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "replica_lagging",
                    "replica_stale",
                    "replica_unknown",
                    "sequence_gaps",
                    "sequence_duplicates",
                    "sequence_unknown",
                    "conflict_unresolved",
                    "conflict_unknown",
                    "view_unknown",
                    "mention_ambiguous",
                    "mention_unknown",
                    "presence_stale",
                    "presence_unknown",
                    "replica_violations_count",
                    "sequence_violations_count",
                    "conflict_violations_count",
                    "view_violations_count",
                    "mention_violations_count",
                    "presence_violations_count",
                    "existence_hiding_leaks_count",
                    "binding_violations_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "ghost_records_count",
                    "unknown_kinds_count",
                    "inventory_weakening_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "reasons",
                    "replica_violations",
                    "sequence_violations",
                    "conflict_violations",
                    "view_violations",
                    "mention_violations",
                    "presence_violations",
                    "existence_hiding_leaks",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "ghost_records",
                    "unknown_kinds",
                    "inventory_weakening",
                    "secret_redactions",
                }
            ),
            require_non_null_when_complete=frozenset({"policy_seal", "inventory_seal", "target_digest"}),
            complete_predicates=complete_preds,
        )
    except VerdictShapeViolation as exc:
        raise MultiplayerConvergenceFailure(exc.code, exc.reason) from exc


# ---------------------------------------------------------------------------
# Seal verification, re-derivation, KG export, and surface projections
# ---------------------------------------------------------------------------


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-check verdict vs shape via shared guard, and re-derive if source given."""
    if not isinstance(report, Mapping):
        raise MultiplayerConvergenceFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise MultiplayerConvergenceFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise MultiplayerConvergenceFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise MultiplayerConvergenceFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise MultiplayerConvergenceFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise MultiplayerConvergenceFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise MultiplayerConvergenceFailure("type_error", "source must be mapping or null")
        rederived = evaluate_multiplayer_convergence(**dict(source))
        if (
            rederived["report_seal"] != supplied_seal
            or rederived["verdict"] != report.get("verdict")
            or rederived["counts"] != report.get("counts")
        ):
            raise MultiplayerConvergenceFailure(
                "rederivation_mismatch",
                "report disagrees with source-rederived evaluation",
            )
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


def export_mpc_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["convergence_run_id"]
    subj = f"mpc:{run_id}"
    counts = report["counts"]
    mode = ver["verification_mode"]
    triples: list[dict[str, Any]] = [
        {
            "subject": subj,
            "predicate": "mpc:verdict",
            "object": report["verdict"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "mpc:convergence_phase",
            "object": report["convergence_phase"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "mpc:surface",
            "object": report["surface"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "mpc:room_converged",
            "object": report["room_converged"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "mpc:report_seal",
            "object": report["report_seal"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"mpc:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "convergence_run_id": run_id,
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
        "convergence_run_id": report["convergence_run_id"],
        "convergence_phase": report["convergence_phase"],
        "verdict": report["verdict"],
        "room_converged": report["room_converged"],
        "counts": dict(report["counts"]),
        "replica_denominator": dict(report["replica_denominator"]),
        "sequence_denominator": dict(report["sequence_denominator"]),
        "conflict_denominator": dict(report["conflict_denominator"]),
        "filtered_view_denominator": dict(report["filtered_view_denominator"]),
        "mention_denominator": dict(report["mention_denominator"]),
        "presence_denominator": dict(report["presence_denominator"]),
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
        "convergence_run_id": report["convergence_run_id"],
        "convergence_phase": report["convergence_phase"],
        "verdict": report["verdict"],
        "room_converged": report["room_converged"],
        "replica_violations": list(report["replica_violations"]),
        "sequence_violations": list(report["sequence_violations"]),
        "conflict_violations": list(report["conflict_violations"]),
        "view_violations": list(report["view_violations"]),
        "mention_violations": list(report["mention_violations"]),
        "presence_violations": list(report["presence_violations"]),
        "existence_hiding_leaks": list(report["existence_hiding_leaks"]),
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
        report["verdict"] == VERDICT_COMPLETE
        and report["room_converged"] is True
        and c["replica_lagging"] == 0
        and c["replica_stale"] == 0
        and c["replica_unknown"] == 0
        and c["sequence_gaps"] == 0
        and c["sequence_duplicates"] == 0
        and c["sequence_unknown"] == 0
        and c["conflict_unresolved"] == 0
        and c["conflict_unknown"] == 0
        and c["view_unknown"] == 0
        and c["mention_ambiguous"] == 0
        and c["mention_unknown"] == 0
        and c["presence_stale"] == 0
        and c["presence_unknown"] == 0
        and c["replica_violations_count"] == 0
        and c["sequence_violations_count"] == 0
        and c["conflict_violations_count"] == 0
        and c["view_violations_count"] == 0
        and c["mention_violations_count"] == 0
        and c["presence_violations_count"] == 0
        and c["existence_hiding_leaks_count"] == 0
        and c["binding_violations_count"] == 0
        and c["contradictions_count"] == 0
        and c["stale_records_count"] == 0
        and c["out_of_inventory_count"] == 0
        and c["duplicate_items_count"] == 0
        and c["ghost_records_count"] == 0
        and c["unknown_kinds_count"] == 0
        and c["inventory_weakening_count"] == 0
        and c["secret_redactions_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "convergence_run_id": report["convergence_run_id"],
        "convergence_phase": report["convergence_phase"],
        "verdict": report["verdict"],
        "policy_gate_pass": policy_safe,
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }
