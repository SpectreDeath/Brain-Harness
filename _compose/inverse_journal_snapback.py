"""Pure-stdlib per-step inverse journal + snap-back verifier (Trend3 #6).

Concept mined from bungee (sherwinvishesh/bungee, Apache-2.0, early) —
concept only, no code or text copied, product not adopted: journal each step's
inverse BEFORE acting so a job can snap back to any earlier step; irreversible
actions always ask first; accessibility-tree first, screenshot only when
sparse. Offline records/fixtures only — live desktop UI, network action, shell,
and process surfaces are parked pending a separate bounds decision and
explicitly de-scoped.

Key invariants (a restored verdict is a denominator claim):
- **Journal denominator**: declared / journaled_pre_exec /
  executed_without_pre_journal / not_executed / unknown reconciled both
  directions against per-step records. Ordering derived from sequence integers
  and ISO-8601 UTC timestamps by value, never list position. Step without a
  proven pre-execution journaled inverse caps verdict partial and blocks
  snap-back claim for that step. Zero steps under any scope label = unknown,
  never vacuously complete.
- **Inverse completeness**: every executed step has exactly one bound inverse;
  duplicate / orphan / ghost inverses are named cells, never dropped or deduped
  silently. Cross-record binding verifies step <-> journal <-> inverse in both
  directions, target match, and scope containment (inverse widening scope
  beyond its owning step is blocked). Inverse recorded after execution is never
  a pre-journaled inverse, whatever its label.
- **Irreversible shape & consent**: send/pay/publish/delete and held-out
  synonyms require consent regardless of label — reversibility derived by shape
  through a closed set, unknown reversibility = irreversible until proven.
  Consent binds to one exact step (ghost/blanket/cross-step/post-exec consent
  never covers). Irreversible step executed without bound consent blocks, never
  partial-complete.
- **Snap-back denominator**: steps reverted/failed/partial/not_reverted/
  invalid/unknown reconciled in reverse execution order against per-step revert
  records. Partial revert never restored-complete. Revert of unexecuted step,
  double-revert, contradictory revert outcomes, and out-of-order revert are
  named cells. Snap-back target binds to the journal (ghost/alias-unresolved
  target = unknown). Restored state digest reconciles against pre-step digest
  where declared.
- **Observation denominator**: accessibility/control inventory declared with
  coverage count; sparse/missing controls = unknown, screenshot fallback named
  with cost, absent control never absent-action. Observations bind cross-record
  to their step and target.
- **Journal replay & inventory weakening**: stale/cross-session/cross-run/
  cross-fleet/cross-surface records rejected (same label, different digest =
  stale). Dropping unjournaled steps, failed reverts, irreversible steps, or
  sparse observations to shrink denominators is blocked.
- **Policy floors, strict types, secrets**: unknown keys block at every level;
  null policy = declared bounded defaults; no floats, bool-as-int, NaN/Infinity,
  or huge ints. Secret/identifier shapes masked on every surface; redaction
  alone never passes — secret-shaped label demotes verdict.
- **Seals & shared verdict-vs-shape guard**: unkeyed SHA-256 tamper-evident
  checksums (NOT keyed signatures). Every export and projection surface routes
  through ``_compose.verdict_shape_guard.check_verdict_shape``.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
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

POLICY_SCHEMA = "compose_core.ijs_policy/1"
INVENTORY_SCHEMA = "compose_core.ijs_inventory/1"
STEP_SCHEMA = "compose_core.ijs_step/1"
JOURNAL_SCHEMA = "compose_core.ijs_journal/1"
INVERSE_SCHEMA = "compose_core.ijs_inverse/1"
CONSENT_SCHEMA = "compose_core.ijs_consent/1"
REVERT_SCHEMA = "compose_core.ijs_revert/1"
OBSERVATION_SCHEMA = "compose_core.ijs_observation/1"
REPORT_SCHEMA = "compose_core.ijs_report/1"
KG_SCHEMA = "compose_core.ijs_kg_triples/1"

POLICY_SEAL_PREFIX = "ijspl:"
INVENTORY_SEAL_PREFIX = "ijsinv:"
STEP_SEAL_PREFIX = "ijsstp:"
JOURNAL_SEAL_PREFIX = "ijsjrn:"
INVERSE_SEAL_PREFIX = "ijsiv:"
CONSENT_SEAL_PREFIX = "ijscns:"
REVERT_SEAL_PREFIX = "ijsrvt:"
OBSERVATION_SEAL_PREFIX = "ijsobs:"
REPORT_SEAL_PREFIX = "ijsrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_desktop_ui",
    "live_network_action",
    "live_shell_runner",
    "live_process_inspector",
)

VERDICT_RESTORED_COMPLETE = "restored_complete_verified"
VERDICT_PARTIAL = "partial"
VERDICT_UNKNOWN = "unknown"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"
VERDICT_BLOCKED = "blocked"

ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {VERDICT_RESTORED_COMPLETE, VERDICT_PARTIAL, VERDICT_UNKNOWN, VERDICT_UNKNOWN_POLARITY, VERDICT_BLOCKED}
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_RESTORED_COMPLETE})
ALLOWED_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "unknown", "blocked"})
COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {
    VERDICT_RESTORED_COMPLETE: frozenset({"reconciled"})
}

DECLARED_SCOPES: frozenset[str] = frozenset(
    {"whole_run", "full_run", "bounded_run", "partial_run", "subset", "unknown"}
)
_WHOLE_SCOPES: frozenset[str] = frozenset({"whole_run", "full_run"})
_DECLARED_SCOPE_ALIASES: dict[str, str] = {
    "whole_run": "whole_run",
    "wholerun": "whole_run",
    "full_run": "full_run",
    "fullrun": "full_run",
    "entire_run": "whole_run",
    "entirerun": "whole_run",
    "all_steps": "whole_run",
    "allsteps": "whole_run",
    "whole_fleet": "whole_run",
    "wholefleet": "whole_run",
    "full_fleet": "whole_run",
    "fullfleet": "whole_run",
    "whole_surface": "whole_run",
    "wholesurface": "whole_run",
    "full_surface": "whole_run",
    "fullsurface": "whole_run",
    "bounded_run": "bounded_run",
    "bounded_case": "bounded_run",
    "partial_run": "partial_run",
    "partial_view": "partial_run",
    "subset": "subset",
    "unknown": "unknown",
}

SCOPE_LEVEL_RANK: dict[str, int] = {
    "single_field": 1,
    "single_record": 2,
    "single_step": 3,
    "multi_step": 4,
    "whole_run": 5,
    "fleet_wide": 6,
    "unknown": 99,
}
SCOPE_LEVELS: frozenset[str] = frozenset(SCOPE_LEVEL_RANK.keys())
_SCOPE_LEVEL_ALIASES: dict[str, str] = {
    "single_field": "single_field",
    "field": "single_field",
    "single_record": "single_record",
    "record": "single_record",
    "single_step": "single_step",
    "step": "single_step",
    "multi_step": "multi_step",
    "whole_run": "whole_run",
    "fleet_wide": "fleet_wide",
    "unknown": "unknown",
}

REVERSIBLE_ACTION_KINDS: frozenset[str] = frozenset(
    {"edit_draft", "set_local_field", "toggle_flag", "stage_item", "create_temp", "read_only"}
)
# Closed vocabulary of verb tokens permitted for reversible actions.
# Any verb containing a token outside this closed set (even if absent from
# _IRREVERSIBLE_VERB_TOKENS) is treated as unknown_irreversible and requires
# step-bound consent.
_REVERSIBLE_VERB_TOKENS: frozenset[str] = frozenset(
    {
        "edit", "update", "draft", "set", "local", "field", "toggle", "flag",
        "stage", "item", "create", "temp", "read", "only", "view", "get",
        "list", "inspect", "noop", "check", "format", "rename", "copy",
        "buffer", "cache", "preview", "val", "value", "prop", "attr", "note",
    }
)
_WILDCARD_SCOPE_TOKENS: frozenset[str] = frozenset(
    {"*", "**", "all", "any", "everything", "global", "whole", "entire", "fleet", "universe"}
)
IRREVERSIBLE_ACTION_KINDS: frozenset[str] = frozenset(
    {
        "send",
        "pay",
        "publish",
        "delete",
        "transfer",
        "dispatch",
        "submit",
        "broadcast",
        "charge",
        "wire",
        "post",
        "email",
        "drop",
        "purge",
        "erase",
        "destroy",
        "revoke",
        "terminate",
        "notify",
        "ship",
        "deploy",
        "release",
        "commit_external",
        "refund",
        "grant_access",
    }
)
ACTION_KINDS: frozenset[str] = REVERSIBLE_ACTION_KINDS | IRREVERSIBLE_ACTION_KINDS | frozenset({"unknown"})
_ACTION_KIND_ALIASES: dict[str, str] = {
    **{k: k for k in REVERSIBLE_ACTION_KINDS},
    **{k: k for k in IRREVERSIBLE_ACTION_KINDS},
    "update_draft": "edit_draft",
    "set_field": "set_local_field",
    "stage": "stage_item",
    "read": "read_only",
    "remove": "delete",
    "unlink": "delete",
    "wipe": "purge",
    "emit_external": "commit_external",
    "invoice_charge": "charge",
    "send_email": "email",
    "send_message": "send",
    "make_payment": "pay",
    "wire_transfer": "wire",
    "post_public": "publish",
    "unknown": "unknown",
}

# Verb-token patterns indicating irreversible external/destructive effects even
# when hidden inside a composite action_verb or action_kind label.
_IRREVERSIBLE_VERB_TOKENS: frozenset[str] = frozenset(
    {
        "send", "sent", "pay", "paid", "payment", "publish", "published",
        "delete", "deleted", "del", "transfer", "dispatch", "submit",
        "broadcast", "charge", "charged", "wire", "post", "email", "mail",
        "drop", "purge", "erase", "destroy", "revoke", "terminate", "notify",
        "ship", "deploy", "release", "refund", "debit", "payout", "execute",
        "rm", "rmdir", "truncate", "wipe", "shred", "nuke", "bill", "invoice",
    }
)

REVERSIBILITY_CLASSES: frozenset[str] = frozenset({"reversible", "irreversible", "unknown"})
_REVERSIBILITY_ALIASES: dict[str, str] = {
    "reversible": "reversible",
    "undoable": "reversible",
    "safe_revert": "reversible",
    "irreversible": "irreversible",
    "non_reversible": "irreversible",
    "nonreversible": "irreversible",
    "destructive": "irreversible",
    "external_commit": "irreversible",
    "unknown": "unknown",
}

INVERSE_KINDS: frozenset[str] = frozenset(
    {"restore_field", "restore_record", "delete_temp", "unstage", "noop_read", "compensate", "unknown"}
)
_INVERSE_KIND_ALIASES: dict[str, str] = {
    "restore_field": "restore_field",
    "restore_record": "restore_record",
    "delete_temp": "delete_temp",
    "unstage": "unstage",
    "noop_read": "noop_read",
    "compensate": "compensate",
    "rollback": "restore_record",
    "undo": "restore_record",
    "unknown": "unknown",
}

REVERT_OUTCOMES: frozenset[str] = frozenset(
    {"reverted", "partial_revert", "failed", "not_reverted", "unknown"}
)
_REVERT_OUTCOME_ALIASES: dict[str, str] = {
    "reverted": "reverted",
    "restored": "reverted",
    "complete": "reverted",
    "undone": "reverted",
    "partial_revert": "partial_revert",
    "partial": "partial_revert",
    "failed": "failed",
    "error": "failed",
    "not_reverted": "not_reverted",
    "skipped": "not_reverted",
    "pending": "not_reverted",
    "unknown": "unknown",
}

OBSERVATION_KINDS: frozenset[str] = frozenset(
    {"accessibility_tree", "screenshot_fallback", "combined", "unknown"}
)
_OBS_KIND_ALIASES: dict[str, str] = {
    "accessibility_tree": "accessibility_tree",
    "a11y_tree": "accessibility_tree",
    "a11y": "accessibility_tree",
    "ax_tree": "accessibility_tree",
    "screenshot_fallback": "screenshot_fallback",
    "screenshot": "screenshot_fallback",
    "combined": "combined",
    "unknown": "unknown",
}

_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)"
    r"(?:run|runs|step|steps|journal|inverse|revert|snapback|fleet|surface|surfaces|scope|universe|inv|inventory|suite|workflow)?"
    r"(?:view|scope|set|list|inv|inventory)?$"
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")

_HARD_MAX_ITEMS = 100_000
_MAX_SAFE_INT = 10**18
_MAX_SCREENSHOT_COST_HARD = 10_000
_MAX_COVERAGE_DEN_HARD = 10_000

_IJS_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "inverse", "journal", "journaled", "snapback", "snap", "back",
        "step", "steps", "revert", "reverted", "restored", "restore",
        "consent", "consented", "reversible", "irreversible", "pre",
        "exec", "executed", "execution", "accessibility", "tree",
        "control", "controls", "screenshot", "fallback", "clean",
        "verified", "complete", "run", "bounded", "whole", "reconciled",
        "digest", "bound", "coverage", "policy", "portal", "hub",
        "model", "gateway", "compile", "fixture", "case", "action",
        "state", "seal", "sealed", "record", "records", "target",
    }
)

_IJS_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "not", "no", "never", "none", "un", "non", "without", "absent",
        "effectively", "mostly", "nearly", "almost", "roughly", "approx",
        "approximately", "partially", "partial", "maybe", "perhaps", "likely",
        "supposedly", "allegedly", "assumed", "presumed", "near",
        "barely", "marginally", "quasi", "pseudo", "virtually", "essentially",
        "practically", "ostensibly", "tentatively", "provisionally", "pending",
        "todo", "tbd", "skip", "skipped", "ignored", "bypass", "bypassed",
        "unverified", "unrestored", "unjournaled", "unconsented", "failed",
        "broken", "incomplete", "dirty", "unsafe", "invalid", "stale",
        "deferred", "wip", "draft", "fake", "stub", "dummy", "unknown",
    }
)

_IJS_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:restored|verified|clean|reconciled|journaled|bound|complete|inverse|snapback|snap_back|run|bounded|whole|consent|pre_exec|ok)"
    r"(?:_(?:restored|verified|clean|reconciled|journaled|bound|complete|inverse|snapback|snap|back|run|bounded|whole|consent|pre|exec|all|steps|a11y|tree|ok))*$"
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_items": 1000,
    "min_control_coverage_num": 4,
    "min_control_coverage_den": 5,
    "max_screenshot_cost": 100,
    "require_pre_exec_journal": True,
    "require_consent_for_irreversible": True,
    "require_restored_digest_when_declared": True,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "max_items",
        "min_control_coverage_num",
        "min_control_coverage_den",
        "max_screenshot_cost",
        "require_pre_exec_journal",
        "require_consent_for_irreversible",
        "require_restored_digest_when_declared",
        "policy_seal",
    }
)

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_step_ids",
        "declared_step_count",
        "declared_journal_ids",
        "declared_journal_count",
        "declared_inverse_ids",
        "declared_inverse_count",
        "declared_consent_ids",
        "declared_consent_count",
        "declared_revert_ids",
        "declared_revert_count",
        "declared_observation_ids",
        "declared_observation_count",
        "declared_target_ids",
        "declared_target_count",
        "claimed_steps_count",
        "claimed_journaled_count",
        "claimed_reverted_count",
        "claimed_restored_complete",
        "inventory_seal",
    }
)

ALLOWED_STEP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "step_id",
        "step_seq",
        "run_id",
        "run_digest",
        "target_id",
        "action_kind",
        "action_verb",
        "declared_reversibility",
        "scope_level",
        "scope_tags",
        "expected_journal_id",
        "expected_inverse_id",
        "expected_consent_id",
        "expected_revert_id",
        "requires_observation",
        "executed",
        "planned_at_utc",
        "executed_at_utc",
        "pre_state_digest",
        "post_state_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "step_seal",
    }
)

ALLOWED_JOURNAL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "journal_id",
        "journal_seq",
        "step_id",
        "inverse_id",
        "run_id",
        "run_digest",
        "target_id",
        "scope_level",
        "scope_tags",
        "pre_state_digest",
        "inverse_digest",
        "journaled_at_utc",
        "declared_pre_exec",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "journal_seal",
    }
)

ALLOWED_INVERSE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inverse_id",
        "inverse_seq",
        "journal_id",
        "step_id",
        "run_id",
        "run_digest",
        "target_id",
        "inverse_kind",
        "scope_level",
        "scope_tags",
        "inverse_digest",
        "declared_pre_journaled",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "inverse_seal",
    }
)

ALLOWED_CONSENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "consent_id",
        "step_id",
        "run_id",
        "run_digest",
        "target_id",
        "action_kind",
        "scope_level",
        "blanket",
        "granted",
        "granted_at_utc",
        "consent_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "consent_seal",
    }
)

ALLOWED_REVERT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "revert_id",
        "revert_seq",
        "step_id",
        "journal_id",
        "inverse_id",
        "run_id",
        "run_digest",
        "target_id",
        "declared_outcome",
        "partial_flag",
        "revert_succeeded",
        "pre_state_digest",
        "restored_state_digest",
        "reverted_at_utc",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "revert_seal",
    }
)

ALLOWED_OBSERVATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "observation_id",
        "step_id",
        "run_id",
        "run_digest",
        "target_id",
        "observation_kind",
        "declared_controls_count",
        "observed_controls_count",
        "control_ids",
        "screenshot_fallback_used",
        "screenshot_cost",
        "absent_action_claimed",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "observation_seal",
    }
)

ALLOWED_REFERENCE_INV_KEYS: frozenset[str] = frozenset(
    {
        "step_ids",
        "journal_ids",
        "inverse_ids",
        "consent_ids",
        "revert_ids",
        "observation_ids",
        "unjournaled_step_ids",
        "failed_revert_ids",
        "irreversible_step_ids",
        "sparse_observation_ids",
    }
)


class InverseJournalFailure(ValueError):
    """Typed failure raised on malformed, unsealed, or policy-violating input."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Serialization, seals, strict primitives
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, obj: Mapping[str, Any], seal_key: str) -> str:
    payload = {k: v for k, v in obj.items() if k != seal_key}
    return prefix + _sha256_hex(_canonical_json(payload))


def compute_digest(label: str) -> str:
    if type(label) is not str or not label:
        raise InverseJournalFailure("type_error", "label must be non-empty str")
    return "sha256:" + _sha256_hex(label)


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_step_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(STEP_SEAL_PREFIX, obj, "step_seal")


def compute_journal_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(JOURNAL_SEAL_PREFIX, obj, "journal_seal")


def compute_inverse_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVERSE_SEAL_PREFIX, obj, "inverse_seal")


def compute_consent_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CONSENT_SEAL_PREFIX, obj, "consent_seal")


def compute_revert_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REVERT_SEAL_PREFIX, obj, "revert_seal")


def compute_observation_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(OBSERVATION_SEAL_PREFIX, obj, "observation_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    raw = obj.get(seal_key)
    if type(raw) is not str or not raw:
        raise InverseJournalFailure("missing_seal", f"{loc}.{seal_key} missing or not strict str")
    expected = fn(obj)
    if raw != expected:
        raise InverseJournalFailure("seal_mismatch", f"{loc}.{seal_key} does not match content")
    return raw


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if math.isnan(obj) or math.isinf(obj):
            raise InverseJournalFailure("non_finite_float", f"{path} contains NaN/Infinity")
        raise InverseJournalFailure("type_error", f"{path} float disallowed; use strict int")
    if type(obj) is int and abs(obj) > _MAX_SAFE_INT:
        raise InverseJournalFailure("out_of_bounds", f"{path} integer exceeds safe bound")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise InverseJournalFailure("type_error", f"{path} mapping key must be strict str")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise InverseJournalFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise InverseJournalFailure("empty_field", f"{field} must be non-empty str")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise InverseJournalFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int or type(val) is bool:
        raise InverseJournalFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise InverseJournalFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field).strip()
    if not _ISO_UTC_RE.match(s):
        raise InverseJournalFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise InverseJournalFailure("invalid_timestamp", f"{field} unparseable ISO-8601 UTC") from exc
    if dt.tzinfo is None:
        raise InverseJournalFailure("invalid_timestamp", f"{field} missing UTC timezone")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise InverseJournalFailure("missing_digest", f"{field} must be non-null digest")
    s = _require_strict_str(val, field).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    if s.lower().startswith("b64:"):
        b64_part = s[4:].strip()
        try:
            decoded = base64.b64decode(b64_part.encode("ascii"), validate=True)
        except Exception as exc:
            raise InverseJournalFailure("invalid_digest", f"{field} invalid base64 digest") from exc
        if len(decoded) != 32:
            raise InverseJournalFailure("invalid_digest", f"{field} b64 digest must decode to 32 bytes")
        return f"sha256:{decoded.hex()}"
    raise InverseJournalFailure("invalid_digest", f"{field} must be sha256:<64hex>, <64hex>, or b64:<32bytes>")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-/.:]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    return _norm_token(raw)


def _normalize_enum_closed(
    val: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    if val is None:
        return "unknown", True
    s = _require_strict_str(val, field)
    tok = _norm_token(s)
    if aliases is not None and tok in aliases:
        mapped = aliases[tok]
        return mapped, mapped == "unknown"
    compact = re.sub(r"[^a-z0-9]", "", s.lower())
    if aliases is not None:
        for ak, av in aliases.items():
            if re.sub(r"[^a-z0-9]", "", ak) == compact:
                return av, av == "unknown"
    if tok in allowed:
        return tok, tok == "unknown"
    return "unknown", True


def _is_whole_scope_claim(raw_scope: str | None) -> bool:
    if not raw_scope:
        return False
    if is_fleet_whole_scope(raw_scope) or is_fleet_whole_scope(re.sub(r"[./:]+", " ", raw_scope)):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


def _normalize_declared_scope(
    raw_scope: str | None,
    redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    if raw_scope is None:
        return None, False, False
    if redacted:
        return "unknown", True, False
    claims_whole = _is_whole_scope_claim(raw_scope)
    canon, is_unk = _normalize_enum_closed(raw_scope, field, DECLARED_SCOPES, _DECLARED_SCOPE_ALIASES)
    if canon in _WHOLE_SCOPES:
        claims_whole = True
    return canon, is_unk, claims_whole


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    s = _require_strict_str(val, field, allow_empty=True)
    secret_hits = _shared_scan_secret_shapes(s)
    ident_hit = contains_identifier_label(s)
    unquoted = unquote(s)
    if unquoted != s:
        secret_hits = sorted(set(secret_hits) | set(_shared_scan_secret_shapes(unquoted)))
        ident_hit = ident_hit or contains_identifier_label(unquoted)
    if secret_hits or ident_hit:
        if ident_hit and not secret_hits:
            safe_val, _ = _shared_redact_identifier_label(s)
            safe = safe_val if type(safe_val) is str and safe_val != s else REDACTED_IDENTIFIER_LABEL
        else:
            safe = REDACTED_IDENTIFIER_LABEL
        classes = sorted(set(secret_hits + (["identifier_or_path"] if ident_hit else [])))
        redactions.append({"field": field, "classes": ",".join(classes)})
        return safe, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    raw = _require_strict_str(val, field)
    safe, redacted = _sanitize_text_field(raw, field, redactions)
    if redacted or safe is None:
        return REDACTED_IDENTIFIER_LABEL
    return safe


def _validate_id_list(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
    max_len: int = _HARD_MAX_ITEMS,
) -> list[str] | None:
    if val is None:
        if allow_null:
            return None
        raise InverseJournalFailure("type_error", f"{field} must be sequence")
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise InverseJournalFailure("type_error", f"{field} must be sequence or null")
    if len(val) > max_len:
        raise InverseJournalFailure("out_of_bounds", f"{field} exceeds {max_len}")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(val)]


def _check_label_binding(
    raw_lbl: str | None,
    was_redacted: bool,
    field: str,
    *,
    polarity_unknown_reasons: list[str],
    binding_violations: list[str],
) -> None:
    if raw_lbl is None:
        return
    if was_redacted:
        binding_violations.append(f"secret_or_path_in_declared_label:{field}")
        return
    res = _check_declared_label_strict(raw_lbl, allow_slug_id=True, extra_allowed_tokens=_IJS_DOMAIN_TOKENS)
    if res is not None:
        sev, rsn = res
        if sev == "block":
            binding_violations.append(f"label_binding_violation:{field}:{rsn}")
        else:
            polarity_unknown_reasons.append(f"unknown_polarity_label:{field}:{rsn}")
        return
    if _pg_is_degenerate_text(raw_lbl):
        polarity_unknown_reasons.append(f"degenerate_declared_label:{field}")
        return
    variants, saw_encoded, unknown_obf = decode_obfuscated_variants(raw_lbl)
    if unknown_obf or saw_encoded or (variants and variants[0].strip().lower() != raw_lbl.strip().lower()):
        polarity_unknown_reasons.append(f"encoded_declared_label:{field}")
        return
    tok = _norm_token(raw_lbl)
    parts = [p for p in tok.split("_") if p]
    if any(p in _IJS_HEDGE_OR_NEG_TOKENS for p in parts):
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    if not _IJS_AFFIRMED_LABEL_RE.match(tok):
        polarity_unknown_reasons.append(f"unrecognized_polarity_label:{field}")


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if not raw_lbl:
        return False
    tok = _norm_token(raw_lbl)
    parts = [p for p in tok.split("_") if p]
    if any(p in _IJS_HEDGE_OR_NEG_TOKENS for p in parts):
        return False
    return bool(_IJS_AFFIRMED_LABEL_RE.match(tok))


def _normalize_scope_level(val: Any, field: str) -> tuple[str, bool]:
    """Normalize scope_level closing whole-scope/fleet synonyms & concatenations."""
    if val is None:
        return "unknown", True
    s = _require_strict_str(val, field)
    canon, is_unk = _normalize_enum_closed(s, field, SCOPE_LEVELS, _SCOPE_LEVEL_ALIASES)
    if not is_unk and canon != "unknown":
        return canon, False
    compact = re.sub(r"[^a-z0-9]", "", s.lower())
    if "fleet" in compact or "global" in compact or "universe" in compact:
        return "fleet_wide", False
    if _is_whole_scope_claim(s) or _CONCAT_WHOLE_SCOPE_RE.match(compact):
        return "whole_run", False
    if "multi" in compact and "step" in compact:
        return "multi_step", False
    return "unknown", True


def _scope_tags_widen(child_tags: Sequence[str], parent_tags: Sequence[str]) -> tuple[bool, str | None]:
    """Check whether child scope_tags widen beyond parent scope_tags (incl. wildcards and empty scope)."""
    for tag in child_tags:
        if tag in _WILDCARD_SCOPE_TOKENS or "*" in tag or tag.endswith("_all") or tag.startswith("all_"):
            return True, "wildcard_scope_tag"
    if not child_tags:
        return True, "empty_scope_tags"
    if not parent_tags:
        return True, "unbound_scope_tags"
    if not set(child_tags).issubset(set(parent_tags)):
        return True, "superset_scope_tags"
    return False, None


def _derive_step_reversibility(
    action_kind: str,
    action_kind_unknown: bool,
    action_verb: str | None,
    declared_rev: str,
    declared_rev_unknown: bool,
) -> tuple[str, list[str]]:
    """Derive reversibility strictly through a closed set; unknown = irreversible."""
    notes: list[str] = []
    verb_tokens: set[str] = set()
    verb_canon: str | None = None
    if action_verb:
        spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", action_verb)
        verb_canon = _norm_token(spaced)
        verb_tokens = {p for p in verb_canon.split("_") if p}
    verb_hits_irrev = bool(verb_tokens & _IRREVERSIBLE_VERB_TOKENS)
    verb_is_closed_rev = True
    if action_verb:
        mapped_verb = _ACTION_KIND_ALIASES.get(verb_canon or "")
        if verb_hits_irrev:
            verb_is_closed_rev = False
        elif mapped_verb in REVERSIBLE_ACTION_KINDS:
            verb_is_closed_rev = True
        elif verb_tokens and verb_tokens.issubset(_REVERSIBLE_VERB_TOKENS):
            verb_is_closed_rev = True
        else:
            verb_is_closed_rev = False

    shape_irrev = (action_kind in IRREVERSIBLE_ACTION_KINDS) or verb_hits_irrev
    shape_rev = (action_kind in REVERSIBLE_ACTION_KINDS) and not shape_irrev and verb_is_closed_rev

    if declared_rev == "reversible" and shape_irrev:
        notes.append("contradiction_declared_reversible_actual_irreversible")
        return "irreversible", notes
    if declared_rev_unknown or action_kind_unknown:
        notes.append("unknown_reversibility_treated_irreversible")
        return "unknown_irreversible", notes
    if shape_irrev or declared_rev == "irreversible":
        return "irreversible", notes
    if action_kind in REVERSIBLE_ACTION_KINDS and not verb_is_closed_rev:
        notes.append("unknown_action_verb_treated_irreversible")
        return "unknown_irreversible", notes
    if shape_rev and declared_rev == "reversible":
        return "reversible", notes
    notes.append("ambiguous_reversibility_treated_irreversible")
    return "unknown_irreversible", notes


# ---------------------------------------------------------------------------
# Normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise InverseJournalFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise InverseJournalFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise InverseJournalFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    max_items = _require_strict_int(
        raw_policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        min_val=1,
        max_val=_HARD_MAX_ITEMS,
    )
    cov_num = _require_strict_int(
        raw_policy.get("min_control_coverage_num", DEFAULT_POLICY["min_control_coverage_num"]),
        "policy.min_control_coverage_num",
        min_val=1,
        max_val=_MAX_COVERAGE_DEN_HARD,
    )
    cov_den = _require_strict_int(
        raw_policy.get("min_control_coverage_den", DEFAULT_POLICY["min_control_coverage_den"]),
        "policy.min_control_coverage_den",
        min_val=1,
        max_val=_MAX_COVERAGE_DEN_HARD,
    )
    if cov_num > cov_den:
        raise InverseJournalFailure("out_of_bounds", "policy min_control_coverage_num cannot exceed den")
    # Floor: weakest caller policy cannot lower control coverage floor below default 4/5
    if cov_num * DEFAULT_POLICY["min_control_coverage_den"] < DEFAULT_POLICY["min_control_coverage_num"] * cov_den:
        raise InverseJournalFailure(
            "policy_floor_violation",
            "policy min_control_coverage cannot be weaker than default floor 4/5",
        )
    max_sc_cost = _require_strict_int(
        raw_policy.get("max_screenshot_cost", DEFAULT_POLICY["max_screenshot_cost"]),
        "policy.max_screenshot_cost",
        min_val=1,
        max_val=_MAX_SCREENSHOT_COST_HARD,
    )
    req_pre = _require_strict_bool(
        raw_policy.get("require_pre_exec_journal", True), "policy.require_pre_exec_journal"
    )
    req_cons = _require_strict_bool(
        raw_policy.get("require_consent_for_irreversible", True), "policy.require_consent_for_irreversible"
    )
    req_dig = _require_strict_bool(
        raw_policy.get("require_restored_digest_when_declared", True),
        "policy.require_restored_digest_when_declared",
    )
    if not req_pre or not req_cons or not req_dig:
        raise InverseJournalFailure(
            "policy_floor_violation",
            "caller policy cannot disable pre-exec journaling, irreversible consent, or digest reconciliation",
        )
    pol = {
        "schema": POLICY_SCHEMA,
        "max_items": max_items,
        "min_control_coverage_num": cov_num,
        "min_control_coverage_den": cov_den,
        "max_screenshot_cost": max_sc_cost,
        "require_pre_exec_journal": True,
        "require_consent_for_irreversible": True,
        "require_restored_digest_when_declared": True,
    }
    return pol, compute_policy_seal(pol)


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise InverseJournalFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise InverseJournalFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise InverseJournalFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory")
    raw_sc, sc_red = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    sc, sc_unk, sc_whole = _normalize_declared_scope(raw_sc, sc_red, "inventory.declared_scope")
    out: dict[str, Any] = {
        "declared_scope": sc,
        "declared_scope_unknown": sc_unk,
        "declared_scope_whole": sc_whole,
    }
    for prefix in ("step", "journal", "inverse", "consent", "revert", "observation", "target"):
        out[f"declared_{prefix}_ids"] = _validate_id_list(
            raw.get(f"declared_{prefix}_ids"), f"inventory.declared_{prefix}_ids", redactions
        )
        c_raw = raw.get(f"declared_{prefix}_count")
        out[f"declared_{prefix}_count"] = (
            _require_strict_int(c_raw, f"inventory.declared_{prefix}_count") if c_raw is not None else None
        )
    for ck in ("claimed_steps_count", "claimed_journaled_count", "claimed_reverted_count"):
        cv = raw.get(ck)
        out[ck] = _require_strict_int(cv, f"inventory.{ck}") if cv is not None else None
    crc = raw.get("claimed_restored_complete")
    out["claimed_restored_complete"] = (
        _require_strict_bool(crc, "inventory.claimed_restored_complete") if crc is not None else None
    )
    return out


def _check_common_meta(raw: Mapping[str, Any], ctx: str, redactions: list[dict[str, str]]) -> dict[str, Any]:
    fl = _validate_id(raw.get("fleet_id"), f"{ctx}.fleet_id", redactions) if raw.get("fleet_id") is not None else None
    sf = _require_strict_str(raw.get("surface"), f"{ctx}.surface")
    if sf not in VALID_SURFACES:
        raise InverseJournalFailure("unknown_surface", f"{ctx}.surface={sf!r} not in closed surface set")
    rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"{ctx}.recorded_at_utc")
    decl_cur = _require_strict_bool(raw.get("declared_current"), f"{ctx}.declared_current")
    lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"{ctx}.declared_label", redactions)
    return {
        "fleet_id": fl,
        "surface": sf,
        "recorded_at_utc": rec_dt,
        "declared_current": decl_cur,
        "declared_label": lbl,
        "declared_label_redacted": lbl_red,
    }


def _normalize_scope_tags(val: Any, field: str, redactions: list[dict[str, str]]) -> list[str]:
    if val is None:
        return []
    ids = _validate_id_list(val, field, redactions, allow_null=False) or []
    return sorted({_canon_id(x) for x in ids})


def _normalize_steps(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InverseJournalFailure("type_error", "steps must be sequence or null")
    if len(raw_list) > max_items:
        raise InverseJournalFailure("out_of_bounds", f"steps exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InverseJournalFailure("type_error", f"steps[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_STEP_KEYS)
        if unk:
            raise InverseJournalFailure("unknown_key", f"Unknown key(s) in steps[{idx}]: {unk}")
        if raw.get("schema") != STEP_SCHEMA:
            raise InverseJournalFailure("schema_mismatch", f"steps[{idx}].schema must be {STEP_SCHEMA}")
        _check_seal(raw, "step_seal", compute_step_seal, "steps", idx)
        sid = _validate_id(raw.get("step_id"), f"steps[{idx}].step_id", redactions)
        sseq = _require_strict_int(raw.get("step_seq"), f"steps[{idx}].step_seq", min_val=1)
        rid = _validate_id(raw.get("run_id"), f"steps[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"steps[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"steps[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        ak, ak_unk = _normalize_enum_closed(raw.get("action_kind"), f"steps[{idx}].action_kind", ACTION_KINDS, _ACTION_KIND_ALIASES)
        av_raw, _ = _sanitize_text_field(raw.get("action_verb"), f"steps[{idx}].action_verb", redactions)
        drev, drev_unk = _normalize_enum_closed(
            raw.get("declared_reversibility"), f"steps[{idx}].declared_reversibility", REVERSIBILITY_CLASSES, _REVERSIBILITY_ALIASES
        )
        slvl, slvl_unk = _normalize_scope_level(raw.get("scope_level"), f"steps[{idx}].scope_level")
        stags = _normalize_scope_tags(raw.get("scope_tags"), f"steps[{idx}].scope_tags", redactions)
        ejid = _validate_id(raw.get("expected_journal_id"), f"steps[{idx}].expected_journal_id", redactions) if raw.get("expected_journal_id") is not None else None
        eiid = _validate_id(raw.get("expected_inverse_id"), f"steps[{idx}].expected_inverse_id", redactions) if raw.get("expected_inverse_id") is not None else None
        ecid = _validate_id(raw.get("expected_consent_id"), f"steps[{idx}].expected_consent_id", redactions) if raw.get("expected_consent_id") is not None else None
        ervid = _validate_id(raw.get("expected_revert_id"), f"steps[{idx}].expected_revert_id", redactions) if raw.get("expected_revert_id") is not None else None
        req_obs = _require_strict_bool(raw.get("requires_observation", False), f"steps[{idx}].requires_observation")
        executed = _require_strict_bool(raw.get("executed"), f"steps[{idx}].executed")
        plan_dt = _parse_iso_utc(raw.get("planned_at_utc"), f"steps[{idx}].planned_at_utc")
        exec_dt = _parse_iso_utc(raw.get("executed_at_utc"), f"steps[{idx}].executed_at_utc") if raw.get("executed_at_utc") is not None else None
        pre_dig = _normalize_digest(raw.get("pre_state_digest"), f"steps[{idx}].pre_state_digest", allow_null=True)
        post_dig = _normalize_digest(raw.get("post_state_digest"), f"steps[{idx}].post_state_digest", allow_null=True)
        meta = _check_common_meta(raw, f"steps[{idx}]", redactions)
        csid = _canon_id(sid)
        sig = (
            sseq, _canon_id(rid), rdig, _canon_id(tid) if tid else None,
            ak, av_raw, drev, slvl, tuple(stags),
            _canon_id(ejid) if ejid else None,
            _canon_id(eiid) if eiid else None,
            _canon_id(ecid) if ecid else None,
            _canon_id(ervid) if ervid else None,
            executed, plan_dt, exec_dt, pre_dig, post_dig,
        )
        if csid in seen:
            if seen[csid] != sig:
                contra_dups.append(f"contradictory_duplicate_step:{sid}")
            else:
                dups.append(f"duplicate_step:{sid}")
            continue
        seen[csid] = sig
        out.append(
            {
                "step_id": sid,
                "canon_id": csid,
                "step_seq": sseq,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "action_kind": ak,
                "action_kind_unknown": ak_unk or ak == "unknown",
                "action_verb": av_raw,
                "declared_reversibility": drev,
                "declared_reversibility_unknown": drev_unk or drev == "unknown",
                "scope_level": slvl,
                "scope_level_unknown": slvl_unk or slvl == "unknown",
                "scope_tags": stags,
                "expected_journal_id": ejid,
                "expected_journal_canon": _canon_id(ejid) if ejid is not None else None,
                "expected_inverse_id": eiid,
                "expected_inverse_canon": _canon_id(eiid) if eiid is not None else None,
                "expected_consent_id": ecid,
                "expected_consent_canon": _canon_id(ecid) if ecid is not None else None,
                "expected_revert_id": ervid,
                "expected_revert_canon": _canon_id(ervid) if ervid is not None else None,
                "requires_observation": req_obs,
                "executed": executed,
                "planned_at_utc": plan_dt,
                "executed_at_utc": exec_dt,
                "pre_state_digest": pre_dig,
                "post_state_digest": post_dig,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_journals(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InverseJournalFailure("type_error", "journals must be sequence or null")
    if len(raw_list) > max_items:
        raise InverseJournalFailure("out_of_bounds", f"journals exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InverseJournalFailure("type_error", f"journals[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_JOURNAL_KEYS)
        if unk:
            raise InverseJournalFailure("unknown_key", f"Unknown key(s) in journals[{idx}]: {unk}")
        if raw.get("schema") != JOURNAL_SCHEMA:
            raise InverseJournalFailure("schema_mismatch", f"journals[{idx}].schema must be {JOURNAL_SCHEMA}")
        _check_seal(raw, "journal_seal", compute_journal_seal, "journals", idx)
        jid = _validate_id(raw.get("journal_id"), f"journals[{idx}].journal_id", redactions)
        jseq = _require_strict_int(raw.get("journal_seq"), f"journals[{idx}].journal_seq", min_val=1)
        sid = _validate_id(raw.get("step_id"), f"journals[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        iid = _validate_id(raw.get("inverse_id"), f"journals[{idx}].inverse_id", redactions) if raw.get("inverse_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"journals[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"journals[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"journals[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        slvl, slvl_unk = _normalize_scope_level(raw.get("scope_level"), f"journals[{idx}].scope_level")
        stags = _normalize_scope_tags(raw.get("scope_tags"), f"journals[{idx}].scope_tags", redactions)
        pre_dig = _normalize_digest(raw.get("pre_state_digest"), f"journals[{idx}].pre_state_digest", allow_null=True)
        inv_dig = _normalize_digest(raw.get("inverse_digest"), f"journals[{idx}].inverse_digest", allow_null=True)
        jdt = _parse_iso_utc(raw.get("journaled_at_utc"), f"journals[{idx}].journaled_at_utc")
        dpre = _require_strict_bool(raw.get("declared_pre_exec"), f"journals[{idx}].declared_pre_exec") if raw.get("declared_pre_exec") is not None else None
        meta = _check_common_meta(raw, f"journals[{idx}]", redactions)
        cjid = _canon_id(jid)
        sig = (
            jseq, _canon_id(sid) if sid else None, _canon_id(iid) if iid else None,
            _canon_id(rid), rdig, _canon_id(tid) if tid else None,
            slvl, tuple(stags), pre_dig, inv_dig, jdt,
        )
        if cjid in seen:
            if seen[cjid] != sig:
                contra_dups.append(f"contradictory_duplicate_journal:{jid}")
            else:
                dups.append(f"duplicate_journal:{jid}")
            continue
        seen[cjid] = sig
        out.append(
            {
                "journal_id": jid,
                "canon_id": cjid,
                "journal_seq": jseq,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "inverse_id": iid,
                "inverse_canon_id": _canon_id(iid) if iid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "scope_level": slvl,
                "scope_level_unknown": slvl_unk or slvl == "unknown",
                "scope_tags": stags,
                "pre_state_digest": pre_dig,
                "inverse_digest": inv_dig,
                "journaled_at_utc": jdt,
                "declared_pre_exec": dpre,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_inverses(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InverseJournalFailure("type_error", "inverses must be sequence or null")
    if len(raw_list) > max_items:
        raise InverseJournalFailure("out_of_bounds", f"inverses exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InverseJournalFailure("type_error", f"inverses[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_INVERSE_KEYS)
        if unk:
            raise InverseJournalFailure("unknown_key", f"Unknown key(s) in inverses[{idx}]: {unk}")
        if raw.get("schema") != INVERSE_SCHEMA:
            raise InverseJournalFailure("schema_mismatch", f"inverses[{idx}].schema must be {INVERSE_SCHEMA}")
        _check_seal(raw, "inverse_seal", compute_inverse_seal, "inverses", idx)
        iid = _validate_id(raw.get("inverse_id"), f"inverses[{idx}].inverse_id", redactions)
        iseq = _require_strict_int(raw.get("inverse_seq"), f"inverses[{idx}].inverse_seq", min_val=1)
        jid = _validate_id(raw.get("journal_id"), f"inverses[{idx}].journal_id", redactions) if raw.get("journal_id") is not None else None
        sid = _validate_id(raw.get("step_id"), f"inverses[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"inverses[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"inverses[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"inverses[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        ikind, ikind_unk = _normalize_enum_closed(
            raw.get("inverse_kind"), f"inverses[{idx}].inverse_kind", INVERSE_KINDS, _INVERSE_KIND_ALIASES
        )
        slvl, slvl_unk = _normalize_scope_level(raw.get("scope_level"), f"inverses[{idx}].scope_level")
        stags = _normalize_scope_tags(raw.get("scope_tags"), f"inverses[{idx}].scope_tags", redactions)
        inv_dig = _normalize_digest(raw.get("inverse_digest"), f"inverses[{idx}].inverse_digest", allow_null=True)
        dpre = _require_strict_bool(raw.get("declared_pre_journaled"), f"inverses[{idx}].declared_pre_journaled") if raw.get("declared_pre_journaled") is not None else None
        meta = _check_common_meta(raw, f"inverses[{idx}]", redactions)
        ciid = _canon_id(iid)
        sig = (
            iseq, _canon_id(jid) if jid else None, _canon_id(sid) if sid else None,
            _canon_id(rid), rdig, _canon_id(tid) if tid else None,
            ikind, slvl, tuple(stags), inv_dig,
        )
        if ciid in seen:
            if seen[ciid] != sig:
                contra_dups.append(f"contradictory_duplicate_inverse:{iid}")
            else:
                dups.append(f"duplicate_inverse:{iid}")
            continue
        seen[ciid] = sig
        out.append(
            {
                "inverse_id": iid,
                "canon_id": ciid,
                "inverse_seq": iseq,
                "journal_id": jid,
                "journal_canon_id": _canon_id(jid) if jid is not None else None,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "inverse_kind": ikind,
                "inverse_kind_unknown": ikind_unk or ikind == "unknown",
                "scope_level": slvl,
                "scope_level_unknown": slvl_unk or slvl == "unknown",
                "scope_tags": stags,
                "inverse_digest": inv_dig,
                "declared_pre_journaled": dpre,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_consents(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InverseJournalFailure("type_error", "consents must be sequence or null")
    if len(raw_list) > max_items:
        raise InverseJournalFailure("out_of_bounds", f"consents exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InverseJournalFailure("type_error", f"consents[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CONSENT_KEYS)
        if unk:
            raise InverseJournalFailure("unknown_key", f"Unknown key(s) in consents[{idx}]: {unk}")
        if raw.get("schema") != CONSENT_SCHEMA:
            raise InverseJournalFailure("schema_mismatch", f"consents[{idx}].schema must be {CONSENT_SCHEMA}")
        _check_seal(raw, "consent_seal", compute_consent_seal, "consents", idx)
        cid = _validate_id(raw.get("consent_id"), f"consents[{idx}].consent_id", redactions)
        sid = _validate_id(raw.get("step_id"), f"consents[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"consents[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"consents[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"consents[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        ak, ak_unk = _normalize_enum_closed(
            raw.get("action_kind"), f"consents[{idx}].action_kind", ACTION_KINDS, _ACTION_KIND_ALIASES
        )
        slvl, slvl_unk = _normalize_scope_level(raw.get("scope_level"), f"consents[{idx}].scope_level")
        blanket = _require_strict_bool(raw.get("blanket", False), f"consents[{idx}].blanket")
        granted = _require_strict_bool(raw.get("granted"), f"consents[{idx}].granted")
        gdt = _parse_iso_utc(raw.get("granted_at_utc"), f"consents[{idx}].granted_at_utc") if raw.get("granted_at_utc") is not None else None
        cdig = _normalize_digest(raw.get("consent_digest"), f"consents[{idx}].consent_digest", allow_null=True)
        meta = _check_common_meta(raw, f"consents[{idx}]", redactions)
        ccid = _canon_id(cid)
        sig = (
            _canon_id(sid) if sid else None, _canon_id(rid), rdig,
            _canon_id(tid) if tid else None, ak, slvl, blanket, granted, gdt, cdig,
        )
        if ccid in seen:
            if seen[ccid] != sig:
                contra_dups.append(f"contradictory_duplicate_consent:{cid}")
            else:
                dups.append(f"duplicate_consent:{cid}")
            continue
        seen[ccid] = sig
        out.append(
            {
                "consent_id": cid,
                "canon_id": ccid,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "action_kind": ak,
                "action_kind_unknown": ak_unk or ak == "unknown",
                "scope_level": slvl,
                "scope_level_unknown": slvl_unk or slvl == "unknown",
                "blanket": blanket,
                "granted": granted,
                "granted_at_utc": gdt,
                "consent_digest": cdig,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_reverts(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InverseJournalFailure("type_error", "reverts must be sequence or null")
    if len(raw_list) > max_items:
        raise InverseJournalFailure("out_of_bounds", f"reverts exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InverseJournalFailure("type_error", f"reverts[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_REVERT_KEYS)
        if unk:
            raise InverseJournalFailure("unknown_key", f"Unknown key(s) in reverts[{idx}]: {unk}")
        if raw.get("schema") != REVERT_SCHEMA:
            raise InverseJournalFailure("schema_mismatch", f"reverts[{idx}].schema must be {REVERT_SCHEMA}")
        _check_seal(raw, "revert_seal", compute_revert_seal, "reverts", idx)
        rvid = _validate_id(raw.get("revert_id"), f"reverts[{idx}].revert_id", redactions)
        rvseq = _require_strict_int(raw.get("revert_seq"), f"reverts[{idx}].revert_seq", min_val=1)
        sid = _validate_id(raw.get("step_id"), f"reverts[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        jid = _validate_id(raw.get("journal_id"), f"reverts[{idx}].journal_id", redactions) if raw.get("journal_id") is not None else None
        iid = _validate_id(raw.get("inverse_id"), f"reverts[{idx}].inverse_id", redactions) if raw.get("inverse_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"reverts[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"reverts[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"reverts[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        decl_raw = raw.get("declared_outcome")
        decl_out, decl_unk = (
            _normalize_enum_closed(decl_raw, f"reverts[{idx}].declared_outcome", REVERT_OUTCOMES, _REVERT_OUTCOME_ALIASES)
            if decl_raw is not None
            else (None, False)
        )
        pflag = _require_strict_bool(raw.get("partial_flag", False), f"reverts[{idx}].partial_flag")
        rsuc = _require_strict_bool(raw.get("revert_succeeded"), f"reverts[{idx}].revert_succeeded") if raw.get("revert_succeeded") is not None else None
        pre_dig = _normalize_digest(raw.get("pre_state_digest"), f"reverts[{idx}].pre_state_digest", allow_null=True)
        res_dig = _normalize_digest(raw.get("restored_state_digest"), f"reverts[{idx}].restored_state_digest", allow_null=True)
        rvdt = _parse_iso_utc(raw.get("reverted_at_utc"), f"reverts[{idx}].reverted_at_utc") if raw.get("reverted_at_utc") is not None else None
        meta = _check_common_meta(raw, f"reverts[{idx}]", redactions)
        crvid = _canon_id(rvid)
        sig = (
            rvseq, _canon_id(sid) if sid else None, _canon_id(jid) if jid else None,
            _canon_id(iid) if iid else None, _canon_id(rid), rdig,
            _canon_id(tid) if tid else None, pflag, rsuc, pre_dig, res_dig, rvdt,
        )
        if crvid in seen:
            if seen[crvid] != sig:
                contra_dups.append(f"contradictory_duplicate_revert:{rvid}")
            else:
                dups.append(f"duplicate_revert:{rvid}")
            continue
        seen[crvid] = sig
        out.append(
            {
                "revert_id": rvid,
                "canon_id": crvid,
                "revert_seq": rvseq,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "journal_id": jid,
                "journal_canon_id": _canon_id(jid) if jid is not None else None,
                "inverse_id": iid,
                "inverse_canon_id": _canon_id(iid) if iid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "declared_outcome": decl_out,
                "declared_outcome_unknown": decl_unk,
                "partial_flag": pflag,
                "revert_succeeded": rsuc,
                "pre_state_digest": pre_dig,
                "restored_state_digest": res_dig,
                "reverted_at_utc": rvdt,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_observations(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise InverseJournalFailure("type_error", "observations must be sequence or null")
    if len(raw_list) > max_items:
        raise InverseJournalFailure("out_of_bounds", f"observations exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise InverseJournalFailure("type_error", f"observations[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_OBSERVATION_KEYS)
        if unk:
            raise InverseJournalFailure("unknown_key", f"Unknown key(s) in observations[{idx}]: {unk}")
        if raw.get("schema") != OBSERVATION_SCHEMA:
            raise InverseJournalFailure("schema_mismatch", f"observations[{idx}].schema must be {OBSERVATION_SCHEMA}")
        _check_seal(raw, "observation_seal", compute_observation_seal, "observations", idx)
        oid = _validate_id(raw.get("observation_id"), f"observations[{idx}].observation_id", redactions)
        sid = _validate_id(raw.get("step_id"), f"observations[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"observations[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"observations[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"observations[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        okind, okind_unk = _normalize_enum_closed(
            raw.get("observation_kind"), f"observations[{idx}].observation_kind", OBSERVATION_KINDS, _OBS_KIND_ALIASES
        )
        decl_ctrl = _require_strict_int(raw.get("declared_controls_count"), f"observations[{idx}].declared_controls_count", min_val=0)
        obs_ctrl = _require_strict_int(raw.get("observed_controls_count"), f"observations[{idx}].observed_controls_count", min_val=0)
        ctrl_ids = _validate_id_list(raw.get("control_ids"), f"observations[{idx}].control_ids", redactions)
        fb_used = _require_strict_bool(raw.get("screenshot_fallback_used", False), f"observations[{idx}].screenshot_fallback_used")
        sc_cost_raw = raw.get("screenshot_cost")
        sc_cost = (
            _require_strict_int(sc_cost_raw, f"observations[{idx}].screenshot_cost", min_val=0, max_val=_MAX_SCREENSHOT_COST_HARD)
            if sc_cost_raw is not None
            else None
        )
        abs_act = _require_strict_bool(raw.get("absent_action_claimed", False), f"observations[{idx}].absent_action_claimed")
        meta = _check_common_meta(raw, f"observations[{idx}]", redactions)
        coid = _canon_id(oid)
        sig = (
            _canon_id(sid) if sid else None, _canon_id(rid), rdig,
            _canon_id(tid) if tid else None, okind, decl_ctrl, obs_ctrl,
            tuple(ctrl_ids or ()), fb_used, sc_cost, abs_act,
        )
        if coid in seen:
            if seen[coid] != sig:
                contra_dups.append(f"contradictory_duplicate_observation:{oid}")
            else:
                dups.append(f"duplicate_observation:{oid}")
            continue
        seen[coid] = sig
        out.append(
            {
                "observation_id": oid,
                "canon_id": coid,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "observation_kind": okind,
                "observation_kind_unknown": okind_unk or okind == "unknown",
                "declared_controls_count": decl_ctrl,
                "observed_controls_count": obs_ctrl,
                "control_ids": ctrl_ids,
                "screenshot_fallback_used": fb_used,
                "screenshot_cost": sc_cost,
                "absent_action_claimed": abs_act,
                **meta,
            }
        )
    return out, dups, contra_dups


def _derive_revert_outcome(rv: Mapping[str, Any], step: Mapping[str, Any] | None) -> str:
    """Derive revert outcome strictly from shape and pre/restored digest agreement."""
    if step is None:
        return "unknown"
    if not step["executed"]:
        return "invalid_revert"
    if rv["revert_succeeded"] is False:
        return "failed"
    if rv["partial_flag"]:
        return "partial_revert"
    expected_pre = step["pre_state_digest"] if step["pre_state_digest"] is not None else rv["pre_state_digest"]
    if expected_pre is not None:
        if rv["restored_state_digest"] is None:
            return "unknown"
        if rv["restored_state_digest"] != expected_pre:
            return "failed"
        if rv["pre_state_digest"] is not None and step["pre_state_digest"] is not None and rv["pre_state_digest"] != step["pre_state_digest"]:
            return "failed"
    else:
        return "unknown"
    if rv["restored_state_digest"] is None:
        return "unknown"
    if rv["revert_succeeded"] is None:
        return "unknown"
    return "reverted"


# ---------------------------------------------------------------------------
# Core Evaluator
# ---------------------------------------------------------------------------


def evaluate_inverse_journal_snapback(
    *,
    job_run_id: str | None = None,
    run_digest: str | None = None,
    fleet_id: str | None = None,
    node_id: str | None = None,
    surface: str = "generic_fixture",
    as_of_utc: str | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
    snap_back_requested: bool = True,
    snap_back_target_step_id: str | None = None,
    policy: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    journals: Sequence[Mapping[str, Any]] | None = None,
    inverses: Sequence[Mapping[str, Any]] | None = None,
    consents: Sequence[Mapping[str, Any]] | None = None,
    reverts: Sequence[Mapping[str, Any]] | None = None,
    observations: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate per-step inverse journal + snap-back records into a sealed report."""
    _reject_float_nan_anywhere(
        {
            "job_run_id": job_run_id,
            "run_digest": run_digest,
            "fleet_id": fleet_id,
            "node_id": node_id,
            "surface": surface,
            "as_of_utc": as_of_utc,
            "declared_scope": declared_scope,
            "declared_label": declared_label,
            "snap_back_requested": snap_back_requested,
            "snap_back_target_step_id": snap_back_target_step_id,
            "policy": policy,
            "inventory": inventory,
            "steps": steps,
            "journals": journals,
            "inverses": inverses,
            "consents": consents,
            "reverts": reverts,
            "observations": observations,
            "reference_inventory": reference_inventory,
        }
    )

    redactions: list[dict[str, str]] = []
    eff_policy, policy_seal = _normalize_policy(policy)
    max_items = eff_policy["max_items"]

    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise InverseJournalFailure("unknown_surface", f"surface={surf!r} not in closed surface set")

    sb_req = _require_strict_bool(snap_back_requested, "snap_back_requested")
    run_id = _validate_id(job_run_id, "job_run_id", redactions) if job_run_id is not None else "unknown-run"
    run_cid = _canon_id(run_id)
    eff_run_dig = _normalize_digest(run_digest, "run_digest", allow_null=True)
    fl_id = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else "fleet-a"
    nd_id = _validate_id(node_id, "node_id", redactions) if node_id is not None else "offline-runner"
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    sb_target_raw = _validate_id(snap_back_target_step_id, "snap_back_target_step_id", redactions) if snap_back_target_step_id is not None else None
    sb_target_cid = _canon_id(sb_target_raw) if sb_target_raw is not None else None

    raw_scope, scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(raw_scope, scope_red, "declared_scope")
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    inv_dict = _normalize_inventory(inventory, redactions)
    norm_steps, dup_steps, cdup_steps = _normalize_steps(steps, max_items=max_items, redactions=redactions)
    norm_journals, dup_jrns, cdup_jrns = _normalize_journals(journals, max_items=max_items, redactions=redactions)
    norm_invs, dup_invs, cdup_invs = _normalize_inverses(inverses, max_items=max_items, redactions=redactions)
    norm_consents, dup_cons, cdup_cons = _normalize_consents(consents, max_items=max_items, redactions=redactions)
    norm_reverts, dup_revs, cdup_revs = _normalize_reverts(reverts, max_items=max_items, redactions=redactions)
    norm_obs, dup_obs, cdup_obs = _normalize_observations(observations, max_items=max_items, redactions=redactions)

    journal_violations: list[str] = []
    inverse_violations: list[str] = []
    consent_violations: list[str] = []
    snapback_violations: list[str] = []
    observation_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = list(cdup_steps + cdup_jrns + cdup_invs + cdup_cons + cdup_revs + cdup_obs)
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_steps + dup_jrns + dup_invs + dup_cons + dup_revs + dup_obs)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []
    screenshot_fallbacks: list[dict[str, Any]] = []

    # Top-level + every record declared_label binding
    _check_label_binding(
        safe_lbl, lbl_red, "declared_label",
        polarity_unknown_reasons=polarity_unknown_reasons,
        binding_violations=binding_violations,
    )
    for coll_name, coll, id_key in (
        ("steps", norm_steps, "step_id"),
        ("journals", norm_journals, "journal_id"),
        ("inverses", norm_invs, "inverse_id"),
        ("consents", norm_consents, "consent_id"),
        ("reverts", norm_reverts, "revert_id"),
        ("observations", norm_obs, "observation_id"),
    ):
        for rec in coll:
            _check_label_binding(
                rec["declared_label"],
                rec["declared_label_redacted"],
                f"{coll_name}[{rec[id_key]}].declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )

    # Cross-fleet / cross-surface / freshness / run_digest binding
    _MAX_RECORD_AGE_SECONDS = 86_400 * 7
    all_rec_dts = [
        rec["recorded_at_utc"]
        for coll in (norm_steps, norm_journals, norm_invs, norm_consents, norm_reverts, norm_obs)
        for rec in coll
    ]
    window_anchor_dt = as_of_dt if as_of_dt is not None else (max(all_rec_dts) if all_rec_dts else None)

    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(fl_id):
            stale_records.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["surface"] != surf and rec["surface"] != "generic_fixture" and surf != "generic_fixture":
            stale_records.append(f"cross_surface_replay:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_non_current:{kind}:{rid}")
        if as_of_dt is not None and rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_recorded_at:{kind}:{rid}")
        if window_anchor_dt is not None and (window_anchor_dt - rec["recorded_at_utc"]).total_seconds() > _MAX_RECORD_AGE_SECONDS:
            stale_records.append(f"stale_ancient_recorded_at:{kind}:{rid}")
        if rec["run_canon_id"] != run_cid:
            stale_records.append(f"cross_session_run_id_mismatch:{kind}:{rid}")
        if eff_run_dig is not None:
            if rec["run_digest"] is None:
                unknown_reasons.append(f"missing_run_digest:{kind}:{rid}")
            elif rec["run_digest"] != eff_run_dig:
                stale_records.append(f"stale_run_digest:{kind}:{rid}")

    def _check_event_ts(dt: datetime | None, field: str, kind: str, rid: str) -> None:
        if dt is None:
            return
        if as_of_dt is not None and dt > as_of_dt:
            stale_records.append(f"future_event_timestamp:{kind}:{rid}:{field}")
        if window_anchor_dt is not None and (window_anchor_dt - dt).total_seconds() > _MAX_RECORD_AGE_SECONDS:
            stale_records.append(f"stale_ancient_event_timestamp:{kind}:{rid}:{field}")

    for st in norm_steps:
        _check_rec_binding(st, "step", st["step_id"])
        _check_event_ts(st.get("executed_at_utc"), "executed_at_utc", "step", st["step_id"])
    for jrn in norm_journals:
        _check_rec_binding(jrn, "journal", jrn["journal_id"])
    for inv in norm_invs:
        _check_rec_binding(inv, "inverse", inv["inverse_id"])
    for con in norm_consents:
        _check_rec_binding(con, "consent", con["consent_id"])
        _check_event_ts(con.get("granted_at_utc"), "granted_at_utc", "consent", con["consent_id"])
    for rv in norm_reverts:
        _check_rec_binding(rv, "revert", rv["revert_id"])
        _check_event_ts(rv.get("reverted_at_utc"), "reverted_at_utc", "revert", rv["revert_id"])
    for obs in norm_obs:
        _check_rec_binding(obs, "observation", obs["observation_id"])

    # Scope resolution
    inv_scope = inv_dict["declared_scope"] if inv_dict else None
    inv_scope_unk = bool(inv_dict["declared_scope_unknown"]) if inv_dict else False
    inv_scope_whole = bool(inv_dict["declared_scope_whole"]) if inv_dict else False
    if top_scope_unk:
        unknown_kinds.append("unknown_declared_scope:declared_scope")
    if inv_scope_unk:
        unknown_kinds.append("unknown_declared_scope:inventory.declared_scope")
    if top_scope is not None and inv_scope is not None and not top_scope_unk and not inv_scope_unk and top_scope != inv_scope:
        contradictions.append("declared_scope_mismatch_inventory")
    safe_scope = top_scope if top_scope is not None else inv_scope
    whole_scope_claimed = bool(top_scope_whole or inv_scope_whole)
    if safe_scope is None:
        unknown_reasons.append("missing_declared_scope")

    step_by_canon = {s["canon_id"]: s for s in norm_steps}
    jrn_by_canon = {j["canon_id"]: j for j in norm_journals}
    inv_by_canon = {i["canon_id"]: i for i in norm_invs}
    con_by_canon = {c["canon_id"]: c for c in norm_consents}
    rv_by_canon = {r["canon_id"]: r for r in norm_reverts}
    obs_by_canon = {o["canon_id"]: o for o in norm_obs}

    # ------------------------------------------------------------------
    # 1) Inventory completeness & weakening
    # ------------------------------------------------------------------
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            journal_violations.append("whole_run_without_inventory")
    else:
        for label_name, id_key, cnt_key, present_set in (
            ("step_ids", "declared_step_ids", "declared_step_count", set(step_by_canon.keys())),
            ("journal_ids", "declared_journal_ids", "declared_journal_count", set(jrn_by_canon.keys())),
            ("inverse_ids", "declared_inverse_ids", "declared_inverse_count", set(inv_by_canon.keys())),
            ("consent_ids", "declared_consent_ids", "declared_consent_count", set(con_by_canon.keys())),
            ("revert_ids", "declared_revert_ids", "declared_revert_count", set(rv_by_canon.keys())),
            ("observation_ids", "declared_observation_ids", "declared_observation_count", set(obs_by_canon.keys())),
        ):
            decl_ids = inv_dict[id_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is not None:
                decl_set = {_canon_id(x) for x in decl_ids}
                for missing_id in sorted(decl_set - present_set):
                    out_of_inventory_items.append(f"inventory_missing_{label_name}:{missing_id}")
                for extra_id in sorted(present_set - decl_set):
                    out_of_inventory_items.append(f"inventory_extra_{label_name}:{extra_id}")
            if decl_cnt is not None and decl_cnt != len(present_set):
                contradictions.append(f"inventory_count_mismatch_{label_name}")
        if inv_dict["declared_target_ids"] is not None:
            decl_tgts = {_canon_id(x) for x in inv_dict["declared_target_ids"]}
            for st in sorted(norm_steps, key=lambda x: x["canon_id"]):
                if st["target_canon_id"] is None:
                    ghost_records.append(f"unbound_step_target:{st['step_id']}")
                elif st["target_canon_id"] not in decl_tgts:
                    out_of_inventory_items.append(f"step_target_out_of_inventory:{st['step_id']}")

    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise InverseJournalFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REFERENCE_INV_KEYS)
        if unk_ref:
            raise InverseJournalFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk_ref}")
        for ref_key, present_set, tag in (
            ("step_ids", set(step_by_canon.keys()), "dropped_step"),
            ("journal_ids", set(jrn_by_canon.keys()), "dropped_journal"),
            ("inverse_ids", set(inv_by_canon.keys()), "dropped_inverse"),
            ("consent_ids", set(con_by_canon.keys()), "dropped_consent"),
            ("revert_ids", set(rv_by_canon.keys()), "dropped_revert"),
            ("observation_ids", set(obs_by_canon.keys()), "dropped_observation"),
            ("unjournaled_step_ids", set(step_by_canon.keys()), "dropped_unjournaled_step"),
            ("failed_revert_ids", set(rv_by_canon.keys()), "dropped_failed_revert"),
            ("irreversible_step_ids", set(step_by_canon.keys()), "dropped_irreversible_step"),
            ("sparse_observation_ids", set(obs_by_canon.keys()), "dropped_sparse_observation"),
        ):
            raw_rids = _validate_id_list(reference_inventory.get(ref_key), f"reference_inventory.{ref_key}", redactions)
            if raw_rids is not None:
                for rid_item in sorted({_canon_id(x) for x in raw_rids} - present_set):
                    inventory_weakening.append(f"{tag}:{rid_item}")

    if len(norm_steps) == 0:
        unknown_reasons.append("zero_step_denominator")

    # Sort steps by VALUE (step_seq, planned_at_utc, canon_id) — NEVER list position
    ordered_steps = sorted(
        norm_steps, key=lambda s: (s["step_seq"], s["planned_at_utc"], s["canon_id"])
    )

    # ------------------------------------------------------------------
    # 2) Journal & Inverse cross-record binding + pre-execution ordering
    # ------------------------------------------------------------------
    jrns_by_step: dict[str, list[dict[str, Any]]] = {}
    invs_by_step: dict[str, list[dict[str, Any]]] = {}
    jrn_dup_or_orphan = 0
    inv_bound_pre = inv_post_exec = inv_orphan = inv_scope_widened = inv_unk = 0

    for jrn in sorted(norm_journals, key=lambda x: x["canon_id"]):
        jid = jrn["journal_id"]
        scid = jrn["step_canon_id"]
        if jrn["scope_level_unknown"]:
            unknown_kinds.append("unknown_journal_scope_level")
        if scid is None:
            ghost_records.append(f"unbound_journal_step:{jid}")
            jrn_dup_or_orphan += 1
        elif scid not in step_by_canon:
            ghost_records.append(f"ghost_journal_step:{jid}")
            jrn_dup_or_orphan += 1
        else:
            jrns_by_step.setdefault(scid, []).append(jrn)
            st_rec = step_by_canon[scid]
            if st_rec["expected_journal_canon"] is not None and st_rec["expected_journal_canon"] != jrn["canon_id"]:
                contradictions.append(f"journal_step_backref_mismatch:{jid}")
                journal_violations.append(f"journal_step_backref_mismatch:{jid}")
            if st_rec["target_canon_id"] is not None:
                if jrn["target_canon_id"] is None:
                    ghost_records.append(f"unbound_journal_target:{jid}")
                    journal_violations.append(f"unbound_journal_target:{jid}")
                elif jrn["target_canon_id"] != st_rec["target_canon_id"]:
                    contradictions.append(f"journal_target_mismatch_step:{jid}")
                    journal_violations.append(f"journal_target_mismatch_step:{jid}")
            if jrn["inverse_canon_id"] is None or jrn["inverse_canon_id"] not in inv_by_canon:
                ghost_records.append(f"ghost_journal_inverse:{jid}")
            elif jrn["inverse_digest"] is None:
                unknown_reasons.append(f"journal_missing_inverse_digest:{jid}")
            else:
                inv_rec = inv_by_canon[jrn["inverse_canon_id"]]
                if inv_rec["inverse_digest"] is not None and inv_rec["inverse_digest"] != jrn["inverse_digest"]:
                    stale_records.append(f"stale_inverse_digest_mismatch:{jid}")
                    contradictions.append(f"journal_inverse_digest_mismatch:{jid}")
            if st_rec["pre_state_digest"] is not None and jrn["pre_state_digest"] is not None and st_rec["pre_state_digest"] != jrn["pre_state_digest"]:
                contradictions.append(f"journal_pre_state_digest_mismatch:{jid}")
            if jrn["pre_state_digest"] is None:
                unknown_reasons.append(f"journal_missing_pre_state_digest:{jid}")
            # Scope containment: journal cannot widen scope beyond owning step
            if jrn["scope_level_unknown"] or st_rec["scope_level_unknown"]:
                unknown_reasons.append(f"journal_or_step_scope_unknown:{jid}")
            elif SCOPE_LEVEL_RANK[jrn["scope_level"]] > SCOPE_LEVEL_RANK[st_rec["scope_level"]]:
                journal_violations.append(f"journal_widens_scope_level:{jid}")
            j_widen, j_wreason = _scope_tags_widen(jrn["scope_tags"], st_rec["scope_tags"])
            if j_widen:
                journal_violations.append(f"journal_{j_wreason}:{jid}")
        if jrn["inverse_canon_id"] is not None and jrn["inverse_canon_id"] not in inv_by_canon:
            journal_violations.append(f"journal_references_missing_inverse:{jid}")

    for inv in sorted(norm_invs, key=lambda x: x["canon_id"]):
        iid = inv["inverse_id"]
        scid = inv["step_canon_id"]
        jcid = inv["journal_canon_id"]
        if inv["inverse_kind_unknown"]:
            unknown_kinds.append("unknown_inverse_kind")
        if inv["scope_level_unknown"]:
            unknown_kinds.append("unknown_inverse_scope_level")
        if scid is None or scid not in step_by_canon:
            ghost_records.append(f"ghost_inverse_step:{iid}")
            inv_orphan += 1
            unknown_reasons.append(f"orphan_inverse:{iid}")
            continue
        invs_by_step.setdefault(scid, []).append(inv)
        st_rec = step_by_canon[scid]
        inv_problem = False
        if st_rec["expected_inverse_canon"] is not None and st_rec["expected_inverse_canon"] != inv["canon_id"]:
            contradictions.append(f"inverse_step_backref_mismatch:{iid}")
            inverse_violations.append(f"inverse_step_backref_mismatch:{iid}")
            inv_problem = True
        if jcid is None or jcid not in jrn_by_canon:
            ghost_records.append(f"ghost_inverse_journal:{iid}")
            inv_orphan += 1
            inv_problem = True
            continue
        jrn_rec = jrn_by_canon[jcid]
        if jrn_rec["step_canon_id"] != scid or jrn_rec["inverse_canon_id"] != inv["canon_id"]:
            contradictions.append(f"inverse_journal_backref_mismatch:{iid}")
            inverse_violations.append(f"inverse_journal_backref_mismatch:{iid}")
            inv_problem = True
        if st_rec["target_canon_id"] is not None:
            if inv["target_canon_id"] is None:
                ghost_records.append(f"unbound_inverse_target:{iid}")
                inverse_violations.append(f"unbound_inverse_target:{iid}")
                inv_problem = True
            elif inv["target_canon_id"] != st_rec["target_canon_id"]:
                contradictions.append(f"inverse_target_mismatch_step:{iid}")
                inverse_violations.append(f"inverse_target_mismatch_step:{iid}")
                inv_problem = True
        # Scope containment: inverse cannot widen scope beyond owning step
        step_rank = SCOPE_LEVEL_RANK[st_rec["scope_level"]]
        inv_rank = SCOPE_LEVEL_RANK[inv["scope_level"]]
        widened = False
        if inv["scope_level_unknown"] or st_rec["scope_level_unknown"]:
            unknown_reasons.append(f"inverse_or_step_scope_unknown:{iid}")
            inv_problem = True
        elif inv_rank > step_rank:
            inverse_violations.append(f"inverse_widens_scope_level:{iid}")
            widened = True
        i_widen, i_wreason = _scope_tags_widen(inv["scope_tags"], st_rec["scope_tags"])
        if i_widen:
            inverse_violations.append(f"inverse_{i_wreason}:{iid}")
            widened = True
        if widened:
            inv_scope_widened += 1
            continue
        if inv["inverse_digest"] is None:
            unknown_reasons.append(f"inverse_missing_digest:{iid}")
            inv_unk += 1
            continue
        if jrn_rec["inverse_digest"] is not None and inv["inverse_digest"] != jrn_rec["inverse_digest"]:
            stale_records.append(f"stale_inverse_digest:{iid}")
            inv_unk += 1
            continue
        # No-op inverse detection: degenerate unless explicitly read_only + noop_read
        is_declared_noop_read = (st_rec["action_kind"] == "read_only" and inv["inverse_kind"] == "noop_read")
        if inv["inverse_kind"] == "noop_read" and st_rec["action_kind"] != "read_only":
            inverse_violations.append(f"noop_inverse_on_mutating_step:{iid}")
            inv_unk += 1
            continue
        if not is_declared_noop_read:
            if st_rec["post_state_digest"] is not None and inv["inverse_digest"] == st_rec["post_state_digest"]:
                unknown_reasons.append(f"noop_inverse_digest_equals_post_state:{iid}")
                inv_unk += 1
                continue
            if st_rec["pre_state_digest"] is not None and inv["inverse_digest"] == st_rec["pre_state_digest"]:
                unknown_reasons.append(f"noop_inverse_digest_equals_pre_state:{iid}")
                inv_unk += 1
                continue
            if (
                st_rec["pre_state_digest"] is not None
                and st_rec["post_state_digest"] is not None
                and st_rec["pre_state_digest"] == st_rec["post_state_digest"]
            ):
                unknown_reasons.append(f"noop_step_unchanged_state_digest:{iid}")
                inv_unk += 1
                continue
        # Pre-execution ordering by VALUE (timestamps & sequence numbers)
        post_exec = False
        if st_rec["executed"]:
            if st_rec["executed_at_utc"] is None:
                unknown_reasons.append(f"step_missing_executed_at_utc:{st_rec['step_id']}")
                inv_unk += 1
                continue
            if inv["recorded_at_utc"] > st_rec["executed_at_utc"] or jrn_rec["journaled_at_utc"] > st_rec["executed_at_utc"]:
                post_exec = True
            if inv["inverse_seq"] > st_rec["step_seq"] or jrn_rec["journal_seq"] > st_rec["step_seq"]:
                post_exec = True
        if post_exec:
            inv_post_exec += 1
            inverse_violations.append(f"inverse_recorded_after_execution:{iid}")
            if inv["declared_pre_journaled"] is True or jrn_rec["declared_pre_exec"] is True:
                contradictions.append(f"post_exec_inverse_claimed_pre_journaled:{iid}")
        elif inv_problem or inv["inverse_kind_unknown"]:
            inv_unk += 1
        else:
            inv_bound_pre += 1

    # Step-level journal denominator
    jrn_pre_exec = jrn_no_pre = jrn_not_exec = jrn_unk = 0
    step_has_valid_pre_inverse: dict[str, bool] = {}
    for st in ordered_steps:
        sid = st["step_id"]
        scid = st["canon_id"]
        if st["action_kind_unknown"]:
            unknown_kinds.append("unknown_step_action_kind")
        if st["declared_reversibility_unknown"]:
            unknown_kinds.append("unknown_step_reversibility")
        if st["scope_level_unknown"]:
            unknown_kinds.append("unknown_step_scope_level")
        if st["target_canon_id"] is None:
            ghost_records.append(f"unbound_step_target:{sid}")
        s_jrns = jrns_by_step.get(scid, [])
        s_invs = invs_by_step.get(scid, [])
        if len(s_jrns) > 1:
            contradictions.append(f"duplicate_step_journal:{sid}")
            journal_violations.append(f"duplicate_step_journal:{sid}")
        if len(s_invs) > 1:
            contradictions.append(f"duplicate_step_inverse:{sid}")
            inverse_violations.append(f"duplicate_step_inverse:{sid}")
        if not st["executed"]:
            jrn_not_exec += 1
            step_has_valid_pre_inverse[scid] = False
            continue
        if st["expected_journal_canon"] is None:
            unknown_reasons.append(f"step_missing_expected_journal_id:{sid}")
        if st["expected_inverse_canon"] is None:
            unknown_reasons.append(f"step_missing_expected_inverse_id:{sid}")
        if st["pre_state_digest"] is None:
            unknown_reasons.append(f"step_missing_pre_state_digest:{sid}")
        if st["post_state_digest"] is None:
            unknown_reasons.append(f"step_missing_post_state_digest:{sid}")
        if len(s_jrns) != 1 or len(s_invs) != 1:
            jrn_no_pre += 1
            step_has_valid_pre_inverse[scid] = False
            partial_reasons.append(f"step_without_proven_pre_inverse:{sid}")
            if not s_jrns:
                unknown_reasons.append(f"step_missing_journal:{sid}")
            if not s_invs:
                unknown_reasons.append(f"step_missing_inverse:{sid}")
            continue
        jrn_rec = s_jrns[0]
        inv_rec = s_invs[0]
        if st["executed_at_utc"] is None:
            jrn_unk += 1
            step_has_valid_pre_inverse[scid] = False
            continue
        pre_ok = (
            st["expected_journal_canon"] is not None
            and st["expected_inverse_canon"] is not None
            and st["pre_state_digest"] is not None
            and st["post_state_digest"] is not None
            and jrn_rec["pre_state_digest"] is not None
            and jrn_rec["inverse_canon_id"] == inv_rec["canon_id"]
            and inv_rec["journal_canon_id"] == jrn_rec["canon_id"]
            and jrn_rec["inverse_digest"] is not None
            and inv_rec["inverse_digest"] == jrn_rec["inverse_digest"]
            and jrn_rec["journaled_at_utc"] <= st["executed_at_utc"]
            and inv_rec["recorded_at_utc"] <= st["executed_at_utc"]
            and jrn_rec["journal_seq"] <= st["step_seq"]
            and inv_rec["inverse_seq"] <= st["step_seq"]
            and not jrn_rec["scope_level_unknown"]
            and not inv_rec["scope_level_unknown"]
            and not st["scope_level_unknown"]
            and SCOPE_LEVEL_RANK[jrn_rec["scope_level"]] <= SCOPE_LEVEL_RANK[st["scope_level"]]
            and SCOPE_LEVEL_RANK[inv_rec["scope_level"]] <= SCOPE_LEVEL_RANK[st["scope_level"]]
            and not _scope_tags_widen(jrn_rec["scope_tags"], st["scope_tags"])[0]
            and not _scope_tags_widen(inv_rec["scope_tags"], st["scope_tags"])[0]
            and (
                st["target_canon_id"] is None
                or (
                    jrn_rec["target_canon_id"] == st["target_canon_id"]
                    and inv_rec["target_canon_id"] == st["target_canon_id"]
                )
            )
            and not inv_rec["inverse_kind_unknown"]
            and (
                (st["action_kind"] == "read_only" and inv_rec["inverse_kind"] == "noop_read")
                or (
                    inv_rec["inverse_kind"] != "noop_read"
                    and inv_rec["inverse_digest"] != st["post_state_digest"]
                    and inv_rec["inverse_digest"] != st["pre_state_digest"]
                    and st["pre_state_digest"] != st["post_state_digest"]
                )
            )
        )
        if pre_ok:
            jrn_pre_exec += 1
            step_has_valid_pre_inverse[scid] = True
        else:
            jrn_no_pre += 1
            step_has_valid_pre_inverse[scid] = False
            partial_reasons.append(f"step_without_proven_pre_inverse:{sid}")

    journal_denominator = {
        "steps_total": len(ordered_steps),
        "journaled_pre_exec": jrn_pre_exec,
        "executed_without_pre_journal": jrn_no_pre,
        "not_executed": jrn_not_exec,
        "unknown": jrn_unk,
        "reconciled": (jrn_pre_exec + jrn_no_pre + jrn_not_exec + jrn_unk) == len(ordered_steps),
    }
    inverse_denominator = {
        "inverses_total": len(norm_invs),
        "bound_pre_exec": inv_bound_pre,
        "post_exec": inv_post_exec,
        "unbound_or_orphan": inv_orphan,
        "scope_widened": inv_scope_widened,
        "unknown": inv_unk,
        "reconciled": (inv_bound_pre + inv_post_exec + inv_orphan + inv_scope_widened + inv_unk) == len(norm_invs),
    }

    # ------------------------------------------------------------------
    # 3) Irreversible shape & step-bound consent denominator
    # ------------------------------------------------------------------
    consents_by_step: dict[str, list[dict[str, Any]]] = {}
    for con in sorted(norm_consents, key=lambda x: x["canon_id"]):
        cid = con["consent_id"]
        if con["action_kind_unknown"]:
            unknown_kinds.append("unknown_consent_action_kind")
        if con["scope_level_unknown"]:
            unknown_kinds.append("unknown_consent_scope_level")
        if con["blanket"] or con["scope_level"] in ("whole_run", "fleet_wide"):
            consent_violations.append(f"blanket_consent_rejected:{cid}")
        if con["step_canon_id"] is None or con["step_canon_id"] not in step_by_canon:
            ghost_records.append(f"ghost_consent_step:{cid}")
            consent_violations.append(f"ghost_consent_step:{cid}")
        else:
            consents_by_step.setdefault(con["step_canon_id"], []).append(con)

    irrev_total = cons_valid = cons_missing = cons_invalid = rev_unk = 0
    for st in ordered_steps:
        sid = st["step_id"]
        scid = st["canon_id"]
        rev_cls, rev_notes = _derive_step_reversibility(
            st["action_kind"],
            st["action_kind_unknown"],
            st["action_verb"],
            st["declared_reversibility"],
            st["declared_reversibility_unknown"],
        )
        for rn in rev_notes:
            if rn.startswith("contradiction_"):
                contradictions.append(f"{rn}:{sid}")
            else:
                unknown_reasons.append(f"{rn}:{sid}")
        if rev_cls == "reversible":
            # Residual #9: reconcile every consent attached to a reversible step too
            for con in consents_by_step.get(scid, []):
                if con["blanket"] or con["scope_level"] in ("whole_run", "fleet_wide"):
                    consent_violations.append(f"blanket_consent_rejected:{con['consent_id']}")
                if not con["granted"]:
                    consent_violations.append(f"consent_not_granted:{sid}:{con['consent_id']}")
                if st["target_canon_id"] is not None and con["target_canon_id"] != st["target_canon_id"]:
                    consent_violations.append(f"consent_target_mismatch:{sid}:{con['consent_id']}")
                if not st["action_kind_unknown"] and con["action_kind"] != st["action_kind"]:
                    consent_violations.append(f"consent_action_mismatch:{sid}:{con['consent_id']}")
                if con["consent_digest"] is None:
                    unknown_reasons.append(f"consent_missing_digest:{sid}:{con['consent_id']}")
                if st["executed"] and con["granted_at_utc"] is not None and st["executed_at_utc"] is not None and con["granted_at_utc"] > st["executed_at_utc"]:
                    consent_violations.append(f"consent_granted_after_execution:{sid}:{con['consent_id']}")
            continue
        irrev_total += 1
        if rev_cls == "unknown_irreversible":
            rev_unk += 1
        step_cons = consents_by_step.get(scid, [])
        if st["expected_consent_canon"] is not None and st["expected_consent_canon"] not in con_by_canon:
            ghost_records.append(f"ghost_expected_consent:{sid}")
        if st["executed"] and st["expected_consent_canon"] is None:
            unknown_reasons.append(f"step_missing_expected_consent_id:{sid}")
        if not step_cons:
            cons_missing += 1
            if st["executed"]:
                consent_violations.append(f"irreversible_executed_without_consent:{sid}")
            else:
                unknown_reasons.append(f"irreversible_unexecuted_missing_consent:{sid}")
            continue
        if len(step_cons) > 1:
            cons_invalid += 1
            consent_violations.append(f"ambiguous_multiple_consents:{sid}")
            continue
        con = step_cons[0]
        bad_con = False
        if con["blanket"] or con["scope_level"] in ("whole_run", "fleet_wide"):
            bad_con = True
        if not con["granted"]:
            bad_con = True
            consent_violations.append(f"consent_not_granted:{sid}")
        if st["expected_consent_canon"] is not None and st["expected_consent_canon"] != con["canon_id"]:
            bad_con = True
            contradictions.append(f"consent_step_backref_mismatch:{sid}")
        if st["target_canon_id"] is not None and con["target_canon_id"] != st["target_canon_id"]:
            bad_con = True
            consent_violations.append(f"consent_target_mismatch:{sid}")
        if not st["action_kind_unknown"] and con["action_kind"] != st["action_kind"]:
            bad_con = True
            consent_violations.append(f"consent_action_mismatch:{sid}")
        if con["consent_digest"] is None:
            bad_con = True
            unknown_reasons.append(f"consent_missing_digest:{sid}")
        if st["executed"] and st["expected_consent_canon"] is None:
            bad_con = True
        if st["executed"]:
            if st["executed_at_utc"] is None or con["granted_at_utc"] is None:
                bad_con = True
                unknown_reasons.append(f"consent_timing_unproven:{sid}")
            elif con["granted_at_utc"] > st["executed_at_utc"]:
                bad_con = True
                consent_violations.append(f"consent_granted_after_execution:{sid}")
        if bad_con:
            cons_invalid += 1
            if st["executed"]:
                consent_violations.append(f"irreversible_executed_with_invalid_consent:{sid}")
        else:
            cons_valid += 1

    consent_denominator = {
        "irreversible_steps": irrev_total,
        "consented_valid": cons_valid,
        "missing_consent": cons_missing,
        "invalid_consent": cons_invalid,
        "unknown_reversibility": rev_unk,
        "reconciled": (cons_valid + cons_missing + cons_invalid) == irrev_total,
    }

    # ------------------------------------------------------------------
    # 4) Snap-back / revert denominator (reverse execution order)
    # ------------------------------------------------------------------
    target_step_seq: int | None = None
    if sb_target_cid is not None:
        if sb_target_cid not in step_by_canon:
            ghost_records.append(f"ghost_snap_back_target:{sb_target_raw}")
            unknown_reasons.append(f"snap_back_target_unresolved:{sb_target_raw}")
        else:
            target_step_seq = step_by_canon[sb_target_cid]["step_seq"]
            if not step_has_valid_pre_inverse.get(sb_target_cid, False) and step_by_canon[sb_target_cid]["executed"]:
                snapback_violations.append(f"snap_back_target_without_pre_inverse:{sb_target_raw}")

    executed_steps = [s for s in reversed(ordered_steps) if s["executed"]]
    if sb_req and ordered_steps:
        if target_step_seq is not None:
            steps_to_revert = [s for s in executed_steps if s["step_seq"] >= target_step_seq]
        else:
            steps_to_revert = list(executed_steps)
    else:
        steps_to_revert = []

    steps_to_revert_canon = {s["canon_id"] for s in steps_to_revert}
    subset_of_executed = len(steps_to_revert) < len(executed_steps)
    if whole_scope_claimed:
        if not sb_req:
            snapback_violations.append("whole_run_claim_without_snapback_requested")
        if subset_of_executed:
            for skipped in executed_steps:
                if skipped["canon_id"] not in steps_to_revert_canon:
                    snapback_violations.append(f"subset_reverted_presented_as_whole_run:{skipped['step_id']}")
        if reference_inventory is not None:
            ref_sids = _validate_id_list(reference_inventory.get("step_ids"), "reference_inventory.step_ids", redactions)
            if ref_sids is not None and not {_canon_id(x) for x in ref_sids}.issubset(set(step_by_canon.keys())):
                snapback_violations.append("subset_steps_presented_as_whole_run")

    any_expected_revert_declared = any(s["expected_revert_canon"] is not None for s in ordered_steps)
    expected_by_revert: dict[str, list[str]] = {}
    for st in ordered_steps:
        if st["expected_revert_canon"] is not None:
            expected_by_revert.setdefault(st["expected_revert_canon"], []).append(st["canon_id"])
            if st["expected_revert_canon"] not in rv_by_canon:
                ghost_records.append(f"ghost_expected_revert:{st['step_id']}")
                unknown_reasons.append(f"ghost_expected_revert:{st['step_id']}")

    decl_target_canon_set: set[str] | None = (
        {_canon_id(x) for x in inv_dict["declared_target_ids"]}
        if (inv_dict is not None and inv_dict["declared_target_ids"] is not None)
        else None
    )

    reverts_by_step: dict[str, list[dict[str, Any]]] = {}
    rv_reverted = rv_partial = rv_failed = rv_not_rev = rv_invalid = rv_unk = 0
    step_rv_records: list[tuple[int, dict[str, Any]]] = []

    for rv in sorted(norm_reverts, key=lambda x: x["canon_id"]):
        rvid = rv["revert_id"]
        scid = rv["step_canon_id"]
        if rv["declared_outcome_unknown"]:
            unknown_kinds.append("unknown_revert_declared_outcome")
        if scid is None or scid not in step_by_canon:
            ghost_records.append(f"ghost_revert_step:{rvid}")
            rv_invalid += 1
            snapback_violations.append(f"ghost_revert_step:{rvid}")
            continue
        st_rec = step_by_canon[scid]
        reverts_by_step.setdefault(scid, []).append(rv)
        derived = _derive_revert_outcome(rv, st_rec)
        if not st_rec["executed"]:
            snapback_violations.append(f"revert_of_unexecuted_step:{rvid}")
        elif sb_req and scid not in steps_to_revert_canon:
            snapback_violations.append(f"unexpected_revert_outside_snapback_scope:{rvid}")
            derived = "invalid_revert"
        # Bidirectional expected_revert_id binding when declared
        if any_expected_revert_declared:
            exp_r_steps = expected_by_revert.get(rv["canon_id"], [])
            if not exp_r_steps:
                ghost_records.append(f"orphan_unexpected_revert:{rvid}")
                snapback_violations.append(f"orphan_unexpected_revert:{rvid}")
                derived = "invalid_revert"
            elif len(exp_r_steps) > 1:
                contradictions.append(f"revert_expected_by_multiple_steps:{rvid}")
                snapback_violations.append(f"revert_expected_by_multiple_steps:{rvid}")
                derived = "invalid_revert"
            elif exp_r_steps[0] != scid:
                contradictions.append(f"revert_step_backref_mismatch:{rvid}")
                snapback_violations.append(f"revert_step_backref_mismatch:{rvid}")
                derived = "invalid_revert"
        # Revert target MUST be present and match both owning step and declared target inventory
        if rv["target_canon_id"] is None:
            ghost_records.append(f"unbound_revert_target:{rvid}")
            snapback_violations.append(f"unbound_revert_target:{rvid}")
            derived = "unknown"
        elif decl_target_canon_set is not None and rv["target_canon_id"] not in decl_target_canon_set:
            ghost_records.append(f"ghost_revert_target:{rvid}")
            snapback_violations.append(f"ghost_revert_target:{rvid}")
            derived = "unknown"
        elif st_rec["target_canon_id"] is None:
            ghost_records.append(f"unbound_step_target_for_revert:{rvid}")
            snapback_violations.append(f"unbound_step_target_for_revert:{rvid}")
            derived = "unknown"
        elif rv["target_canon_id"] != st_rec["target_canon_id"]:
            contradictions.append(f"revert_target_mismatch_step:{rvid}")
            snapback_violations.append(f"revert_target_mismatch_step:{rvid}")
            derived = "invalid_revert"
        if rv["pre_state_digest"] is None:
            unknown_reasons.append(f"revert_missing_pre_state_digest:{rvid}")
            if derived == "reverted":
                derived = "unknown"
        if rv["restored_state_digest"] is None:
            unknown_reasons.append(f"revert_missing_restored_state_digest:{rvid}")
            if derived == "reverted":
                derived = "unknown"
        if rv["journal_canon_id"] is None or rv["journal_canon_id"] not in jrn_by_canon:
            ghost_records.append(f"ghost_revert_journal:{rvid}")
            derived = "unknown"
        elif jrn_by_canon[rv["journal_canon_id"]]["step_canon_id"] != scid:
            contradictions.append(f"revert_journal_mismatch_step:{rvid}")
            derived = "invalid_revert"
        if rv["inverse_canon_id"] is None or rv["inverse_canon_id"] not in inv_by_canon:
            ghost_records.append(f"ghost_revert_inverse:{rvid}")
            derived = "unknown"
        else:
            rv_inv = inv_by_canon[rv["inverse_canon_id"]]
            if rv_inv["step_canon_id"] != scid:
                contradictions.append(f"revert_inverse_mismatch_step:{rvid}")
                derived = "invalid_revert"
            else:
                is_declared_noop_read = (st_rec["action_kind"] == "read_only" and rv_inv["inverse_kind"] == "noop_read")
                if rv_inv["inverse_kind"] == "noop_read" and st_rec["action_kind"] != "read_only":
                    derived = "invalid_revert"
                elif not is_declared_noop_read and (
                    (st_rec["post_state_digest"] is not None and rv_inv["inverse_digest"] == st_rec["post_state_digest"])
                    or (st_rec["pre_state_digest"] is not None and rv_inv["inverse_digest"] == st_rec["pre_state_digest"])
                    or (
                        st_rec["pre_state_digest"] is not None
                        and st_rec["post_state_digest"] is not None
                        and st_rec["pre_state_digest"] == st_rec["post_state_digest"]
                    )
                ):
                    if derived == "reverted":
                        derived = "unknown"
        if st_rec["executed"] and st_rec["executed_at_utc"] is not None and rv["reverted_at_utc"] is not None:
            if rv["reverted_at_utc"] < st_rec["executed_at_utc"]:
                contradictions.append(f"revert_before_execution_timestamp:{rvid}")
                derived = "invalid_revert"
        if rv["declared_outcome"] is not None and not rv["declared_outcome_unknown"]:
            if rv["declared_outcome"] != derived:
                contradictions.append(f"revert_claimed_{rv['declared_outcome']}_actual_{derived}:{rvid}")
                if rv["declared_outcome"] == "reverted" and derived in ("partial_revert", "failed", "unknown", "invalid_revert"):
                    snapback_violations.append(f"partial_or_failed_revert_claimed_restored:{rvid}")
        if derived == "reverted":
            rv_reverted += 1
            step_rv_records.append((st_rec["step_seq"], rv))
        elif derived == "partial_revert":
            rv_partial += 1
            partial_reasons.append(f"partial_revert:{rvid}")
            step_rv_records.append((st_rec["step_seq"], rv))
        elif derived == "failed":
            rv_failed += 1
            snapback_violations.append(f"revert_failed:{rvid}")
            step_rv_records.append((st_rec["step_seq"], rv))
        elif derived == "invalid_revert":
            rv_invalid += 1
        else:
            rv_unk += 1
            unknown_reasons.append(f"revert_outcome_unknown:{rvid}")

    # Double-revert & contradictory revert outcomes per step
    for st in ordered_steps:
        sid = st["step_id"]
        scid = st["canon_id"]
        s_rvs = reverts_by_step.get(scid, [])
        if len(s_rvs) > 1:
            contradictions.append(f"double_revert:{sid}")
            snapback_violations.append(f"double_revert:{sid}")
            outs = {_derive_revert_outcome(r, st) for r in s_rvs}
            if len(outs) > 1:
                contradictions.append(f"contradictory_revert_outcomes:{sid}")

    # Reverse execution order check: higher step_seq must revert at or before lower step_seq
    # Check BOTH revert_seq ordering and reverted_at_utc ordering independently.
    if len(step_rv_records) >= 2:
        by_rv_seq = sorted(
            step_rv_records,
            key=lambda item: (item[1]["revert_seq"], item[1]["canon_id"]),
        )
        for i in range(1, len(by_rv_seq)):
            prev_seq, prev_rv = by_rv_seq[i - 1]
            cur_seq, cur_rv = by_rv_seq[i]
            if cur_seq > prev_seq:
                snapback_violations.append(f"out_of_order_revert:{cur_rv['revert_id']}_after_{prev_rv['revert_id']}")
        timed_rvs = [(s, r) for s, r in step_rv_records if r["reverted_at_utc"] is not None]
        if len(timed_rvs) >= 2:
            by_rv_ts = sorted(
                timed_rvs,
                key=lambda item: (item[1]["reverted_at_utc"], item[1]["canon_id"]),
            )
            for i in range(1, len(by_rv_ts)):
                prev_seq, prev_rv = by_rv_ts[i - 1]
                cur_seq, cur_rv = by_rv_ts[i]
                if cur_seq > prev_seq and cur_rv["reverted_at_utc"] > prev_rv["reverted_at_utc"]:
                    snapback_violations.append(f"out_of_order_revert_timestamp:{cur_rv['revert_id']}_after_{prev_rv['revert_id']}")

    # Missing reverts for target executed steps
    for st in steps_to_revert:
        scid = st["canon_id"]
        if scid not in reverts_by_step:
            rv_not_rev += 1
            unknown_reasons.append(f"step_not_reverted:{st['step_id']}")
            if whole_scope_claimed:
                snapback_violations.append(f"subset_reverted_presented_as_whole_run:{st['step_id']}")

    if sb_req and len(steps_to_revert) == 0 and len(ordered_steps) > 0:
        unknown_reasons.append("zero_executed_steps_for_snapback")

    rv_denom_total = rv_reverted + rv_partial + rv_failed + rv_not_rev + rv_invalid + rv_unk
    snapback_denominator = {
        "executed_steps_total": len(executed_steps),
        "subset_of_executed": subset_of_executed,
        "steps_reverted_target": len(steps_to_revert),
        "reverts_total": rv_denom_total,
        "reverted_verified": rv_reverted,
        "partial_revert": rv_partial,
        "failed": rv_failed,
        "not_reverted": rv_not_rev,
        "invalid_revert": rv_invalid,
        "unknown": rv_unk,
        "reconciled": (rv_reverted + rv_partial + rv_failed + rv_not_rev + rv_invalid + rv_unk) == rv_denom_total,
    }

    # ------------------------------------------------------------------
    # 5) Observation denominator (accessibility-tree first + coverage)
    # ------------------------------------------------------------------
    obs_rich = obs_sp_fb = obs_sp_nofb = obs_miss_ctrl = obs_unk = 0
    obs_by_step: dict[str, list[dict[str, Any]]] = {}
    cov_num = eff_policy["min_control_coverage_num"]
    cov_den = eff_policy["min_control_coverage_den"]

    for obs in sorted(norm_obs, key=lambda x: x["canon_id"]):
        oid = obs["observation_id"]
        scid = obs["step_canon_id"]
        if obs["observation_kind_unknown"]:
            unknown_kinds.append("unknown_observation_kind")
        bind_ok = True
        if scid is None or scid not in step_by_canon:
            ghost_records.append(f"ghost_observation_step:{oid}")
            bind_ok = False
        else:
            obs_by_step.setdefault(scid, []).append(obs)
            st_rec = step_by_canon[scid]
            if st_rec["target_canon_id"] is not None:
                if obs["target_canon_id"] is None:
                    ghost_records.append(f"unbound_observation_target:{oid}")
                    observation_violations.append(f"unbound_observation_target:{oid}")
                    bind_ok = False
                elif obs["target_canon_id"] != st_rec["target_canon_id"]:
                    contradictions.append(f"observation_target_mismatch_step:{oid}")
                    observation_violations.append(f"observation_target_mismatch_step:{oid}")
                    bind_ok = False
        decl_c = obs["declared_controls_count"]
        obs_c = obs["observed_controls_count"]
        if obs["control_ids"] is not None:
            canon_cids = [_canon_id(x) for x in obs["control_ids"]]
            distinct_cids = set(canon_cids)
            if len(distinct_cids) != len(canon_cids):
                duplicate_items.append(f"duplicate_observation_control_id:{oid}")
                if len(distinct_cids) != obs_c:
                    contradictions.append(f"observation_control_ids_duplicate_inflates_count:{oid}")
                obs_c = len(distinct_cids)
            elif len(obs["control_ids"]) != obs_c:
                contradictions.append(f"observation_control_ids_count_mismatch:{oid}")
        if not bind_ok or obs["observation_kind_unknown"]:
            obs_unk += 1
            unknown_reasons.append(f"observation_unknown:{oid}")
            continue
        if obs_c > decl_c:
            contradictions.append(f"observed_controls_exceed_declared:{oid}")
            obs_unk += 1
            continue
        if decl_c == 0:
            obs_miss_ctrl += 1
            unknown_reasons.append(f"observation_missing_controls:{oid}")
            if obs["absent_action_claimed"]:
                observation_violations.append(f"absent_control_claimed_absent_action:{oid}")
            continue
        is_rich = (obs_c * cov_den) >= (cov_num * decl_c)
        if is_rich:
            if obs["screenshot_fallback_used"]:
                observation_violations.append(f"unnecessary_screenshot_fallback:{oid}")
                obs_unk += 1
            else:
                obs_rich += 1
        else:
            if obs["absent_action_claimed"]:
                observation_violations.append(f"absent_control_claimed_absent_action:{oid}")
            if obs["screenshot_fallback_used"]:
                if obs["screenshot_cost"] is None or obs["screenshot_cost"] < 1:
                    observation_violations.append(f"screenshot_fallback_missing_cost:{oid}")
                    obs_sp_nofb += 1
                elif obs["screenshot_cost"] > eff_policy["max_screenshot_cost"]:
                    observation_violations.append(f"screenshot_fallback_cost_exceeded:{oid}")
                    obs_sp_fb += 1
                else:
                    obs_sp_fb += 1
                screenshot_fallbacks.append(
                    {
                        "observation_id": oid,
                        "step_id": obs["step_id"],
                        "observed_controls": obs_c,
                        "declared_controls": decl_c,
                        "screenshot_cost": obs["screenshot_cost"],
                    }
                )
                unknown_reasons.append(f"sparse_observation_with_fallback:{oid}")
            else:
                obs_sp_nofb += 1
                unknown_reasons.append(f"sparse_observation_no_fallback:{oid}")

    unobserved_steps = 0
    for st in ordered_steps:
        if st["requires_observation"] and st["canon_id"] not in obs_by_step:
            unobserved_steps += 1
            unknown_reasons.append(f"step_missing_observation:{st['step_id']}")

    obs_total = len(norm_obs)
    observation_denominator = {
        "observations_total": obs_total,
        "accessibility_rich": obs_rich,
        "sparse_with_fallback": obs_sp_fb,
        "sparse_no_fallback": obs_sp_nofb,
        "missing_controls": obs_miss_ctrl,
        "unknown": obs_unk,
        "unobserved_steps": unobserved_steps,
        "reconciled": (obs_rich + obs_sp_fb + obs_sp_nofb + obs_miss_ctrl + obs_unk) == obs_total,
    }

    # Supplied inventory claims vs derived counts
    if inv_dict is not None:
        if inv_dict["claimed_steps_count"] is not None and inv_dict["claimed_steps_count"] != len(ordered_steps):
            contradictions.append("claimed_steps_count_mismatch_derived")
        if inv_dict["claimed_journaled_count"] is not None and inv_dict["claimed_journaled_count"] != jrn_pre_exec:
            contradictions.append("claimed_journaled_count_mismatch_derived")
        if inv_dict["claimed_reverted_count"] is not None and inv_dict["claimed_reverted_count"] != rv_reverted:
            contradictions.append("claimed_reverted_count_mismatch_derived")
        if inv_dict["claimed_restored_complete"] is True and (
            rv_reverted < 1
            or rv_partial > 0
            or rv_failed > 0
            or rv_not_rev > 0
            or rv_invalid > 0
            or rv_unk > 0
            or jrn_no_pre > 0
            or jrn_unk > 0
            or len(ordered_steps) == 0
        ):
            contradictions.append("claimed_restored_complete_contradicts_shape")

    # Secret/path redaction alone never passes
    if redactions:
        binding_violations.append("secret_or_identifier_redacted_in_input")

    # Favourable label against non-complete state demotes verdict
    if _is_favourable_label(safe_lbl):
        if (
            journal_violations
            or inverse_violations
            or consent_violations
            or snapback_violations
            or observation_violations
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or len(ordered_steps) == 0
            or jrn_no_pre > 0
            or jrn_unk > 0
            or inv_post_exec > 0
            or inv_orphan > 0
            or inv_scope_widened > 0
            or inv_unk > 0
            or cons_missing > 0
            or cons_invalid > 0
            or rv_reverted < 1
            or rv_partial > 0
            or rv_failed > 0
            or rv_not_rev > 0
            or rv_invalid > 0
            or rv_unk > 0
            or obs_sp_fb > 0
            or obs_sp_nofb > 0
            or obs_miss_ctrl > 0
            or obs_unk > 0
            or unobserved_steps > 0
        ):
            unknown_reasons.append("favourable_label_with_non_complete_state")

    # ------------------------------------------------------------------
    # Verdict derivation
    # ------------------------------------------------------------------
    has_block = bool(
        journal_violations
        or inverse_violations
        or consent_violations
        or snapback_violations
        or observation_violations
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
        or len(ordered_steps) == 0
        or jrn_unk > 0
        or inv_orphan > 0
        or inv_unk > 0
        or rv_not_rev > 0
        or rv_unk > 0
        or rv_reverted < 1
        or obs_sp_fb > 0
        or obs_sp_nofb > 0
        or obs_miss_ctrl > 0
        or obs_unk > 0
        or unobserved_steps > 0
        or not journal_denominator["reconciled"]
        or not inverse_denominator["reconciled"]
        or not consent_denominator["reconciled"]
        or not snapback_denominator["reconciled"]
        or not observation_denominator["reconciled"]
    )
    has_partial = bool(partial_reasons or jrn_no_pre > 0 or rv_partial > 0)

    reasons = sorted(
        set(
            journal_violations
            + inverse_violations
            + consent_violations
            + snapback_violations
            + observation_violations
            + binding_violations
            + contradictions
            + stale_records
            + out_of_inventory_items
            + duplicate_items
            + ghost_records
            + unknown_kinds
            + inventory_weakening
            + unknown_reasons
            + polarity_unknown_reasons
            + partial_reasons
        )
    )

    if has_block:
        verdict = VERDICT_BLOCKED
        phase = "blocked"
    elif polarity_unknown_reasons:
        verdict = VERDICT_UNKNOWN_POLARITY
        phase = "unknown"
    elif has_partial and not any(r.startswith("zero_step") or r.startswith("missing_inventory") or r.startswith("sparse_") or r.startswith("observation_missing") or r.startswith("unknown_") for r in reasons):
        verdict = VERDICT_PARTIAL
        phase = "partial"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_RESTORED_COMPLETE
        phase = "reconciled"

    counts = {
        "steps_total": len(ordered_steps),
        "journaled_pre_exec": jrn_pre_exec,
        "executed_without_pre_journal": jrn_no_pre,
        "not_executed": jrn_not_exec,
        "journal_unknown": jrn_unk,
        "inverses_total": len(norm_invs),
        "inverses_bound_pre_exec": inv_bound_pre,
        "inverses_post_exec": inv_post_exec,
        "inverses_unbound_or_orphan": inv_orphan,
        "inverses_scope_widened": inv_scope_widened,
        "inverses_unknown": inv_unk,
        "irreversible_steps": irrev_total,
        "consented_valid": cons_valid,
        "missing_consent": cons_missing,
        "invalid_consent": cons_invalid,
        "unknown_reversibility": rev_unk,
        "steps_reverted_target": len(steps_to_revert),
        "reverts_total": rv_denom_total,
        "reverted_verified": rv_reverted,
        "partial_revert": rv_partial,
        "failed_revert": rv_failed,
        "not_reverted": rv_not_rev,
        "invalid_revert": rv_invalid,
        "revert_unknown": rv_unk,
        "observations_total": obs_total,
        "accessibility_rich": obs_rich,
        "sparse_with_fallback": obs_sp_fb,
        "sparse_no_fallback": obs_sp_nofb,
        "missing_controls": obs_miss_ctrl,
        "observation_unknown": obs_unk,
        "unobserved_steps": unobserved_steps,
        "journal_violations_count": len(journal_violations),
        "inverse_violations_count": len(inverse_violations),
        "consent_violations_count": len(consent_violations),
        "snapback_violations_count": len(snapback_violations),
        "observation_violations_count": len(observation_violations),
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
        "job_run_id": run_id,
        "run_digest": eff_run_dig,
        "journal_phase": phase,
        "surface": surf,
        "fleet_id": fl_id,
        "node_id": nd_id,
        "as_of_utc": as_of_utc,
        "declared_scope": safe_scope,
        "declared_label": safe_lbl,
        "snap_back_requested": sb_req,
        "snap_back_target_step_id": sb_target_raw,
        "verdict": verdict,
        "absence_claimable": False,
        "unkeyed_seal_notice": "unkeyed SHA-256 tamper-evident checksum only (not a keyed signature)",
        "policy_seal": policy_seal,
        "policy_floors": {
            "min_control_coverage_num": cov_num,
            "min_control_coverage_den": cov_den,
            "max_screenshot_cost": eff_policy["max_screenshot_cost"],
        },
        "journal_denominator": journal_denominator,
        "inverse_denominator": inverse_denominator,
        "consent_denominator": consent_denominator,
        "snapback_denominator": snapback_denominator,
        "observation_denominator": observation_denominator,
        "screenshot_fallbacks": screenshot_fallbacks,
        "counts": counts,
        "journal_violations": journal_violations,
        "inverse_violations": inverse_violations,
        "consent_violations": consent_violations,
        "snapback_violations": snapback_violations,
        "observation_violations": observation_violations,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "ghost_records": ghost_records,
        "unknown_kinds": unknown_kinds,
        "inventory_weakening": inventory_weakening,
        "secret_redactions": redactions,
        "reasons": reasons,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Shared verdict-vs-shape guard & seal verification
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "steps_total",
        "journaled_pre_exec",
        "executed_without_pre_journal",
        "not_executed",
        "journal_unknown",
        "inverses_total",
        "inverses_bound_pre_exec",
        "inverses_post_exec",
        "inverses_unbound_or_orphan",
        "inverses_scope_widened",
        "inverses_unknown",
        "irreversible_steps",
        "consented_valid",
        "missing_consent",
        "invalid_consent",
        "unknown_reversibility",
        "steps_reverted_target",
        "reverts_total",
        "reverted_verified",
        "partial_revert",
        "failed_revert",
        "not_reverted",
        "invalid_revert",
        "revert_unknown",
        "observations_total",
        "accessibility_rich",
        "sparse_with_fallback",
        "sparse_no_fallback",
        "missing_controls",
        "observation_unknown",
        "unobserved_steps",
        "journal_violations_count",
        "inverse_violations_count",
        "consent_violations_count",
        "snapback_violations_count",
        "observation_violations_count",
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
        section="journal_denominator",
        total_key="steps_total",
        component_keys=("journaled_pre_exec", "executed_without_pre_journal", "not_executed", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("executed_without_pre_journal", "unknown"),
    ),
    DenominatorSpec(
        section="inverse_denominator",
        total_key="inverses_total",
        component_keys=("bound_pre_exec", "post_exec", "unbound_or_orphan", "scope_widened", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("post_exec", "unbound_or_orphan", "scope_widened", "unknown"),
    ),
    DenominatorSpec(
        section="consent_denominator",
        total_key="irreversible_steps",
        component_keys=("consented_valid", "missing_consent", "invalid_consent"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("missing_consent", "invalid_consent"),
    ),
    DenominatorSpec(
        section="snapback_denominator",
        total_key="reverts_total",
        component_keys=("reverted_verified", "partial_revert", "failed", "not_reverted", "invalid_revert", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("partial_revert", "failed", "not_reverted", "invalid_revert", "unknown"),
    ),
    DenominatorSpec(
        section="observation_denominator",
        total_key="observations_total",
        component_keys=("accessibility_rich", "sparse_with_fallback", "sparse_no_fallback", "missing_controls", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("sparse_with_fallback", "sparse_no_fallback", "missing_controls", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("steps_total", "journal_denominator", "steps_total"),
    ("journaled_pre_exec", "journal_denominator", "journaled_pre_exec"),
    ("executed_without_pre_journal", "journal_denominator", "executed_without_pre_journal"),
    ("not_executed", "journal_denominator", "not_executed"),
    ("journal_unknown", "journal_denominator", "unknown"),
    ("inverses_total", "inverse_denominator", "inverses_total"),
    ("inverses_bound_pre_exec", "inverse_denominator", "bound_pre_exec"),
    ("inverses_post_exec", "inverse_denominator", "post_exec"),
    ("inverses_unbound_or_orphan", "inverse_denominator", "unbound_or_orphan"),
    ("inverses_scope_widened", "inverse_denominator", "scope_widened"),
    ("inverses_unknown", "inverse_denominator", "unknown"),
    ("irreversible_steps", "consent_denominator", "irreversible_steps"),
    ("consented_valid", "consent_denominator", "consented_valid"),
    ("missing_consent", "consent_denominator", "missing_consent"),
    ("invalid_consent", "consent_denominator", "invalid_consent"),
    ("unknown_reversibility", "consent_denominator", "unknown_reversibility"),
    ("steps_reverted_target", "snapback_denominator", "steps_reverted_target"),
    ("reverts_total", "snapback_denominator", "reverts_total"),
    ("reverted_verified", "snapback_denominator", "reverted_verified"),
    ("partial_revert", "snapback_denominator", "partial_revert"),
    ("failed_revert", "snapback_denominator", "failed"),
    ("not_reverted", "snapback_denominator", "not_reverted"),
    ("invalid_revert", "snapback_denominator", "invalid_revert"),
    ("revert_unknown", "snapback_denominator", "unknown"),
    ("observations_total", "observation_denominator", "observations_total"),
    ("accessibility_rich", "observation_denominator", "accessibility_rich"),
    ("sparse_with_fallback", "observation_denominator", "sparse_with_fallback"),
    ("sparse_no_fallback", "observation_denominator", "sparse_no_fallback"),
    ("missing_controls", "observation_denominator", "missing_controls"),
    ("observation_unknown", "observation_denominator", "unknown"),
    ("unobserved_steps", "observation_denominator", "unobserved_steps"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("journal_violations_count", "journal_violations"),
    ("inverse_violations_count", "inverse_violations"),
    ("consent_violations_count", "consent_violations"),
    ("snapback_violations_count", "snapback_violations"),
    ("observation_violations_count", "observation_violations"),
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


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, cross-check via shared verdict_shape_guard, and re-derive if source given."""
    if not isinstance(report, Mapping):
        raise InverseJournalFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise InverseJournalFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise InverseJournalFailure("verdict_contradiction", "report.absence_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="journal_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {"steps_total", "journaled_pre_exec", "inverses_total", "inverses_bound_pre_exec", "reverted_verified"}
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "executed_without_pre_journal",
                    "journal_unknown",
                    "inverses_post_exec",
                    "inverses_unbound_or_orphan",
                    "inverses_scope_widened",
                    "inverses_unknown",
                    "missing_consent",
                    "invalid_consent",
                    "partial_revert",
                    "failed_revert",
                    "not_reverted",
                    "invalid_revert",
                    "revert_unknown",
                    "sparse_with_fallback",
                    "sparse_no_fallback",
                    "missing_controls",
                    "observation_unknown",
                    "unobserved_steps",
                    "journal_violations_count",
                    "inverse_violations_count",
                    "consent_violations_count",
                    "snapback_violations_count",
                    "observation_violations_count",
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
                    "journal_violations",
                    "inverse_violations",
                    "consent_violations",
                    "snapback_violations",
                    "observation_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "ghost_records",
                    "unknown_kinds",
                    "inventory_weakening",
                    "secret_redactions",
                    "reasons",
                }
            ),
        )
    except VerdictShapeViolation as exc:
        raise InverseJournalFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise InverseJournalFailure("type_error", "source must be a mapping")
        rederived = evaluate_inverse_journal_snapback(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise InverseJournalFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise InverseJournalFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_ijs_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + verdict_shape_guard + optional source re-derivation before KG export."""
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["job_run_id"]
    subj = f"urn:ijs:run:{_canon_id(run_id)}"
    c = report["counts"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "ijs:schema", "object": REPORT_SCHEMA},
        {"subject": subj, "predicate": "ijs:verdict", "object": report["verdict"]},
        {"subject": subj, "predicate": "ijs:journal_phase", "object": report["journal_phase"]},
        {"subject": subj, "predicate": "ijs:absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "ijs:verification_mode", "object": ver["verification_mode"]},
        {"subject": subj, "predicate": "ijs:report_seal", "object": ver["report_seal"]},
        {"subject": subj, "predicate": "ijs:steps_total", "object": str(c["steps_total"])},
        {"subject": subj, "predicate": "ijs:journaled_pre_exec", "object": str(c["journaled_pre_exec"])},
        {"subject": subj, "predicate": "ijs:inverses_bound_pre_exec", "object": str(c["inverses_bound_pre_exec"])},
        {"subject": subj, "predicate": "ijs:irreversible_steps", "object": str(c["irreversible_steps"])},
        {"subject": subj, "predicate": "ijs:reverted_verified", "object": str(c["reverted_verified"])},
        {"subject": subj, "predicate": "ijs:partial_revert", "object": str(c["partial_revert"])},
        {"subject": subj, "predicate": "ijs:failed_revert", "object": str(c["failed_revert"])},
        {"subject": subj, "predicate": "ijs:sparse_with_fallback", "object": str(c["sparse_with_fallback"])},
    ]
    return {
        "schema": KG_SCHEMA,
        "job_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified inverse-journal snap-back report to portal_hub surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "job_run_id": report["job_run_id"],
        "verdict": report["verdict"],
        "journal_phase": report["journal_phase"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "journal_denominator": report["journal_denominator"],
        "inverse_denominator": report["inverse_denominator"],
        "consent_denominator": report["consent_denominator"],
        "snapback_denominator": report["snapback_denominator"],
        "observation_denominator": report["observation_denominator"],
        "screenshot_fallbacks": report["screenshot_fallbacks"],
        "counts": report["counts"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified inverse-journal snap-back report to model_gateway surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    return {
        "surface": "model_gateway",
        "job_run_id": report["job_run_id"],
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "steps_total": c["steps_total"],
        "journaled_pre_exec": c["journaled_pre_exec"],
        "reverted_verified": c["reverted_verified"],
        "irreversible_steps": c["irreversible_steps"],
        "missing_consent": c["missing_consent"],
        "sparse_with_fallback": c["sparse_with_fallback"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified inverse-journal snap-back report to policy_compile gate surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    policy_gate_pass = (
        report["verdict"] == VERDICT_RESTORED_COMPLETE
        and c["executed_without_pre_journal"] == 0
        and c["inverses_post_exec"] == 0
        and c["inverses_scope_widened"] == 0
        and c["missing_consent"] == 0
        and c["invalid_consent"] == 0
        and c["partial_revert"] == 0
        and c["failed_revert"] == 0
        and c["not_reverted"] == 0
        and c["invalid_revert"] == 0
    )
    return {
        "surface": "policy_compile",
        "job_run_id": report["job_run_id"],
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "policy_gate_pass": policy_gate_pass,
        "journaled_pre_exec": c["journaled_pre_exec"],
        "reverted_verified": c["reverted_verified"],
        "missing_consent": c["missing_consent"],
        "partial_revert": c["partial_revert"],
        "failed_revert": c["failed_revert"],
    }
