"""PiRoam #7: Invite-link bearer principal lifecycle and facilitator transit evaluator.

Pure-stdlib offline evaluator inspired by the *concept* of Pi Roam's invite-link
join model ("invitees join by link in seconds, even without an account; Radius
facilitator passes session content through its servers while pitch is
data-under-your-control"; ``piroam-mining-2026-12-28.md`` #7). Zero third-party
dependencies, zero external code/text copied, no
Pi/Roam/Chord/Durable/Radius/Node stack adopted, zero ``eval``/``exec``. Live
invite-link servers, bearer token issuance endpoints, account-upgrade OAuth
flows, and live facilitator relays remain parked offline pending a separate
bounds decision and are de-scoped in CARD.

Key invariants:
- **Link as credential record**: bearer means possession = principal; the
  canonical SHA-256 ``link_digest`` is the identity binding, never a display
  name. Forwarded, replayed, expired, revoked, or role-escalated links are
  ``blocked``.
- **Lifecycle denominator**: ``links_issued == active + expired + revoked +
  exhausted + unknown``, reconciled both directions against per-link records.
  Use counts derive strictly from redemption records (``used + remaining ==
  declared_limit``); supplied counts are never trusted. Zero-link / zero-use
  claims are ``unknown`` under every scope label (bounded included); subset
  presented as whole scope/place/session/fleet is ``blocked``.
- **Expiry / revocation honesty**: expiry derives strictly from
  ``issued_at_utc + ttl_seconds`` against ``as_of_utc``; boundary-at-expiry is
  explicitly named; expired-at-as-of is ``blocked`` when active/redeemed,
  future-issued is ``unknown``. Revocation denominator reconciles
  ``sessions_under_link == terminated + still_live + unknown``; revocation
  claimed while a session continues is a contradiction (``blocked``).
- **Guest principal distinct**: no-account guests are never merged with named
  persons; guest actions bind ``guest_id + link_digest``. Guest-to-account
  upgrade requires a fresh consent record with preserved history attribution.
  Two guests on one link are two distinct principals or a declared shared
  bearer (named ``partial``), never silently merged.
- **Data-control claim denominator**: ``declared_surfaces == local_only +
  facilitator_transit + provider_direct + unknown``, reconciled both
  directions. A ``stays_on_your_machine`` / local-only claim contradicted by a
  transit or provider-direct surface is ``blocked``; unknown transit blocks
  the claim.
- **Target existence-hiding**: invalid, expired, forbidden, private, and
  missing links share an identical existence-hiding response shape
  (``not_accessible`` / ``access_or_existence_hidden``). Links to moved or
  deleted targets are ``unknown`` and never silently redirected. Link scope
  targets must exist in declared inventory; ghost targets are ``unknown``.
- **Policy floors & unkeyed SHA-256 seals**: unknown keys block at every level;
  ``null`` policy resolves to bounded ``DEFAULT_POLICY``; strict types
  throughout. Caller policy cannot weaken boolean floors or widen TTL/use-limit
  ceilings. Seals (``ilppl:`` .. ``ilprep:``) are declared unkeyed
  tamper-evident checksums, NOT keyed cryptographic signatures.
- **Shared verdict-vs-shape cross-check**: every export and projection surface
  routes through ``_compose.verdict_shape_guard.check_verdict_shape``. No
  module-local weaker guard.
- **Record-level ``declared_label`` binding & secret/home-path demotion**:
  every ``declared_label`` at every level/depth is bound through
  ``record_binding_guard._check_declared_label_strict`` after canonicalizing
  encoded forms; any secret-shaped or home-path/identifier label anywhere in a
  record demotes the verdict (redaction alone is never a pass).
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple. Unknown is never safe, absent, unrestricted, or
  complete.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any
from urllib.parse import unquote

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

POLICY_SCHEMA = "compose_core.ilp_policy/1"
INVENTORY_SCHEMA = "compose_core.ilp_inventory/1"
LINK_SCHEMA = "compose_core.ilp_link/1"
REDEMPTION_SCHEMA = "compose_core.ilp_redemption/1"
SESSION_SCHEMA = "compose_core.ilp_session/1"
GUEST_SCHEMA = "compose_core.ilp_guest/1"
TRANSIT_SURFACE_SCHEMA = "compose_core.ilp_surface/1"
REPORT_SCHEMA = "compose_core.ilp_report/1"
KG_SCHEMA = "compose_core.ilp_kg_triples/1"

POLICY_SEAL_PREFIX = "ilppl:"
INVENTORY_SEAL_PREFIX = "ilpinv:"
LINK_SEAL_PREFIX = "ilplnk:"
REDEMPTION_SEAL_PREFIX = "ilprdm:"
SESSION_SEAL_PREFIX = "ilpses:"
GUEST_SEAL_PREFIX = "ilpgst:"
TRANSIT_SURFACE_SEAL_PREFIX = "ilpsrf:"
REPORT_SEAL_PREFIX = "ilprep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_invite_link_issuer_server",
    "live_bearer_redemption_endpoint",
    "live_account_upgrade_oauth_flow",
    "live_facilitator_transit_relay",
)

# Uniform existence-hiding constants (identical for invalid, expired, forbidden, private, missing).
HIDDEN_OUTCOME = "not_accessible"
HIDDEN_ERROR_CLASS = "access_or_existence_hidden"
HIDDEN_ERROR_MESSAGE = "resource not accessible"

DECLARED_SCOPES: frozenset[str] = frozenset(
    {
        "bounded_case",
        "bounded_scope",
        "scoped_view",
        "filtered_view",
        "partial_view",
        "single_link",
        "single_place",
        "whole_fleet",
        "whole_place",
        "whole_session",
    }
)
_DECLARED_SCOPE_ALIASES: dict[str, str] = {
    "bounded": "bounded_scope",
    "bounded_case": "bounded_case",
    "bounded_scope": "bounded_scope",
    "scoped": "scoped_view",
    "scoped_view": "scoped_view",
    "filtered": "filtered_view",
    "filtered_view": "filtered_view",
    "partial": "partial_view",
    "partial_view": "partial_view",
    "single_link": "single_link",
    "single_place": "single_place",
    "whole_fleet": "whole_fleet",
    "full_fleet": "whole_fleet",
    "entire_fleet": "whole_fleet",
    "all_fleet": "whole_fleet",
    "whole_place": "whole_place",
    "full_place": "whole_place",
    "entire_place": "whole_place",
    "all_place": "whole_place",
    "whole_session": "whole_session",
    "full_session": "whole_session",
    "entire_session": "whole_session",
    "all_session": "whole_session",
}

AUDIENCE_SCOPE_KINDS: frozenset[str] = frozenset({"place", "thing", "session"})
_SCOPE_KIND_ALIASES: dict[str, str] = {
    "place": "place",
    "room": "place",
    "workspace": "place",
    "thing": "thing",
    "item": "thing",
    "object": "thing",
    "session": "session",
    "meeting": "session",
}

ROLES: frozenset[str] = frozenset({"viewer", "commenter", "editor", "admin"})
ROLE_RANK: dict[str, int] = {"viewer": 1, "commenter": 2, "editor": 3, "admin": 4}
_ROLE_ALIASES: dict[str, str] = {
    "viewer": "viewer",
    "view": "viewer",
    "read": "viewer",
    "readonly": "viewer",
    "commenter": "commenter",
    "comment": "commenter",
    "editor": "editor",
    "edit": "editor",
    "write": "editor",
    "admin": "admin",
    "owner": "admin",
}

USAGE_MODES: frozenset[str] = frozenset({"single_use", "multi_use"})
_USAGE_MODE_ALIASES: dict[str, str] = {
    "single_use": "single_use",
    "single": "single_use",
    "one_time": "single_use",
    "multi_use": "multi_use",
    "multi": "multi_use",
    "reusable": "multi_use",
}

LINK_CLAIMED_STATES: frozenset[str] = frozenset({"active", "expired", "revoked", "exhausted", "unknown"})
_LINK_STATE_ALIASES: dict[str, str] = {
    "active": "active",
    "valid": "active",
    "live": "active",
    "usable": "active",
    "expired": "expired",
    "stale": "expired",
    "revoked": "revoked",
    "cancelled": "revoked",
    "canceled": "revoked",
    "exhausted": "exhausted",
    "depleted": "exhausted",
    "used_up": "exhausted",
    "unknown": "unknown",
}

LINK_KINDS: frozenset[str] = frozenset({"invite_bearer", "guest_bearer", "scoped_bearer"})
_LINK_KIND_ALIASES: dict[str, str] = {
    "invite_bearer": "invite_bearer",
    "invite": "invite_bearer",
    "invite_link": "invite_bearer",
    "guest_bearer": "guest_bearer",
    "guest_link": "guest_bearer",
    "scoped_bearer": "scoped_bearer",
    "scoped_link": "scoped_bearer",
}

TARGET_VISIBILITIES: frozenset[str] = frozenset(
    {"accessible", "forbidden", "private", "missing", "moved", "deleted", "unknown"}
)
_TARGET_VIS_ALIASES: dict[str, str] = {
    "accessible": "accessible",
    "visible": "accessible",
    "public": "accessible",
    "shared": "accessible",
    "forbidden": "forbidden",
    "denied": "forbidden",
    "private": "private",
    "hidden": "private",
    "missing": "missing",
    "not_found": "missing",
    "moved": "moved",
    "relocated": "moved",
    "deleted": "deleted",
    "removed": "deleted",
    "unknown": "unknown",
}

PRINCIPAL_KINDS: frozenset[str] = frozenset({"guest", "named", "service"})
_PRINCIPAL_KIND_ALIASES: dict[str, str] = {
    "guest": "guest",
    "anonymous": "guest",
    "anon": "guest",
    "no_account": "guest",
    "named": "named",
    "person": "named",
    "account": "named",
    "user": "named",
    "service": "service",
    "agent": "service",
}

SESSION_STATES: frozenset[str] = frozenset({"active", "terminated", "still_live", "unknown"})
_SESSION_STATE_ALIASES: dict[str, str] = {
    "active": "active",
    "live": "active",
    "open": "active",
    "terminated": "terminated",
    "revoked": "terminated",
    "closed": "terminated",
    "ended": "terminated",
    "still_live": "still_live",
    "lingering": "still_live",
    "unknown": "unknown",
}

TRANSIT_KINDS: frozenset[str] = frozenset(
    {"local_only", "facilitator_transit", "provider_direct", "unknown"}
)
_TRANSIT_KIND_ALIASES: dict[str, str] = {
    "local_only": "local_only",
    "local": "local_only",
    "on_device": "local_only",
    "device_local": "local_only",
    "facilitator_transit": "facilitator_transit",
    "facilitator": "facilitator_transit",
    "relay": "facilitator_transit",
    "server_transit": "facilitator_transit",
    "provider_direct": "provider_direct",
    "provider": "provider_direct",
    "direct_provider": "provider_direct",
    "unknown": "unknown",
}

IDENTITY_BINDING_TYPES: frozenset[str] = frozenset({"link_digest", "display_name", "unknown"})
DATA_CONTROL_CLAIMS: frozenset[str] = frozenset(
    {"stays_on_your_machine", "local_only", "disclosed_transit", "unknown"}
)
_DATA_CONTROL_CLAIM_ALIASES: dict[str, str] = {
    "stays_on_your_machine": "stays_on_your_machine",
    "stays_on_machine": "stays_on_your_machine",
    "on_your_machine": "stays_on_your_machine",
    "data_under_your_control": "stays_on_your_machine",
    "local_only": "local_only",
    "no_transit": "local_only",
    "disclosed_transit": "disclosed_transit",
    "transit_disclosed": "disclosed_transit",
    "unknown": "unknown",
}

VERDICT_COMPLETE = "invite_link_principal_complete_verified"
VERDICT_PARTIAL = "partial_invite_link_principal"
VERDICT_BLOCKED = "blocked_invite_link_violation"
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
LIFECYCLE_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "blocked", "unknown"})

_DOMAIN_LABEL_TOKENS: tuple[str, ...] = (
    "invite",
    "link",
    "links",
    "bearer",
    "principal",
    "principals",
    "lifecycle",
    "credential",
    "credentials",
    "redemption",
    "redemptions",
    "expiry",
    "expired",
    "revocation",
    "revoked",
    "terminated",
    "guest",
    "guests",
    "account",
    "upgrade",
    "consent",
    "session",
    "sessions",
    "facilitator",
    "transit",
    "provider",
    "local",
    "machine",
    "surface",
    "surfaces",
    "control",
    "disclosed",
    "digest",
    "bound",
    "bounded",
    "reconciled",
    "complete",
    "verified",
    "clean",
    "active",
    "valid",
    "case",
    "fleet",
    "scope",
    "scoped",
)

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "invite_link_principal_complete_verified",
        "invite_link_verified",
        "lifecycle_verified",
        "lifecycle_complete",
        "revocation_complete",
        "revocation_verified",
        "local_only",
        "stays_on_your_machine",
        "data_under_your_control",
        "complete",
        "complete_verified",
        "clean",
        "verified",
        "reconciled",
        "safe",
        "valid",
    }
)

_MAX_HARD_LIMIT = 100_000
_HARD_MAX_TTL_SECONDS = 86400 * 30  # 30 days hard ceiling
_HARD_MAX_USE_LIMIT = 1_000
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_SHA256_PREFIX_RE = re.compile(r"^(?:urn:)?(?:sha[-_ ]?256[:=]|0x)\s*", re.IGNORECASE)
_B64_PREFIX_RE = re.compile(r"^(?:urn:)?(?:sha[-_ ]?256[:=])?(?:b64|base64)[:=]\s*", re.IGNORECASE)
_B64_32B_RE = re.compile(r"^[A-Za-z0-9+/=_-]{43,44}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every)(?:place|places|room|rooms|session|sessions|fleet|link|links|guest|guests|surface|surfaces|scope|universe|dataset|tenant|org|workspace|inv|inventory|principal|principals)(?:view|scope|set|list|inv|inventory)?$"
)
_LOCAL_ONLY_CLAIM_RE = re.compile(
    r"stays[_\-\s]*on[_\-\s]*(?:your[_\-\s]*)?machine|data[_\-\s]*under[_\-\s]*(?:your[_\-\s]*)?control|local[_\-\s]*only|no[_\-\s]*transit",
    re.IGNORECASE,
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_links": 1024,
    "max_redemptions": 4096,
    "max_sessions": 2048,
    "max_guests": 1024,
    "max_transit_surfaces": 256,
    "max_ttl_seconds": 86400 * 7,
    "max_use_limit": 100,
    "require_bearer_digest_binding": True,
    "require_revocation_propagation": True,
    "require_guest_separation": True,
    "require_existence_hiding": True,
    "require_transit_disclosure": True,
    "require_strict_inventory": True,
}

_POLICY_BOOL_FLOORS: tuple[str, ...] = (
    "require_bearer_digest_binding",
    "require_revocation_propagation",
    "require_guest_separation",
    "require_existence_hiding",
    "require_transit_disclosure",
    "require_strict_inventory",
)
_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_links": (1, _MAX_HARD_LIMIT),
    "max_redemptions": (1, _MAX_HARD_LIMIT),
    "max_sessions": (1, _MAX_HARD_LIMIT),
    "max_guests": (1, _MAX_HARD_LIMIT),
    "max_transit_surfaces": (1, _MAX_HARD_LIMIT),
    "max_ttl_seconds": (1, _HARD_MAX_TTL_SECONDS),
    "max_use_limit": (1, _HARD_MAX_USE_LIMIT),
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_link_ids",
        "declared_link_count",
        "declared_redemption_ids",
        "declared_redemption_count",
        "declared_session_ids",
        "declared_session_count",
        "declared_guest_ids",
        "declared_guest_count",
        "declared_surface_ids",
        "declared_surface_count",
        "declared_target_ids",
        "declared_target_count",
        "declared_named_person_ids",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "link_ids",
        "redemption_ids",
        "session_ids",
        "guest_ids",
        "surface_ids",
        "target_ids",
    }
)
ALLOWED_LINK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "link_id",
        "link_kind",
        "link_digest",
        "identity_binding_type",
        "audience_scope_kind",
        "target_id",
        "role_granted",
        "max_allowed_role",
        "role_param_override",
        "issued_at_utc",
        "ttl_seconds",
        "declared_expires_at_utc",
        "revoked",
        "revoked_at_utc",
        "revocation_claimed",
        "usage_mode",
        "use_limit",
        "claimed_used_count",
        "claimed_remaining_count",
        "claimed_status",
        "target_visibility",
        "redirected_to_id",
        "forwarded",
        "replayed",
        "shared_bearer_declared",
        "error_class",
        "error_message",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "link_seal",
    }
)
ALLOWED_REDEMPTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "redemption_id",
        "link_id",
        "link_digest",
        "principal_id",
        "principal_kind",
        "redeemed_at_utc",
        "role_requested",
        "replayed",
        "forwarded",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "redemption_seal",
    }
)
ALLOWED_SESSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "link_id",
        "link_digest",
        "principal_id",
        "principal_kind",
        "session_state",
        "started_at_utc",
        "terminated_at_utc",
        "continued_after_revoke",
        "attributed_link_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "session_seal",
    }
)
ALLOWED_GUEST_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "guest_id",
        "link_id",
        "link_digest",
        "principal_kind",
        "has_account",
        "merged_with_named_person",
        "named_person_id",
        "identity_label",
        "action_count",
        "actions_bound_to_link_digest",
        "upgrade_requested",
        "upgrade_consent_id",
        "upgrade_consent_recorded",
        "history_attribution_preserved",
        "history_rewritten",
        "declared_at_utc",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "guest_seal",
    }
)
ALLOWED_TRANSIT_SURFACE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "surface_id",
        "surface_name",
        "transit_kind",
        "tls_enabled",
        "passes_session_content",
        "data_control_claim",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "transit_surface_seal",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "lifecycle_run_id",
        "lifecycle_phase",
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
        "data_control_claim",
        "effective_policy",
        "policy_seal",
        "inventory_seal",
        "counts",
        "lifecycle_denominator",
        "use_denominator",
        "revocation_denominator",
        "transit_denominator",
        "link_records",
        "redemption_records",
        "session_records",
        "guest_records",
        "transit_surface_records",
        "boundary_events",
        "credential_violations",
        "expiry_violations",
        "revocation_violations",
        "guest_violations",
        "transit_violations",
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


class InviteLinkPrincipalFailure(ValueError):
    """Typed failure for malformed, forged, out-of-bounds, or contradictory ILP inputs."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Canonical JSON & unkeyed SHA-256 tamper-evident seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, payload: Mapping[str, Any], seal_key: str) -> str:
    body = {k: v for k, v in payload.items() if k != seal_key}
    return f"{prefix}{_sha256_hex(_canonical_json(body))}"


def compute_policy_seal(policy: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, policy, "policy_seal")


def compute_inventory_seal(inv: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, inv, "inventory_seal")


def compute_link_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(LINK_SEAL_PREFIX, rec, "link_seal")


def compute_redemption_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(REDEMPTION_SEAL_PREFIX, rec, "redemption_seal")


def compute_session_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(SESSION_SEAL_PREFIX, rec, "session_seal")


def compute_guest_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(GUEST_SEAL_PREFIX, rec, "guest_seal")


def compute_transit_surface_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(TRANSIT_SURFACE_SEAL_PREFIX, rec, "transit_surface_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def compute_digest(label: str) -> str:
    if type(label) is not str:
        raise InviteLinkPrincipalFailure("type_error", "digest label must be strict str")
    return f"sha256:{_sha256_hex(label)}"


# ---------------------------------------------------------------------------
# Strict validators, canonicalizers, redaction, polarity binding
# ---------------------------------------------------------------------------


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise InviteLinkPrincipalFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise InviteLinkPrincipalFailure("out_of_bounds", f"{field} out of bounds [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise InviteLinkPrincipalFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise InviteLinkPrincipalFailure("type_error", f"{field} must be strict str")
    s = val.strip()
    if not s and not allow_empty:
        raise InviteLinkPrincipalFailure("missing_field", f"{field} must be non-empty str")
    return s


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise InviteLinkPrincipalFailure("type_error", f"{path} contains NaN/Infinity float")
        raise InviteLinkPrincipalFailure("type_error", f"{path} contains disallowed float")
    if isinstance(obj, int):
        if abs(obj) > 10**18:
            raise InviteLinkPrincipalFailure("out_of_bounds", f"{path} contains huge int")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise InviteLinkPrincipalFailure("type_error", f"{path} has non-str key")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _reject_float_nan_anywhere(v, f"{path}[{i}]")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise InviteLinkPrincipalFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC string")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise InviteLinkPrincipalFailure("invalid_timestamp", f"{field} invalid ISO-8601 UTC") from exc
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise InviteLinkPrincipalFailure("missing_digest", f"{field} must be valid sha256 digest")
    s = _require_strict_str(val, field)
    if "%" in s:
        s = unquote(s).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    # Canonicalize prefix/separator variants (sha-256:, sha_256:, urn:sha256:, 0x, grouped hex)
    b64_candidate = _B64_PREFIX_RE.sub("", s).strip() if _B64_PREFIX_RE.match(s) else None
    stripped = _SHA256_PREFIX_RE.sub("", s).strip()
    compact_hex = re.sub(r"[\s:\-]+", "", stripped)
    if _HEX64_RE.match(compact_hex):
        return f"sha256:{compact_hex.lower()}"
    # Canonicalize unambiguous 32-byte base64 / base64url digest variants
    for cand in (b64_candidate, stripped):
        if cand is not None and _B64_32B_RE.match(cand):
            try:
                raw_b = base64.b64decode(cand + "=" * ((4 - len(cand) % 4) % 4), altchars=b"-_", validate=False)
            except Exception:
                raw_b = b""
            if len(raw_b) == 32:
                # Require exact round-trip under standard or urlsafe base64 to avoid false positives.
                std_enc = base64.b64encode(raw_b).decode("ascii")
                url_enc = base64.urlsafe_b64encode(raw_b).decode("ascii")
                if cand in (std_enc, std_enc.rstrip("="), url_enc, url_enc.rstrip("=")):
                    return f"sha256:{raw_b.hex()}"
    raise InviteLinkPrincipalFailure("invalid_digest", f"{field} must be sha256:<64hex> or <64hex>")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-/.:]+", "_", s)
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


def _normalize_declared_scope(
    raw_scope: str | None,
    redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    """Closed-set scope normalizer matching multiplayer_convergence view_scope semantics.

    Returns ``(canonical_scope, is_unknown, claims_whole_scope)``.
    """
    if raw_scope is None:
        return None, False, False
    if redacted:
        return "unknown", True, False
    claims_whole = _is_whole_scope_claim(raw_scope)
    canon, is_unk = _normalize_enum_closed(raw_scope, field, DECLARED_SCOPES, _DECLARED_SCOPE_ALIASES)
    if canon in ("whole_fleet", "whole_place", "whole_session"):
        claims_whole = True
    return canon, is_unk, claims_whole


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
        raise InviteLinkPrincipalFailure("type_error", f"{field} must be strict str or null")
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
        raise InviteLinkPrincipalFailure("secret_in_identifier", f"{field} contains secret shape")
    if contains_identifier_label(s) and not re.match(r"^svc-[a-z0-9][a-z0-9\-]{0,31}$", s.lower()):
        redactions.append({"field": field, "reason": "identifier_label"})
        raise InviteLinkPrincipalFailure("identifier_in_id", f"{field} contains identifier shape")
    if _pg_is_degenerate_text(s):
        raise InviteLinkPrincipalFailure("degenerate_id", f"{field} is degenerate")
    return s


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    if type(supplied) is not str or not supplied.strip():
        raise InviteLinkPrincipalFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    expected = expected_fn(rec)
    if supplied != expected:
        raise InviteLinkPrincipalFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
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
                    if contains_identifier_label(cand):
                        redactions.append({"field": sub_path, "reason": "encoded_identifier_label"})
                        block_reasons.append(f"identifier_in_declared_label:{sub_path}")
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
) -> list[str] | None:
    if raw is None:
        if allow_null:
            return None
        raise InviteLinkPrincipalFailure("missing_field", f"{field} must be sequence")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise InviteLinkPrincipalFailure("type_error", f"{field} must be sequence")
    if len(raw) > _MAX_HARD_LIMIT:
        raise InviteLinkPrincipalFailure("out_of_bounds", f"{field} exceeds max length")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(raw)]


# ---------------------------------------------------------------------------
# Policy & record normalizers
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if policy is None:
        eff = dict(DEFAULT_POLICY)
        return eff, compute_policy_seal(eff)
    if not isinstance(policy, Mapping):
        raise InviteLinkPrincipalFailure("type_error", "policy must be mapping or null")
    _reject_float_nan_anywhere(policy, "policy")
    unk = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise InviteLinkPrincipalFailure("unknown_key", f"Unknown policy key(s): {unk}")
    eff = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] != POLICY_SCHEMA:
            raise InviteLinkPrincipalFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    for key in _POLICY_BOOL_FLOORS:
        if key in policy:
            val = _require_strict_bool(policy[key], f"policy.{key}")
            if not val:
                raise InviteLinkPrincipalFailure(
                    "policy_floor_violation",
                    f"policy.{key} cannot be weakened to False",
                )
            eff[key] = val
    for key, (lo, hi) in _POLICY_INT_BOUNDS.items():
        if key in policy:
            eff[key] = _require_strict_int(policy[key], f"policy.{key}", min_val=lo, max_val=hi)
    return eff, compute_policy_seal(eff)


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, Any] | None, str | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, Mapping):
        raise InviteLinkPrincipalFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise InviteLinkPrincipalFailure("unknown_key", f"Unknown inventory key(s): {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise InviteLinkPrincipalFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    inv_seal = _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory", 0)
    scope_raw, scope_red = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    scope, scope_unk, scope_whole = _normalize_declared_scope(scope_raw, scope_red, "inventory.declared_scope")
    safe_lbl, _ = _sanitize_text_field(raw.get("declared_label"), "inventory.declared_label", redactions)

    def _opt_int(key: str) -> int | None:
        v = raw.get(key)
        return _require_strict_int(v, f"inventory.{key}", min_val=0) if v is not None else None

    return (
        {
            "declared_scope": scope,
            "declared_scope_raw": scope_raw,
            "declared_scope_unknown": scope_unk,
            "declared_scope_whole": scope_whole,
            "declared_link_ids": _parse_id_list(raw.get("declared_link_ids"), "inventory.declared_link_ids", redactions),
            "declared_link_count": _opt_int("declared_link_count"),
            "declared_redemption_ids": _parse_id_list(
                raw.get("declared_redemption_ids"), "inventory.declared_redemption_ids", redactions
            ),
            "declared_redemption_count": _opt_int("declared_redemption_count"),
            "declared_session_ids": _parse_id_list(
                raw.get("declared_session_ids"), "inventory.declared_session_ids", redactions
            ),
            "declared_session_count": _opt_int("declared_session_count"),
            "declared_guest_ids": _parse_id_list(
                raw.get("declared_guest_ids"), "inventory.declared_guest_ids", redactions
            ),
            "declared_guest_count": _opt_int("declared_guest_count"),
            "declared_surface_ids": _parse_id_list(
                raw.get("declared_surface_ids"), "inventory.declared_surface_ids", redactions
            ),
            "declared_surface_count": _opt_int("declared_surface_count"),
            "declared_target_ids": _parse_id_list(
                raw.get("declared_target_ids"), "inventory.declared_target_ids", redactions
            ),
            "declared_target_count": _opt_int("declared_target_count"),
            "declared_named_person_ids": _parse_id_list(
                raw.get("declared_named_person_ids"), "inventory.declared_named_person_ids", redactions
            ),
            "declared_label": safe_lbl,
        },
        inv_seal,
    )


def _normalize_ref_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, set[str]] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise InviteLinkPrincipalFailure("type_error", "reference_inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_REF_INVENTORY_KEYS)
    if unk:
        raise InviteLinkPrincipalFailure("unknown_key", f"Unknown reference_inventory key(s): {unk}")
    out: dict[str, set[str]] = {}
    for k in sorted(ALLOWED_REF_INVENTORY_KEYS):
        if k in raw and raw[k] is not None:
            ids = _parse_id_list(raw[k], f"reference_inventory.{k}", redactions, allow_null=False)
            out[k] = {_canon_id(x) for x in (ids or [])}
    return out


def _normalize_links(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    max_ttl_seconds: int,
    max_use_limit: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InviteLinkPrincipalFailure("type_error", "links must be sequence or null")
    if len(raw_list) > max_items:
        raise InviteLinkPrincipalFailure("out_of_bounds", f"links exceeds max_links={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InviteLinkPrincipalFailure("type_error", f"links[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_LINK_KEYS)
        if unk:
            raise InviteLinkPrincipalFailure("unknown_key", f"Unknown key(s) in links[{idx}]: {unk}")
        if raw.get("schema") != LINK_SCHEMA:
            raise InviteLinkPrincipalFailure("schema_mismatch", f"links[{idx}].schema must be {LINK_SCHEMA}")
        _check_seal(raw, "link_seal", compute_link_seal, "links", idx)
        lid = _validate_id(raw.get("link_id"), f"links[{idx}].link_id", redactions)
        lkind, lkind_unk = _normalize_enum_closed(
            raw.get("link_kind", "invite_bearer"), f"links[{idx}].link_kind", LINK_KINDS, _LINK_KIND_ALIASES
        )
        ldig = _normalize_digest(raw.get("link_digest"), f"links[{idx}].link_digest", allow_null=True)
        id_btype_raw = raw.get("identity_binding_type", "link_digest")
        id_btype, id_btype_unk = _normalize_enum_closed(
            id_btype_raw, f"links[{idx}].identity_binding_type", IDENTITY_BINDING_TYPES
        )
        scope_kind, scope_kind_unk = _normalize_enum_closed(
            raw.get("audience_scope_kind"), f"links[{idx}].audience_scope_kind", AUDIENCE_SCOPE_KINDS, _SCOPE_KIND_ALIASES
        )
        tid = _validate_id(raw.get("target_id"), f"links[{idx}].target_id", redactions)
        role_g, role_g_unk = _normalize_enum_closed(
            raw.get("role_granted"), f"links[{idx}].role_granted", ROLES, _ROLE_ALIASES
        )
        max_role_raw = raw.get("max_allowed_role")
        if max_role_raw is not None:
            max_role, max_role_unk = _normalize_enum_closed(
                max_role_raw, f"links[{idx}].max_allowed_role", ROLES, _ROLE_ALIASES
            )
        else:
            max_role, max_role_unk = None, False
        role_ovr_raw = raw.get("role_param_override")
        if role_ovr_raw is not None:
            role_ovr, role_ovr_unk = _normalize_enum_closed(
                role_ovr_raw, f"links[{idx}].role_param_override", ROLES, _ROLE_ALIASES
            )
        else:
            role_ovr, role_ovr_unk = None, False

        issued_dt = (
            _parse_iso_utc(raw.get("issued_at_utc"), f"links[{idx}].issued_at_utc")
            if raw.get("issued_at_utc") is not None
            else None
        )
        ttl_s = (
            _require_strict_int(raw.get("ttl_seconds"), f"links[{idx}].ttl_seconds", min_val=1, max_val=_HARD_MAX_TTL_SECONDS)
            if raw.get("ttl_seconds") is not None
            else None
        )
        decl_exp_dt = (
            _parse_iso_utc(raw.get("declared_expires_at_utc"), f"links[{idx}].declared_expires_at_utc")
            if raw.get("declared_expires_at_utc") is not None
            else None
        )
        revoked = _require_strict_bool(raw.get("revoked", False), f"links[{idx}].revoked")
        rev_dt = (
            _parse_iso_utc(raw.get("revoked_at_utc"), f"links[{idx}].revoked_at_utc")
            if raw.get("revoked_at_utc") is not None
            else None
        )
        rev_claimed = _require_strict_bool(raw.get("revocation_claimed", revoked), f"links[{idx}].revocation_claimed")
        umode, umode_unk = _normalize_enum_closed(
            raw.get("usage_mode"), f"links[{idx}].usage_mode", USAGE_MODES, _USAGE_MODE_ALIASES
        )
        use_lim = _require_strict_int(
            raw.get("use_limit"), f"links[{idx}].use_limit", min_val=1, max_val=_HARD_MAX_USE_LIMIT
        )
        cl_used = (
            _require_strict_int(raw.get("claimed_used_count"), f"links[{idx}].claimed_used_count", min_val=0)
            if raw.get("claimed_used_count") is not None
            else None
        )
        cl_rem = (
            _require_strict_int(raw.get("claimed_remaining_count"), f"links[{idx}].claimed_remaining_count", min_val=0)
            if raw.get("claimed_remaining_count") is not None
            else None
        )
        cs_raw = raw.get("claimed_status")
        if cs_raw is not None:
            cstat, cunk = _normalize_enum_closed(cs_raw, f"links[{idx}].claimed_status", LINK_CLAIMED_STATES, _LINK_STATE_ALIASES)
            claimed_status = "unknown" if cunk else cstat
        else:
            claimed_status = None
        tv_raw = raw.get("target_visibility", "accessible")
        tvis, tvis_unk = _normalize_enum_closed(
            tv_raw, f"links[{idx}].target_visibility", TARGET_VISIBILITIES, _TARGET_VIS_ALIASES
        )
        redir_id = (
            _validate_id(raw.get("redirected_to_id"), f"links[{idx}].redirected_to_id", redactions)
            if raw.get("redirected_to_id") is not None
            else None
        )
        forwarded = _require_strict_bool(raw.get("forwarded", False), f"links[{idx}].forwarded")
        replayed = _require_strict_bool(raw.get("replayed", False), f"links[{idx}].replayed")
        shared_bearer = _require_strict_bool(
            raw.get("shared_bearer_declared", False), f"links[{idx}].shared_bearer_declared"
        )
        err_cls, _ = _sanitize_text_field(raw.get("error_class"), f"links[{idx}].error_class", redactions)
        err_msg, _ = _sanitize_text_field(raw.get("error_message"), f"links[{idx}].error_message", redactions)
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"links[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"links[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"links[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"links[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"links[{idx}].declared_label", redactions)

        clid = _canon_id(lid)
        if clid in seen_ids:
            dups.append(f"duplicate_link:{lid}")
            continue
        seen_ids.add(clid)
        out.append(
            {
                "link_id": lid,
                "canon_id": clid,
                "link_kind": lkind,
                "link_kind_unknown": lkind_unk,
                "link_digest": ldig,
                "identity_binding_type": id_btype,
                "identity_binding_unknown": id_btype_unk,
                "audience_scope_kind": scope_kind,
                "audience_scope_kind_unknown": scope_kind_unk,
                "target_id": tid,
                "target_canon_id": _canon_id(tid),
                "role_granted": role_g,
                "role_granted_unknown": role_g_unk,
                "max_allowed_role": max_role,
                "max_allowed_role_unknown": max_role_unk,
                "role_param_override": role_ovr,
                "role_param_override_unknown": role_ovr_unk,
                "issued_at_utc": issued_dt,
                "ttl_seconds": ttl_s,
                "ttl_exceeds_policy": (ttl_s is not None and ttl_s > max_ttl_seconds),
                "declared_expires_at_utc": decl_exp_dt,
                "revoked": revoked,
                "revoked_at_utc": rev_dt,
                "revocation_claimed": rev_claimed,
                "usage_mode": umode,
                "usage_mode_unknown": umode_unk,
                "use_limit": use_lim,
                "use_limit_exceeds_policy": use_lim > max_use_limit,
                "claimed_used_count": cl_used,
                "claimed_remaining_count": cl_rem,
                "claimed_status": claimed_status,
                "target_visibility": tvis,
                "target_visibility_unknown": tvis_unk,
                "redirected_to_id": redir_id,
                "forwarded": forwarded,
                "replayed": replayed,
                "shared_bearer_declared": shared_bearer,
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


def _normalize_redemptions(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InviteLinkPrincipalFailure("type_error", "redemptions must be sequence or null")
    if len(raw_list) > max_items:
        raise InviteLinkPrincipalFailure("out_of_bounds", f"redemptions exceeds max_redemptions={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InviteLinkPrincipalFailure("type_error", f"redemptions[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_REDEMPTION_KEYS)
        if unk:
            raise InviteLinkPrincipalFailure("unknown_key", f"Unknown key(s) in redemptions[{idx}]: {unk}")
        if raw.get("schema") != REDEMPTION_SCHEMA:
            raise InviteLinkPrincipalFailure(
                "schema_mismatch", f"redemptions[{idx}].schema must be {REDEMPTION_SCHEMA}"
            )
        _check_seal(raw, "redemption_seal", compute_redemption_seal, "redemptions", idx)
        rid = _validate_id(raw.get("redemption_id"), f"redemptions[{idx}].redemption_id", redactions)
        lid = _validate_id(raw.get("link_id"), f"redemptions[{idx}].link_id", redactions)
        ldig = _normalize_digest(raw.get("link_digest"), f"redemptions[{idx}].link_digest", allow_null=True)
        pid = _validate_id(raw.get("principal_id"), f"redemptions[{idx}].principal_id", redactions)
        pkind, pkind_unk = _normalize_enum_closed(
            raw.get("principal_kind", "guest"),
            f"redemptions[{idx}].principal_kind",
            PRINCIPAL_KINDS,
            _PRINCIPAL_KIND_ALIASES,
        )
        red_dt = _parse_iso_utc(raw.get("redeemed_at_utc"), f"redemptions[{idx}].redeemed_at_utc")
        role_req_raw = raw.get("role_requested")
        if role_req_raw is not None:
            role_req, role_req_unk = _normalize_enum_closed(
                role_req_raw, f"redemptions[{idx}].role_requested", ROLES, _ROLE_ALIASES
            )
        else:
            role_req, role_req_unk = None, False
        replayed = _require_strict_bool(raw.get("replayed", False), f"redemptions[{idx}].replayed")
        forwarded = _require_strict_bool(raw.get("forwarded", False), f"redemptions[{idx}].forwarded")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"redemptions[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"redemptions[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"redemptions[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"redemptions[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"redemptions[{idx}].declared_label", redactions
        )
        crid = _canon_id(rid)
        if crid in seen_ids:
            dups.append(f"duplicate_redemption:{rid}")
            continue
        seen_ids.add(crid)
        out.append(
            {
                "redemption_id": rid,
                "canon_id": crid,
                "link_id": lid,
                "link_canon_id": _canon_id(lid),
                "link_digest": ldig,
                "principal_id": pid,
                "principal_canon_id": _canon_id(pid),
                "principal_kind": pkind,
                "principal_kind_unknown": pkind_unk,
                "redeemed_at_utc": red_dt,
                "role_requested": role_req,
                "role_requested_unknown": role_req_unk,
                "replayed": replayed,
                "forwarded": forwarded,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_sessions(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InviteLinkPrincipalFailure("type_error", "sessions must be sequence or null")
    if len(raw_list) > max_items:
        raise InviteLinkPrincipalFailure("out_of_bounds", f"sessions exceeds max_sessions={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InviteLinkPrincipalFailure("type_error", f"sessions[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SESSION_KEYS)
        if unk:
            raise InviteLinkPrincipalFailure("unknown_key", f"Unknown key(s) in sessions[{idx}]: {unk}")
        if raw.get("schema") != SESSION_SCHEMA:
            raise InviteLinkPrincipalFailure("schema_mismatch", f"sessions[{idx}].schema must be {SESSION_SCHEMA}")
        _check_seal(raw, "session_seal", compute_session_seal, "sessions", idx)
        sid = _validate_id(raw.get("session_id"), f"sessions[{idx}].session_id", redactions)
        lid = _validate_id(raw.get("link_id"), f"sessions[{idx}].link_id", redactions)
        ldig = _normalize_digest(raw.get("link_digest"), f"sessions[{idx}].link_digest", allow_null=True)
        pid = _validate_id(raw.get("principal_id"), f"sessions[{idx}].principal_id", redactions)
        pkind, pkind_unk = _normalize_enum_closed(
            raw.get("principal_kind", "guest"),
            f"sessions[{idx}].principal_kind",
            PRINCIPAL_KINDS,
            _PRINCIPAL_KIND_ALIASES,
        )
        sstate, sstate_unk = _normalize_enum_closed(
            raw.get("session_state"), f"sessions[{idx}].session_state", SESSION_STATES, _SESSION_STATE_ALIASES
        )
        start_dt = (
            _parse_iso_utc(raw.get("started_at_utc"), f"sessions[{idx}].started_at_utc")
            if raw.get("started_at_utc") is not None
            else None
        )
        term_dt = (
            _parse_iso_utc(raw.get("terminated_at_utc"), f"sessions[{idx}].terminated_at_utc")
            if raw.get("terminated_at_utc") is not None
            else None
        )
        cont_after = _require_strict_bool(
            raw.get("continued_after_revoke", False), f"sessions[{idx}].continued_after_revoke"
        )
        attr_dig = _normalize_digest(
            raw.get("attributed_link_digest"), f"sessions[{idx}].attributed_link_digest", allow_null=True
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"sessions[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"sessions[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"sessions[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"sessions[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"sessions[{idx}].declared_label", redactions
        )
        csid = _canon_id(sid)
        if csid in seen_ids:
            dups.append(f"duplicate_session:{sid}")
            continue
        seen_ids.add(csid)
        out.append(
            {
                "session_id": sid,
                "canon_id": csid,
                "link_id": lid,
                "link_canon_id": _canon_id(lid),
                "link_digest": ldig,
                "principal_id": pid,
                "principal_canon_id": _canon_id(pid),
                "principal_kind": pkind,
                "principal_kind_unknown": pkind_unk,
                "session_state": sstate,
                "session_state_unknown": sstate_unk,
                "started_at_utc": start_dt,
                "terminated_at_utc": term_dt,
                "continued_after_revoke": cont_after,
                "attributed_link_digest": attr_dig,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_guests(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InviteLinkPrincipalFailure("type_error", "guests must be sequence or null")
    if len(raw_list) > max_items:
        raise InviteLinkPrincipalFailure("out_of_bounds", f"guests exceeds max_guests={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InviteLinkPrincipalFailure("type_error", f"guests[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_GUEST_KEYS)
        if unk:
            raise InviteLinkPrincipalFailure("unknown_key", f"Unknown key(s) in guests[{idx}]: {unk}")
        if raw.get("schema") != GUEST_SCHEMA:
            raise InviteLinkPrincipalFailure("schema_mismatch", f"guests[{idx}].schema must be {GUEST_SCHEMA}")
        _check_seal(raw, "guest_seal", compute_guest_seal, "guests", idx)
        gid = _validate_id(raw.get("guest_id"), f"guests[{idx}].guest_id", redactions)
        lid = _validate_id(raw.get("link_id"), f"guests[{idx}].link_id", redactions)
        ldig = _normalize_digest(raw.get("link_digest"), f"guests[{idx}].link_digest", allow_null=True)
        pkind, pkind_unk = _normalize_enum_closed(
            raw.get("principal_kind", "guest"), f"guests[{idx}].principal_kind", PRINCIPAL_KINDS, _PRINCIPAL_KIND_ALIASES
        )
        has_acct = _require_strict_bool(raw.get("has_account", False), f"guests[{idx}].has_account")
        merged = _require_strict_bool(
            raw.get("merged_with_named_person", False), f"guests[{idx}].merged_with_named_person"
        )
        named_pid = (
            _validate_id(raw.get("named_person_id"), f"guests[{idx}].named_person_id", redactions)
            if raw.get("named_person_id") is not None
            else None
        )
        id_lbl, id_lbl_red = _sanitize_text_field(
            raw.get("identity_label"), f"guests[{idx}].identity_label", redactions
        )
        act_cnt = _require_strict_int(raw.get("action_count", 0), f"guests[{idx}].action_count", min_val=0)
        acts_bound = _require_strict_bool(
            raw.get("actions_bound_to_link_digest", True), f"guests[{idx}].actions_bound_to_link_digest"
        )
        upg_req = _require_strict_bool(raw.get("upgrade_requested", False), f"guests[{idx}].upgrade_requested")
        upg_cid = (
            _validate_id(raw.get("upgrade_consent_id"), f"guests[{idx}].upgrade_consent_id", redactions)
            if raw.get("upgrade_consent_id") is not None
            else None
        )
        upg_ok = _require_strict_bool(
            raw.get("upgrade_consent_recorded", False), f"guests[{idx}].upgrade_consent_recorded"
        )
        hist_pres = _require_strict_bool(
            raw.get("history_attribution_preserved", True), f"guests[{idx}].history_attribution_preserved"
        )
        hist_rewr = _require_strict_bool(raw.get("history_rewritten", False), f"guests[{idx}].history_rewritten")
        decl_dt = (
            _parse_iso_utc(raw.get("declared_at_utc"), f"guests[{idx}].declared_at_utc")
            if raw.get("declared_at_utc") is not None
            else None
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"guests[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"guests[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"guests[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"guests[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"guests[{idx}].declared_label", redactions
        )
        cgid = _canon_id(gid)
        if cgid in seen_ids:
            dups.append(f"duplicate_guest:{gid}")
            continue
        seen_ids.add(cgid)
        out.append(
            {
                "guest_id": gid,
                "canon_id": cgid,
                "link_id": lid,
                "link_canon_id": _canon_id(lid),
                "link_digest": ldig,
                "principal_kind": pkind,
                "principal_kind_unknown": pkind_unk,
                "has_account": has_acct,
                "merged_with_named_person": merged,
                "named_person_id": named_pid,
                "identity_label": id_lbl,
                "identity_label_redacted": id_lbl_red,
                "action_count": act_cnt,
                "actions_bound_to_link_digest": acts_bound,
                "upgrade_requested": upg_req,
                "upgrade_consent_id": upg_cid,
                "upgrade_consent_recorded": upg_ok,
                "history_attribution_preserved": hist_pres,
                "history_rewritten": hist_rewr,
                "declared_at_utc": decl_dt,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_transit_surfaces(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InviteLinkPrincipalFailure("type_error", "transit_surfaces must be sequence or null")
    if len(raw_list) > max_items:
        raise InviteLinkPrincipalFailure(
            "out_of_bounds", f"transit_surfaces exceeds max_transit_surfaces={max_items}"
        )
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InviteLinkPrincipalFailure("type_error", f"transit_surfaces[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_TRANSIT_SURFACE_KEYS)
        if unk:
            raise InviteLinkPrincipalFailure("unknown_key", f"Unknown key(s) in transit_surfaces[{idx}]: {unk}")
        if raw.get("schema") != TRANSIT_SURFACE_SCHEMA:
            raise InviteLinkPrincipalFailure(
                "schema_mismatch", f"transit_surfaces[{idx}].schema must be {TRANSIT_SURFACE_SCHEMA}"
            )
        _check_seal(raw, "transit_surface_seal", compute_transit_surface_seal, "transit_surfaces", idx)
        sid = _validate_id(raw.get("surface_id"), f"transit_surfaces[{idx}].surface_id", redactions)
        sname, sname_red = _sanitize_text_field(
            raw.get("surface_name"), f"transit_surfaces[{idx}].surface_name", redactions
        )
        tkind, tkind_unk = _normalize_enum_closed(
            raw.get("transit_kind"), f"transit_surfaces[{idx}].transit_kind", TRANSIT_KINDS, _TRANSIT_KIND_ALIASES
        )
        tls = _require_strict_bool(raw.get("tls_enabled", True), f"transit_surfaces[{idx}].tls_enabled")
        passes = _require_strict_bool(
            raw.get("passes_session_content", tkind != "local_only"),
            f"transit_surfaces[{idx}].passes_session_content",
        )
        dc_raw = raw.get("data_control_claim")
        if dc_raw is not None:
            dc_claim, dc_unk = _normalize_enum_closed(
                dc_raw, f"transit_surfaces[{idx}].data_control_claim", DATA_CONTROL_CLAIMS, _DATA_CONTROL_CLAIM_ALIASES
            )
            if dc_unk:
                dc_claim = "unknown"
        else:
            dc_claim = None
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"transit_surfaces[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"transit_surfaces[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"transit_surfaces[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"transit_surfaces[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"transit_surfaces[{idx}].declared_label", redactions
        )
        csid = _canon_id(sid)
        if csid in seen_ids:
            dups.append(f"duplicate_transit_surface:{sid}")
            continue
        seen_ids.add(csid)
        out.append(
            {
                "surface_id": sid,
                "canon_id": csid,
                "surface_name": sname,
                "surface_name_redacted": sname_red,
                "transit_kind": tkind,
                "transit_kind_unknown": tkind_unk,
                "tls_enabled": tls,
                "passes_session_content": passes,
                "data_control_claim": dc_claim,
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


def evaluate_invite_link_principal(
    *,
    lifecycle_run_id: str | None = None,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-a",
    node_id: str = "ilp-hub-a",
    as_of_utc: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    links: Sequence[Mapping[str, Any]] | None = None,
    redemptions: Sequence[Mapping[str, Any]] | None = None,
    sessions: Sequence[Mapping[str, Any]] | None = None,
    guests: Sequence[Mapping[str, Any]] | None = None,
    transit_surfaces: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    data_control_claim: str | None = None,
) -> dict[str, Any]:
    """Evaluate offline PiRoam #7 invite-link bearer principal lifecycle & facilitator transit."""
    redactions: list[dict[str, str]] = []
    block_reasons: list[str] = []
    unknown_reasons: list[str] = []
    partial_reasons: list[str] = []
    boundary_events: list[str] = []

    _reject_float_nan_anywhere(
        {
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "links": links,
            "redemptions": redemptions,
            "sessions": sessions,
            "guests": guests,
            "transit_surfaces": transit_surfaces,
            "policy": policy,
        },
        "input",
    )

    eff_policy, policy_seal = validate_policy(policy)
    run_id = _validate_id(lifecycle_run_id, "lifecycle_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise InviteLinkPrincipalFailure("unknown_surface", f"Unknown surface {surf!r}")
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions)
    nid_root = _validate_id(node_id, "node_id", redactions)
    if as_of_utc is None:
        raise InviteLinkPrincipalFailure("missing_field", "as_of_utc is required")
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc")
    as_of_str = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)
    raw_scope_san, scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(raw_scope_san, scope_red, "declared_scope")
    dc_claim_top: str | None = None
    dc_claim_unknown = False
    if data_control_claim is not None:
        dc_claim_top, dc_claim_unknown = _normalize_enum_closed(
            data_control_claim, "data_control_claim", DATA_CONTROL_CLAIMS, _DATA_CONTROL_CLAIM_ALIASES
        )

    # Recursive closed-set polarity binding of every declared_label across all inputs.
    polarity_unknown = False
    for sec_name, sec_obj in (
        ("declared_label", {"declared_label": declared_label} if declared_label is not None else {}),
        ("inventory", inventory),
        ("links", links),
        ("redemptions", redemptions),
        ("sessions", sessions),
        ("guests", guests),
        ("transit_surfaces", transit_surfaces),
    ):
        if _audit_declared_labels_recursive(sec_obj, sec_name, block_reasons, unknown_reasons, redactions):
            polarity_unknown = True

    inv_dict, inv_seal = _normalize_inventory(inventory, redactions)
    ref_inv_dict = _normalize_ref_inventory(reference_inventory, redactions)

    norm_links, dup_l = _normalize_links(
        links,
        max_items=eff_policy["max_links"],
        max_ttl_seconds=eff_policy["max_ttl_seconds"],
        max_use_limit=eff_policy["max_use_limit"],
        redactions=redactions,
    )
    norm_redemptions, dup_r = _normalize_redemptions(
        redemptions, max_items=eff_policy["max_redemptions"], redactions=redactions
    )
    norm_sessions, dup_s = _normalize_sessions(
        sessions, max_items=eff_policy["max_sessions"], redactions=redactions
    )
    norm_guests, dup_g = _normalize_guests(
        guests, max_items=eff_policy["max_guests"], redactions=redactions
    )
    norm_surfaces, dup_t = _normalize_transit_surfaces(
        transit_surfaces, max_items=eff_policy["max_transit_surfaces"], redactions=redactions
    )

    credential_violations: list[str] = []
    expiry_violations: list[str] = []
    revocation_violations: list[str] = []
    guest_violations: list[str] = []
    transit_violations: list[str] = []
    existence_hiding_leaks: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = []
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = sorted(set(dup_l + dup_r + dup_s + dup_g + dup_t))
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []

    if dc_claim_unknown:
        unknown_kinds.append("unknown_data_control_claim")

    def _check_binding_and_freshness(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(eff_fleet):
            binding_violations.append(f"cross_fleet_replay:{kind}:{rid}")
        if _canon_id(rec["surface"]) != _canon_id(surf):
            binding_violations.append(f"cross_surface_replay:{kind}:{rid}")
        if rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_timestamp:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_record:{kind}:{rid}")

    link_by_canon = {lk["canon_id"]: lk for lk in norm_links}
    for lk in norm_links:
        _check_binding_and_freshness(lk, "links", lk["link_id"])
        if lk["link_kind_unknown"]:
            unknown_kinds.append(f"unknown_link_kind:{lk['link_id']}")
        if lk["audience_scope_kind_unknown"]:
            unknown_kinds.append(f"unknown_audience_scope_kind:{lk['link_id']}")
        if lk["role_granted_unknown"]:
            unknown_kinds.append(f"unknown_role_granted:{lk['link_id']}")
        if lk["usage_mode_unknown"]:
            unknown_kinds.append(f"unknown_usage_mode:{lk['link_id']}")
        if lk["target_visibility_unknown"]:
            unknown_kinds.append(f"unknown_target_visibility:{lk['link_id']}")
        if lk["identity_binding_unknown"]:
            unknown_kinds.append(f"unknown_identity_binding_type:{lk['link_id']}")
    for r in norm_redemptions:
        _check_binding_and_freshness(r, "redemptions", r["redemption_id"])
        if r["principal_kind_unknown"]:
            unknown_kinds.append(f"unknown_principal_kind:redemption:{r['redemption_id']}")
    for s in norm_sessions:
        _check_binding_and_freshness(s, "sessions", s["session_id"])
        if s["principal_kind_unknown"]:
            unknown_kinds.append(f"unknown_principal_kind:session:{s['session_id']}")
        if s["session_state_unknown"]:
            unknown_kinds.append(f"unknown_session_state:{s['session_id']}")
    for g in norm_guests:
        _check_binding_and_freshness(g, "guests", g["guest_id"])
        if g["principal_kind_unknown"]:
            unknown_kinds.append(f"unknown_principal_kind:guest:{g['guest_id']}")
    for sf in norm_surfaces:
        _check_binding_and_freshness(sf, "transit_surfaces", sf["surface_id"])
        if sf["transit_kind_unknown"]:
            unknown_kinds.append(f"unknown_transit_kind:{sf['surface_id']}")

    # Inventory reconciliation & weakening checks (closed-set scope parity with view_scope)
    inv_scope = inv_dict["declared_scope"] if inv_dict else None
    inv_scope_unk = bool(inv_dict["declared_scope_unknown"]) if inv_dict else False
    inv_scope_whole = bool(inv_dict["declared_scope_whole"]) if inv_dict else False

    if top_scope_unk:
        unknown_kinds.append("unknown_declared_scope:declared_scope")
    if inv_scope_unk:
        unknown_kinds.append("unknown_declared_scope:inventory.declared_scope")
    if top_scope is not None and inv_scope is not None and not top_scope_unk and not inv_scope_unk:
        if top_scope != inv_scope:
            contradictions.append("declared_scope_mismatch_inventory")

    safe_scope = top_scope if top_scope is not None else inv_scope
    whole_scope_claimed = bool(top_scope_whole or inv_scope_whole)
    if safe_scope is None:
        unknown_reasons.append("missing_declared_scope")
    declared_target_universe: set[str] = set()
    declared_named_persons: set[str] = set()

    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            unknown_reasons.append("whole_scope_without_inventory")
    else:
        if inv_dict["declared_target_ids"] is not None:
            declared_target_universe = {_canon_id(x) for x in inv_dict["declared_target_ids"]}
            if len(declared_target_universe) != len(inv_dict["declared_target_ids"]):
                duplicate_items.append("duplicate_in_inventory:declared_target_ids")
            if inv_dict["declared_target_count"] is None:
                unknown_reasons.append("incomplete_inventory:declared_target_count")
            elif inv_dict["declared_target_count"] != len(declared_target_universe):
                contradictions.append("inventory_count_mismatch:declared_target_count")
        else:
            unknown_reasons.append("incomplete_inventory:declared_target_ids")

        if inv_dict["declared_named_person_ids"] is not None:
            declared_named_persons = {_canon_id(x) for x in inv_dict["declared_named_person_ids"]}
            if len(declared_named_persons) != len(inv_dict["declared_named_person_ids"]):
                duplicate_items.append("duplicate_in_inventory:declared_named_person_ids")

        id_map_checks = (
            ("link_ids", "declared_link_ids", "declared_link_count", set(link_by_canon.keys())),
            ("redemption_ids", "declared_redemption_ids", "declared_redemption_count", {r["canon_id"] for r in norm_redemptions}),
            ("session_ids", "declared_session_ids", "declared_session_count", {s["canon_id"] for s in norm_sessions}),
            ("guest_ids", "declared_guest_ids", "declared_guest_count", {g["canon_id"] for g in norm_guests}),
            ("surface_ids", "declared_surface_ids", "declared_surface_count", {sf["canon_id"] for sf in norm_surfaces}),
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

        if ref_inv_dict is not None and "target_ids" in ref_inv_dict:
            for dr in sorted(ref_inv_dict["target_ids"] - declared_target_universe):
                inventory_weakening.append(f"dropped_from_reference_inventory:target_ids:{dr}")

        if whole_scope_claimed:
            if ref_inv_dict is not None:
                for ref_key, _ids_key, _cnt_key, present_set in id_map_checks:
                    if ref_key in ref_inv_dict and not ref_inv_dict[ref_key].issubset(present_set):
                        block_reasons.append(f"subset_presented_as_whole_scope:{ref_key}")
                if "target_ids" in ref_inv_dict and not ref_inv_dict["target_ids"].issubset(declared_target_universe):
                    block_reasons.append("subset_presented_as_whole_scope:target_ids")
            if duplicate_items or out_of_inventory_items:
                block_reasons.append("subset_or_mismatch_with_whole_scope_label")

    # Zero-link / zero-surface denominators are unknown under EVERY scope label (bounded included).
    if not norm_links:
        unknown_reasons.append("zero_link_denominator")
    if not norm_surfaces:
        unknown_reasons.append("zero_transit_surface_denominator")
    if inv_dict is None or not declared_target_universe:
        unknown_reasons.append("zero_target_denominator")

    # ------------------------------------------------------------------
    # Index declared guest/principal inventory for strict binding
    # ------------------------------------------------------------------
    guest_by_canon: dict[str, dict[str, Any]] = {g["canon_id"]: g for g in norm_guests}
    declared_guest_ids_set: set[str] = (
        {_canon_id(x) for x in inv_dict["declared_guest_ids"]}
        if (inv_dict is not None and inv_dict["declared_guest_ids"] is not None)
        else set()
    )

    def _reconcile_principal_ref(
        *,
        rec_kind: str,
        rec_id: str,
        principal_id: str,
        principal_canon_id: str,
        principal_kind: str,
        link_canon_id: str,
        event_dt: datetime | None,
        record_dt: datetime,
    ) -> None:
        """Bind every principal reference in redemptions/sessions to declared inventory."""
        if principal_kind == "guest":
            g_obj = guest_by_canon.get(principal_canon_id)
            if g_obj is None:
                ghost_records.append(f"ghost_{rec_kind}_principal:{rec_id}:{principal_id}")
                return
            if inv_dict is not None and inv_dict["declared_guest_ids"] is not None:
                if principal_canon_id not in declared_guest_ids_set:
                    ghost_records.append(f"undeclared_{rec_kind}_guest:{rec_id}:{principal_id}")
            if g_obj["link_canon_id"] != link_canon_id:
                binding_violations.append(f"cross_link_{rec_kind}_principal:{rec_id}:{principal_id}")
            if g_obj["principal_kind"] != principal_kind:
                binding_violations.append(f"{rec_kind}_principal_kind_mismatch:{rec_id}:{principal_id}")
            if g_obj["declared_at_utc"] is not None:
                if event_dt is not None and g_obj["declared_at_utc"] > event_dt:
                    contradictions.append(f"principal_declared_after_{rec_kind}:{rec_id}:{principal_id}")
            elif g_obj["recorded_at_utc"] > record_dt:
                contradictions.append(f"principal_recorded_after_{rec_kind}:{rec_id}:{principal_id}")
        elif principal_kind == "named":
            if principal_canon_id not in declared_named_persons:
                ghost_records.append(f"ghost_{rec_kind}_named_principal:{rec_id}:{principal_id}")
        elif principal_kind == "service":
            if principal_canon_id not in declared_named_persons and principal_canon_id not in guest_by_canon:
                ghost_records.append(f"ghost_{rec_kind}_service_principal:{rec_id}:{principal_id}")
        else:
            ghost_records.append(f"ghost_{rec_kind}_unknown_principal:{rec_id}:{principal_id}")

    # ------------------------------------------------------------------
    # 1) Redemptions indexed by link AND by bearer digest
    # ------------------------------------------------------------------
    redemptions_by_link: dict[str, list[dict[str, Any]]] = {}
    redemptions_by_digest: dict[str, list[dict[str, Any]]] = {}
    redemptions_by_link_principal: dict[tuple[str, str], list[dict[str, Any]]] = {}
    redemption_records: list[dict[str, Any]] = []
    for r in sorted(norm_redemptions, key=lambda x: (x["redeemed_at_utc"], x["canon_id"])):
        if r["link_digest"] is not None:
            redemptions_by_digest.setdefault(r["link_digest"], []).append(r)
        lk = link_by_canon.get(r["link_canon_id"])
        if lk is None:
            ghost_records.append(f"ghost_redemption_link:{r['redemption_id']}:{r['link_id']}")
        else:
            if r["link_digest"] is None or (lk["link_digest"] is not None and r["link_digest"] != lk["link_digest"]):
                binding_violations.append(f"redemption_digest_mismatch:{r['redemption_id']}")
            if r["role_requested"] is not None and not r["role_requested_unknown"] and not lk["role_granted_unknown"]:
                if ROLE_RANK[r["role_requested"]] > ROLE_RANK[lk["role_granted"]]:
                    credential_violations.append(f"role_escalation_on_redemption:{r['redemption_id']}")
            if r["replayed"]:
                credential_violations.append(f"replayed_redemption:{r['redemption_id']}")
            if r["forwarded"]:
                credential_violations.append(f"forwarded_redemption:{r['redemption_id']}")
            if r["redeemed_at_utc"] > as_of_dt:
                stale_records.append(f"future_redemption:{r['redemption_id']}")
            if lk["issued_at_utc"] is not None and r["redeemed_at_utc"] < lk["issued_at_utc"]:
                contradictions.append(f"redemption_before_issuance:{r['redemption_id']}:{r['link_id']}")
            redemptions_by_link.setdefault(lk["canon_id"], []).append(r)
            redemptions_by_link_principal.setdefault((lk["canon_id"], r["principal_canon_id"]), []).append(r)
        _reconcile_principal_ref(
            rec_kind="redemption",
            rec_id=r["redemption_id"],
            principal_id=r["principal_id"],
            principal_canon_id=r["principal_canon_id"],
            principal_kind=r["principal_kind"],
            link_canon_id=r["link_canon_id"],
            event_dt=r["redeemed_at_utc"],
            record_dt=r["recorded_at_utc"],
        )
        redemption_records.append(
            {
                "redemption_id": r["redemption_id"],
                "link_id": r["link_id"],
                "link_digest": r["link_digest"],
                "principal_id": r["principal_id"],
                "principal_kind": r["principal_kind"],
                "redeemed_at_utc": r["redeemed_at_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                "role_requested": r["role_requested"],
                "absence_claimable": False,
            }
        )

    # ------------------------------------------------------------------
    # 2) Link lifecycle & credential denominator + bearer digest uniqueness
    # ------------------------------------------------------------------
    links_by_digest: dict[str, list[dict[str, Any]]] = {}
    for lk in sorted(norm_links, key=lambda x: x["canon_id"]):
        if lk["link_digest"] is not None:
            links_by_digest.setdefault(lk["link_digest"], []).append(lk)

    digest_derived_statuses: dict[str, set[str]] = {}
    digest_revoked_dts: dict[str, list[datetime]] = {}
    digest_expired_dts: dict[str, list[datetime]] = {}
    duplicate_digests: set[str] = set()
    for dig, grp in sorted(links_by_digest.items()):
        if len(grp) > 1:
            duplicate_digests.add(dig)
            short_dig = dig[:23]
            duplicate_items.append(f"duplicate_link_digest:{short_dig}")
            binding_violations.append(f"duplicate_bearer_digest:{short_dig}")
            contradictions.append(f"duplicate_bearer_digest_across_links:{short_dig}")
        # Reconcile use counts across the entire digest group (prevents splitting use limits across records)
        seen_rc: set[str] = set()
        grp_reds: list[dict[str, Any]] = []
        for r in redemptions_by_digest.get(dig, []):
            if r["canon_id"] not in seen_rc:
                seen_rc.add(r["canon_id"])
                grp_reds.append(r)
        for lk_m in grp:
            for r in redemptions_by_link.get(lk_m["canon_id"], []):
                if r["canon_id"] not in seen_rc:
                    seen_rc.add(r["canon_id"])
                    grp_reds.append(r)
        min_lim = min(lk_m["use_limit"] for lk_m in grp)
        if len(grp) > 1 and len(grp_reds) > min_lim:
            credential_violations.append(f"bearer_digest_limit_split_exceeded:{dig[:23]}")

    lk_active = lk_expired = lk_revoked = lk_exhausted = lk_unk = 0
    use_declared_limit = use_used = use_remaining = use_unk = 0
    link_records: list[dict[str, Any]] = []
    derived_status_by_link: dict[str, str] = {}

    for lk in sorted(norm_links, key=lambda x: x["canon_id"]):
        lid = lk["link_id"]
        lk_reds = redemptions_by_link.get(lk["canon_id"], [])
        dig = lk["link_digest"]
        if dig is not None:
            seen_rc_l: set[str] = {r["canon_id"] for r in lk_reds}
            dig_reds = list(lk_reds)
            for r in redemptions_by_digest.get(dig, []):
                if r["canon_id"] not in seen_rc_l:
                    seen_rc_l.add(r["canon_id"])
                    dig_reds.append(r)
        else:
            dig_reds = lk_reds
        derived_used = len(lk_reds)
        dig_used = len(dig_reds)
        declared_limit = lk["use_limit"]

        # Identity binding: bearer digest required, never display name.
        if lk["identity_binding_type"] == "display_name":
            credential_violations.append(f"bearer_bound_to_display_name:{lid}")
        if lk["link_digest"] is None:
            binding_violations.append(f"missing_link_digest:{lid}")

        # Policy ceiling checks on TTL and use_limit
        if lk["ttl_exceeds_policy"]:
            credential_violations.append(f"ttl_exceeds_policy_ceiling:{lid}")
        if lk["use_limit_exceeds_policy"]:
            credential_violations.append(f"use_limit_exceeds_policy_ceiling:{lid}")
        if lk["usage_mode"] == "single_use" and declared_limit != 1:
            contradictions.append(f"single_use_limit_not_one:{lid}")

        # Role escalation via link parameters
        if lk["max_allowed_role"] is not None and not lk["max_allowed_role_unknown"] and not lk["role_granted_unknown"]:
            if ROLE_RANK[lk["role_granted"]] > ROLE_RANK[lk["max_allowed_role"]]:
                credential_violations.append(f"role_escalation_on_link:{lid}")
        if lk["role_param_override"] is not None and not lk["role_param_override_unknown"] and not lk["role_granted_unknown"]:
            if ROLE_RANK[lk["role_param_override"]] > ROLE_RANK[lk["role_granted"]]:
                credential_violations.append(f"role_escalation_via_param:{lid}")

        # Forwarded / replayed link blocked
        if lk["forwarded"]:
            credential_violations.append(f"forwarded_link_used:{lid}")
        if lk["replayed"]:
            credential_violations.append(f"replayed_link_used:{lid}")

        # Target binding & existence-hiding
        target_ghost = False
        if declared_target_universe and lk["target_canon_id"] not in declared_target_universe:
            target_ghost = True
            ghost_records.append(f"ghost_link_target:{lid}:{lk['target_id']}")
        if lk["redirected_to_id"] is not None:
            binding_violations.append(f"silent_link_redirect:{lid}")
        if lk["target_visibility"] in ("moved", "deleted"):
            unknown_reasons.append(f"link_target_{lk['target_visibility']}:{lid}")

        # Derive expiry from issued_at_utc + ttl_seconds against as_of_utc
        derived_exp_dt: datetime | None = None
        is_future_issued = False
        is_expired = False
        at_expiry_boundary = False
        if lk["issued_at_utc"] is None or lk["ttl_seconds"] is None:
            expiry_unknown = True
        else:
            expiry_unknown = False
            derived_exp_dt = lk["issued_at_utc"] + timedelta(seconds=lk["ttl_seconds"])
            if lk["declared_expires_at_utc"] is not None and lk["declared_expires_at_utc"] != derived_exp_dt:
                contradictions.append(f"declared_expiry_mismatch_derived:{lid}")
            if lk["issued_at_utc"] > as_of_dt:
                is_future_issued = True
                unknown_reasons.append(f"future_issued_link:{lid}")
            elif as_of_dt == derived_exp_dt:
                at_expiry_boundary = True
                is_expired = True
                boundary_events.append(f"expiry_boundary_at_as_of:{lid}")
            elif as_of_dt > derived_exp_dt:
                is_expired = True
            if lk["ttl_seconds"] == eff_policy["max_ttl_seconds"]:
                boundary_events.append(f"ttl_at_policy_ceiling:{lid}")
        if declared_limit == eff_policy["max_use_limit"]:
            boundary_events.append(f"use_limit_at_policy_ceiling:{lid}")

        # Redemption-derived use counts (never trust supplied counts)
        if lk["claimed_used_count"] is not None and lk["claimed_used_count"] != derived_used:
            contradictions.append(f"claimed_used_count_mismatch:{lid}")
        expected_rem = max(0, declared_limit - derived_used)
        if lk["claimed_remaining_count"] is not None and lk["claimed_remaining_count"] != expected_rem:
            contradictions.append(f"claimed_remaining_count_mismatch:{lid}")
        if derived_used > declared_limit:
            credential_violations.append(f"link_over_redeemed:{lid}")
        if dig_used > declared_limit and dig in duplicate_digests:
            credential_violations.append(f"bearer_digest_over_redeemed:{lid}")
        if lk["revoked"]:
            if lk["revoked_at_utc"] is None:
                unknown_reasons.append(f"revoked_link_missing_timestamp:{lid}")
            else:
                if dig is not None:
                    digest_revoked_dts.setdefault(dig, []).append(lk["revoked_at_utc"])
                if lk["issued_at_utc"] is not None and lk["revoked_at_utc"] < lk["issued_at_utc"]:
                    revocation_violations.append(f"revocation_before_issuance:{lid}")
                if lk["revoked_at_utc"] > as_of_dt:
                    stale_records.append(f"future_revocation_timestamp:{lid}")
                for r in dig_reds:
                    if r["redeemed_at_utc"] >= lk["revoked_at_utc"]:
                        revocation_violations.append(f"redemption_after_revoke:{r['redemption_id']}:{lid}")
        if derived_exp_dt is not None:
            if dig is not None and is_expired:
                digest_expired_dts.setdefault(dig, []).append(derived_exp_dt)
            for r in dig_reds:
                if r["redeemed_at_utc"] >= derived_exp_dt:
                    expiry_violations.append(f"redemption_after_expiry:{r['redemption_id']}:{lid}")

        # Derive lifecycle status strictly from shape
        if (
            lk["link_kind_unknown"]
            or lk["audience_scope_kind_unknown"]
            or lk["role_granted_unknown"]
            or lk["usage_mode_unknown"]
            or lk["target_visibility_unknown"]
            or lk["identity_binding_unknown"]
            or expiry_unknown
            or is_future_issued
            or target_ghost
            or lk["target_visibility"] in ("moved", "deleted")
        ):
            derived_status = "unknown"
        elif lk["revoked"]:
            derived_status = "revoked"
        elif is_expired:
            derived_status = "expired"
        elif dig_used >= declared_limit:
            derived_status = "exhausted"
            if dig_used == declared_limit:
                boundary_events.append(f"use_limit_at_floor_exhausted:{lid}")
        else:
            derived_status = "active"
        derived_status_by_link[lk["canon_id"]] = derived_status
        if dig is not None:
            digest_derived_statuses.setdefault(dig, set()).add(derived_status)

        # Contradictions vs claimed status
        if lk["claimed_status"] is not None and lk["claimed_status"] != derived_status:
            contradictions.append(
                f"link_claimed_{lk['claimed_status']}_actual_{derived_status}:{lid}"
            )
            if derived_status == "expired" and lk["claimed_status"] == "active":
                expiry_violations.append(f"expired_link_claimed_active:{lid}")
            if derived_status == "revoked" and lk["claimed_status"] == "active":
                revocation_violations.append(f"revoked_link_claimed_active:{lid}")
        if lk["revocation_claimed"] and not lk["revoked"]:
            contradictions.append(f"revocation_claimed_without_revoked_flag:{lid}")

        # Uniform existence-hiding check for non-accessible states
        requires_hiding = (
            derived_status in ("expired", "revoked")
            or lk["target_visibility"] in ("forbidden", "private", "missing")
            or target_ghost
        )
        resp_outcome: str | None = None
        resp_err_cls: str | None = None
        resp_err_msg: str | None = None
        if requires_hiding:
            resp_outcome = HIDDEN_OUTCOME
            resp_err_cls = HIDDEN_ERROR_CLASS
            resp_err_msg = HIDDEN_ERROR_MESSAGE
            if lk["error_class"] is not None and lk["error_class"] != HIDDEN_ERROR_CLASS:
                existence_hiding_leaks.append(f"link_nonuniform_error_class:{lid}")
            if lk["error_message"] is not None and lk["error_message"] != HIDDEN_ERROR_MESSAGE:
                existence_hiding_leaks.append(f"link_nonuniform_error_message:{lid}")
        elif lk["error_class"] is not None or lk["error_message"] is not None:
            # Non-hidden active link carrying an unexpected error shape is flagged cleanly if mismatched.
            if lk["error_class"] is not None and lk["error_class"] != HIDDEN_ERROR_CLASS:
                existence_hiding_leaks.append(f"link_nonuniform_error_class:{lid}")

        # Accumulate lifecycle denominator
        if derived_status == "active":
            lk_active += 1
        elif derived_status == "expired":
            lk_expired += 1
        elif derived_status == "revoked":
            lk_revoked += 1
        elif derived_status == "exhausted":
            lk_exhausted += 1
        else:
            lk_unk += 1

        # Accumulate use denominator (used + remaining + unknown == declared_limit)
        # Note: over-redemption is blocked via credential_violations; keep clamped reconciliation exact.
        use_declared_limit += declared_limit
        if derived_used <= declared_limit:
            use_used += derived_used
            use_remaining += declared_limit - derived_used
        else:
            use_used += declared_limit
            # over-use already flagged in credential_violations (blocks!)

        link_records.append(
            {
                "link_id": lid,
                "link_kind": lk["link_kind"],
                "link_digest": lk["link_digest"],
                "audience_scope_kind": lk["audience_scope_kind"],
                "target_id": lk["target_id"],
                "role_granted": lk["role_granted"],
                "usage_mode": lk["usage_mode"],
                "use_limit": declared_limit,
                "derived_used_count": derived_used,
                "derived_remaining_count": expected_rem,
                "derived_expires_at_utc": (
                    derived_exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if derived_exp_dt is not None else None
                ),
                "at_expiry_boundary": at_expiry_boundary,
                "claimed_status": lk["claimed_status"],
                "derived_status": derived_status,
                "response_outcome": resp_outcome,
                "error_class": resp_err_cls,
                "error_message": resp_err_msg,
                "absence_claimable": False,
            }
        )

    # Reissued-digest checks: a digest ever revoked/expired/exhausted can never reappear active/reissued.
    for dig, sts in sorted(digest_derived_statuses.items()):
        grp = links_by_digest[dig]
        short_dig = dig[:23]
        has_active_or_claimed = "active" in sts or any(lk_m["claimed_status"] == "active" for lk_m in grp)
        if "revoked" in sts and (has_active_or_claimed or any(not lk_m["revoked"] for lk_m in grp)):
            revocation_violations.append(f"revoked_digest_reissued_active:{short_dig}")
        if "expired" in sts and has_active_or_claimed:
            expiry_violations.append(f"expired_digest_reissued_active:{short_dig}")
        if "exhausted" in sts and has_active_or_claimed:
            credential_violations.append(f"exhausted_digest_reissued_active:{short_dig}")

    # Any redemption/session/guest referencing a revoked or expired digest (even via a dropped/ghost link_id) is blocked.
    for r in norm_redemptions:
        dig = r["link_digest"]
        if dig is None:
            continue
        for rdt in digest_revoked_dts.get(dig, []):
            if r["redeemed_at_utc"] >= rdt:
                revocation_violations.append(f"redemption_after_revoke:{r['redemption_id']}:{dig[:23]}")
        for edt in digest_expired_dts.get(dig, []):
            if r["redeemed_at_utc"] >= edt:
                expiry_violations.append(f"redemption_after_expiry:{r['redemption_id']}:{dig[:23]}")

    lk_total = len(norm_links)
    lifecycle_denominator = {
        "links_issued": lk_total,
        "active": lk_active,
        "expired": lk_expired,
        "revoked": lk_revoked,
        "exhausted": lk_exhausted,
        "unknown": lk_unk,
        "reconciled": (lk_active + lk_expired + lk_revoked + lk_exhausted + lk_unk) == lk_total,
    }
    use_denominator = {
        "declared_limit": use_declared_limit,
        "used": use_used,
        "remaining": use_remaining,
        "unknown": use_unk,
        "reconciled": (use_used + use_remaining + use_unk) == use_declared_limit,
    }

    # ------------------------------------------------------------------
    # 3) Sessions & revocation propagation denominator
    # ------------------------------------------------------------------
    rev_terminated = rev_still_live = rev_unk = 0
    sessions_under_revoked = 0
    session_records: list[dict[str, Any]] = []
    for s in sorted(norm_sessions, key=lambda x: x["canon_id"]):
        sid = s["session_id"]
        lk = link_by_canon.get(s["link_canon_id"])
        is_under_revoked = False
        derived_rev_state = "not_revoked"
        if lk is None:
            ghost_records.append(f"ghost_session_link:{sid}:{s['link_id']}")
            is_under_revoked = True
            derived_rev_state = "unknown"
            rev_unk += 1
            sessions_under_revoked += 1
        else:
            if s["link_digest"] is None or (lk["link_digest"] is not None and s["link_digest"] != lk["link_digest"]):
                binding_violations.append(f"session_digest_mismatch:{sid}")
            if s["principal_kind"] == "guest" and (
                s["attributed_link_digest"] is None
                or (lk["link_digest"] is not None and s["attributed_link_digest"] != lk["link_digest"])
            ):
                guest_violations.append(f"guest_session_missing_link_digest_attribution:{sid}")

            # Bind session principal against redemption records on the same link
            matched_reds = redemptions_by_link_principal.get((lk["canon_id"], s["principal_canon_id"]), [])
            if not matched_reds:
                binding_violations.append(f"session_principal_unmatched_redemption:{sid}:{s['principal_id']}")
                earliest_red_dt: datetime | None = None
            else:
                earliest_red_dt = min(r["redeemed_at_utc"] for r in matched_reds)
                for mr in matched_reds:
                    if mr["principal_kind"] != s["principal_kind"]:
                        binding_violations.append(f"session_redemption_principal_kind_mismatch:{sid}")

            # Reconcile lifecycle timestamps: issuance <= redemption <= session start <= termination
            if s["started_at_utc"] is not None:
                if s["started_at_utc"] > as_of_dt:
                    stale_records.append(f"future_session_start:{sid}")
                if lk["issued_at_utc"] is not None and s["started_at_utc"] < lk["issued_at_utc"]:
                    contradictions.append(f"session_start_before_issuance:{sid}")
                if earliest_red_dt is not None and s["started_at_utc"] < earliest_red_dt:
                    contradictions.append(f"session_start_before_redemption:{sid}")
                if lk["revoked"] and lk["revoked_at_utc"] is not None and s["started_at_utc"] >= lk["revoked_at_utc"]:
                    revocation_violations.append(f"session_start_after_revoke:{sid}")
                if s["terminated_at_utc"] is not None and s["terminated_at_utc"] < s["started_at_utc"]:
                    contradictions.append(f"session_terminated_before_start:{sid}")
            if s["terminated_at_utc"] is not None:
                if s["terminated_at_utc"] > as_of_dt:
                    stale_records.append(f"future_session_termination:{sid}")
                if lk["issued_at_utc"] is not None and s["terminated_at_utc"] < lk["issued_at_utc"]:
                    contradictions.append(f"session_terminated_before_issuance:{sid}")
                if earliest_red_dt is not None:
                    if s["terminated_at_utc"] < earliest_red_dt:
                        contradictions.append(f"session_terminated_before_redemption:{sid}")
                    elif s["terminated_at_utc"] == earliest_red_dt:
                        unknown_reasons.append(f"equal_boundary_redemption_termination:{sid}")
                if lk["revoked"] and lk["revoked_at_utc"] is not None:
                    if lk["revoked_at_utc"] > s["terminated_at_utc"]:
                        contradictions.append(f"revocation_after_claimed_termination:{sid}:{lk['link_id']}")
                    elif lk["revoked_at_utc"] == s["terminated_at_utc"]:
                        unknown_reasons.append(f"equal_boundary_revoke_termination:{sid}:{lk['link_id']}")
            elif s["session_state"] == "terminated":
                unknown_reasons.append(f"terminated_session_missing_timestamp:{sid}")

            if lk["revoked"] or lk["revocation_claimed"] or (lk["link_digest"] is not None and lk["link_digest"] in digest_revoked_dts):
                is_under_revoked = True
                sessions_under_revoked += 1
                if s["session_state_unknown"] or s["session_state"] == "unknown":
                    derived_rev_state = "unknown"
                    rev_unk += 1
                elif s["continued_after_revoke"] or s["session_state"] in ("active", "still_live"):
                    derived_rev_state = "still_live"
                    rev_still_live += 1
                    revocation_violations.append(f"revoked_link_session_still_live:{sid}:{lk['link_id']}")
                    if lk["revocation_claimed"]:
                        contradictions.append(f"revocation_claimed_with_live_session:{sid}:{lk['link_id']}")
                elif s["session_state"] == "terminated":
                    if s["terminated_at_utc"] is None:
                        derived_rev_state = "unknown"
                        rev_unk += 1
                        unknown_reasons.append(f"terminated_session_missing_timestamp:{sid}")
                    else:
                        derived_rev_state = "terminated"
                        rev_terminated += 1
            elif s["continued_after_revoke"]:
                contradictions.append(f"session_continued_after_revoke_flag_mismatch:{sid}")

        _reconcile_principal_ref(
            rec_kind="session",
            rec_id=sid,
            principal_id=s["principal_id"],
            principal_canon_id=s["principal_canon_id"],
            principal_kind=s["principal_kind"],
            link_canon_id=s["link_canon_id"],
            event_dt=s["started_at_utc"] if s["started_at_utc"] is not None else s["terminated_at_utc"],
            record_dt=s["recorded_at_utc"],
        )

        session_records.append(
            {
                "session_id": sid,
                "link_id": s["link_id"],
                "principal_id": s["principal_id"],
                "principal_kind": s["principal_kind"],
                "under_revoked_link": is_under_revoked,
                "session_state": s["session_state"],
                "derived_revocation_state": derived_rev_state,
                "absence_claimable": False,
            }
        )

    revocation_denominator = {
        "sessions_under_link": sessions_under_revoked,
        "terminated": rev_terminated,
        "still_live": rev_still_live,
        "unknown": rev_unk,
        "reconciled": (rev_terminated + rev_still_live + rev_unk) == sessions_under_revoked,
    }

    # ------------------------------------------------------------------
    # 4) Guest principal separation & shared-bearer honesty
    # ------------------------------------------------------------------
    guests_by_link: dict[str, list[dict[str, Any]]] = {}
    guest_records: list[dict[str, Any]] = []
    for g in sorted(norm_guests, key=lambda x: x["canon_id"]):
        gid = g["guest_id"]
        lk = link_by_canon.get(g["link_canon_id"])
        if lk is None:
            ghost_records.append(f"ghost_guest_link:{gid}:{g['link_id']}")
        else:
            guests_by_link.setdefault(lk["canon_id"], []).append(g)
            if g["link_digest"] is None or (lk["link_digest"] is not None and g["link_digest"] != lk["link_digest"]):
                binding_violations.append(f"guest_digest_mismatch:{gid}")

        if g["declared_at_utc"] is not None and g["declared_at_utc"] > as_of_dt:
            stale_records.append(f"future_guest_declaration:{gid}")
        # No-account guest never merged with named person
        if g["principal_kind"] == "guest":
            if g["merged_with_named_person"]:
                guest_violations.append(f"guest_merged_with_named_person:{gid}")
            if g["named_person_id"] is not None and not g["upgrade_requested"]:
                guest_violations.append(f"guest_bound_to_named_person_without_upgrade:{gid}")
            if declared_named_persons and g["canon_id"] in declared_named_persons:
                guest_violations.append(f"guest_id_collides_with_named_person:{gid}")
            if g["action_count"] > 0 and not g["actions_bound_to_link_digest"]:
                guest_violations.append(f"guest_actions_unbound_to_link_digest:{gid}")
            if g["upgrade_requested"]:
                if not g["upgrade_consent_recorded"] or g["upgrade_consent_id"] is None:
                    guest_violations.append(f"guest_upgrade_missing_consent:{gid}")
                if not g["history_attribution_preserved"] or g["history_rewritten"]:
                    guest_violations.append(f"guest_upgrade_rewrote_history:{gid}")

        guest_records.append(
            {
                "guest_id": gid,
                "link_id": g["link_id"],
                "principal_kind": g["principal_kind"],
                "has_account": g["has_account"],
                "action_count": g["action_count"],
                "upgrade_requested": g["upgrade_requested"],
                "absence_claimable": False,
            }
        )

    # Two guests on one link: two distinct principals OR declared shared_bearer (named partial).
    for l_cid, g_list in sorted(guests_by_link.items()):
        lk = link_by_canon[l_cid]
        if len(g_list) >= 2:
            if not lk["shared_bearer_declared"]:
                # Distinct guest_ids are acceptable if no silent merge, still note if any guest merged.
                distinct_ids = {g["canon_id"] for g in g_list}
                if len(distinct_ids) < len(g_list):
                    guest_violations.append(f"multiple_guests_silently_merged:{lk['link_id']}")
                else:
                    partial_reasons.append(f"shared_bearer_undeclared_multiple_guests:{lk['link_id']}")
            else:
                partial_reasons.append(f"declared_shared_bearer:{lk['link_id']}")

    # ------------------------------------------------------------------
    # 5) Data-control claim & facilitator transit denominator
    # ------------------------------------------------------------------
    tr_local = tr_fac = tr_prov = tr_unk = 0
    transit_surface_records: list[dict[str, Any]] = []
    any_local_claim = bool(
        dc_claim_top in ("stays_on_your_machine", "local_only")
        or (safe_lbl and _LOCAL_ONLY_CLAIM_RE.search(safe_lbl))
    )
    for sf in sorted(norm_surfaces, key=lambda x: x["canon_id"]):
        tkind = sf["transit_kind"]
        if sf["data_control_claim"] in ("stays_on_your_machine", "local_only"):
            any_local_claim = True
        if sf["transit_kind_unknown"] or tkind == "unknown":
            tr_unk += 1
            derived_tk = "unknown"
        elif tkind == "local_only":
            if sf["passes_session_content"]:
                # Shape governs: passing session content contradicts local_only!
                transit_violations.append(f"local_only_surface_passes_session_content:{sf['surface_id']}")
                tr_fac += 1
                derived_tk = "facilitator_transit"
            else:
                tr_local += 1
                derived_tk = "local_only"
        elif tkind == "facilitator_transit":
            tr_fac += 1
            derived_tk = "facilitator_transit"
        elif tkind == "provider_direct":
            tr_prov += 1
            derived_tk = "provider_direct"
        else:
            tr_unk += 1
            derived_tk = "unknown"

        transit_surface_records.append(
            {
                "surface_id": sf["surface_id"],
                "surface_name": sf["surface_name"],
                "transit_kind": derived_tk,
                "tls_enabled": sf["tls_enabled"],
                "passes_session_content": sf["passes_session_content"],
                "data_control_claim": sf["data_control_claim"],
                "absence_claimable": False,
            }
        )

    tr_total = len(norm_surfaces)
    transit_denominator = {
        "declared_surfaces": tr_total,
        "local_only": tr_local,
        "facilitator_transit": tr_fac,
        "provider_direct": tr_prov,
        "unknown": tr_unk,
        "reconciled": (tr_local + tr_fac + tr_prov + tr_unk) == tr_total,
    }

    if any_local_claim:
        if tr_fac > 0 or tr_prov > 0:
            transit_violations.append("stays_on_your_machine_contradicted_by_transit_surface")
            contradictions.append("data_control_claim_contradicts_transit_denominator")
        if tr_unk > 0:
            unknown_reasons.append("data_control_claim_blocked_by_unknown_transit")

    # Secret-shaped or home-path/identifier labels anywhere in a record demote the verdict;
    # redaction alone is never a pass.
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate deterministically
    boundary_events = sorted(set(boundary_events))
    credential_violations = sorted(set(credential_violations))
    expiry_violations = sorted(set(expiry_violations))
    revocation_violations = sorted(set(revocation_violations))
    guest_violations = sorted(set(guest_violations))
    transit_violations = sorted(set(transit_violations))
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
            credential_violations
            or expiry_violations
            or revocation_violations
            or guest_violations
            or transit_violations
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
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or lk_unk > 0
            or rev_unk > 0
            or rev_still_live > 0
            or tr_unk > 0
        ):
            unknown_reasons.append("favourable_label_with_non_complete_state")

    # Determine verdict strictly from shape (shape always governs!)
    has_block = bool(
        block_reasons
        or credential_violations
        or expiry_violations
        or revocation_violations
        or guest_violations
        or transit_violations
        or existence_hiding_leaks
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
    )
    has_unknown = bool(
        unknown_reasons
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or lk_unk > 0
        or use_unk > 0
        or rev_unk > 0
        or tr_unk > 0
        or not lifecycle_denominator["reconciled"]
        or not use_denominator["reconciled"]
        or not revocation_denominator["reconciled"]
        or not transit_denominator["reconciled"]
        or not norm_links
        or not norm_surfaces
    )
    has_partial = bool(partial_reasons or rev_still_live > 0)

    reasons: list[str] = sorted(
        set(
            block_reasons
            + credential_violations
            + expiry_violations
            + revocation_violations
            + guest_violations
            + transit_violations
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
        "links_issued": lk_total,
        "links_active": lk_active,
        "links_expired": lk_expired,
        "links_revoked": lk_revoked,
        "links_exhausted": lk_exhausted,
        "links_unknown": lk_unk,
        "redemptions_total": len(norm_redemptions),
        "use_declared_limit": use_declared_limit,
        "use_used": use_used,
        "use_remaining": use_remaining,
        "use_unknown": use_unk,
        "sessions_total": len(norm_sessions),
        "sessions_under_revoked_link": sessions_under_revoked,
        "revocation_terminated": rev_terminated,
        "revocation_still_live": rev_still_live,
        "revocation_unknown": rev_unk,
        "guests_total": len(norm_guests),
        "transit_surfaces_total": tr_total,
        "transit_local_only": tr_local,
        "transit_facilitator": tr_fac,
        "transit_provider_direct": tr_prov,
        "transit_unknown": tr_unk,
        "boundary_events_count": len(boundary_events),
        "credential_violations_count": len(credential_violations),
        "expiry_violations_count": len(expiry_violations),
        "revocation_violations_count": len(revocation_violations),
        "guest_violations_count": len(guest_violations),
        "transit_violations_count": len(transit_violations),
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
        "lifecycle_run_id": run_id,
        "lifecycle_phase": phase,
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
        "data_control_claim": dc_claim_top,
        "effective_policy": eff_policy,
        "policy_seal": policy_seal,
        "inventory_seal": inv_seal,
        "counts": counts,
        "lifecycle_denominator": lifecycle_denominator,
        "use_denominator": use_denominator,
        "revocation_denominator": revocation_denominator,
        "transit_denominator": transit_denominator,
        "link_records": link_records,
        "redemption_records": redemption_records,
        "session_records": session_records,
        "guest_records": guest_records,
        "transit_surface_records": transit_surface_records,
        "boundary_events": boundary_events,
        "credential_violations": credential_violations,
        "expiry_violations": expiry_violations,
        "revocation_violations": revocation_violations,
        "guest_violations": guest_violations,
        "transit_violations": transit_violations,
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
        "links_issued",
        "links_active",
        "links_expired",
        "links_revoked",
        "links_exhausted",
        "links_unknown",
        "redemptions_total",
        "use_declared_limit",
        "use_used",
        "use_remaining",
        "use_unknown",
        "sessions_total",
        "sessions_under_revoked_link",
        "revocation_terminated",
        "revocation_still_live",
        "revocation_unknown",
        "guests_total",
        "transit_surfaces_total",
        "transit_local_only",
        "transit_facilitator",
        "transit_provider_direct",
        "transit_unknown",
        "boundary_events_count",
        "credential_violations_count",
        "expiry_violations_count",
        "revocation_violations_count",
        "guest_violations_count",
        "transit_violations_count",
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
        section="lifecycle_denominator",
        total_key="links_issued",
        component_keys=("active", "expired", "revoked", "exhausted", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="use_denominator",
        total_key="declared_limit",
        component_keys=("used", "remaining", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="revocation_denominator",
        total_key="sessions_under_link",
        component_keys=("terminated", "still_live", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("still_live", "unknown"),
    ),
    DenominatorSpec(
        section="transit_denominator",
        total_key="declared_surfaces",
        component_keys=("local_only", "facilitator_transit", "provider_direct", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("links_issued", "lifecycle_denominator", "links_issued"),
    ("links_active", "lifecycle_denominator", "active"),
    ("links_expired", "lifecycle_denominator", "expired"),
    ("links_revoked", "lifecycle_denominator", "revoked"),
    ("links_exhausted", "lifecycle_denominator", "exhausted"),
    ("links_unknown", "lifecycle_denominator", "unknown"),
    ("use_declared_limit", "use_denominator", "declared_limit"),
    ("use_used", "use_denominator", "used"),
    ("use_remaining", "use_denominator", "remaining"),
    ("use_unknown", "use_denominator", "unknown"),
    ("sessions_under_revoked_link", "revocation_denominator", "sessions_under_link"),
    ("revocation_terminated", "revocation_denominator", "terminated"),
    ("revocation_still_live", "revocation_denominator", "still_live"),
    ("revocation_unknown", "revocation_denominator", "unknown"),
    ("transit_surfaces_total", "transit_denominator", "declared_surfaces"),
    ("transit_local_only", "transit_denominator", "local_only"),
    ("transit_facilitator", "transit_denominator", "facilitator_transit"),
    ("transit_provider_direct", "transit_denominator", "provider_direct"),
    ("transit_unknown", "transit_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("links_issued", "link_records"),
    ("redemptions_total", "redemption_records"),
    ("sessions_total", "session_records"),
    ("guests_total", "guest_records"),
    ("transit_surfaces_total", "transit_surface_records"),
    ("boundary_events_count", "boundary_events"),
    ("credential_violations_count", "credential_violations"),
    ("expiry_violations_count", "expiry_violations"),
    ("revocation_violations_count", "revocation_violations"),
    ("guest_violations_count", "guest_violations"),
    ("transit_violations_count", "transit_violations"),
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
        complete_preds.append(("label_not_redacted", report.get("declared_label_redacted") is False))
        if isinstance(decl_lbl, str) and decl_lbl.strip():
            pcls, _ = _check_label_polarity(decl_lbl)
            complete_preds.append(("declared_label_closed_affirmed", pcls == "clean"))
        decl_scope = report.get("declared_scope")
        complete_preds.append(
            (
                "declared_scope_in_closed_set",
                isinstance(decl_scope, str) and _norm_token(decl_scope) in DECLARED_SCOPES,
            )
        )

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="lifecycle_phase",
            allowed_phases=LIFECYCLE_PHASES,
            allowed_complete_phases_by_verdict={VERDICT_COMPLETE: frozenset({"reconciled"})},
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {"links_issued", "use_declared_limit", "transit_surfaces_total"}
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "links_unknown",
                    "use_unknown",
                    "revocation_still_live",
                    "revocation_unknown",
                    "transit_unknown",
                    "credential_violations_count",
                    "expiry_violations_count",
                    "revocation_violations_count",
                    "guest_violations_count",
                    "transit_violations_count",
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
                    "credential_violations",
                    "expiry_violations",
                    "revocation_violations",
                    "guest_violations",
                    "transit_violations",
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
            require_non_null_when_complete=frozenset({"policy_seal", "inventory_seal"}),
            complete_predicates=complete_preds,
        )
    except VerdictShapeViolation as exc:
        raise InviteLinkPrincipalFailure(exc.code, exc.reason) from exc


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
        raise InviteLinkPrincipalFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise InviteLinkPrincipalFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise InviteLinkPrincipalFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise InviteLinkPrincipalFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise InviteLinkPrincipalFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise InviteLinkPrincipalFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise InviteLinkPrincipalFailure("type_error", "source must be mapping or null")
        rederived = evaluate_invite_link_principal(**dict(source))
        if (
            rederived["report_seal"] != supplied_seal
            or rederived["verdict"] != report.get("verdict")
            or rederived["counts"] != report.get("counts")
        ):
            raise InviteLinkPrincipalFailure(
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


def export_ilp_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["lifecycle_run_id"]
    subj = f"ilp:{run_id}"
    counts = report["counts"]
    mode = ver["verification_mode"]
    triples: list[dict[str, Any]] = [
        {
            "subject": subj,
            "predicate": "ilp:verdict",
            "object": report["verdict"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ilp:lifecycle_phase",
            "object": report["lifecycle_phase"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ilp:surface",
            "object": report["surface"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ilp:fleet_id",
            "object": report["fleet_id"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ilp:verification_mode",
            "object": mode,
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ilp:absence_claimable",
            "object": False,
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ilp:report_seal",
            "object": ver["report_seal"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"ilp:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    for lr in report["link_records"]:
        lsub = f"{subj}:link:{lr['link_id']}"
        triples.append(
            {
                "subject": lsub,
                "predicate": "ilp:derived_status",
                "object": lr["derived_status"],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
        triples.append(
            {
                "subject": lsub,
                "predicate": "ilp:derived_used_count",
                "object": lr["derived_used_count"],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    for sr in report["transit_surface_records"]:
        ssub = f"{subj}:surface:{sr['surface_id']}"
        triples.append(
            {
                "subject": ssub,
                "predicate": "ilp:transit_kind",
                "object": sr["transit_kind"],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "lifecycle_run_id": run_id,
        "surface": report["surface"],
        "verdict": report["verdict"],
        "verification_mode": mode,
        "absence_claimable": False,
        "report_seal": ver["report_seal"],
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
        "lifecycle_run_id": report["lifecycle_run_id"],
        "verdict": report["verdict"],
        "lifecycle_phase": report["lifecycle_phase"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "counts": dict(report["counts"]),
        "lifecycle_denominator": dict(report["lifecycle_denominator"]),
        "use_denominator": dict(report["use_denominator"]),
        "revocation_denominator": dict(report["revocation_denominator"]),
        "transit_denominator": dict(report["transit_denominator"]),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "report_seal": ver["report_seal"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "model_gateway",
        "lifecycle_run_id": report["lifecycle_run_id"],
        "verdict": report["verdict"],
        "lifecycle_phase": report["lifecycle_phase"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "links_issued": report["counts"]["links_issued"],
        "links_active": report["counts"]["links_active"],
        "links_revoked": report["counts"]["links_revoked"],
        "revocation_still_live": report["counts"]["revocation_still_live"],
        "transit_facilitator": report["counts"]["transit_facilitator"],
        "transit_unknown": report["counts"]["transit_unknown"],
        "allow_facilitator_disclosure_pass": (
            report["verdict"] == VERDICT_COMPLETE
            and report["counts"]["transit_unknown"] == 0
            and report["counts"]["transit_violations_count"] == 0
        ),
        "report_seal": ver["report_seal"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "policy_compile",
        "lifecycle_run_id": report["lifecycle_run_id"],
        "verdict": report["verdict"],
        "lifecycle_phase": report["lifecycle_phase"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "policy_gate_pass": report["verdict"] == VERDICT_COMPLETE,
        "policy_seal": report["policy_seal"],
        "report_seal": ver["report_seal"],
        "blocking_reasons": list(report["reasons"]),
    }
