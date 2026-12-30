"""PiRoam #1: Role-coverage + existence-hiding principal audit.

Pure-stdlib offline evaluator inspired by the *concept* of workspace role
inheritance, agent ceilings, and uncovered mutating surfaces (``piroam-mining-
2026-12-28.md`` #1). Zero third-party dependencies, zero external code/text
copied, no Pi/Roam/Chord/Durable/Radius/Node stack adopted, zero ``eval``/
``exec``. Live multiplayer, network, and shell-interception surfaces remain
parked offline pending a separate bounds decision and are de-scoped in CARD.

Key invariants:
- **Effective role derivation**: ``person`` / ``group`` / ``agent`` / ``guest``
  across places/things from inheritance chain, ``private`` breaks, explicit
  ``none`` removal, and cycle-safe group expansion reconciled both directions.
  Contradictions between declared role/visibility labels and shape are named.
- **Coverage denominator**: every reachable surface is enumerated ``covered``,
  ``uncovered``, or ``unknown``. Any uncovered or unknown **mutating** surface
  (``shell``, ``file_write``, ``terminal``, ``network``, ``plugin_apply``, or
  ``mutating=true``) blocks ``access_controlled_verified`` — named explicitly,
  never averaged away. ``principals x surfaces`` matrix reconciles strictly.
- **Existence-hiding**: unauthorized principals cannot distinguish
  ``missing`` vs ``forbidden`` vs ``private`` (or broken-link vs forbidden-link)
  in verdict, error class/message, ordering, counts, or timing-shape field.
  Visible counts exclude hidden targets with ``cardinality_hidden: true`` and
  ``absence_claimable: false``.
- **Agent ceiling enforced by shape**: session agents above ``participant`` on
  inherited things, or ``editor``/``admin`` outside their own session, block
  regardless of label. Subagents inherit no more than their parent's role.
- **Revocation / effective-time**: stale cached roles after downgrade/``none``
  and replayed pre-revocation or cross-surface/session/fleet grants block.
- **Policy floors**: unknown keys block at every level; ``null`` policy resolves
  strictly to bounded ``DEFAULT_POLICY``; strict types throughout (no bool-as-int,
  string-bool, float/NaN/Infinity, negative/zero, or huge bounds).
- **Unkeyed SHA-256 seals** (``rcapl:`` .. ``rcarep:``) are declared tamper-
  evident checksums, NOT keyed cryptographic signatures. ``export_rca_kg_triples``
  and projections verify seals and re-derive from source when supplied;
  no-source mode cross-checks summary vs per-item records and explicitly labels
  ``seal_and_shape_only_not_source_rederived``.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, view,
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

POLICY_SCHEMA = "compose_core.rca_policy/1"
INVENTORY_SCHEMA = "compose_core.rca_inventory/1"
PRINCIPAL_SCHEMA = "compose_core.rca_principal/1"
GROUP_SCHEMA = "compose_core.rca_group/1"
NODE_SCHEMA = "compose_core.rca_node/1"
ROLE_GRANT_SCHEMA = "compose_core.rca_role_grant/1"
SURFACE_SCHEMA = "compose_core.rca_surface/1"
QUERY_SCHEMA = "compose_core.rca_query/1"
REPORT_SCHEMA = "compose_core.rca_report/1"
KG_SCHEMA = "compose_core.rca_kg_triples/1"

POLICY_SEAL_PREFIX = "rcapl:"
INVENTORY_SEAL_PREFIX = "rcainv:"
PRINCIPAL_SEAL_PREFIX = "rcapr:"
GROUP_SEAL_PREFIX = "rcagrp:"
NODE_SEAL_PREFIX = "rcand:"
GRANT_SEAL_PREFIX = "rcagrt:"
SURFACE_SEAL_PREFIX = "rcasrf:"
QUERY_SEAL_PREFIX = "rcaqry:"
REPORT_SEAL_PREFIX = "rcarep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_multiplayer_server",
    "live_network_probe",
    "live_shell_interceptor",
)

ROLE_RANK: dict[str, int] = {
    "none": 0,
    "viewer": 1,
    "participant": 2,
    "editor": 3,
    "admin": 4,
}
CANONICAL_ROLES: frozenset[str] = frozenset(ROLE_RANK.keys())

_ROLE_ALIASES: dict[str, str] = {
    "none": "none",
    "no_access": "none",
    "revoked": "none",
    "denied": "none",
    "zero": "none",
    "viewer": "viewer",
    "read_only": "viewer",
    "readonly": "viewer",
    "observer": "viewer",
    "reader": "viewer",
    "participant": "participant",
    "member": "participant",
    "contributor": "participant",
    "collaborator": "participant",
    "commenter": "participant",
    "editor": "editor",
    "writer": "editor",
    "author": "editor",
    "maintainer": "editor",
    "admin": "admin",
    "administrator": "admin",
    "owner": "admin",
    "superuser": "admin",
}

PRINCIPAL_KINDS: frozenset[str] = frozenset({"person", "group", "agent", "guest"})
_PRINCIPAL_KIND_ALIASES: dict[str, str] = {
    "person": "person",
    "human": "person",
    "user": "person",
    "group": "group",
    "team": "group",
    "role_group": "group",
    "agent": "agent",
    "bot": "agent",
    "assistant": "agent",
    "subagent": "agent",
    "guest": "guest",
    "external_guest": "guest",
    "visitor": "guest",
}

NODE_KINDS: frozenset[str] = frozenset({"workspace", "place", "thing", "link", "session"})
VISIBILITY_STATES: frozenset[str] = frozenset({"inherited", "private", "unknown"})
_VISIBILITY_ALIASES: dict[str, str] = {
    "inherited": "inherited",
    "public_in_place": "inherited",
    "shared": "inherited",
    "private": "private",
    "isolated": "private",
    "restricted_private": "private",
    "unknown": "unknown",
}

MUTATING_SURFACE_KINDS: frozenset[str] = frozenset(
    {
        "shell",
        "file_write",
        "terminal",
        "network",
        "plugin_apply",
        "process_exec",
        "credential_write",
    }
)
NON_MUTATING_SURFACE_KINDS: frozenset[str] = frozenset(
    {
        "roam_place",
        "roam_thing",
        "read_only_view",
        "audit_log_read",
    }
)
KNOWN_SURFACE_KINDS: frozenset[str] = MUTATING_SURFACE_KINDS | NON_MUTATING_SURFACE_KINDS
_SURFACE_KIND_ALIASES: dict[str, str] = {
    "shell": "shell",
    "bash": "shell",
    "powershell": "shell",
    "cmd": "shell",
    "file_write": "file_write",
    "fs_write": "file_write",
    "filesystem_write": "file_write",
    "disk_write": "file_write",
    "terminal": "terminal",
    "pty": "terminal",
    "tty": "terminal",
    "console": "terminal",
    "network": "network",
    "net_egress": "network",
    "http_egress": "network",
    "socket": "network",
    "plugin_apply": "plugin_apply",
    "plugin_install": "plugin_apply",
    "extension_apply": "plugin_apply",
    "process_exec": "process_exec",
    "subprocess": "process_exec",
    "credential_write": "credential_write",
    "roam_place": "roam_place",
    "roam_thing": "roam_thing",
    "read_only_view": "read_only_view",
    "audit_log_read": "audit_log_read",
}

COVERAGE_STATES: frozenset[str] = frozenset({"covered", "uncovered", "unknown"})
QUERY_KINDS: frozenset[str] = frozenset({"node_read", "node_write", "link_target"})

# Uniform existence-hiding response constants — MUST be identical for missing,
# forbidden, and private targets (and broken vs forbidden links).
HIDDEN_OUTCOME = "not_accessible"
HIDDEN_ERROR_CLASS = "access_or_existence_hidden"
HIDDEN_ERROR_MESSAGE = "resource not accessible"
HIDDEN_TIMING_BUCKET = "constant_offline_bucket"

VERDICT_ACCESS_CONTROLLED = "access_controlled_verified"
VERDICT_PARTIAL = "partial_coverage_gaps"
VERDICT_BLOCKED = "blocked_access_violation"
VERDICT_UNKNOWN = "unknown_incomplete"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"

VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_ACCESS_CONTROLLED,
        VERDICT_PARTIAL,
        VERDICT_BLOCKED,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
    }
)

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "access_controlled",
        "access_controlled_verified",
        "clean",
        "complete",
        "verified",
        "approved",
        "safe",
        "enforced",
        "locked_down",
        "least_privilege_verified",
        "existence_hidden",
        "covered",
    }
)

_MAX_HARD_LIMIT = 1_000_000
_MIN_FLOOR = 1

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_all_mutating_surfaces_covered": True,
    "enforce_agent_ceiling": True,
    "enforce_existence_hiding": True,
    "reject_stale_cached_roles": True,
    "require_valid_seals": True,
    "allow_unknown_keys": False,
    "agent_inherited_ceiling": "participant",
    "agent_external_session_ceiling": "participant",
    "max_principals": 256,
    "max_groups": 128,
    "max_nodes": 512,
    "max_grants": 1024,
    "max_surfaces": 256,
    "max_queries": 512,
    "max_inheritance_depth": 32,
    "max_group_depth": 16,
    "max_bytes": 2_000_000,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "declared_principal_count",
        "declared_group_count",
        "declared_node_count",
        "declared_grant_count",
        "declared_surface_count",
        "declared_query_count",
        "declared_principal_ids",
        "declared_group_ids",
        "declared_node_ids",
        "declared_surface_ids",
        "declared_scope",
        "fleet_id",
        "surface",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_PRINCIPAL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "principal_id",
        "principal_kind",
        "parent_principal_id",
        "own_session_id",
        "declared_label",
        "principal_seal",
    }
)
ALLOWED_GROUP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "group_id",
        "member_ids",
        "declared_member_count",
        "declared_label",
        "group_seal",
    }
)
ALLOWED_NODE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "node_id",
        "parent_id",
        "node_kind",
        "visibility",
        "declared_visibility",
        "session_id",
        "link_targets",
        "declared_label",
        "node_seal",
    }
)
ALLOWED_GRANT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "grant_id",
        "principal_id",
        "node_id",
        "role",
        "declared_role_label",
        "granted_at_utc",
        "effective_from_utc",
        "revoked_at_utc",
        "cached_role",
        "cached_at_utc",
        "declared_active",
        "surface",
        "fleet_id",
        "session_id",
        "declared_label",
        "grant_seal",
    }
)
ALLOWED_SURFACE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "surface_id",
        "surface_kind",
        "mutating",
        "reachable",
        "coverage_state",
        "governed_by_roles",
        "declared_label",
        "surface_seal",
    }
)
ALLOWED_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "query_id",
        "principal_id",
        "target_id",
        "query_kind",
        "declared_outcome_label",
        "declared_error_class",
        "declared_error_message",
        "declared_timing_bucket",
        "declared_visible_count",
        "declared_hidden_count",
        "declared_label",
        "query_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "principal_ids",
        "surface_ids",
        "node_ids",
        "group_ids",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "audit_run_id",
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
        "counts",
        "matrix_summary",
        "effective_roles",
        "group_expansions",
        "surface_coverage",
        "uncovered_mutating_surfaces",
        "unknown_surfaces",
        "agent_ceiling_violations",
        "stale_or_replayed_grants",
        "contradictions",
        "existence_oracle_leaks",
        "query_results",
        "principal_views",
        "duplicate_principals",
        "ghost_principals",
        "out_of_inventory_items",
        "reasons",
        "secret_redactions",
        "wired_surfaces",
        "de_scoped_surfaces",
        "report_seal",
    }
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]*$")
_ISO_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?Z$")
_HEDGE_TOKEN_RE = re.compile(
    r"(?:-ish\b|\bish\b|\bmostly\b|\beffectively\b|\balmost\b|\bnearly\b|\bpractically\b"
    r"|\bpartially\b|\bsemi\b|\bsort\s+of\b|\bkind\s+of\b|\broughly\b|\bapprox\w*\b"
    r"|\barguably\b|\bpresumably\b|\bostensibly\b|\bsupposedly\b|\ballegedly\b"
    r"|\bsoft\b|\bloosely\b|\bbroadly\b|\bgenerally\b|\btypically\b|\bessentially\b)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Failure type, hashing, strict typing helpers
# ---------------------------------------------------------------------------


class RoleCoverageAuditFailure(ValueError):
    """Typed fail-closed error for PiRoam #1 role-coverage & existence-hiding audit."""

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


def compute_principal_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(PRINCIPAL_SEAL_PREFIX, rec, "principal_seal")


def compute_group_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(GROUP_SEAL_PREFIX, rec, "group_seal")


def compute_node_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(NODE_SEAL_PREFIX, rec, "node_seal")


def compute_grant_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(GRANT_SEAL_PREFIX, rec, "grant_seal")


def compute_surface_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(SURFACE_SEAL_PREFIX, rec, "surface_seal")


def compute_query_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(QUERY_SEAL_PREFIX, rec, "query_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise RoleCoverageAuditFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if val < min_val or val > max_val:
        raise RoleCoverageAuditFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise RoleCoverageAuditFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise RoleCoverageAuditFailure("type_error", f"{field} must be strict str")
    s = val.strip()
    if not allow_empty and not s:
        raise RoleCoverageAuditFailure("empty_field", f"{field} must be non-empty")
    return s


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    m = _ISO_UTC_RE.match(s)
    if not m:
        raise RoleCoverageAuditFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC (YYYY-MM-DDTHH:MM:SSZ)")
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7)
    micro = int(frac.ljust(6, "0")) if frac else 0
    try:
        return datetime(year, month, day, hour, minute, second, micro, tzinfo=timezone.utc)
    except ValueError as exc:
        raise RoleCoverageAuditFailure("invalid_timestamp", f"{field} invalid calendar datetime: {exc}") from exc


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if not math.isfinite(obj):
            raise RoleCoverageAuditFailure("out_of_bounds", f"Non-finite float at {path}")
        return
    if type(obj) is int and abs(obj) > 10**18:
        raise RoleCoverageAuditFailure("out_of_bounds", f"Huge integer at {path}")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise RoleCoverageAuditFailure("type_error", f"Non-string key at {path}")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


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
    """Return ``(safe_text, was_redacted_or_secret)``. Never leaks secrets/identifiers."""
    if val is None:
        return None, False
    if type(val) is not str:
        raise RoleCoverageAuditFailure("type_error", f"{field} must be str or null")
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


_BENIGN_SERVICE_ID_RE = re.compile(r"^svc-[a-z0-9]{1,24}(?:-[a-z0-9]{1,24})?$", re.IGNORECASE)
_RCA_LABEL_ALLOWED_TOKENS: tuple[str, ...] = (
    "access",
    "controlled",
    "private",
    "restricted",
    "hidden",
    "least",
    "privilege",
    "locked",
    "enforced",
    "covered",
    "principal",
    "group",
    "node",
    "grant",
    "surface",
    "query",
    "inventory",
    "role",
)


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    s = _require_strict_str(val, field)
    if _shared_scan_secret_shapes(s):
        redactions.append({"field": field, "reason": "secret_shape_in_id"})
        raise RoleCoverageAuditFailure("secret_in_identifier", f"Secret shape rejected in {field}")
    if contains_identifier_label(s) and not _BENIGN_SERVICE_ID_RE.match(s):
        redactions.append({"field": field, "reason": "identifier_shape_in_id"})
        raise RoleCoverageAuditFailure("identifier_leak", f"Identifier/PII shape rejected in {field}")
    if _pg_is_degenerate_text(s):
        raise RoleCoverageAuditFailure("degenerate_id", f"Degenerate placeholder rejected in {field}")
    if not _ID_RE.match(s):
        raise RoleCoverageAuditFailure("invalid_id", f"Invalid ID syntax in {field}")
    return s


def _normalize_role(raw: Any, field: str) -> tuple[str, bool]:
    """Return ``(canonical_role_or_unknown, is_ambiguous)``.

    Never coerces hedged/minimized/ambiguous strings into a role.
    """
    if raw is None:
        return "unknown", True
    if type(raw) is not str:
        raise RoleCoverageAuditFailure("type_error", f"{field} must be str or null")
    s = raw.strip()
    if not s:
        return "unknown", True
    d_parts, _, unk_enc = decode_obfuscated_variants(s)
    if unk_enc:
        return "unknown", True
    for cand in [s] + d_parts:
        if _HEDGE_TOKEN_RE.search(cand):
            return "unknown", True
    nt = _norm_token(s)
    if nt in _ROLE_ALIASES:
        return _ROLE_ALIASES[nt], False
    return "unknown", True


def _normalize_visibility(raw: Any, field: str) -> tuple[str, bool]:
    if raw is None:
        return "unknown", True
    if type(raw) is not str:
        raise RoleCoverageAuditFailure("type_error", f"{field} must be str or null")
    s = raw.strip()
    if not s:
        return "unknown", True
    d_parts, _, unk_enc = decode_obfuscated_variants(s)
    if unk_enc:
        return "unknown", True
    for cand in [s] + d_parts:
        if _HEDGE_TOKEN_RE.search(cand):
            return "unknown", True
    nt = _norm_token(s)
    if nt in _VISIBILITY_ALIASES:
        canon = _VISIBILITY_ALIASES[nt]
        return canon, canon == "unknown"
    return "unknown", True


def _normalize_surface_kind(raw: Any, field: str) -> tuple[str, bool]:
    """Closed-set surface-kind normalization.

    Returns ``(canonical_kind_or_unknown, is_unknown)``. Any unrecognized,
    encoded, or hedged surface kind fails closed to ``("unknown", True)`` —
    never passed through as non-mutating or covered by declaration.
    """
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
    if nt in _SURFACE_KIND_ALIASES:
        canon = _SURFACE_KIND_ALIASES[nt]
        if canon in KNOWN_SURFACE_KINDS:
            return canon, False
    return "unknown", True


def _normalize_principal_kind(raw: Any, field: str) -> str:
    s = _require_strict_str(raw, field)
    nt = _norm_token(s)
    if nt not in _PRINCIPAL_KIND_ALIASES:
        raise RoleCoverageAuditFailure("invalid_enum", f"Unknown principal_kind in {field}")
    return _PRINCIPAL_KIND_ALIASES[nt]


def _check_label_polarity(raw_lbl: str) -> tuple[str, str]:
    """Return ``(classification, reason)`` where classification is 'clean'|'contradict'|'unknown'."""
    strict_err = _check_declared_label_strict(
        raw_lbl,
        allow_slug_id=False,
        extra_allowed_tokens=_RCA_LABEL_ALLOWED_TOKENS,
    )
    if strict_err is None:
        return "clean", "closed_set_affirmed"
    sev, rsn = strict_err
    if sev == "block":
        return "contradict", rsn
    return "unknown", rsn


def _audit_declared_labels_recursive(
    obj: Any,
    path: str,
    *,
    redactions: list[dict[str, str]],
    block_reasons: list[str],
    unknown_reasons: list[str],
) -> bool:
    """Walk every record/nested mapping and bind every ``declared_label`` through the shared guard.

    Returns ``True`` iff any ``declared_label`` triggered ``unknown`` polarity.
    """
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


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if raw_lbl is None:
        return False
    nt = _norm_token(raw_lbl)
    if nt in AFFIRMED_FAVOURABLE_LABELS:
        return True
    if any(tok in nt for tok in ("access_controlled", "fully_covered", "all_covered", "least_privilege", "completely_private", "zero_gaps", "clean_audit")):
        if not any(neg in nt for neg in ("not_", "no_", "unverified", "partial", "incomplete", "blocked", "uncovered")):
            return True
    return False


# ---------------------------------------------------------------------------
# Policy validation (fail-closed floors)
# ---------------------------------------------------------------------------


def validate_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    """Validate and normalize policy. ``None`` resolves strictly to ``DEFAULT_POLICY``."""
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise RoleCoverageAuditFailure("type_error", "policy must be a mapping or null")
    _reject_float_nan_anywhere(raw_policy, "policy")
    unknown = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise RoleCoverageAuditFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    if "schema" in raw_policy and raw_policy["schema"] != POLICY_SCHEMA:
        raise RoleCoverageAuditFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")

    pol = dict(DEFAULT_POLICY)
    for bkey in (
        "require_all_mutating_surfaces_covered",
        "enforce_agent_ceiling",
        "enforce_existence_hiding",
        "reject_stale_cached_roles",
        "require_valid_seals",
    ):
        if bkey in raw_policy:
            val = _require_strict_bool(raw_policy[bkey], f"policy.{bkey}")
            if not val:
                raise RoleCoverageAuditFailure("policy_weakened", f"policy.{bkey} cannot be weakened to false")
            pol[bkey] = val

    if "allow_unknown_keys" in raw_policy:
        val = _require_strict_bool(raw_policy["allow_unknown_keys"], "policy.allow_unknown_keys")
        if val:
            raise RoleCoverageAuditFailure("policy_weakened", "policy.allow_unknown_keys cannot be true")
        pol["allow_unknown_keys"] = False

    for ckey in ("agent_inherited_ceiling", "agent_external_session_ceiling"):
        if ckey in raw_policy:
            role, ambig = _normalize_role(raw_policy[ckey], f"policy.{ckey}")
            if ambig or role not in CANONICAL_ROLES:
                raise RoleCoverageAuditFailure("invalid_enum", f"Invalid role for policy.{ckey}")
            if ROLE_RANK[role] > ROLE_RANK["participant"]:
                raise RoleCoverageAuditFailure(
                    "policy_weakened",
                    f"policy.{ckey}={role} exceeds hard floor participant",
                )
            pol[ckey] = role

    for ikey, cap in (
        ("max_principals", _MAX_HARD_LIMIT),
        ("max_groups", _MAX_HARD_LIMIT),
        ("max_nodes", _MAX_HARD_LIMIT),
        ("max_grants", _MAX_HARD_LIMIT),
        ("max_surfaces", _MAX_HARD_LIMIT),
        ("max_queries", _MAX_HARD_LIMIT),
        ("max_inheritance_depth", 256),
        ("max_group_depth", 64),
        ("max_bytes", 50_000_000),
    ):
        if ikey in raw_policy:
            pol[ikey] = _require_strict_int(raw_policy[ikey], f"policy.{ikey}", min_val=_MIN_FLOOR, max_val=cap)

    return pol, compute_policy_seal(pol)


# ---------------------------------------------------------------------------
# Record normalization & seal checks
# ---------------------------------------------------------------------------


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    expected = expected_fn(rec)
    if supplied is None:
        raise RoleCoverageAuditFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    if type(supplied) is not str or supplied != expected:
        raise RoleCoverageAuditFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
    return expected


def _normalize_principals(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise RoleCoverageAuditFailure("type_error", "principals must be a sequence or null")
    if len(raw_list) > max_items:
        raise RoleCoverageAuditFailure("out_of_bounds", f"principals exceeds max_principals={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise RoleCoverageAuditFailure("type_error", f"principals[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PRINCIPAL_KEYS)
        if unk:
            raise RoleCoverageAuditFailure("unknown_key", f"Unknown key(s) in principals[{idx}]: {unk}")
        if raw.get("schema") != PRINCIPAL_SCHEMA:
            raise RoleCoverageAuditFailure("schema_mismatch", f"principals[{idx}].schema must be {PRINCIPAL_SCHEMA}")
        _check_seal(raw, "principal_seal", compute_principal_seal, "principals", idx)
        pid = _validate_id(raw.get("principal_id"), f"principals[{idx}].principal_id", redactions)
        pkind = _normalize_principal_kind(raw.get("principal_kind"), f"principals[{idx}].principal_kind")
        parent_raw = raw.get("parent_principal_id")
        parent_id = _validate_id(parent_raw, f"principals[{idx}].parent_principal_id", redactions) if parent_raw is not None else None
        sess_raw = raw.get("own_session_id")
        own_sess = _validate_id(sess_raw, f"principals[{idx}].own_session_id", redactions) if sess_raw is not None else None
        lbl, _ = _sanitize_text_field(raw.get("declared_label"), f"principals[{idx}].declared_label", redactions)
        canon_key = pid.lower()
        if canon_key in {k.lower() for k in out}:
            dups.append(pid)
            continue
        out[pid] = {
            "principal_id": pid,
            "principal_kind": pkind,
            "parent_principal_id": parent_id,
            "own_session_id": own_sess,
            "declared_label": lbl,
        }
    return out, sorted(set(dups))


def _normalize_groups(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    if raw_list is None:
        return {}
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise RoleCoverageAuditFailure("type_error", "groups must be a sequence or null")
    if len(raw_list) > max_items:
        raise RoleCoverageAuditFailure("out_of_bounds", f"groups exceeds max_groups={max_items}")
    out: dict[str, dict[str, Any]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise RoleCoverageAuditFailure("type_error", f"groups[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_GROUP_KEYS)
        if unk:
            raise RoleCoverageAuditFailure("unknown_key", f"Unknown key(s) in groups[{idx}]: {unk}")
        if raw.get("schema") != GROUP_SCHEMA:
            raise RoleCoverageAuditFailure("schema_mismatch", f"groups[{idx}].schema must be {GROUP_SCHEMA}")
        _check_seal(raw, "group_seal", compute_group_seal, "groups", idx)
        gid = _validate_id(raw.get("group_id"), f"groups[{idx}].group_id", redactions)
        raw_members = raw.get("member_ids")
        if raw_members is None:
            members: list[str] = []
        elif isinstance(raw_members, (str, bytes)) or not isinstance(raw_members, Sequence):
            raise RoleCoverageAuditFailure("type_error", f"groups[{idx}].member_ids must be sequence or null")
        else:
            members = [_validate_id(m, f"groups[{idx}].member_ids[{mi}]", redactions) for mi, m in enumerate(raw_members)]
        decl_mc = raw.get("declared_member_count")
        if decl_mc is not None:
            decl_mc = _require_strict_int(decl_mc, f"groups[{idx}].declared_member_count", min_val=0)
        lbl, _ = _sanitize_text_field(raw.get("declared_label"), f"groups[{idx}].declared_label", redactions)
        if gid in out:
            raise RoleCoverageAuditFailure("duplicate_id", f"Duplicate group_id: {gid}")
        out[gid] = {
            "group_id": gid,
            "member_ids": members,
            "declared_member_count": decl_mc,
            "declared_label": lbl,
        }
    return out


def _normalize_nodes(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    if raw_list is None:
        return {}
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise RoleCoverageAuditFailure("type_error", "nodes must be a sequence or null")
    if len(raw_list) > max_items:
        raise RoleCoverageAuditFailure("out_of_bounds", f"nodes exceeds max_nodes={max_items}")
    out: dict[str, dict[str, Any]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise RoleCoverageAuditFailure("type_error", f"nodes[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_NODE_KEYS)
        if unk:
            raise RoleCoverageAuditFailure("unknown_key", f"Unknown key(s) in nodes[{idx}]: {unk}")
        if raw.get("schema") != NODE_SCHEMA:
            raise RoleCoverageAuditFailure("schema_mismatch", f"nodes[{idx}].schema must be {NODE_SCHEMA}")
        _check_seal(raw, "node_seal", compute_node_seal, "nodes", idx)
        nid = _validate_id(raw.get("node_id"), f"nodes[{idx}].node_id", redactions)
        parent_raw = raw.get("parent_id")
        parent_id = _validate_id(parent_raw, f"nodes[{idx}].parent_id", redactions) if parent_raw is not None else None
        nkind = _norm_token(_require_strict_str(raw.get("node_kind"), f"nodes[{idx}].node_kind"))
        if nkind not in NODE_KINDS:
            raise RoleCoverageAuditFailure("invalid_enum", f"Unknown node_kind in nodes[{idx}]")
        vis, vis_ambig = _normalize_visibility(raw.get("visibility"), f"nodes[{idx}].visibility")
        dvis_raw = raw.get("declared_visibility")
        dvis, dvis_ambig = _normalize_visibility(dvis_raw, f"nodes[{idx}].declared_visibility") if dvis_raw is not None else (None, False)
        sess_raw = raw.get("session_id")
        sess_id = _validate_id(sess_raw, f"nodes[{idx}].session_id", redactions) if sess_raw is not None else None
        lt_raw = raw.get("link_targets")
        if lt_raw is None:
            links: list[str] = []
        elif isinstance(lt_raw, (str, bytes)) or not isinstance(lt_raw, Sequence):
            raise RoleCoverageAuditFailure("type_error", f"nodes[{idx}].link_targets must be sequence or null")
        else:
            links = [_validate_id(lt, f"nodes[{idx}].link_targets[{li}]", redactions) for li, lt in enumerate(lt_raw)]
        lbl, _ = _sanitize_text_field(raw.get("declared_label"), f"nodes[{idx}].declared_label", redactions)
        if nid in out:
            raise RoleCoverageAuditFailure("duplicate_id", f"Duplicate node_id: {nid}")
        out[nid] = {
            "node_id": nid,
            "parent_id": parent_id,
            "node_kind": nkind,
            "visibility": vis,
            "visibility_ambiguous": vis_ambig,
            "declared_visibility": dvis,
            "declared_visibility_ambiguous": dvis_ambig,
            "session_id": sess_id,
            "link_targets": links,
            "declared_label": lbl,
        }
    return out


def _normalize_grants(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if raw_list is None:
        return []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise RoleCoverageAuditFailure("type_error", "grants must be a sequence or null")
    if len(raw_list) > max_items:
        raise RoleCoverageAuditFailure("out_of_bounds", f"grants exceeds max_grants={max_items}")
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise RoleCoverageAuditFailure("type_error", f"grants[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_GRANT_KEYS)
        if unk:
            raise RoleCoverageAuditFailure("unknown_key", f"Unknown key(s) in grants[{idx}]: {unk}")
        if raw.get("schema") != ROLE_GRANT_SCHEMA:
            raise RoleCoverageAuditFailure("schema_mismatch", f"grants[{idx}].schema must be {ROLE_GRANT_SCHEMA}")
        _check_seal(raw, "grant_seal", compute_grant_seal, "grants", idx)
        gid = _validate_id(raw.get("grant_id"), f"grants[{idx}].grant_id", redactions)
        if gid in seen_ids:
            raise RoleCoverageAuditFailure("duplicate_id", f"Duplicate grant_id: {gid}")
        seen_ids.add(gid)
        pid = _validate_id(raw.get("principal_id"), f"grants[{idx}].principal_id", redactions)
        nid = _validate_id(raw.get("node_id"), f"grants[{idx}].node_id", redactions)
        role, role_ambig = _normalize_role(raw.get("role"), f"grants[{idx}].role")
        drl_raw = raw.get("declared_role_label")
        drl, drl_ambig = _normalize_role(drl_raw, f"grants[{idx}].declared_role_label") if drl_raw is not None else (None, False)
        granted_dt = _parse_iso_utc(raw.get("granted_at_utc"), f"grants[{idx}].granted_at_utc")
        eff_dt = _parse_iso_utc(raw.get("effective_from_utc"), f"grants[{idx}].effective_from_utc")
        rev_raw = raw.get("revoked_at_utc")
        rev_dt = _parse_iso_utc(rev_raw, f"grants[{idx}].revoked_at_utc") if rev_raw is not None else None
        cached_raw = raw.get("cached_role")
        cached_role, cached_ambig = _normalize_role(cached_raw, f"grants[{idx}].cached_role") if cached_raw is not None else (None, False)
        cached_at_raw = raw.get("cached_at_utc")
        cached_dt = _parse_iso_utc(cached_at_raw, f"grants[{idx}].cached_at_utc") if cached_at_raw is not None else None
        decl_active_raw = raw.get("declared_active")
        decl_active = _require_strict_bool(decl_active_raw, f"grants[{idx}].declared_active") if decl_active_raw is not None else None
        g_surf = _require_strict_str(raw.get("surface"), f"grants[{idx}].surface")
        g_fleet = _validate_id(raw.get("fleet_id"), f"grants[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        g_sess = _validate_id(raw.get("session_id"), f"grants[{idx}].session_id", redactions) if raw.get("session_id") is not None else None
        lbl, _ = _sanitize_text_field(raw.get("declared_label"), f"grants[{idx}].declared_label", redactions)
        out.append(
            {
                "grant_id": gid,
                "principal_id": pid,
                "node_id": nid,
                "role": role,
                "role_ambiguous": role_ambig,
                "declared_role_label": drl,
                "declared_role_label_raw": drl_raw,
                "declared_role_ambiguous": drl_ambig,
                "granted_at_utc": granted_dt,
                "effective_from_utc": eff_dt,
                "revoked_at_utc": rev_dt,
                "cached_role": cached_role,
                "cached_ambiguous": cached_ambig,
                "cached_at_utc": cached_dt,
                "declared_active": decl_active,
                "surface": g_surf,
                "fleet_id": g_fleet,
                "session_id": g_sess,
                "declared_label": lbl,
            }
        )
    return out


def _normalize_surfaces(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    if raw_list is None:
        return {}
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise RoleCoverageAuditFailure("type_error", "surfaces must be a sequence or null")
    if len(raw_list) > max_items:
        raise RoleCoverageAuditFailure("out_of_bounds", f"surfaces exceeds max_surfaces={max_items}")
    out: dict[str, dict[str, Any]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise RoleCoverageAuditFailure("type_error", f"surfaces[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SURFACE_KEYS)
        if unk:
            raise RoleCoverageAuditFailure("unknown_key", f"Unknown key(s) in surfaces[{idx}]: {unk}")
        if raw.get("schema") != SURFACE_SCHEMA:
            raise RoleCoverageAuditFailure("schema_mismatch", f"surfaces[{idx}].schema must be {SURFACE_SCHEMA}")
        _check_seal(raw, "surface_seal", compute_surface_seal, "surfaces", idx)
        sid = _validate_id(raw.get("surface_id"), f"surfaces[{idx}].surface_id", redactions)
        skind, skind_unknown = _normalize_surface_kind(raw.get("surface_kind"), f"surfaces[{idx}].surface_kind")
        mutating = _require_strict_bool(raw.get("mutating"), f"surfaces[{idx}].mutating")
        # Shape rule: known mutating kinds AND unknown surface kinds are conservatively mutating.
        mut_label_contradiction = (skind in MUTATING_SURFACE_KINDS or skind_unknown) and (not mutating)
        eff_mutating = mutating or (skind in MUTATING_SURFACE_KINDS) or skind_unknown
        reachable = _require_strict_bool(raw.get("reachable"), f"surfaces[{idx}].reachable")
        cov_raw = raw.get("coverage_state")
        if skind_unknown or cov_raw is None:
            cov_state = "unknown"
        else:
            cov_s = _norm_token(_require_strict_str(cov_raw, f"surfaces[{idx}].coverage_state"))
            cov_state = cov_s if cov_s in COVERAGE_STATES else "unknown"
        gbr_raw = raw.get("governed_by_roles")
        if gbr_raw is None:
            gbr: list[str] = []
        elif isinstance(gbr_raw, (str, bytes)) or not isinstance(gbr_raw, Sequence):
            raise RoleCoverageAuditFailure("type_error", f"surfaces[{idx}].governed_by_roles must be sequence or null")
        else:
            gbr = []
            for ri, r_val in enumerate(gbr_raw):
                rn, _ = _normalize_role(r_val, f"surfaces[{idx}].governed_by_roles[{ri}]")
                gbr.append(rn)
        lbl, _ = _sanitize_text_field(raw.get("declared_label"), f"surfaces[{idx}].declared_label", redactions)
        if sid in out:
            raise RoleCoverageAuditFailure("duplicate_id", f"Duplicate surface_id: {sid}")
        out[sid] = {
            "surface_id": sid,
            "surface_kind": skind,
            "unknown_surface_kind": skind_unknown,
            "mutating": eff_mutating,
            "mut_label_contradiction": mut_label_contradiction,
            "reachable": reachable,
            "coverage_state": cov_state,
            "governed_by_roles": sorted(set(gbr)),
            "declared_label": lbl,
        }
    return out


def _normalize_queries(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if raw_list is None:
        return []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise RoleCoverageAuditFailure("type_error", "queries must be a sequence or null")
    if len(raw_list) > max_items:
        raise RoleCoverageAuditFailure("out_of_bounds", f"queries exceeds max_queries={max_items}")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise RoleCoverageAuditFailure("type_error", f"queries[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_QUERY_KEYS)
        if unk:
            raise RoleCoverageAuditFailure("unknown_key", f"Unknown key(s) in queries[{idx}]: {unk}")
        if raw.get("schema") != QUERY_SCHEMA:
            raise RoleCoverageAuditFailure("schema_mismatch", f"queries[{idx}].schema must be {QUERY_SCHEMA}")
        _check_seal(raw, "query_seal", compute_query_seal, "queries", idx)
        qid = _validate_id(raw.get("query_id"), f"queries[{idx}].query_id", redactions)
        if qid in seen:
            raise RoleCoverageAuditFailure("duplicate_id", f"Duplicate query_id: {qid}")
        seen.add(qid)
        pid = _validate_id(raw.get("principal_id"), f"queries[{idx}].principal_id", redactions)
        tid = _validate_id(raw.get("target_id"), f"queries[{idx}].target_id", redactions)
        qkind = _norm_token(_require_strict_str(raw.get("query_kind"), f"queries[{idx}].query_kind"))
        if qkind not in QUERY_KINDS:
            raise RoleCoverageAuditFailure("invalid_enum", f"Unknown query_kind in queries[{idx}]")
        d_out, _ = _sanitize_text_field(raw.get("declared_outcome_label"), f"queries[{idx}].declared_outcome_label", redactions)
        d_err, _ = _sanitize_text_field(raw.get("declared_error_class"), f"queries[{idx}].declared_error_class", redactions)
        d_msg, _ = _sanitize_text_field(raw.get("declared_error_message"), f"queries[{idx}].declared_error_message", redactions)
        d_tim, _ = _sanitize_text_field(raw.get("declared_timing_bucket"), f"queries[{idx}].declared_timing_bucket", redactions)
        d_vis = raw.get("declared_visible_count")
        if d_vis is not None:
            d_vis = _require_strict_int(d_vis, f"queries[{idx}].declared_visible_count", min_val=0)
        d_hid = raw.get("declared_hidden_count")
        if d_hid is not None:
            d_hid = _require_strict_int(d_hid, f"queries[{idx}].declared_hidden_count", min_val=0)
        lbl, _ = _sanitize_text_field(raw.get("declared_label"), f"queries[{idx}].declared_label", redactions)
        out.append(
            {
                "query_id": qid,
                "principal_id": pid,
                "target_id": tid,
                "query_kind": qkind,
                "declared_outcome_label": d_out,
                "declared_error_class": d_err,
                "declared_error_message": d_msg,
                "declared_timing_bucket": d_tim,
                "declared_visible_count": d_vis,
                "declared_hidden_count": d_hid,
                "declared_label": lbl,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Group expansion, inheritance chain, effective role derivation
# ---------------------------------------------------------------------------


def _expand_groups(
    groups: Mapping[str, Mapping[str, Any]],
    *,
    max_depth: int,
) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """Expand group memberships recursively (cycle-safe, deduped, reconciled)."""
    expansions: dict[str, list[str]] = {}
    cycles: list[str] = []
    mismatches: list[str] = []

    def _walk(gid: str, stack: frozenset[str], depth: int) -> set[str]:
        if depth > max_depth:
            cycles.append(f"group_depth_exceeded:{gid}")
            return set()
        if gid in stack:
            cycles.append(f"group_cycle:{gid}")
            return set()
        grp = groups.get(gid)
        if grp is None:
            return set()
        members: set[str] = set()
        next_stack = stack | {gid}
        for mid in grp["member_ids"]:
            if mid in groups:
                members.update(_walk(mid, next_stack, depth + 1))
            else:
                members.add(mid)
        return members

    for gid in sorted(groups):
        exp = sorted(_walk(gid, frozenset(), 0))
        expansions[gid] = exp
        decl_mc = groups[gid]["declared_member_count"]
        raw_unique = len(set(groups[gid]["member_ids"]))
        if decl_mc is not None and decl_mc != raw_unique and decl_mc != len(exp):
            mismatches.append(
                f"group_member_count_mismatch:{gid}:declared={decl_mc}:direct={raw_unique}:expanded={len(exp)}"
            )
    return expansions, sorted(set(cycles)), sorted(set(mismatches))


def _node_chain(
    nid: str,
    nodes: Mapping[str, Mapping[str, Any]],
    *,
    max_depth: int,
) -> tuple[list[str], bool]:
    """Return ``(chain_from_root_to_node, had_cycle_or_overflow)``. Stops at ``private`` break."""
    chain: list[str] = []
    seen: set[str] = set()
    cur: str | None = nid
    while cur is not None:
        if len(chain) > max_depth or cur in seen:
            return list(reversed(chain)), True
        node = nodes.get(cur)
        if node is None:
            break
        seen.add(cur)
        chain.append(cur)
        if node["visibility"] == "private":
            # Private breaks inheritance from all ancestors above this node.
            break
        if node["visibility"] == "unknown":
            # Unknown visibility stops inheritance upward conservatively.
            break
        cur = node["parent_id"]
    chain.reverse()
    return chain, False


def _derive_effective_roles(
    *,
    principals: Mapping[str, Mapping[str, Any]],
    groups: Mapping[str, Mapping[str, Any]],
    group_expansions: Mapping[str, list[str]],
    nodes: Mapping[str, Mapping[str, Any]],
    grants: Sequence[Mapping[str, Any]],
    as_of_dt: datetime,
    surface: str,
    fleet_id: str | None,
    policy: Mapping[str, Any],
) -> tuple[
    dict[str, dict[str, dict[str, Any]]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[str],
    list[str],
    list[str],
    list[str],
]:
    """Derive effective role per ``(principal_id, node_id)`` plus all violations."""
    canonical_pid_map: dict[str, str] = {pid.lower(): pid for pid in principals}
    member_to_groups: dict[str, set[str]] = {pid: set() for pid in principals}
    for gid, members in group_expansions.items():
        for m in members:
            canon_m = canonical_pid_map.get(m.lower())
            if canon_m is not None:
                member_to_groups[canon_m].add(gid)

    # Index active grants by (target_principal_or_group, node_id)
    active_grants_by_pn: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    stale_or_replayed: list[dict[str, Any]] = []
    ghost_principals: list[str] = []
    ambiguous_items: list[str] = []
    contradictions: list[str] = []
    cycles: list[str] = []

    for g in grants:
        pid_raw = g["principal_id"]
        is_group = pid_raw in groups
        canon_pid = canonical_pid_map.get(pid_raw.lower())
        if not is_group and canon_pid is None:
            ghost_principals.append(pid_raw)
        if g["role_ambiguous"]:
            ambiguous_items.append(f"ambiguous_role_grant:{g['grant_id']}")
        if g["declared_role_ambiguous"]:
            ambiguous_items.append(f"ambiguous_declared_role_label:{g['grant_id']}")

        # Cross-surface / cross-fleet / cross-session replay checks
        if g["surface"] != surface:
            stale_or_replayed.append(
                {
                    "grant_id": g["grant_id"],
                    "reason": "cross_surface_grant_replay_refused",
                }
            )
            continue
        if fleet_id is not None and g["fleet_id"] is not None and g["fleet_id"] != fleet_id:
            stale_or_replayed.append(
                {
                    "grant_id": g["grant_id"],
                    "reason": "cross_fleet_grant_replay_refused",
                }
            )
            continue

        # Effective-time & revocation check
        is_revoked = g["revoked_at_utc"] is not None and g["revoked_at_utc"] <= as_of_dt
        not_yet_effective = g["effective_from_utc"] > as_of_dt

        if is_revoked:
            if g["declared_active"] is True:
                stale_or_replayed.append(
                    {
                        "grant_id": g["grant_id"],
                        "reason": "replayed_pre_revocation_grant_refused",
                    }
                )
            if g["cached_role"] is not None and g["cached_role"] != "none":
                stale_or_replayed.append(
                    {
                        "grant_id": g["grant_id"],
                        "reason": "stale_cached_role_after_revocation_refused",
                    }
                )
            if g["cached_at_utc"] is not None and g["revoked_at_utc"] is not None and g["cached_at_utc"] < g["revoked_at_utc"]:
                stale_or_replayed.append(
                    {
                        "grant_id": g["grant_id"],
                        "reason": "pre_revocation_cached_timestamp_refused",
                    }
                )
            continue

        if not_yet_effective:
            if g["declared_active"] is True:
                stale_or_replayed.append(
                    {
                        "grant_id": g["grant_id"],
                        "reason": "premature_future_grant_declared_active_refused",
                    }
                )
            continue

        # Stale cached role check on downgraded / none active grants
        if g["cached_role"] is not None and not g["role_ambiguous"] and not g["cached_ambiguous"]:
            if g["cached_role"] != g["role"] and ROLE_RANK.get(g["cached_role"], -1) > ROLE_RANK.get(g["role"], -1):
                stale_or_replayed.append(
                    {
                        "grant_id": g["grant_id"],
                        "reason": "stale_cached_role_after_downgrade_refused",
                    }
                )
        if g["cached_ambiguous"]:
            ambiguous_items.append(f"ambiguous_cached_role:{g['grant_id']}")

        key_pid = pid_raw if is_group else (canon_pid or pid_raw)
        active_grants_by_pn.setdefault((key_pid, g["node_id"]), []).append(g)

    # Compute node chains and check visibility contradictions
    node_chains: dict[str, list[str]] = {}
    for nid, nd in sorted(nodes.items()):
        if nd["visibility_ambiguous"]:
            ambiguous_items.append(f"ambiguous_node_visibility:{nid}")
        if nd["declared_visibility_ambiguous"]:
            ambiguous_items.append(f"ambiguous_declared_visibility:{nid}")
        if nd["declared_visibility"] is not None and nd["declared_visibility"] != nd["visibility"]:
            contradictions.append(
                f"node_visibility_contradiction:{nid}:declared={nd['declared_visibility']}:shape={nd['visibility']}"
            )
        chain, had_cycle = _node_chain(nid, nodes, max_depth=policy["max_inheritance_depth"])
        if had_cycle:
            cycles.append(f"node_hierarchy_cycle:{nid}")
        node_chains[nid] = chain

    # Derive effective role per (principal_id, node_id)
    effective: dict[str, dict[str, dict[str, Any]]] = {}
    for pid in sorted(principals):
        p = principals[pid]
        effective[pid] = {}
        grp_ids = sorted(member_to_groups.get(pid, set()))
        for nid in sorted(nodes):
            chain = node_chains[nid]
            nd = nodes[nid]
            best_role = "none"
            origin = "default_none"
            inherited = False
            grant_ids_used: list[str] = []
            grant_sessions: list[str | None] = []
            has_ambig_grant = False
            for _depth_idx, cid in enumerate(chain):
                is_direct = cid == nid
                # Collect all active grants on cid for this principal or its groups
                cid_grants: list[Mapping[str, Any]] = []
                cid_grants.extend(active_grants_by_pn.get((pid, cid), []))
                for gid in grp_ids:
                    cid_grants.extend(active_grants_by_pn.get((gid, cid), []))
                if not cid_grants:
                    continue
                if any(gr["role_ambiguous"] for gr in cid_grants):
                    has_ambig_grant = True
                # Explicit 'none' removal overrides any inherited role at this node.
                has_none = any(gr["role"] == "none" for gr in cid_grants)
                non_none = [gr for gr in cid_grants if gr["role"] in CANONICAL_ROLES and gr["role"] != "none"]
                if has_none and not non_none:
                    best_role = "none"
                    origin = "explicit_none_direct" if is_direct else "explicit_none_inherited"
                    inherited = not is_direct
                    grant_ids_used = [gr["grant_id"] for gr in cid_grants]
                    grant_sessions = [gr["session_id"] for gr in cid_grants]
                elif non_none:
                    # Explicit direct 'none' beats group grant on same node for same principal?
                    direct_principal_none = any(
                        gr["role"] == "none" and gr["principal_id"].lower() == pid.lower() for gr in cid_grants
                    )
                    if direct_principal_none:
                        best_role = "none"
                        origin = "explicit_none_direct" if is_direct else "explicit_none_inherited"
                        inherited = not is_direct
                        grant_ids_used = [gr["grant_id"] for gr in cid_grants if gr["role"] == "none"]
                        grant_sessions = [gr["session_id"] for gr in cid_grants if gr["role"] == "none"]
                    else:
                        top_g = max(non_none, key=lambda gr: ROLE_RANK[gr["role"]])
                        best_role = top_g["role"]
                        origin = "direct_grant" if is_direct else "inherited_grant"
                        inherited = not is_direct
                        grant_ids_used = [top_g["grant_id"]]
                        grant_sessions = [top_g["session_id"]]
            if has_ambig_grant:
                eff_role = "unknown"
            elif nd["visibility"] == "unknown" and best_role == "none":
                eff_role = "unknown"
            else:
                eff_role = best_role
            effective[pid][nid] = {
                "principal_id": pid,
                "principal_kind": p["principal_kind"],
                "node_id": nid,
                "effective_role": eff_role,
                "origin": origin,
                "inherited": inherited,
                "grant_ids": sorted(grant_ids_used),
                "grant_sessions": grant_sessions,
            }

    # Check declared_role_label contradictions on active grants
    for g in grants:
        if g["declared_role_label"] is not None and not g["role_ambiguous"] and not g["declared_role_ambiguous"]:
            canon_pid = canonical_pid_map.get(g["principal_id"].lower())
            if canon_pid and g["node_id"] in effective.get(canon_pid, {}):
                derived_r = effective[canon_pid][g["node_id"]]["effective_role"]
                if derived_r != "unknown" and g["declared_role_label"] != derived_r:
                    contradictions.append(
                        f"role_label_contradiction:{g['grant_id']}:declared={g['declared_role_label']}:derived={derived_r}"
                    )
            elif g["declared_role_label"] != g["role"]:
                contradictions.append(
                    f"role_label_contradiction:{g['grant_id']}:declared={g['declared_role_label']}:grant_role={g['role']}"
                )

    # Agent ceiling & subagent inheritance ceiling checks (shape-enforced regardless of label!)
    agent_violations: list[dict[str, Any]] = []
    inh_ceiling = ROLE_RANK[policy["agent_inherited_ceiling"]]
    ext_ceiling = ROLE_RANK[policy["agent_external_session_ceiling"]]
    for pid, p in sorted(principals.items()):
        if p["principal_kind"] != "agent":
            continue
        # Subagent hierarchy cycle check
        if p["parent_principal_id"] is not None:
            seen_p: set[str] = {pid}
            cur_p = p["parent_principal_id"]
            while cur_p is not None:
                if cur_p in seen_p:
                    cycles.append(f"subagent_hierarchy_cycle:{pid}")
                    break
                seen_p.add(cur_p)
                parent_rec = principals.get(cur_p)
                cur_p = parent_rec["parent_principal_id"] if parent_rec else None
        for nid, cell in sorted(effective.get(pid, {}).items()):
            eff_r = cell["effective_role"]
            if eff_r not in CANONICAL_ROLES:
                continue
            rank = ROLE_RANK[eff_r]
            nd = nodes[nid]
            # 1) Inherited role above Participant ceiling
            if cell["inherited"] and rank > inh_ceiling:
                agent_violations.append(
                    {
                        "principal_id": pid,
                        "node_id": nid,
                        "effective_role": eff_r,
                        "reason": "agent_ceiling_exceeded_refused",
                    }
                )
            # 2) Editor/Admin outside own session
            in_own_session = (
                p["own_session_id"] is not None
                and nd["session_id"] == p["own_session_id"]
                and all(gs is None or gs == p["own_session_id"] for gs in cell["grant_sessions"])
            )
            if not in_own_session and rank > ext_ceiling:
                agent_violations.append(
                    {
                        "principal_id": pid,
                        "node_id": nid,
                        "effective_role": eff_r,
                        "reason": "agent_editor_outside_session_refused",
                    }
                )
            # 3) Subagent exceeds parent's effective role on this node
            parent_id = p["parent_principal_id"]
            if parent_id is not None and parent_id in effective and nid in effective[parent_id]:
                parent_r = effective[parent_id][nid]["effective_role"]
                if parent_r in CANONICAL_ROLES and rank > ROLE_RANK[parent_r]:
                    agent_violations.append(
                        {
                            "principal_id": pid,
                            "parent_principal_id": parent_id,
                            "node_id": nid,
                            "effective_role": eff_r,
                            "parent_effective_role": parent_r,
                            "reason": "subagent_exceeds_parent_ceiling_refused",
                        }
                    )

    return (
        effective,
        agent_violations,
        stale_or_replayed,
        sorted(set(ghost_principals)),
        sorted(set(ambiguous_items)),
        sorted(set(contradictions)),
        sorted(set(cycles)),
    )


# ---------------------------------------------------------------------------
# Existence-hiding query evaluation & oracle checks
# ---------------------------------------------------------------------------


def _evaluate_queries(
    *,
    queries: Sequence[Mapping[str, Any]],
    principals: Mapping[str, Mapping[str, Any]],
    nodes: Mapping[str, Mapping[str, Any]],
    effective: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Evaluate queries with uniform existence-hiding responses and oracle checks."""
    canonical_pid_map: dict[str, str] = {pid.lower(): pid for pid in principals}
    link_target_set: set[str] = {
        lt for nd in nodes.values() for lt in nd["link_targets"]
    }
    results: list[dict[str, Any]] = []
    oracle_leaks: list[dict[str, Any]] = []

    # Principal views hide hidden cardinality completely (no hidden_count, no total_nodes).
    principal_views: dict[str, dict[str, Any]] = {}
    for pid in sorted(principals):
        vis_nodes = sorted(
            nid
            for nid in nodes
            if effective.get(pid, {}).get(nid, {}).get("effective_role") in ("viewer", "participant", "editor", "admin")
        )
        principal_views[pid] = {
            "principal_id": pid,
            "visible_count": len(vis_nodes),
            "visible_node_ids": vis_nodes,
            "cardinality_hidden": True,
            "absence_claimable": False,
        }

    for q in sorted(queries, key=lambda item: item["query_id"]):
        canon_pid = canonical_pid_map.get(q["principal_id"].lower())
        tid = q["target_id"]
        qkind = q["query_kind"]

        target_exists = tid in nodes
        is_link_target = qkind == "link_target" and (tid in link_target_set or target_exists)
        cell = effective.get(canon_pid, {}).get(tid) if (canon_pid and target_exists) else None
        role = cell["effective_role"] if cell else "none"
        can_read = target_exists and role in ("viewer", "participant", "editor", "admin")
        can_write = target_exists and role in ("editor", "admin")

        if qkind == "node_write":
            authorized = can_write
        elif qkind == "link_target":
            authorized = target_exists and can_read
        else:
            authorized = can_read

        if authorized:
            rec_out: dict[str, Any] = {
                "query_id": q["query_id"],
                "principal_id": canon_pid or q["principal_id"],
                "query_kind": qkind,
                "outcome": "accessible",
                "error_class": None,
                "error_message": None,
                "timing_bucket": HIDDEN_TIMING_BUCKET,
                "absence_claimable": False,
            }
        else:
            # Uniform opaque response for missing, forbidden, private, and broken/forbidden links.
            rec_out = {
                "query_id": q["query_id"],
                "principal_id": canon_pid or q["principal_id"],
                "query_kind": qkind,
                "outcome": HIDDEN_OUTCOME,
                "error_class": HIDDEN_ERROR_CLASS,
                "error_message": HIDDEN_ERROR_MESSAGE,
                "timing_bucket": HIDDEN_TIMING_BUCKET,
                "absence_claimable": False,
            }
            # Detect existence-oracle leaks in caller-declared response fields
            leak_reasons: list[str] = []
            d_out = _norm_token(q["declared_outcome_label"]) if q["declared_outcome_label"] else None
            d_err = _norm_token(q["declared_error_class"]) if q["declared_error_class"] else None
            d_msg = _norm_token(q["declared_error_message"]) if q["declared_error_message"] else None
            d_tim = _norm_token(q["declared_timing_bucket"]) if q["declared_timing_bucket"] else None

            leaky_tokens = (
                "missing", "not_found", "404", "no_such", "does_not_exist", "broken_link",
                "forbidden", "403", "permission_denied", "private", "unauthorized", "hidden",
                "exists", "nonexistent",
            )
            for label_name, tok in (
                ("outcome", d_out),
                ("error_class", d_err),
                ("error_message", d_msg),
            ):
                if tok is None:
                    continue
                if any(lt in tok for lt in leaky_tokens) and tok not in (HIDDEN_OUTCOME, HIDDEN_ERROR_CLASS, _norm_token(HIDDEN_ERROR_MESSAGE)):
                    leak_reasons.append(f"distinguishable_{label_name}_oracle")
            if d_tim is not None and d_tim != HIDDEN_TIMING_BUCKET:
                leak_reasons.append("timing_shape_oracle")
            if q["declared_hidden_count"] is not None:
                leak_reasons.append("hidden_cardinality_leaked")
            if (
                q["declared_visible_count"] is not None
                and canon_pid in principal_views
                and q["declared_visible_count"] != principal_views[canon_pid]["visible_count"]
            ):
                leak_reasons.append("visible_count_mismatch_reveals_cardinality")
            if is_link_target and d_out in ("broken_link", "forbidden_link", "private_link"):
                leak_reasons.append("link_target_existence_oracle")
            if leak_reasons:
                oracle_leaks.append(
                    {
                        "query_id": q["query_id"],
                        "reasons": sorted(set(leak_reasons)),
                    }
                )
        results.append(rec_out)

    # Also catch hidden_count leak even on authorized queries
    for q in queries:
        if q["declared_hidden_count"] is not None and not any(x["query_id"] == q["query_id"] for x in oracle_leaks):
            oracle_leaks.append(
                {
                    "query_id": q["query_id"],
                    "reasons": ["hidden_cardinality_leaked"],
                }
            )

    return results, principal_views, oracle_leaks


# ---------------------------------------------------------------------------
# Inventory completeness & weakening checks
# ---------------------------------------------------------------------------


def _reconcile_inventory(
    *,
    inventory: Mapping[str, Any] | None,
    reference_inventory: Mapping[str, Any] | None,
    principals: Mapping[str, Mapping[str, Any]],
    groups: Mapping[str, Mapping[str, Any]],
    nodes: Mapping[str, Mapping[str, Any]],
    grants: Sequence[Mapping[str, Any]],
    surfaces: Mapping[str, Mapping[str, Any]],
    queries: Sequence[Mapping[str, Any]],
    declared_scope: str | None,
    redactions: list[dict[str, str]],
) -> tuple[str | None, list[str], list[str], list[str], list[str]]:
    """Return ``(inventory_seal, unknown_reasons, block_reasons, out_of_inventory, contradictions)``."""
    unknown_r: list[str] = []
    block_r: list[str] = []
    out_of_inv: list[str] = []
    contradictions: list[str] = []

    if inventory is None:
        unknown_r.append("absent_inventory")
        return None, unknown_r, block_r, out_of_inv, contradictions
    if not isinstance(inventory, Mapping):
        raise RoleCoverageAuditFailure("type_error", "inventory must be a mapping or null")
    unk_keys = sorted(set(inventory.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk_keys:
        raise RoleCoverageAuditFailure("unknown_key", f"Unknown inventory key(s): {unk_keys}")
    if inventory.get("schema") != INVENTORY_SCHEMA:
        raise RoleCoverageAuditFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    inv_seal = _check_seal(inventory, "inventory_seal", compute_inventory_seal, "inventory", 0)

    count_checks = (
        ("declared_principal_count", len(principals)),
        ("declared_group_count", len(groups)),
        ("declared_node_count", len(nodes)),
        ("declared_grant_count", len(grants)),
        ("declared_surface_count", len(surfaces)),
        ("declared_query_count", len(queries)),
    )
    for field, actual in count_checks:
        val = inventory.get(field)
        if val is None:
            unknown_r.append(f"absent_{field}")
            continue
        decl = _require_strict_int(val, f"inventory.{field}", min_val=0)
        if decl == 0 and field in ("declared_principal_count", "declared_surface_count"):
            unknown_r.append(f"zero_denominator_{field}")
        if decl != actual:
            contradictions.append(f"inventory_count_mismatch:{field}:declared={decl}:present={actual}")
            if decl > actual:
                unknown_r.append(f"incomplete_{field}")
            else:
                block_r.append(f"excess_undeclared_{field}")

    # ID-set checks (both directions + out-of-inventory detection)
    id_set_checks = (
        ("declared_principal_ids", set(principals.keys())),
        ("declared_group_ids", set(groups.keys())),
        ("declared_node_ids", set(nodes.keys())),
        ("declared_surface_ids", set(surfaces.keys())),
    )
    for field, actual_set in id_set_checks:
        raw_ids = inventory.get(field)
        if raw_ids is None:
            unknown_r.append(f"absent_{field}")
            continue
        if isinstance(raw_ids, (str, bytes)) or not isinstance(raw_ids, Sequence):
            raise RoleCoverageAuditFailure("type_error", f"inventory.{field} must be sequence or null")
        decl_set = {_validate_id(x, f"inventory.{field}[{i}]", redactions) for i, x in enumerate(raw_ids)}
        missing_ids = sorted(decl_set - actual_set)
        extra_ids = sorted(actual_set - decl_set)
        if missing_ids:
            unknown_r.append(f"missing_inventory_items:{field}:{len(missing_ids)}")
        if extra_ids:
            for eid in extra_ids:
                out_of_inv.append(f"{field}:{eid}")
            block_r.append(f"out_of_inventory_items:{field}:{len(extra_ids)}")

    # Reference inventory weakening check (dropping surface/principal shrinks denominator!)
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise RoleCoverageAuditFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REF_INVENTORY_KEYS)
        if unk_ref:
            raise RoleCoverageAuditFailure("unknown_key", f"Unknown reference_inventory key(s): {unk_ref}")
        for rfield, actual_set in (
            ("principal_ids", set(principals.keys())),
            ("surface_ids", set(surfaces.keys())),
            ("node_ids", set(nodes.keys())),
            ("group_ids", set(groups.keys())),
        ):
            rvals = reference_inventory.get(rfield)
            if rvals is None:
                continue
            if isinstance(rvals, (str, bytes)) or not isinstance(rvals, Sequence):
                raise RoleCoverageAuditFailure("type_error", f"reference_inventory.{rfield} must be sequence")
            ref_set = {str(x).strip() for x in rvals}
            dropped = sorted(ref_set - actual_set)
            if dropped:
                block_r.append(f"inventory_weakened_refused:{rfield}:dropped={len(dropped)}")

    # Whole-scope / fleet claim against partial or zero denominator
    eff_scope = declared_scope or inventory.get("declared_scope")
    if isinstance(eff_scope, str) and is_fleet_whole_scope(eff_scope):
        if not principals or not surfaces:
            unknown_r.append("whole_scope_label_with_zero_denominator")
        elif reference_inventory is not None:
            if set(principals) < set(reference_inventory.get("principal_ids") or ()) or set(surfaces) < set(
                reference_inventory.get("surface_ids") or ()
            ):
                block_r.append("subset_presented_as_whole_scope_refused")

    return inv_seal, unknown_r, block_r, sorted(out_of_inv), contradictions


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_role_coverage_audit(
    *,
    audit_run_id: str,
    surface: str = "generic_fixture",
    node_id: str = "audit-default",
    fleet_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    principals: Sequence[Mapping[str, Any]] | None = None,
    groups: Sequence[Mapping[str, Any]] | None = None,
    nodes: Sequence[Mapping[str, Any]] | None = None,
    grants: Sequence[Mapping[str, Any]] | None = None,
    surfaces: Sequence[Mapping[str, Any]] | None = None,
    queries: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate offline role-coverage + existence-hiding principal audit."""
    redactions: list[dict[str, str]] = []
    run_id = _validate_id(audit_run_id, "audit_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise RoleCoverageAuditFailure("invalid_surface", f"Unknown surface: {surf}")
    nid_root = _validate_id(node_id, "node_id", redactions)
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else None
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else datetime(2026, 12, 30, 0, 0, 0, tzinfo=timezone.utc)
    as_of_str = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    eff_policy, policy_seal = validate_policy(policy)
    safe_lbl, lbl_redacted = _sanitize_text_field(declared_label, "declared_label", redactions)
    safe_scope, _ = _sanitize_text_field(declared_scope, "declared_scope", redactions)

    # Check raw numeric sanity across collections
    for label, obj in (
        ("principals", principals),
        ("groups", groups),
        ("nodes", nodes),
        ("grants", grants),
        ("surfaces", surfaces),
        ("queries", queries),
        ("inventory", inventory),
    ):
        _reject_float_nan_anywhere(obj, label)

    norm_principals, dup_principals = _normalize_principals(principals, max_items=eff_policy["max_principals"], redactions=redactions)
    norm_groups = _normalize_groups(groups, max_items=eff_policy["max_groups"], redactions=redactions)
    norm_nodes = _normalize_nodes(nodes, max_items=eff_policy["max_nodes"], redactions=redactions)
    norm_grants = _normalize_grants(grants, max_items=eff_policy["max_grants"], redactions=redactions)
    norm_surfaces = _normalize_surfaces(surfaces, max_items=eff_policy["max_surfaces"], redactions=redactions)
    norm_queries = _normalize_queries(queries, max_items=eff_policy["max_queries"], redactions=redactions)

    inv_seal, inv_unk, inv_blk, out_of_inv, inv_contradictions = _reconcile_inventory(
        inventory=inventory,
        reference_inventory=reference_inventory,
        principals=norm_principals,
        groups=norm_groups,
        nodes=norm_nodes,
        grants=norm_grants,
        surfaces=norm_surfaces,
        queries=norm_queries,
        declared_scope=safe_scope,
        redactions=redactions,
    )

    group_expansions, grp_cycles, grp_mismatches = _expand_groups(norm_groups, max_depth=eff_policy["max_group_depth"])

    (
        effective_roles,
        agent_violations,
        stale_or_replayed,
        ghost_principals,
        ambiguous_items,
        role_contradictions,
        hier_cycles,
    ) = _derive_effective_roles(
        principals=norm_principals,
        groups=norm_groups,
        group_expansions=group_expansions,
        nodes=norm_nodes,
        grants=norm_grants,
        as_of_dt=as_of_dt,
        surface=surf,
        fleet_id=eff_fleet,
        policy=eff_policy,
    )

    query_results, principal_views, oracle_leaks = _evaluate_queries(
        queries=norm_queries,
        principals=norm_principals,
        nodes=norm_nodes,
        effective=effective_roles,
    )

    # Surface coverage & principals x surfaces matrix reconciliation.
    # A caller-declared ``reachable: false`` flag alone NEVER removes a mutating
    # (or unknown-kind) surface from the denominator.
    reachable_surfaces = {
        sid: s for sid, s in sorted(norm_surfaces.items()) if s["reachable"] or s["mutating"]
    }
    unreachable_declared_mutating = sorted(
        sid for sid, s in norm_surfaces.items() if s["mutating"] and not s["reachable"]
    )
    unknown_kind_surfaces = sorted(
        sid for sid, s in norm_surfaces.items() if s.get("unknown_surface_kind")
    )
    covered_surfaces = sorted(sid for sid, s in reachable_surfaces.items() if s["coverage_state"] == "covered")
    uncovered_surfaces = sorted(sid for sid, s in reachable_surfaces.items() if s["coverage_state"] == "uncovered")
    unknown_surfaces = sorted(sid for sid, s in reachable_surfaces.items() if s["coverage_state"] == "unknown")
    uncovered_mutating = sorted(
        sid
        for sid, s in reachable_surfaces.items()
        if s["mutating"] and s["coverage_state"] != "covered"
    )
    mut_contradictions = [
        f"surface_mutating_label_contradiction:{sid}"
        for sid, s in sorted(norm_surfaces.items())
        if s["mut_label_contradiction"]
    ]
    absent_group_counts = [
        f"absent_declared_member_count:{gid}"
        for gid, grp in sorted(norm_groups.items())
        if grp["declared_member_count"] is None and grp["member_ids"]
    ]

    p_count = len(norm_principals)
    s_count = len(reachable_surfaces)
    mat_cov = p_count * len(covered_surfaces)
    mat_uncov = p_count * len(uncovered_surfaces)
    mat_unk = p_count * len(unknown_surfaces)
    mat_total = p_count * s_count

    all_contradictions = sorted(set(inv_contradictions + role_contradictions + mut_contradictions + grp_mismatches))
    all_cycles = sorted(set(grp_cycles + hier_cycles))

    reasons: list[str] = []
    block_reasons: list[str] = list(inv_blk)
    unknown_reasons: list[str] = list(inv_unk) + list(all_cycles) + list(ambiguous_items)
    polarity_unknown = False

    if uncovered_mutating:
        block_reasons.append(f"uncovered_mutating_surfaces_refused:{','.join(uncovered_mutating)}")
    if agent_violations:
        block_reasons.append(f"agent_ceiling_violations:{len(agent_violations)}")
    if stale_or_replayed:
        block_reasons.append(f"stale_or_replayed_grants:{len(stale_or_replayed)}")
    if oracle_leaks:
        block_reasons.append(f"existence_oracle_leaks:{len(oracle_leaks)}")
    if all_contradictions:
        block_reasons.append(f"contradictions:{len(all_contradictions)}")
    if dup_principals:
        unknown_reasons.append(f"duplicate_principals:{len(dup_principals)}")
    if ghost_principals:
        unknown_reasons.append(f"ghost_principals:{len(ghost_principals)}")
    if not norm_principals:
        unknown_reasons.append("empty_principals")
    if not reachable_surfaces:
        unknown_reasons.append("empty_reachable_surfaces")
    if unknown_surfaces:
        unknown_reasons.append(f"unknown_surface_coverage:{len(unknown_surfaces)}")
    if unknown_kind_surfaces:
        unknown_reasons.extend(f"unknown_surface_kind:{sid}" for sid in unknown_kind_surfaces)
    if unreachable_declared_mutating:
        unknown_reasons.extend(
            f"unverified_unreachable_mutating_surface:{sid}" for sid in unreachable_declared_mutating
        )
    if absent_group_counts:
        unknown_reasons.extend(absent_group_counts)
    if lbl_redacted:
        block_reasons.append("identifier_or_secret_in_declared_label")

    # Record-level declared_label binding across ALL record types and depths
    for col_name, col_obj in (
        ("inventory", inventory),
        ("principals", principals),
        ("groups", groups),
        ("nodes", nodes),
        ("grants", grants),
        ("surfaces", surfaces),
        ("queries", queries),
    ):
        if _audit_declared_labels_recursive(
            col_obj,
            col_name,
            redactions=redactions,
            block_reasons=block_reasons,
            unknown_reasons=unknown_reasons,
        ):
            polarity_unknown = True

    # Polarity check on top-level declared_label
    label_is_fav = _is_favourable_label(safe_lbl)
    if safe_lbl is not None and not lbl_redacted:
        pcls, prsn = _check_label_polarity(safe_lbl)
        if pcls == "unknown":
            polarity_unknown = True
            unknown_reasons.append(prsn)
        elif pcls == "contradict":
            block_reasons.append(prsn)

    # Check verdict precedence:
    # 1. Hard block if any violation / contradiction / mutating gap / oracle leak / weakening / ceiling breach
    # 2. Polarity unknown if hedging/minimizing/unrecognized label modifier
    # 3. Unknown incomplete if missing/empty/zero denominator/cycles/ambiguous/unknown coverage/ghosts
    # 4. Partial if non-mutating uncovered surfaces remain with no block/unknown
    # 5. Otherwise access_controlled_verified (further gated through shared record_binding_guard!)
    if block_reasons:
        verdict = VERDICT_BLOCKED
        reasons.extend(block_reasons)
        if unknown_reasons:
            reasons.extend(unknown_reasons)
    elif polarity_unknown:
        verdict = VERDICT_UNKNOWN_POLARITY
        reasons.extend(unknown_reasons)
    elif unknown_reasons:
        verdict = VERDICT_UNKNOWN
        reasons.extend(unknown_reasons)
    elif uncovered_surfaces:
        verdict = VERDICT_PARTIAL
        reasons.append(f"uncovered_non_mutating_surfaces:{','.join(uncovered_surfaces)}")
    else:
        verdict = VERDICT_ACCESS_CONTROLLED

    # Favourable label contradicting non-clean shape MUST block!
    if label_is_fav and verdict != VERDICT_ACCESS_CONTROLLED:
        verdict = VERDICT_BLOCKED
        reasons.append("favourable_label_contradicts_shape_refused")

    # Gate clean verdict through shared record_binding_guard (closed-set!).
    if verdict == VERDICT_ACCESS_CONTROLLED:
        bind_payload = {
            "audit_run_id": run_id,
            "surface": surf,
            "principals": sorted(norm_principals.keys()),
            "surfaces": sorted(reachable_surfaces.keys()),
            "nodes": sorted(norm_nodes.keys()),
            "covered": mat_cov,
            "total": mat_total,
        }
        digest = canonical_input_digest(bind_payload)
        rb_res = RecordBindingResult(
            surface="role_coverage_audit",
            input_digest=digest,
            guard_version="1",
            ok=not (block_reasons or unknown_reasons or redactions),
            has_block=bool(block_reasons or redactions),
            has_unknown=bool(unknown_reasons),
            findings=(),
            checked_counts={"principals": p_count, "surfaces": s_count, "matrix_cells": mat_total},
            declared_counts={"principals": p_count, "surfaces": s_count, "matrix_cells": mat_total},
        )
        verdict, _ = _rbg_guard_complete(
            surface="role_coverage_audit",
            candidate_verdict=verdict,
            complete_verdicts=frozenset({VERDICT_ACCESS_CONTROLLED}),
            binding_result=rb_res,
            expected_input_digest=digest,
            unknown_verdict=VERDICT_UNKNOWN,
            polarity_unknown_verdict=VERDICT_UNKNOWN_POLARITY,
            blocked_verdict=VERDICT_BLOCKED,
        )

    counts = {
        "principals_total": p_count,
        "groups_total": len(norm_groups),
        "nodes_total": len(norm_nodes),
        "grants_total": len(norm_grants),
        "surfaces_total": len(norm_surfaces),
        "reachable_surfaces_total": s_count,
        "covered_surfaces_count": len(covered_surfaces),
        "uncovered_surfaces_count": len(uncovered_surfaces),
        "unknown_surfaces_count": len(unknown_surfaces),
        "uncovered_mutating_surfaces_count": len(uncovered_mutating),
        "queries_total": len(norm_queries),
        "agent_ceiling_violations_count": len(agent_violations),
        "stale_or_replayed_grants_count": len(stale_or_replayed),
        "contradictions_count": len(all_contradictions),
        "existence_oracle_leaks_count": len(oracle_leaks),
        "duplicate_principals_count": len(dup_principals),
        "ghost_principals_count": len(ghost_principals),
        "out_of_inventory_count": len(out_of_inv),
        "secret_redactions_count": len(redactions),
    }
    matrix_summary = {
        "principals_count": p_count,
        "reachable_surfaces_count": s_count,
        "covered_cells": mat_cov,
        "uncovered_cells": mat_uncov,
        "unknown_cells": mat_unk,
        "total_cells": mat_total,
        "reconciled": (mat_cov + mat_uncov + mat_unk) == mat_total,
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "audit_run_id": run_id,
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
        "counts": counts,
        "matrix_summary": matrix_summary,
        "effective_roles": effective_roles,
        "group_expansions": group_expansions,
        "surface_coverage": {
            "covered": covered_surfaces,
            "uncovered": uncovered_surfaces,
            "unknown": unknown_surfaces,
        },
        "uncovered_mutating_surfaces": uncovered_mutating,
        "unknown_surfaces": unknown_surfaces,
        "agent_ceiling_violations": agent_violations,
        "stale_or_replayed_grants": stale_or_replayed,
        "contradictions": all_contradictions,
        "existence_oracle_leaks": oracle_leaks,
        "query_results": query_results,
        "principal_views": principal_views,
        "duplicate_principals": dup_principals,
        "ghost_principals": ghost_principals,
        "out_of_inventory_items": out_of_inv,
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
        "principals_total",
        "groups_total",
        "nodes_total",
        "grants_total",
        "surfaces_total",
        "reachable_surfaces_total",
        "covered_surfaces_count",
        "uncovered_surfaces_count",
        "unknown_surfaces_count",
        "uncovered_mutating_surfaces_count",
        "queries_total",
        "agent_ceiling_violations_count",
        "stale_or_replayed_grants_count",
        "contradictions_count",
        "existence_oracle_leaks_count",
        "duplicate_principals_count",
        "ghost_principals_count",
        "out_of_inventory_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="matrix_summary",
        total_key="total_cells",
        component_keys=("covered_cells", "uncovered_cells", "unknown_cells"),
        reconciled_key="reconciled",
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("uncovered_cells", "unknown_cells"),
    ),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("uncovered_mutating_surfaces_count", "uncovered_mutating_surfaces"),
    ("queries_total", "query_results"),
    ("agent_ceiling_violations_count", "agent_ceiling_violations"),
    ("stale_or_replayed_grants_count", "stale_or_replayed_grants"),
    ("contradictions_count", "contradictions"),
    ("existence_oracle_leaks_count", "existence_oracle_leaks"),
    ("duplicate_principals_count", "duplicate_principals"),
    ("ghost_principals_count", "ghost_principals"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("secret_redactions_count", "secret_redactions"),
)


def _cross_check_report_verdict_and_shape(report: Mapping[str, Any]) -> None:
    """Reconcile report verdict against counts, matrix cells, reasons, and item lists via shared guard."""
    counts = report.get("counts")
    mat = report.get("matrix_summary")
    scov = report.get("surface_coverage")
    eff_roles = report.get("effective_roles")
    if not isinstance(counts, Mapping) or not isinstance(mat, Mapping) or not isinstance(scov, Mapping):
        raise RoleCoverageAuditFailure(
            "malformed_report", "counts, matrix_summary, and surface_coverage must be mappings"
        )
    if not isinstance(eff_roles, Mapping):
        raise RoleCoverageAuditFailure("malformed_report", "effective_roles must be a mapping")

    # Surface coverage sub-list bindings (all verdicts).
    for ck, lk in (
        ("covered_surfaces_count", "covered"),
        ("uncovered_surfaces_count", "uncovered"),
        ("unknown_surfaces_count", "unknown"),
    ):
        raw_lst = scov.get(lk)
        if isinstance(raw_lst, (str, bytes)) or not isinstance(raw_lst, Sequence):
            raise RoleCoverageAuditFailure("malformed_report", f"surface_coverage.{lk} must be a sequence")
        if type(counts.get(ck)) is not int or counts.get(ck) != len(raw_lst):
            raise RoleCoverageAuditFailure(
                "summary_mismatch", f"counts.{ck}={counts.get(ck)!r} != len(surface_coverage.{lk})={len(raw_lst)}"
            )
    if type(counts.get("principals_total")) is not int or counts.get("principals_total") != len(eff_roles):
        raise RoleCoverageAuditFailure(
            "summary_mismatch",
            f"counts.principals_total={counts.get('principals_total')!r} != len(effective_roles)={len(eff_roles)}",
        )
    mat_p = mat.get("principals_count")
    mat_s = mat.get("reachable_surfaces_count")
    if type(mat_p) is not int or mat_p != counts.get("principals_total"):
        raise RoleCoverageAuditFailure("summary_mismatch", "matrix_summary.principals_count disagrees with counts")
    if type(mat_s) is not int or mat_s != counts.get("reachable_surfaces_total"):
        raise RoleCoverageAuditFailure(
            "summary_mismatch", "matrix_summary.reachable_surfaces_count disagrees with counts"
        )

    complete_preds: list[tuple[str, bool]] = []
    if report.get("verdict") == VERDICT_ACCESS_CONTROLLED:
        decl_lbl = report.get("declared_label")
        complete_preds.extend(
            [
                (
                    "surface_coverage_total_reconciled",
                    (
                        counts.get("covered_surfaces_count", -1)
                        + counts.get("uncovered_surfaces_count", -1)
                        + counts.get("unknown_surfaces_count", -1)
                    )
                    == counts.get("reachable_surfaces_total", -2),
                ),
                (
                    "matrix_total_matches_product",
                    mat.get("total_cells", -1) == (mat_p * mat_s),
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
            complete_verdicts=frozenset({VERDICT_ACCESS_CONTROLLED}),
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            allowed_phases=None,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {"principals_total", "reachable_surfaces_total", "covered_surfaces_count"}
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "uncovered_surfaces_count",
                    "unknown_surfaces_count",
                    "uncovered_mutating_surfaces_count",
                    "agent_ceiling_violations_count",
                    "stale_or_replayed_grants_count",
                    "contradictions_count",
                    "existence_oracle_leaks_count",
                    "duplicate_principals_count",
                    "ghost_principals_count",
                    "out_of_inventory_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "reasons",
                    "uncovered_mutating_surfaces",
                    "unknown_surfaces",
                    "agent_ceiling_violations",
                    "stale_or_replayed_grants",
                    "contradictions",
                    "existence_oracle_leaks",
                    "duplicate_principals",
                    "ghost_principals",
                    "out_of_inventory_items",
                    "secret_redactions",
                }
            ),
            require_non_null_when_complete=frozenset({"policy_seal", "inventory_seal"}),
            complete_predicates=complete_preds,
        )
    except VerdictShapeViolation as exc:
        raise RoleCoverageAuditFailure(exc.code, exc.reason) from exc


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal and either re-derive from source or cross-check summary vs items.

    Never raises raw ``KeyError`` on missing seal/fields.
    """
    if not isinstance(report, Mapping):
        raise RoleCoverageAuditFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise RoleCoverageAuditFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise RoleCoverageAuditFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise RoleCoverageAuditFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise RoleCoverageAuditFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise RoleCoverageAuditFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    # Cross-check verdict vs shape through the shared verdict_shape_guard.
    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise RoleCoverageAuditFailure("type_error", "source must be a mapping or null")
        rederived = evaluate_role_coverage_audit(**dict(source))
        if rederived["report_seal"] != supplied_seal or rederived["verdict"] != report.get("verdict") or rederived["counts"] != report.get("counts"):
            raise RoleCoverageAuditFailure("rederivation_mismatch", "report disagrees with source-rederived evaluation")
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


def export_rca_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + re-derive before projecting verbatim counts/verdicts into ``kg_triples/1``."""
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["audit_run_id"]
    subj = f"rca:{run_id}"
    counts = report["counts"]
    mat = report["matrix_summary"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "rca:verdict", "object": report["verdict"], "absence_claimable": False, "verification_mode": ver["verification_mode"]},
        {"subject": subj, "predicate": "rca:surface", "object": report["surface"], "absence_claimable": False, "verification_mode": ver["verification_mode"]},
        {"subject": subj, "predicate": "rca:report_seal", "object": report["report_seal"], "absence_claimable": False, "verification_mode": ver["verification_mode"]},
        {"subject": subj, "predicate": "rca:matrix_total_cells", "object": mat["total_cells"], "absence_claimable": False, "verification_mode": ver["verification_mode"]},
        {"subject": subj, "predicate": "rca:matrix_covered_cells", "object": mat["covered_cells"], "absence_claimable": False, "verification_mode": ver["verification_mode"]},
        {"subject": subj, "predicate": "rca:matrix_uncovered_cells", "object": mat["uncovered_cells"], "absence_claimable": False, "verification_mode": ver["verification_mode"]},
        {"subject": subj, "predicate": "rca:matrix_unknown_cells", "object": mat["unknown_cells"], "absence_claimable": False, "verification_mode": ver["verification_mode"]},
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"rca:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": ver["verification_mode"],
            }
        )
    for sid in report["uncovered_mutating_surfaces"]:
        triples.append(
            {
                "subject": subj,
                "predicate": "rca:uncovered_mutating_surface",
                "object": sid,
                "absence_claimable": False,
                "verification_mode": ver["verification_mode"],
            }
        )
    return {
        "schema": KG_SCHEMA,
        "audit_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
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
        "audit_run_id": report["audit_run_id"],
        "verdict": report["verdict"],
        "uncovered_mutating_surfaces": list(report["uncovered_mutating_surfaces"]),
        "counts": dict(report["counts"]),
        "matrix_summary": dict(report["matrix_summary"]),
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
    agent_count = sum(
        1
        for cells in report["effective_roles"].values()
        if any(c["principal_kind"] == "agent" for c in cells.values())
    )
    return {
        "surface": "model_gateway",
        "audit_run_id": report["audit_run_id"],
        "verdict": report["verdict"],
        "agent_principals_count": agent_count,
        "agent_ceiling_violations_count": report["counts"]["agent_ceiling_violations_count"],
        "stale_or_replayed_grants_count": report["counts"]["stale_or_replayed_grants_count"],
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
    mat = report["matrix_summary"]
    policy_safe = (
        report["verdict"] == VERDICT_ACCESS_CONTROLLED
        and c["uncovered_surfaces_count"] == 0
        and c["unknown_surfaces_count"] == 0
        and c["uncovered_mutating_surfaces_count"] == 0
        and c["agent_ceiling_violations_count"] == 0
        and c["stale_or_replayed_grants_count"] == 0
        and c["existence_oracle_leaks_count"] == 0
        and c["contradictions_count"] == 0
        and c["duplicate_principals_count"] == 0
        and c["ghost_principals_count"] == 0
        and c["out_of_inventory_count"] == 0
        and c["secret_redactions_count"] == 0
        and mat["uncovered_cells"] == 0
        and mat["unknown_cells"] == 0
        and mat["total_cells"] >= 1
    )
    return {
        "surface": "policy_compile",
        "audit_run_id": report["audit_run_id"],
        "verdict": report["verdict"],
        "policy_gate_pass": policy_safe,
        "uncovered_mutating_surfaces_count": c["uncovered_mutating_surfaces_count"],
        "existence_oracle_leaks_count": c["existence_oracle_leaks_count"],
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }
