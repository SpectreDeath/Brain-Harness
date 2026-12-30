"""PiRoam #5: Effective place-inheritance provenance evaluator (override/disable/private).

Pure-stdlib offline evaluator inspired by the *concept* of Pi Roam's hierarchical
place configuration model (``global -> workspace -> session`` with explicit
override, disable, and private boundary semantics; ``piroam-mining-2026-12-28.md``
#5). Zero third-party dependencies, zero external code/text copied, no
Pi/Roam/Chord/Durable/Radius/Node stack adopted, zero ``eval``/``exec``. Live
multiplayer place sync, network config stores, shell tool registries, and live
session prompt runtimes remain parked offline pending a separate bounds decision
and are de-scoped in CARD.

Key invariants:
- **Inheritance denominator**: for every session, all unique items declared at
  its ancestor places reconcile strictly both directions:
  ``declared_total == effective + overridden + disabled + shadowed +
  private_blocked + unknown``. None silently dropped, none counted twice.
- **Override-chain denominator**: every override names the item it overrides,
  the level it overrides from, and retains the loser in provenance. Chains
  reconcile end-to-end (``global -> workspace -> session``): broken/missing
  links = ``unknown`` (never nearest-name guess); self-override, override of
  nonexistent item, cross-kind override, and override cycles are ``blocked``.
- **Disable semantics by shape**: disabled tools/skills/instructions/defaults
  must be absent from both the effective set and the agent-visible describe
  surface. A disable label with an item still reachable = contradiction
  ``blocked``. Re-enabling a disabled item at a lower level requires an
  explicit ``re_enable`` record with declared rule and provenance.
- **Private place boundary (both ways)**: ancestor config does not flow into a
  private place, and session content does not flow up or out. Leaks in either
  direction are ``blocked``. Private-boundary items are counted as
  ``private_blocked`` in the denominator, never dropped to shrink it.
- **Conflict & kind separation**: same-name different-kind (``tool`` vs
  ``skill`` vs ``instruction`` vs ``default``) are never conflated. Ambiguous
  same-level duplicates are ``unknown``, never last-wins.
- **Prompt assembly denominator**: instructions/skills/tools/defaults actually
  in the prompt reconcile both directions against the effective set; gaps or
  extras are named (``partial`` / ``blocked``). Ordering claims derive strictly
  from declared order rules, never list position alone.
- **Policy floors & unkeyed SHA-256 seals**: unknown keys block at every level;
  ``null`` policy resolves to bounded ``DEFAULT_POLICY``; strict types
  throughout. Seals (``pippl:`` .. ``piprep:``) are declared unkeyed
  tamper-evident checksums, NOT keyed cryptographic signatures.
- **Mechanism-level verdict-vs-shape cross-check**: every export and projection
  surface runs ``_compose.verdict_shape_guard.check_verdict_shape`` before
  projecting so resealed verdict flips cannot export verbatim.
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
import unicodedata
from typing import Any

from .polarity_guard import (
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
)
from .record_binding_guard import (
    _check_declared_label_strict,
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

POLICY_SCHEMA = "compose_core.pip_policy/1"
INVENTORY_SCHEMA = "compose_core.pip_inventory/1"
PLACE_SCHEMA = "compose_core.pip_place/1"
ITEM_SCHEMA = "compose_core.pip_item/1"
OVERRIDE_SCHEMA = "compose_core.pip_override/1"
DISABLE_SCHEMA = "compose_core.pip_disable/1"
SESSION_SCHEMA = "compose_core.pip_session/1"
REPORT_SCHEMA = "compose_core.pip_report/1"
KG_SCHEMA = "compose_core.pip_kg_triples/1"

POLICY_SEAL_PREFIX = "pippl:"
INVENTORY_SEAL_PREFIX = "pipinv:"
PLACE_SEAL_PREFIX = "pipplc:"
ITEM_SEAL_PREFIX = "pipitm:"
OVERRIDE_SEAL_PREFIX = "pipovr:"
DISABLE_SEAL_PREFIX = "pipdis:"
SESSION_SEAL_PREFIX = "pipses:"
REPORT_SEAL_PREFIX = "piprep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_multiplayer_place_sync",
    "live_network_config_store",
    "live_shell_tool_registry",
    "live_session_prompt_runtime",
)

PLACE_KINDS: frozenset[str] = frozenset({"global", "workspace", "session"})
PLACE_KIND_RANK: dict[str, int] = {"global": 0, "workspace": 1, "session": 2}
_PLACE_KIND_ALIASES: dict[str, str] = {
    "global": "global",
    "root": "global",
    "workspace": "workspace",
    "ws": "workspace",
    "session": "session",
    "sess": "session",
}

ITEM_KINDS: frozenset[str] = frozenset({"instruction", "tool", "skill", "default"})
_ITEM_KIND_ALIASES: dict[str, str] = {
    "instruction": "instruction",
    "instructions": "instruction",
    "tool": "tool",
    "tools": "tool",
    "skill": "skill",
    "skills": "skill",
    "default": "default",
    "defaults": "default",
}

PLACE_VISIBILITIES: frozenset[str] = frozenset({"shared", "private"})
_VISIBILITY_ALIASES: dict[str, str] = {
    "shared": "shared",
    "inherited": "shared",
    "public": "shared",
    "private": "private",
    "isolated": "private",
}

OVERRIDE_RULES: frozenset[str] = frozenset({"explicit_override", "place_precedence", "pinned_default"})
DISABLE_ACTIONS: frozenset[str] = frozenset({"disable", "re_enable"})
REENABLE_RULES: frozenset[str] = frozenset({"explicit_reenable", "scoped_override"})
ORDER_RULES: frozenset[str] = frozenset(
    {"declared_order_asc", "level_then_declared_order", "kind_then_declared_order"}
)

OUTCOME_STATUSES: frozenset[str] = frozenset(
    {"effective", "overridden", "disabled", "shadowed", "private_blocked", "unknown"}
)

VERDICT_COMPLETE = "place_inheritance_complete_verified"
VERDICT_PARTIAL = "partial_place_inheritance"
VERDICT_BLOCKED = "blocked_inheritance_violation"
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
INHERITANCE_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "blocked", "unknown"})

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "inherited",
        "inheritance_verified",
        "place_inheritance",
        "place_inheritance_complete",
        "place_inheritance_complete_verified",
        "effective_set_verified",
        "override_reconciled",
        "disable_verified",
        "private_isolated",
        "clean",
        "complete",
        "verified",
        "reconciled",
        "safe",
        "approved",
    }
)

_PIP_LABEL_ALLOWED_TOKENS: tuple[str, ...] = (
    "place",
    "places",
    "inheritance",
    "inherited",
    "inherit",
    "effective",
    "override",
    "overridden",
    "overrides",
    "disable",
    "disabled",
    "disables",
    "enable",
    "enabled",
    "reenable",
    "shadowed",
    "private",
    "shared",
    "isolated",
    "isolation",
    "boundary",
    "global",
    "workspace",
    "session",
    "sessions",
    "item",
    "items",
    "instruction",
    "instructions",
    "tool",
    "tools",
    "skill",
    "skills",
    "default",
    "defaults",
    "prompt",
    "assembly",
    "order",
    "ordered",
    "chain",
    "provenance",
    "inventory",
    "fleet",
    "bounded",
    "reconciled",
    "clean",
    "complete",
    "verified",
    "safe",
    "approved",
    "set",
    "surface",
    "rule",
    "level",
    "config",
    "role",
    "roles",
    "describe",
    "scoped",
)

_MAX_HARD_LIMIT = 1_000_000
_MAX_CHAIN_DEPTH_CEILING = 16

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_valid_seals": True,
    "require_explicit_override_for_conflict": True,
    "require_explicit_reenable_rule": True,
    "enforce_private_boundary": True,
    "enforce_prompt_reconciliation": True,
    "enforce_declared_order": True,
    "block_ambiguous_same_level_duplicates": True,
    "allow_unknown_keys": False,
    "min_chain_depth": 1,
    "max_chain_depth": 3,
    "max_places": 256,
    "max_items": 4096,
    "max_overrides": 2048,
    "max_disables": 2048,
    "max_sessions": 128,
    "max_bytes": 2_000_000,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "declared_place_count",
        "declared_place_ids",
        "declared_item_count",
        "declared_item_ids",
        "declared_override_count",
        "declared_override_ids",
        "declared_disable_count",
        "declared_disable_ids",
        "declared_session_count",
        "declared_session_ids",
        "declared_scope",
        "fleet_id",
        "surface",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "place_ids",
        "item_ids",
        "override_ids",
        "disable_ids",
        "session_ids",
    }
)
ALLOWED_PLACE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "place_id",
        "place_kind",
        "parent_place_id",
        "visibility",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "place_seal",
    }
)
ALLOWED_ITEM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "item_id",
        "place_id",
        "item_name",
        "item_kind",
        "item_digest",
        "declared_order",
        "flows_in_from_ancestor",
        "flows_out_to_ancestor",
        "exposed_to_place_id",
        "reachable_on_describe",
        "declared_status_claim",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "item_seal",
    }
)
ALLOWED_OVERRIDE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "override_id",
        "place_id",
        "item_id",
        "overrides_item_id",
        "overrides_from_place_id",
        "override_rule",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "override_seal",
    }
)
ALLOWED_DISABLE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "disable_id",
        "place_id",
        "target_item_id",
        "target_item_name",
        "target_item_kind",
        "target_place_id",
        "disable_action",
        "reenable_rule",
        "lifts_disable_id",
        "still_reachable_on_describe",
        "in_effective_set_claim",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "disable_seal",
    }
)
ALLOWED_SESSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "place_id",
        "fleet_id",
        "surface",
        "effective_set_claims",
        "describe_surface_items",
        "prompt_items",
        "prompt_order_claimed",
        "declared_order_rule",
        "declared_inherited_from_place_ids",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "session_seal",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inheritance_run_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "node_id",
        "verdict",
        "inheritance_phase",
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
        "inheritance_denominator",
        "override_chain_denominator",
        "prompt_assembly_denominator",
        "per_session_effective",
        "per_session_denominators",
        "per_session_prompt_denominators",
        "per_level_inventory_coverage",
        "override_provenance",
        "disable_provenance",
        "private_boundary_leaks",
        "override_violations",
        "override_chain_broken",
        "disable_violations",
        "hierarchy_violations",
        "ambiguous_duplicates",
        "shadow_without_override_rule",
        "prompt_mismatches",
        "ordering_violations",
        "binding_violations",
        "contradictions",
        "stale_records",
        "out_of_inventory_items",
        "duplicate_items",
        "unknown_place_kinds",
        "unknown_item_kinds",
        "inventory_weakening",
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
_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all)(?:inheritance|places|place|config|configs|fleet|dataset|scope|sessions|hierarchy|chain|set|inventory)$",
    re.IGNORECASE,
)


def _is_whole_scope_claim(raw_scope: str | None) -> bool:
    if not raw_scope:
        return False
    if is_fleet_whole_scope(raw_scope):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


# ---------------------------------------------------------------------------
# Failure type, canonical JSON, seals, strict typing
# ---------------------------------------------------------------------------


class PlaceInheritanceFailure(ValueError):
    """Typed fail-closed error for PiRoam #5 effective place-inheritance provenance."""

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


def compute_place_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(PLACE_SEAL_PREFIX, rec, "place_seal")


def compute_item_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(ITEM_SEAL_PREFIX, rec, "item_seal")


def compute_override_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(OVERRIDE_SEAL_PREFIX, rec, "override_seal")


def compute_disable_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(DISABLE_SEAL_PREFIX, rec, "disable_seal")


def compute_session_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(SESSION_SEAL_PREFIX, rec, "session_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def compute_digest(label: str) -> str:
    """Deterministic SHA-256 digest helper for offline fixtures/tests."""
    return "sha256:" + _sha256_hex(label)


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise PlaceInheritanceFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if val < min_val or val > max_val:
        raise PlaceInheritanceFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise PlaceInheritanceFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise PlaceInheritanceFailure("type_error", f"{field} must be strict str")
    s = val.strip()
    if not allow_empty and not s:
        raise PlaceInheritanceFailure("empty_field", f"{field} must be non-empty")
    return s


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if not math.isfinite(obj):
            raise PlaceInheritanceFailure("out_of_bounds", f"Non-finite float at {path}")
        return
    if type(obj) is int and abs(obj) > 10**18:
        raise PlaceInheritanceFailure("out_of_bounds", f"Huge integer at {path}")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise PlaceInheritanceFailure("type_error", f"Non-string key at {path}")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    m = _ISO_UTC_RE.match(s)
    if not m:
        raise PlaceInheritanceFailure(
            "invalid_timestamp",
            f"{field} must be strict ISO-8601 UTC (YYYY-MM-DDTHH:MM:SSZ or +00:00)",
        )
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7)
    micro = int(frac.ljust(6, "0")) if frac else 0
    try:
        return datetime(year, month, day, hour, minute, second, micro, tzinfo=timezone.utc)
    except ValueError as exc:
        raise PlaceInheritanceFailure("invalid_timestamp", f"{field} invalid calendar datetime: {exc}") from exc


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise PlaceInheritanceFailure("missing_digest", f"{field} must be sha256:<64 hex>")
    s = _require_strict_str(val, field)
    m = _DIGEST_RE.match(s)
    if not m:
        raise PlaceInheritanceFailure("invalid_digest", f"{field} must be sha256:<64 hex>")
    return "sha256:" + m.group(1).lower()


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    """Meaning-preserving canonical form for ID cross-matching (case & hyphen/underscore)."""
    return _norm_token(raw)


_KIND_ADJACENCY_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"tool", "skill"}),
    frozenset({"instruction", "default"}),
)
_NAME_ALIAS_SUFFIX_RE = re.compile(
    r"(?:[_\-\s./:]+(?:v\d+(?:[._]\d+)*|r(?:ev)?\d*|rc\d*|\d+|alias|copy|clone|new|alt|repl|replacement|shadow|fork|shim|proxy|next|bis|beta|alpha|canary|prime|dup|backup|bak|temp|tmp))+$",
    re.IGNORECASE,
)
_NAME_ALIAS_PREFIX_RE = re.compile(
    r"^(?:new|alt|copy|clone|repl|replacement|shadow|fork|shim|proxy|next|my|tmp|temp|re)[_\-\s./:]+",
    re.IGNORECASE,
)
_TRAILING_VERSION_DIGIT_RE = re.compile(r"(?:v\d+(?:[._]\d+)*|\d+)$", re.IGNORECASE)
_CONFUSABLE_LEET_TRANS = str.maketrans(
    {
        "0": "o",
        "1": "l",
        "3": "e",
        "4": "a",
        "5": "s",
        "6": "g",
        "7": "t",
        "8": "b",
        "9": "g",
        "@": "a",
        "$": "s",
        "!": "i",
        "|": "l",
        # Common Cyrillic confusables
        "\u0430": "a",
        "\u0435": "e",
        "\u043e": "o",
        "\u0440": "p",
        "\u0441": "c",
        "\u0443": "y",
        "\u0445": "x",
        "\u0456": "i",
        "\u0455": "s",
        "\u0458": "j",
        # Common Greek confusables
        "\u03b1": "a",
        "\u03b5": "e",
        "\u03bf": "o",
        "\u03c1": "p",
        "\u03c4": "t",
        "\u03c7": "x",
        "\u03b9": "i",
        "\u03ba": "k",
        "\u03bd": "v",
    }
)


def _fold_confusable_leet(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text).lower()
    return nfkc.translate(_CONFUSABLE_LEET_TRANS)


def _collapse_char_runs(compact: str) -> str:
    return re.sub(r"([a-z0-9])\1+", r"\1", compact)


def _canon_disable_names(raw: str) -> frozenset[str]:
    """Canonical identity keys for binding disables across separator/case/alias/digit/leet renames."""
    nfkc = unicodedata.normalize("NFKC", raw).lower().strip()
    norm = _norm_token(nfkc)
    raw_forms: set[str] = set()
    if norm:
        raw_forms.add(norm)
    no_pref = _NAME_ALIAS_PREFIX_RE.sub("", norm).strip("_-./: ")
    if no_pref:
        raw_forms.add(no_pref)

    expanded: set[str] = set()
    for form in list(raw_forms):
        expanded.add(form)
        no_suf = _NAME_ALIAS_SUFFIX_RE.sub("", form).strip("_-./: ")
        if no_suf and len(re.sub(r"[^a-z0-9]", "", no_suf)) >= 3:
            expanded.add(no_suf)
        no_trail_dig = _TRAILING_VERSION_DIGIT_RE.sub("", form).strip("_-./: ")
        if no_trail_dig and len(re.sub(r"[^a-z0-9]", "", no_trail_dig)) >= 3:
            # Keep exact trailing digit only when stripping would turn distinct numbered roots like tool-1/tool-2 ambiguous.
            base_compact = re.sub(r"[^a-z0-9]", "", no_trail_dig)
            if base_compact and form != no_trail_dig and re.search(r"[a-z]", no_trail_dig[-1:]):
                expanded.add(no_trail_dig)

    names: set[str] = set()
    for form in expanded:
        compact = re.sub(r"[^a-z0-9]", "", form)
        if form:
            names.add(form)
        if compact:
            names.add(compact)
        folded = _fold_confusable_leet(form)
        folded_compact = re.sub(r"[^a-z0-9]", "", folded)
        if folded_compact:
            names.add(folded_compact)
            if len(folded_compact) >= 5:
                names.add(_collapse_char_runs(folded_compact))
        # Also strip trailing digits/version after leet folding (handles t00l-x2 -> tool-x2 -> toolx).
        f_no_suf = _NAME_ALIAS_SUFFIX_RE.sub("", folded).strip("_-./: ")
        f_no_suf_compact = re.sub(r"[^a-z0-9]", "", f_no_suf)
        if f_no_suf_compact and len(f_no_suf_compact) >= 3:
            names.add(f_no_suf_compact)
    return frozenset(names)


def _canon_disable_exact_folded(raw: str) -> frozenset[str]:
    """Folded core forms WITHOUT stripping trailing digits, for directional suffix-digit matching."""
    nfkc = unicodedata.normalize("NFKC", raw).lower().strip()
    norm = _norm_token(nfkc)
    out: set[str] = set()
    for form in (norm, _NAME_ALIAS_PREFIX_RE.sub("", norm).strip("_-./: ")):
        if not form:
            continue
        compact = re.sub(r"[^a-z0-9]", "", form)
        if compact:
            out.add(compact)
        folded_compact = re.sub(r"[^a-z0-9]", "", _fold_confusable_leet(form))
        if folded_compact:
            out.add(folded_compact)
    return frozenset(out)


def _disable_alias_name_match(dis_raw_names: set[str], item_raw_name: str) -> bool:
    """True when item matches disabled name via exact/folded/alias/suffix-digit identity.

    Preserves separation between distinct numbered sibling tools (e.g. ``tool-1`` vs ``tool-2``)
    while catching replacements such as ``tool-x2``, ``tool-x-2``, ``t00l-x``, ``t00l-x2``,
    ``tool-x-v2``, ``tool_x_alias``, ``tooll-x``, and homoglyph variants against ``tool-x``.
    """
    it_exact = _canon_disable_exact_folded(item_raw_name)
    it_all = _canon_disable_names(item_raw_name)
    for d_raw in dis_raw_names:
        d_exact = _canon_disable_exact_folded(d_raw)
        # 1. Direct or confusable/leet-folded match (e.g. tool-x == t00l-x == Tool.X)
        if d_exact & it_exact:
            return True
        # 2. Directional suffix-digit/alias/version match against disabled core (e.g. tool-x -> tool-x2, t00l-x2)
        for dc in d_exact:
            if len(dc) >= 4:
                for ic in it_exact:
                    if ic.startswith(dc):
                        rem = ic[len(dc) :]
                        if rem.isdigit() or re.fullmatch(r"v\d+", rem):
                            return True
        # 3. Alias word/separator/collapse match when disabled name has no trailing bare digit collision
        d_all = _canon_disable_names(d_raw)
        # Guard: if both are simple <word>-<digits> with different digits (e.g. tool-1 vs tool-2), do not conflate.
        d_num = re.fullmatch(r"([a-z]+)[_\-\s./:]*(\d+)", _norm_token(d_raw))
        i_num = re.fullmatch(r"([a-z]+)[_\-\s./:]*(\d+)", _norm_token(item_raw_name))
        if d_num and i_num and d_num.group(1) == i_num.group(1) and d_num.group(2) != i_num.group(2):
            continue
        if d_all & it_all:
            return True
    return False


def _kinds_compatible_for_disable(kind_a: str, kind_a_unk: bool, kind_b: str, kind_b_unk: bool) -> bool:
    """True when two item kinds match exactly, share a capability/declarative adjacency group, or one is unknown."""
    if kind_a_unk or kind_b_unk or kind_a == "unknown" or kind_b == "unknown":
        return True
    if kind_a == kind_b:
        return True
    return any(kind_a in grp and kind_b in grp for grp in _KIND_ADJACENCY_GROUPS)


def _disable_matches_item_identity(
    dis: Mapping[str, Any],
    dis_target: Mapping[str, Any] | None,
    item: Mapping[str, Any],
) -> bool:
    """True iff *dis* binds to *item* by exact id OR by canonical (name/alias/digit/leet + kind/adjacent-kind) identity."""
    if dis["target_item_canon_id"] == item["canon_id"]:
        return True
    dis_raw_names: set[str] = set()
    if dis_target is not None:
        dis_raw_names.add(dis_target["item_name"])
    if dis["target_item_name"] is not None:
        dis_raw_names.add(dis["target_item_name"])
    if not dis_raw_names:
        return False
    if not _disable_alias_name_match(dis_raw_names, item["item_name"]):
        return False
    d_kind = dis_target["item_kind"] if dis_target is not None else dis["target_item_kind"]
    d_kind_unk = dis_target["item_kind_unknown"] if dis_target is not None else dis["target_item_kind_unknown"]
    return _kinds_compatible_for_disable(d_kind, d_kind_unk, item["item_kind"], item["item_kind_unknown"])


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    if type(val) is not str:
        raise PlaceInheritanceFailure("type_error", f"{field} must be str or null")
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
        raise PlaceInheritanceFailure("secret_in_identifier", f"Secret shape rejected in {field}")
    if contains_identifier_label(s) and not _BENIGN_SERVICE_ID_RE.match(s):
        redactions.append({"field": field, "reason": "identifier_shape_in_id"})
        raise PlaceInheritanceFailure("identifier_leak", f"Identifier/PII shape rejected in {field}")
    if _pg_is_degenerate_text(s):
        raise PlaceInheritanceFailure("degenerate_id", f"Degenerate placeholder rejected in {field}")
    if not _ID_RE.match(s):
        raise PlaceInheritanceFailure("invalid_id", f"Invalid ID syntax in {field}")
    return s


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    expected = expected_fn(rec)
    if supplied is None:
        raise PlaceInheritanceFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    if type(supplied) is not str or supplied != expected:
        raise PlaceInheritanceFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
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
        extra_allowed_tokens=_PIP_LABEL_ALLOWED_TOKENS,
    )
    if strict_err is None:
        if _HEDGE_TOKEN_RE.search(raw_lbl):
            return "unknown", "hedged_label_modifier"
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
            "place_inheritance_complete",
            "effective_set_verified",
            "inheritance_verified",
            "override_reconciled",
            "disable_verified",
            "private_isolated",
            "fully_inherited",
            "all_inherited",
        )
    ):
        if not any(
            neg in nt
            for neg in ("not_", "no_", "unverified", "partial", "incomplete", "blocked", "failed", "leaked")
        ):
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
        raise PlaceInheritanceFailure("type_error", f"{field} must be list of str")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise PlaceInheritanceFailure("type_error", f"{field} must be sequence of str or null")
    out: list[str] = []
    for i, item in enumerate(raw):
        out.append(_validate_id(item, f"{field}[{i}]", redactions))
    return out


# ---------------------------------------------------------------------------
# Policy validation (floors enforced, null -> DEFAULT_POLICY)
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if policy is None:
        eff = dict(DEFAULT_POLICY)
        return eff, compute_policy_seal(eff)
    if not isinstance(policy, Mapping):
        raise PlaceInheritanceFailure("type_error", "policy must be mapping or null")
    _reject_float_nan_anywhere(policy, "policy")
    unk = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise PlaceInheritanceFailure("unknown_key", f"Unknown policy key(s): {unk}")
    eff = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise PlaceInheritanceFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
        elif k in (
            "require_valid_seals",
            "require_explicit_override_for_conflict",
            "require_explicit_reenable_rule",
            "enforce_private_boundary",
            "enforce_prompt_reconciliation",
            "enforce_declared_order",
            "block_ambiguous_same_level_duplicates",
        ):
            b = _require_strict_bool(v, f"policy.{k}")
            if not b:
                raise PlaceInheritanceFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
            eff[k] = b
        elif k == "allow_unknown_keys":
            b = _require_strict_bool(v, "policy.allow_unknown_keys")
            if b:
                raise PlaceInheritanceFailure("policy_floor_violation", "policy.allow_unknown_keys cannot be True")
            eff[k] = b
        elif k == "min_chain_depth":
            fl = _require_strict_int(v, "policy.min_chain_depth", min_val=1, max_val=_MAX_CHAIN_DEPTH_CEILING)
            eff[k] = fl
        elif k == "max_chain_depth":
            ceil = _require_strict_int(v, "policy.max_chain_depth", min_val=1, max_val=_MAX_CHAIN_DEPTH_CEILING)
            if ceil > DEFAULT_POLICY["max_chain_depth"]:
                raise PlaceInheritanceFailure(
                    "policy_floor_violation",
                    f"policy.max_chain_depth={ceil} exceeds floor ceiling {DEFAULT_POLICY['max_chain_depth']}",
                )
            eff[k] = ceil
        elif k.startswith("max_"):
            lim = _require_strict_int(v, f"policy.{k}", min_val=1, max_val=DEFAULT_POLICY[k])
            eff[k] = lim
    if eff["min_chain_depth"] > eff["max_chain_depth"]:
        raise PlaceInheritanceFailure(
            "policy_floor_violation",
            f"policy.min_chain_depth={eff['min_chain_depth']} > max_chain_depth={eff['max_chain_depth']}",
        )
    return eff, compute_policy_seal(eff)


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _normalize_places(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise PlaceInheritanceFailure("type_error", "places must be sequence or null")
    if len(raw_list) > max_items:
        raise PlaceInheritanceFailure("out_of_bounds", f"places length exceeds max_places={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise PlaceInheritanceFailure("type_error", f"places[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PLACE_KEYS)
        if unk:
            raise PlaceInheritanceFailure("unknown_key", f"Unknown key(s) in places[{idx}]: {unk}")
        if raw.get("schema") != PLACE_SCHEMA:
            raise PlaceInheritanceFailure("schema_mismatch", f"places[{idx}].schema must be {PLACE_SCHEMA}")
        _check_seal(raw, "place_seal", compute_place_seal, "places", idx)
        pid = _validate_id(raw.get("place_id"), f"places[{idx}].place_id", redactions)
        pkind, pkind_unk = _normalize_enum_closed(
            raw.get("place_kind"), f"places[{idx}].place_kind", PLACE_KINDS, _PLACE_KIND_ALIASES
        )
        parent_raw = raw.get("parent_place_id")
        parent_id = (
            _validate_id(parent_raw, f"places[{idx}].parent_place_id", redactions)
            if parent_raw is not None
            else None
        )
        vis, vis_unk = _normalize_enum_closed(
            raw.get("visibility"), f"places[{idx}].visibility", PLACE_VISIBILITIES, _VISIBILITY_ALIASES
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"places[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"places[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"places[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"places[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"places[{idx}].declared_label", redactions)
        cpid = _canon_id(pid)
        if cpid in seen_ids:
            dups.append(f"duplicate_place:{pid}")
            continue
        seen_ids.add(cpid)
        out.append(
            {
                "place_id": pid,
                "canon_id": cpid,
                "place_kind": pkind,
                "place_kind_unknown": pkind_unk,
                "parent_place_id": parent_id,
                "parent_canon_id": _canon_id(parent_id) if parent_id else None,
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


def _normalize_items(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise PlaceInheritanceFailure("type_error", "items must be sequence or null")
    if len(raw_list) > max_items:
        raise PlaceInheritanceFailure("out_of_bounds", f"items length exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise PlaceInheritanceFailure("type_error", f"items[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_ITEM_KEYS)
        if unk:
            raise PlaceInheritanceFailure("unknown_key", f"Unknown key(s) in items[{idx}]: {unk}")
        if raw.get("schema") != ITEM_SCHEMA:
            raise PlaceInheritanceFailure("schema_mismatch", f"items[{idx}].schema must be {ITEM_SCHEMA}")
        _check_seal(raw, "item_seal", compute_item_seal, "items", idx)
        iid = _validate_id(raw.get("item_id"), f"items[{idx}].item_id", redactions)
        pid = _validate_id(raw.get("place_id"), f"items[{idx}].place_id", redactions)
        iname = _validate_id(raw.get("item_name"), f"items[{idx}].item_name", redactions)
        ikind, ikind_unk = _normalize_enum_closed(
            raw.get("item_kind"), f"items[{idx}].item_kind", ITEM_KINDS, _ITEM_KIND_ALIASES
        )
        idig = _normalize_digest(raw.get("item_digest"), f"items[{idx}].item_digest")
        dord = (
            _require_strict_int(raw.get("declared_order"), f"items[{idx}].declared_order", min_val=0)
            if raw.get("declared_order") is not None
            else None
        )
        flows_in = _require_strict_bool(
            raw.get("flows_in_from_ancestor", False), f"items[{idx}].flows_in_from_ancestor"
        )
        flows_out = _require_strict_bool(
            raw.get("flows_out_to_ancestor", False), f"items[{idx}].flows_out_to_ancestor"
        )
        exposed_to = (
            _validate_id(raw.get("exposed_to_place_id"), f"items[{idx}].exposed_to_place_id", redactions)
            if raw.get("exposed_to_place_id") is not None
            else None
        )
        reachable = _require_strict_bool(
            raw.get("reachable_on_describe", True), f"items[{idx}].reachable_on_describe"
        )
        status_claim_raw = raw.get("declared_status_claim")
        status_claim: str | None = None
        if status_claim_raw is not None:
            sc_norm, sc_unk = _normalize_enum_closed(
                status_claim_raw,
                f"items[{idx}].declared_status_claim",
                OUTCOME_STATUSES,
                {
                    "inherited": "effective",
                    "effective": "effective",
                    "overridden": "overridden",
                    "disabled": "disabled",
                    "shadowed": "shadowed",
                    "private_blocked": "private_blocked",
                    "unknown": "unknown",
                },
            )
            status_claim = "unknown" if sc_unk else sc_norm
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"items[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"items[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"items[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"items[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"items[{idx}].declared_label", redactions)
        ciid = _canon_id(iid)
        if ciid in seen_ids:
            dups.append(f"duplicate_item:{iid}")
            continue
        seen_ids.add(ciid)
        out.append(
            {
                "item_id": iid,
                "canon_id": ciid,
                "place_id": pid,
                "place_canon_id": _canon_id(pid),
                "item_name": iname,
                "canon_name": _canon_id(iname),
                "item_kind": ikind,
                "item_kind_unknown": ikind_unk,
                "item_digest": idig,
                "declared_order": dord,
                "flows_in_from_ancestor": flows_in,
                "flows_out_to_ancestor": flows_out,
                "exposed_to_place_id": exposed_to,
                "exposed_to_canon_id": _canon_id(exposed_to) if exposed_to else None,
                "reachable_on_describe": reachable,
                "declared_status_claim": status_claim,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_overrides(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise PlaceInheritanceFailure("type_error", "overrides must be sequence or null")
    if len(raw_list) > max_items:
        raise PlaceInheritanceFailure("out_of_bounds", f"overrides length exceeds max_overrides={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise PlaceInheritanceFailure("type_error", f"overrides[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_OVERRIDE_KEYS)
        if unk:
            raise PlaceInheritanceFailure("unknown_key", f"Unknown key(s) in overrides[{idx}]: {unk}")
        if raw.get("schema") != OVERRIDE_SCHEMA:
            raise PlaceInheritanceFailure("schema_mismatch", f"overrides[{idx}].schema must be {OVERRIDE_SCHEMA}")
        _check_seal(raw, "override_seal", compute_override_seal, "overrides", idx)
        oid = _validate_id(raw.get("override_id"), f"overrides[{idx}].override_id", redactions)
        pid = _validate_id(raw.get("place_id"), f"overrides[{idx}].place_id", redactions)
        iid = _validate_id(raw.get("item_id"), f"overrides[{idx}].item_id", redactions)
        over_iid = (
            _validate_id(raw.get("overrides_item_id"), f"overrides[{idx}].overrides_item_id", redactions)
            if raw.get("overrides_item_id") is not None
            else None
        )
        over_pid = (
            _validate_id(raw.get("overrides_from_place_id"), f"overrides[{idx}].overrides_from_place_id", redactions)
            if raw.get("overrides_from_place_id") is not None
            else None
        )
        orule, orule_unk = _normalize_enum_closed(
            raw.get("override_rule"), f"overrides[{idx}].override_rule", OVERRIDE_RULES
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"overrides[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"overrides[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"overrides[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"overrides[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"overrides[{idx}].declared_label", redactions
        )
        coid = _canon_id(oid)
        if coid in seen_ids:
            dups.append(f"duplicate_override:{oid}")
            continue
        seen_ids.add(coid)
        out.append(
            {
                "override_id": oid,
                "canon_id": coid,
                "place_id": pid,
                "place_canon_id": _canon_id(pid),
                "item_id": iid,
                "item_canon_id": _canon_id(iid),
                "overrides_item_id": over_iid,
                "overrides_item_canon_id": _canon_id(over_iid) if over_iid else None,
                "overrides_from_place_id": over_pid,
                "overrides_from_place_canon_id": _canon_id(over_pid) if over_pid else None,
                "override_rule": orule,
                "override_rule_unknown": orule_unk,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_disables(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise PlaceInheritanceFailure("type_error", "disables must be sequence or null")
    if len(raw_list) > max_items:
        raise PlaceInheritanceFailure("out_of_bounds", f"disables length exceeds max_disables={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise PlaceInheritanceFailure("type_error", f"disables[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_DISABLE_KEYS)
        if unk:
            raise PlaceInheritanceFailure("unknown_key", f"Unknown key(s) in disables[{idx}]: {unk}")
        if raw.get("schema") != DISABLE_SCHEMA:
            raise PlaceInheritanceFailure("schema_mismatch", f"disables[{idx}].schema must be {DISABLE_SCHEMA}")
        _check_seal(raw, "disable_seal", compute_disable_seal, "disables", idx)
        did = _validate_id(raw.get("disable_id"), f"disables[{idx}].disable_id", redactions)
        pid = _validate_id(raw.get("place_id"), f"disables[{idx}].place_id", redactions)
        tiid = _validate_id(raw.get("target_item_id"), f"disables[{idx}].target_item_id", redactions)
        tname = (
            _validate_id(raw.get("target_item_name"), f"disables[{idx}].target_item_name", redactions)
            if raw.get("target_item_name") is not None
            else None
        )
        tkind_raw = raw.get("target_item_kind")
        if tkind_raw is not None:
            tkind, tkind_unk = _normalize_enum_closed(
                tkind_raw, f"disables[{idx}].target_item_kind", ITEM_KINDS, _ITEM_KIND_ALIASES
            )
        else:
            tkind, tkind_unk = "unknown", True
        tpid = (
            _validate_id(raw.get("target_place_id"), f"disables[{idx}].target_place_id", redactions)
            if raw.get("target_place_id") is not None
            else None
        )
        dact, dact_unk = _normalize_enum_closed(
            raw.get("disable_action", "disable"),
            f"disables[{idx}].disable_action",
            DISABLE_ACTIONS,
        )
        rrule_raw = raw.get("reenable_rule")
        if rrule_raw is not None:
            rrule, rrule_unk = _normalize_enum_closed(
                rrule_raw, f"disables[{idx}].reenable_rule", REENABLE_RULES
            )
        else:
            rrule, rrule_unk = None, False
        lifts_id = (
            _validate_id(raw.get("lifts_disable_id"), f"disables[{idx}].lifts_disable_id", redactions)
            if raw.get("lifts_disable_id") is not None
            else None
        )
        still_reach = _require_strict_bool(
            raw.get("still_reachable_on_describe", False), f"disables[{idx}].still_reachable_on_describe"
        )
        in_eff_claim = _require_strict_bool(
            raw.get("in_effective_set_claim", False), f"disables[{idx}].in_effective_set_claim"
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"disables[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"disables[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"disables[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"disables[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"disables[{idx}].declared_label", redactions
        )
        cdid = _canon_id(did)
        if cdid in seen_ids:
            dups.append(f"duplicate_disable:{did}")
            continue
        seen_ids.add(cdid)
        out.append(
            {
                "disable_id": did,
                "canon_id": cdid,
                "place_id": pid,
                "place_canon_id": _canon_id(pid),
                "target_item_id": tiid,
                "target_item_canon_id": _canon_id(tiid),
                "target_item_name": tname,
                "target_canon_name": _canon_id(tname) if tname else None,
                "target_item_kind": tkind,
                "target_item_kind_unknown": tkind_unk,
                "target_place_id": tpid,
                "target_place_canon_id": _canon_id(tpid) if tpid else None,
                "disable_action": dact,
                "disable_action_unknown": dact_unk,
                "reenable_rule": rrule,
                "reenable_rule_unknown": rrule_unk,
                "lifts_disable_id": lifts_id,
                "lifts_disable_canon_id": _canon_id(lifts_id) if lifts_id else None,
                "still_reachable_on_describe": still_reach,
                "in_effective_set_claim": in_eff_claim,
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
        raise PlaceInheritanceFailure("type_error", "sessions must be sequence or null")
    if len(raw_list) > max_items:
        raise PlaceInheritanceFailure("out_of_bounds", f"sessions length exceeds max_sessions={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise PlaceInheritanceFailure("type_error", f"sessions[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SESSION_KEYS)
        if unk:
            raise PlaceInheritanceFailure("unknown_key", f"Unknown key(s) in sessions[{idx}]: {unk}")
        if raw.get("schema") != SESSION_SCHEMA:
            raise PlaceInheritanceFailure("schema_mismatch", f"sessions[{idx}].schema must be {SESSION_SCHEMA}")
        _check_seal(raw, "session_seal", compute_session_seal, "sessions", idx)
        sid = _validate_id(raw.get("session_id"), f"sessions[{idx}].session_id", redactions)
        pid = _validate_id(raw.get("place_id"), f"sessions[{idx}].place_id", redactions)
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"sessions[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"sessions[{idx}].surface")
        eff_claims = _parse_id_list(
            raw.get("effective_set_claims"), f"sessions[{idx}].effective_set_claims", redactions
        )
        desc_items = _parse_id_list(
            raw.get("describe_surface_items"), f"sessions[{idx}].describe_surface_items", redactions
        )
        prompt_items = _parse_id_list(raw.get("prompt_items"), f"sessions[{idx}].prompt_items", redactions)
        prompt_order = _parse_id_list(
            raw.get("prompt_order_claimed"), f"sessions[{idx}].prompt_order_claimed", redactions
        )
        ord_rule_raw = raw.get("declared_order_rule")
        if ord_rule_raw is not None:
            ord_rule, ord_rule_unk = _normalize_enum_closed(
                ord_rule_raw, f"sessions[{idx}].declared_order_rule", ORDER_RULES
            )
        else:
            ord_rule, ord_rule_unk = None, False
        decl_inh_from = _parse_id_list(
            raw.get("declared_inherited_from_place_ids"),
            f"sessions[{idx}].declared_inherited_from_place_ids",
            redactions,
        )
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
                "place_id": pid,
                "place_canon_id": _canon_id(pid),
                "fleet_id": fleet_id,
                "surface": surf,
                "effective_set_claims": eff_claims,
                "describe_surface_items": desc_items,
                "prompt_items": prompt_items,
                "prompt_order_claimed": prompt_order,
                "declared_order_rule": ord_rule,
                "declared_order_rule_unknown": ord_rule_unk,
                "declared_inherited_from_place_ids": decl_inh_from,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


# ---------------------------------------------------------------------------
# Helpers for place chains, override cycle detection, ordering
# ---------------------------------------------------------------------------


def _build_place_chain(
    start_canon_id: str,
    place_by_canon: Mapping[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool, bool]:
    """Return ``(chain_root_to_leaf, has_cycle, has_missing_parent)``."""
    chain_rev: list[dict[str, Any]] = []
    seen: set[str] = set()
    cur: str | None = start_canon_id
    has_cycle = False
    has_missing = False
    while cur is not None:
        if cur in seen:
            has_cycle = True
            break
        seen.add(cur)
        plc = place_by_canon.get(cur)
        if plc is None:
            has_missing = True
            break
        chain_rev.append(plc)
        cur = plc["parent_canon_id"]
    chain_rev.reverse()
    return chain_rev, has_cycle, has_missing


def _detect_override_cycles(overrides: Sequence[dict[str, Any]]) -> set[str]:
    """Return canon override_ids participating in self-overrides or multi-step cycles."""
    # Map winner_item_canon -> list of (override_canon_id, loser_item_canon)
    adj: dict[str, list[tuple[str, str]]] = {}
    cyclic_oids: set[str] = set()
    for ov in overrides:
        w = ov["item_canon_id"]
        l = ov["overrides_item_canon_id"]
        if l is None:
            continue
        if w == l:
            cyclic_oids.add(ov["canon_id"])
            continue
        adj.setdefault(w, []).append((ov["canon_id"], l))

    # Standard 3-color DFS over item graph to flag every edge inside a cycle.
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    edge_stack: list[tuple[str, str]] = []  # (node, oid)

    def _dfs(u: str) -> None:
        color[u] = 1
        for oid, v in adj.get(u, []):
            st = color.get(v, 0)
            if st == 1:
                cyclic_oids.add(oid)
                # Mark edges back to v
                for back_u, back_oid in reversed(edge_stack):
                    cyclic_oids.add(back_oid)
                    if back_u == v:
                        break
            elif st == 0:
                edge_stack.append((u, oid))
                _dfs(v)
                edge_stack.pop()
        color[u] = 2

    for node in sorted(adj.keys()):
        if color.get(node, 0) == 0:
            _dfs(node)
    return cyclic_oids


def _expected_prompt_order(
    items: Sequence[dict[str, Any]],
    rule: str,
    level_index_by_place: Mapping[str, int],
) -> list[str] | None:
    """Compute expected prompt order (list of canon item IDs) from declared rule."""
    if any(it["declared_order"] is None for it in items):
        return None
    if rule == "declared_order_asc":
        ordered = sorted(items, key=lambda it: (it["declared_order"], it["canon_id"]))
    elif rule == "level_then_declared_order":
        ordered = sorted(
            items,
            key=lambda it: (
                level_index_by_place.get(it["place_canon_id"], 999),
                it["declared_order"],
                it["canon_id"],
            ),
        )
    elif rule == "kind_then_declared_order":
        ordered = sorted(
            items,
            key=lambda it: (it["item_kind"], it["declared_order"], it["canon_id"]),
        )
    else:
        return None
    return [it["canon_id"] for it in ordered]


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_place_inheritance(
    *,
    inheritance_run_id: str,
    surface: str = "generic_fixture",
    fleet_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    places: Sequence[Mapping[str, Any]] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    overrides: Sequence[Mapping[str, Any]] | None = None,
    disables: Sequence[Mapping[str, Any]] | None = None,
    sessions: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    node_id: str = "local",
    as_of_utc: str = "2026-12-30T12:00:00Z",
) -> dict[str, Any]:
    """Evaluate offline PiRoam #5 effective place-inheritance provenance."""
    redactions: list[dict[str, str]] = []
    run_id = _validate_id(inheritance_run_id, "inheritance_run_id", redactions)
    nid_root = _validate_id(node_id, "node_id", redactions)
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc")
    as_of_str = as_of_dt.isoformat().replace("+00:00", "Z")

    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise PlaceInheritanceFailure(
            "invalid_surface",
            f"surface {surf!r} not in valid offline surfaces (de-scoped live surfaces rejected)",
        )
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else None

    _reject_float_nan_anywhere(
        {
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "places": places,
            "items": items,
            "overrides": overrides,
            "disables": disables,
            "sessions": sessions,
            "policy": policy,
        },
        "input",
    )

    eff_policy, policy_seal = validate_policy(policy)

    safe_lbl, lbl_redacted = _sanitize_text_field(declared_label, "declared_label", redactions)
    safe_scope, scope_redacted = _sanitize_text_field(declared_scope, "declared_scope", redactions)

    # Global recursive declared_label audit before any verdict is constructed.
    block_reasons: list[str] = []
    unknown_reasons: list[str] = []
    partial_reasons: list[str] = []
    polarity_unknown = False

    if lbl_redacted:
        block_reasons.append("identifier_or_secret_in_declared_label")
    if scope_redacted:
        block_reasons.append("identifier_or_secret_in_declared_scope")
    if safe_lbl is not None and not lbl_redacted:
        pcls, prsn = _check_label_polarity(safe_lbl)
        if pcls == "contradict":
            block_reasons.append(f"declared_label:{prsn}")
        elif pcls == "unknown":
            polarity_unknown = True
            unknown_reasons.append(f"declared_label:{prsn}")

    for sec_name, sec_obj in (
        ("inventory", inventory),
        ("places", places),
        ("items", items),
        ("overrides", overrides),
        ("disables", disables),
        ("sessions", sessions),
    ):
        if sec_obj is not None:
            if _audit_declared_labels_recursive(
                sec_obj,
                sec_name,
                redactions=redactions,
                block_reasons=block_reasons,
                unknown_reasons=unknown_reasons,
            ):
                polarity_unknown = True

    # Normalize inventory
    inv_seal: str | None = None
    inv_dict: dict[str, Any] | None = None
    if inventory is not None:
        if not isinstance(inventory, Mapping):
            raise PlaceInheritanceFailure("type_error", "inventory must be mapping or null")
        unk_inv = sorted(set(inventory.keys()) - ALLOWED_INVENTORY_KEYS)
        if unk_inv:
            raise PlaceInheritanceFailure("unknown_key", f"Unknown inventory key(s): {unk_inv}")
        if inventory.get("schema") != INVENTORY_SCHEMA:
            raise PlaceInheritanceFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
        inv_seal = _check_seal(inventory, "inventory_seal", compute_inventory_seal, "inventory", 0)
        _validate_id(inventory.get("inventory_id"), "inventory.inventory_id", redactions)
        inv_scope_safe, inv_scope_red = _sanitize_text_field(
            inventory.get("declared_scope"), "inventory.declared_scope", redactions
        )
        if inv_scope_red:
            block_reasons.append("identifier_or_secret_in_inventory_scope")
        inv_fleet = (
            _validate_id(inventory.get("fleet_id"), "inventory.fleet_id", redactions)
            if inventory.get("fleet_id") is not None
            else None
        )
        inv_surf = _require_strict_str(inventory.get("surface"), "inventory.surface")
        inv_dict = {
            "declared_place_count": _require_strict_int(
                inventory.get("declared_place_count"), "inventory.declared_place_count"
            )
            if inventory.get("declared_place_count") is not None
            else None,
            "declared_place_ids": _parse_id_list(
                inventory.get("declared_place_ids"), "inventory.declared_place_ids", redactions
            ),
            "declared_item_count": _require_strict_int(
                inventory.get("declared_item_count"), "inventory.declared_item_count"
            )
            if inventory.get("declared_item_count") is not None
            else None,
            "declared_item_ids": _parse_id_list(
                inventory.get("declared_item_ids"), "inventory.declared_item_ids", redactions
            ),
            "declared_override_count": _require_strict_int(
                inventory.get("declared_override_count"), "inventory.declared_override_count"
            )
            if inventory.get("declared_override_count") is not None
            else None,
            "declared_override_ids": _parse_id_list(
                inventory.get("declared_override_ids"), "inventory.declared_override_ids", redactions
            ),
            "declared_disable_count": _require_strict_int(
                inventory.get("declared_disable_count"), "inventory.declared_disable_count"
            )
            if inventory.get("declared_disable_count") is not None
            else None,
            "declared_disable_ids": _parse_id_list(
                inventory.get("declared_disable_ids"), "inventory.declared_disable_ids", redactions
            ),
            "declared_session_count": _require_strict_int(
                inventory.get("declared_session_count"), "inventory.declared_session_count"
            )
            if inventory.get("declared_session_count") is not None
            else None,
            "declared_session_ids": _parse_id_list(
                inventory.get("declared_session_ids"), "inventory.declared_session_ids", redactions
            ),
            "declared_scope": inv_scope_safe,
            "fleet_id": inv_fleet,
            "surface": inv_surf,
        }
    else:
        unknown_reasons.append("missing_inventory")

    # Optional reference inventory (detects inventory weakening)
    ref_inv_dict: dict[str, set[str]] | None = None
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise PlaceInheritanceFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REF_INVENTORY_KEYS)
        if unk_ref:
            raise PlaceInheritanceFailure("unknown_key", f"Unknown reference_inventory key(s): {unk_ref}")
        ref_inv_dict = {}
        for rk in ALLOWED_REF_INVENTORY_KEYS:
            parsed = _parse_id_list(reference_inventory.get(rk), f"reference_inventory.{rk}", redactions)
            if parsed is not None:
                ref_inv_dict[rk] = {_canon_id(x) for x in parsed}

    # Normalize records
    norm_places, dup_places = _normalize_places(places, max_items=eff_policy["max_places"], redactions=redactions)
    norm_items, dup_items = _normalize_items(items, max_items=eff_policy["max_items"], redactions=redactions)
    norm_overrides, dup_overrides = _normalize_overrides(
        overrides, max_items=eff_policy["max_overrides"], redactions=redactions
    )
    norm_disables, dup_disables = _normalize_disables(
        disables, max_items=eff_policy["max_disables"], redactions=redactions
    )
    norm_sessions, dup_sessions = _normalize_sessions(
        sessions, max_items=eff_policy["max_sessions"], redactions=redactions
    )

    duplicate_items: list[str] = sorted(set(dup_places + dup_items + dup_overrides + dup_disables + dup_sessions))
    out_of_inventory_items: list[str] = []
    inventory_weakening: list[str] = []
    binding_violations: list[str] = []
    stale_records: list[str] = []
    hierarchy_violations: list[str] = []
    private_boundary_leaks: list[str] = []
    override_violations: list[str] = []
    override_chain_broken: list[str] = []
    disable_violations: list[str] = []
    ambiguous_duplicates: list[str] = []
    shadow_without_override_rule: list[str] = []
    prompt_mismatches: list[str] = []
    ordering_violations: list[str] = []
    contradictions: list[str] = []
    unknown_place_kinds: list[str] = []
    unknown_item_kinds: list[str] = []

    # Binding (surface / fleet) & staleness checks on every record
    def _check_binding_and_freshness(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["surface"] != surf:
            binding_violations.append(f"cross_surface_replay:{kind}:{rid}")
        if eff_fleet is not None:
            if rec["fleet_id"] is None:
                binding_violations.append(f"missing_fleet_binding:{kind}:{rid}")
            elif _canon_id(rec["fleet_id"]) != _canon_id(eff_fleet):
                binding_violations.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["declared_current"] is False:
            stale_records.append(f"stale_not_current:{kind}:{rid}")
        if rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_timestamp:{kind}:{rid}")

    if inv_dict is not None:
        if inv_dict["surface"] != surf:
            binding_violations.append("cross_surface_replay:inventory")
        if eff_fleet is not None:
            if inv_dict["fleet_id"] is None:
                binding_violations.append("missing_fleet_binding:inventory")
            elif _canon_id(inv_dict["fleet_id"]) != _canon_id(eff_fleet):
                binding_violations.append("cross_fleet_replay:inventory")

    for plc in norm_places:
        _check_binding_and_freshness(plc, "place", plc["place_id"])
        if plc["place_kind_unknown"]:
            unknown_place_kinds.append(f"unknown_place_kind:{plc['place_id']}")
            out_of_inventory_items.append(f"unknown_place_kind:{plc['place_id']}")
            unknown_reasons.append(f"unknown_place_kind:{plc['place_id']}")
        if plc["visibility_unknown"]:
            unknown_reasons.append(f"unknown_place_visibility:{plc['place_id']}")
    for it in norm_items:
        _check_binding_and_freshness(it, "item", it["item_id"])
        if it["item_kind_unknown"]:
            unknown_item_kinds.append(f"unknown_item_kind:{it['item_id']}")
            out_of_inventory_items.append(f"unknown_item_kind:{it['item_id']}")
            unknown_reasons.append(f"unknown_item_kind:{it['item_id']}")
    for ov in norm_overrides:
        _check_binding_and_freshness(ov, "override", ov["override_id"])
        if ov["override_rule_unknown"]:
            override_chain_broken.append(f"unknown_override_rule:{ov['override_id']}")
    for dis in norm_disables:
        _check_binding_and_freshness(dis, "disable", dis["disable_id"])
        if dis["disable_action_unknown"]:
            unknown_reasons.append(f"unknown_disable_action:{dis['disable_id']}")
        if dis["target_item_kind_unknown"]:
            unknown_item_kinds.append(f"unknown_disable_target_kind:{dis['disable_id']}")
            unknown_reasons.append(f"unknown_disable_target_kind:{dis['disable_id']}")
        if dis["disable_action"] == "re_enable" and (dis["reenable_rule"] is None or dis["reenable_rule_unknown"]):
            disable_violations.append(f"reenable_without_declared_rule:{dis['disable_id']}")
    for ses in norm_sessions:
        _check_binding_and_freshness(ses, "session", ses["session_id"])
        if ses["declared_order_rule_unknown"]:
            unknown_reasons.append(f"unknown_order_rule:{ses['session_id']}")

    # Indexes (sorted canon IDs for deterministic traversal regardless of input order)
    place_by_canon: dict[str, dict[str, Any]] = {p["canon_id"]: p for p in norm_places}
    item_by_canon: dict[str, dict[str, Any]] = {it["canon_id"]: it for it in norm_items}
    disable_by_canon: dict[str, dict[str, Any]] = {d["canon_id"]: d for d in norm_disables}

    # Inventory reconciliation & weakening check
    effective_scope = safe_scope or (inv_dict["declared_scope"] if inv_dict else None)
    whole_scope_claimed = bool(effective_scope and _is_whole_scope_claim(effective_scope))
    if inv_dict is not None:
        id_map_checks = (
            ("place_ids", "declared_place_ids", "declared_place_count", set(place_by_canon.keys())),
            ("item_ids", "declared_item_ids", "declared_item_count", set(item_by_canon.keys())),
            ("override_ids", "declared_override_ids", "declared_override_count", {o["canon_id"] for o in norm_overrides}),
            ("disable_ids", "declared_disable_ids", "declared_disable_count", set(disable_by_canon.keys())),
            ("session_ids", "declared_session_ids", "declared_session_count", {s["canon_id"] for s in norm_sessions}),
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
            missing_from_present = sorted(decl_set - present_set)
            extra_beyond_decl = sorted(present_set - decl_set)
            for mid in missing_from_present:
                out_of_inventory_items.append(f"missing_declared:{ref_key}:{mid}")
                unknown_reasons.append(f"missing_declared:{ref_key}:{mid}")
            for eid in extra_beyond_decl:
                out_of_inventory_items.append(f"extra_undeclared:{ref_key}:{eid}")
                unknown_reasons.append(f"extra_undeclared:{ref_key}:{eid}")
            if ref_inv_dict is not None and ref_key in ref_inv_dict:
                dropped = sorted(ref_inv_dict[ref_key] - decl_set)
                if dropped:
                    for dr in dropped:
                        inventory_weakening.append(f"dropped_from_reference_inventory:{ref_key}:{dr}")
        if whole_scope_claimed:
            if not norm_places or not norm_items:
                unknown_reasons.append("zero_denominator_with_whole_scope_label")
            if ref_inv_dict is not None:
                for ref_key, _ids_key, _cnt_key, present_set in id_map_checks:
                    if ref_key in ref_inv_dict and not ref_inv_dict[ref_key].issubset(present_set):
                        block_reasons.append(f"subset_presented_as_whole_scope:{ref_key}")
            if duplicate_items or out_of_inventory_items:
                block_reasons.append("subset_or_mismatch_with_whole_scope_label")
    else:
        if whole_scope_claimed:
            unknown_reasons.append("whole_scope_without_inventory")

    # Per-level inventory coverage
    per_level_inventory_coverage: dict[str, dict[str, Any]] = {}
    for lvl in ("global", "workspace", "session", "unknown"):
        lvl_places = sorted(p["place_id"] for p in norm_places if p["place_kind"] == lvl)
        lvl_place_canons = {p["canon_id"] for p in norm_places if p["place_kind"] == lvl}
        lvl_items = sorted(it["item_id"] for it in norm_items if it["place_canon_id"] in lvl_place_canons)
        zero_item_places = sorted(
            p["place_id"]
            for p in norm_places
            if p["place_kind"] == lvl
            and not any(it["place_canon_id"] == p["canon_id"] for it in norm_items)
        )
        per_level_inventory_coverage[lvl] = {
            "place_count": len(lvl_places),
            "item_count": len(lvl_items),
            "zero_item_places": zero_item_places,
        }
    # Zero-item place with whole-scope label -> unknown
    if whole_scope_claimed and any(
        per_level_inventory_coverage[lvl]["zero_item_places"] for lvl in ("global", "workspace", "session")
    ):
        unknown_reasons.append("zero_item_place_with_whole_scope_label")

    # Place hierarchy validation (cycles, ancestor<->descendant swap, chain depth)
    place_chain_cache: dict[str, tuple[list[dict[str, Any]], bool, bool]] = {}
    for p in sorted(norm_places, key=lambda x: x["canon_id"]):
        chain, has_cyc, has_miss = _build_place_chain(p["canon_id"], place_by_canon)
        place_chain_cache[p["canon_id"]] = (chain, has_cyc, has_miss)
        if has_cyc:
            hierarchy_violations.append(f"place_cycle:{p['place_id']}")
        if has_miss:
            unknown_reasons.append(f"missing_parent_place:{p['place_id']}")
        if not p["place_kind_unknown"]:
            if p["place_kind"] == "global" and p["parent_place_id"] is not None:
                hierarchy_violations.append(f"global_has_parent:{p['place_id']}")
            elif p["place_kind"] in ("workspace", "session") and p["parent_place_id"] is None:
                hierarchy_violations.append(f"non_global_missing_parent:{p['place_id']}")
        if not has_cyc and not has_miss:
            for anc_i in range(len(chain) - 1):
                par = chain[anc_i]
                chd = chain[anc_i + 1]
                if not par["place_kind_unknown"] and not chd["place_kind_unknown"]:
                    pr = PLACE_KIND_RANK[par["place_kind"]]
                    cr = PLACE_KIND_RANK[chd["place_kind"]]
                    if pr >= cr:
                        hierarchy_violations.append(
                            f"ancestor_descendant_order_violation:{par['place_id']}->{chd['place_id']}"
                        )
            depth = len(chain)
            if depth > eff_policy["max_chain_depth"]:
                hierarchy_violations.append(
                    f"chain_depth_exceeded:{p['place_id']}:depth={depth}>max={eff_policy['max_chain_depth']}"
                )
            elif p["place_kind"] == "session" and depth < eff_policy["min_chain_depth"]:
                hierarchy_violations.append(
                    f"chain_depth_below_floor:{p['place_id']}:depth={depth}<min={eff_policy['min_chain_depth']}"
                )

    # Items referencing unknown places
    items_by_place: dict[str, list[dict[str, Any]]] = {}
    for it in sorted(norm_items, key=lambda x: x["canon_id"]):
        if it["place_canon_id"] not in place_by_canon:
            out_of_inventory_items.append(f"item_unknown_place:{it['item_id']}")
            unknown_reasons.append(f"item_unknown_place:{it['item_id']}")
        items_by_place.setdefault(it["place_canon_id"], []).append(it)

    # Private boundary checks on item records (flows_in / flows_out / exposed_to_place_id)
    for it in sorted(norm_items, key=lambda x: x["canon_id"]):
        owner_plc = place_by_canon.get(it["place_canon_id"])
        if owner_plc is None:
            continue
        chain, has_cyc, has_miss = place_chain_cache.get(owner_plc["canon_id"], ([], False, True))
        chain_ids = [c["canon_id"] for c in chain]
        owner_is_private = owner_plc["visibility"] == "private"
        any_anc_private = any(c["visibility"] == "private" for c in chain[:-1])
        if it["flows_in_from_ancestor"] and owner_is_private:
            private_boundary_leaks.append(f"ancestor_config_flowed_into_private:{it['item_id']}")
        if it["flows_out_to_ancestor"] and (owner_is_private or any_anc_private):
            private_boundary_leaks.append(f"private_content_flowed_up_out:{it['item_id']}")
        if it["exposed_to_canon_id"] is not None:
            exp_cid = it["exposed_to_canon_id"]
            if exp_cid not in place_by_canon:
                unknown_reasons.append(f"item_exposed_to_unknown_place:{it['item_id']}")
            elif owner_is_private and exp_cid != owner_plc["canon_id"]:
                private_boundary_leaks.append(f"private_item_exposed_outside:{it['item_id']}")
            elif any_anc_private and exp_cid in chain_ids:
                # Exposed above the nearest private ancestor
                priv_idx = max(i for i, c in enumerate(chain[:-1]) if c["visibility"] == "private")
                if chain_ids.index(exp_cid) < priv_idx:
                    private_boundary_leaks.append(f"content_exposed_above_private_boundary:{it['item_id']}")

    # Same-level duplicate (canon_name, item_kind) detection (never last-wins!)
    ambiguous_item_canons: set[str] = set()
    for p_cid, p_items in sorted(items_by_place.items()):
        by_nk: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for it in p_items:
            if it["item_kind_unknown"]:
                continue
            by_nk.setdefault((it["canon_name"], it["item_kind"]), []).append(it)
        for (cname, ikind), grp in sorted(by_nk.items()):
            if len(grp) > 1:
                plc_label = place_by_canon[p_cid]["place_id"]
                ambiguous_duplicates.append(
                    f"ambiguous_same_level:{plc_label}:{cname}:{ikind}:count={len(grp)}"
                )
                for it in grp:
                    ambiguous_item_canons.add(it["canon_id"])

    # Override validation & override-chain denominator
    cyclic_override_ids = _detect_override_cycles(norm_overrides)
    ov_valid_resolved = 0
    ov_broken_link = 0
    ov_cycle_or_self = 0
    ov_nonexistent_target = 0
    ov_unknown = 0
    valid_overrides_by_loser: dict[str, list[dict[str, Any]]] = {}
    override_provenance: list[dict[str, Any]] = []

    for ov in sorted(norm_overrides, key=lambda x: x["canon_id"]):
        oid = ov["override_id"]
        winner = item_by_canon.get(ov["item_canon_id"])
        loser = item_by_canon.get(ov["overrides_item_canon_id"]) if ov["overrides_item_canon_id"] else None
        ov_plc = place_by_canon.get(ov["place_canon_id"])
        from_plc = place_by_canon.get(ov["overrides_from_place_canon_id"]) if ov["overrides_from_place_canon_id"] else None

        status = "valid_resolved"
        detail = "resolved"

        if ov["canon_id"] in cyclic_override_ids:
            status = "cycle_or_self"
            detail = "self_override" if ov["item_canon_id"] == ov["overrides_item_canon_id"] else "override_cycle"
            override_violations.append(f"{detail}:{oid}")
            ov_cycle_or_self += 1
        elif winner is None or ov_plc is None:
            status = "nonexistent_target"
            detail = "missing_winner_item_or_place"
            override_violations.append(f"{detail}:{oid}")
            ov_nonexistent_target += 1
        elif ov["overrides_item_canon_id"] is None or loser is None:
            status = "nonexistent_target"
            detail = "override_of_nonexistent_item"
            override_violations.append(f"{detail}:{oid}")
            ov_nonexistent_target += 1
        elif ov["overrides_from_place_canon_id"] is None or from_plc is None:
            status = "broken_link"
            detail = "missing_overrides_from_place"
            override_chain_broken.append(f"{detail}:{oid}")
            ov_broken_link += 1
        elif ov["override_rule_unknown"]:
            status = "unknown_override"
            detail = "unknown_override_rule"
            ov_unknown += 1
        elif winner["place_canon_id"] != ov["place_canon_id"]:
            status = "broken_link"
            detail = "winner_place_mismatch"
            override_chain_broken.append(f"{detail}:{oid}")
            ov_broken_link += 1
        elif loser["place_canon_id"] != ov["overrides_from_place_canon_id"]:
            status = "broken_link"
            detail = "loser_place_mismatch"
            override_chain_broken.append(f"{detail}:{oid}")
            ov_broken_link += 1
        elif winner["item_kind"] != loser["item_kind"] or winner["item_kind_unknown"] or loser["item_kind_unknown"]:
            status = "broken_link"
            detail = "cross_kind_override_refused"
            override_violations.append(f"{detail}:{oid}")
            ov_broken_link += 1
        elif winner["canon_name"] != loser["canon_name"]:
            status = "broken_link"
            detail = "override_name_mismatch"
            override_chain_broken.append(f"{detail}:{oid}")
            ov_broken_link += 1
        else:
            chain, has_cyc, has_miss = place_chain_cache.get(ov_plc["canon_id"], ([], False, True))
            chain_ids = [c["canon_id"] for c in chain]
            if has_cyc or has_miss or loser["place_canon_id"] not in chain_ids[:-1]:
                status = "broken_link"
                detail = "loser_not_in_ancestor_chain"
                override_chain_broken.append(f"{detail}:{oid}")
                ov_broken_link += 1
            else:
                loser_idx = chain_ids.index(loser["place_canon_id"])
                # Private boundary between loser and winner blocks inheritance override.
                if any(c["visibility"] == "private" for c in chain[loser_idx + 1 :]):
                    status = "broken_link"
                    detail = "override_crosses_private_boundary"
                    private_boundary_leaks.append(f"{detail}:{oid}")
                    ov_broken_link += 1
                else:
                    # Check for an unbridged intermediate level defining the same (name, kind).
                    inter_exists = False
                    for mid_plc in chain[loser_idx + 1 : -1]:
                        for mid_it in items_by_place.get(mid_plc["canon_id"], []):
                            if (
                                mid_it["canon_name"] == winner["canon_name"]
                                and mid_it["item_kind"] == winner["item_kind"]
                            ):
                                inter_exists = True
                                break
                        if inter_exists:
                            break
                    if inter_exists:
                        status = "broken_link"
                        detail = "skipped_intermediate_level_in_chain"
                        override_chain_broken.append(f"{detail}:{oid}")
                        ov_broken_link += 1
                    else:
                        ov_valid_resolved += 1
                        valid_overrides_by_loser.setdefault(loser["canon_id"], []).append(ov)

        override_provenance.append(
            {
                "override_id": oid,
                "place_id": ov["place_id"],
                "winner_item_id": ov["item_id"],
                "loser_item_id": ov["overrides_item_id"],
                "loser_place_id": ov["overrides_from_place_id"],
                "loser_digest": loser["item_digest"] if loser is not None else None,
                "override_rule": ov["override_rule"],
                "status": status,
                "detail": detail,
                "absence_claimable": False,
            }
        )

    ov_total = len(norm_overrides)
    override_chain_denominator = {
        "declared_overrides_total": ov_total,
        "valid_resolved": ov_valid_resolved,
        "broken_link": ov_broken_link,
        "cycle_or_self": ov_cycle_or_self,
        "nonexistent_target": ov_nonexistent_target,
        "unknown_override": ov_unknown,
        "reconciled": (
            ov_valid_resolved + ov_broken_link + ov_cycle_or_self + ov_nonexistent_target + ov_unknown
            == ov_total
        ),
    }

    # Disable & re-enable provenance validation
    disable_provenance: list[dict[str, Any]] = []
    disables_by_target: dict[str, list[dict[str, Any]]] = {}
    for dis in sorted(norm_disables, key=lambda x: x["canon_id"]):
        did = dis["disable_id"]
        target = item_by_canon.get(dis["target_item_canon_id"])
        d_plc = place_by_canon.get(dis["place_canon_id"])
        t_plc = place_by_canon.get(dis["target_place_canon_id"]) if dis["target_place_canon_id"] else None
        d_status = "recorded"
        if target is None or d_plc is None:
            d_status = "unknown_target"
            unknown_reasons.append(f"disable_unknown_target:{did}")
        else:
            if t_plc is not None and target["place_canon_id"] != dis["target_place_canon_id"]:
                d_status = "target_place_mismatch"
                contradictions.append(f"disable_target_place_mismatch:{did}")
            if dis["target_canon_name"] is not None and dis["target_canon_name"] != target["canon_name"]:
                d_status = "target_name_mismatch"
                contradictions.append(f"disable_target_name_mismatch:{did}")
            if not dis["target_item_kind_unknown"] and dis["target_item_kind"] != target["item_kind"]:
                d_status = "target_kind_mismatch"
                disable_violations.append(f"disable_target_kind_mismatch:{did}")
            chain, has_cyc, has_miss = place_chain_cache.get(d_plc["canon_id"], ([], False, True))
            chain_ids = [c["canon_id"] for c in chain]
            if not has_cyc and not has_miss and target["place_canon_id"] not in chain_ids:
                d_status = "target_outside_chain"
                disable_violations.append(f"disable_target_outside_chain:{did}")
            elif not has_cyc and not has_miss:
                t_idx = chain_ids.index(target["place_canon_id"])
                if any(c["visibility"] == "private" for c in chain[t_idx + 1 :]):
                    d_status = "crosses_private_boundary"
                    private_boundary_leaks.append(f"disable_crosses_private_boundary:{did}")
            if dis["disable_action"] == "disable":
                if dis["still_reachable_on_describe"] or dis["in_effective_set_claim"]:
                    d_status = "contradiction_still_reachable"
                    contradictions.append(f"disabled_but_still_reachable:{did}:{target['item_id']}")
                    disable_violations.append(f"disabled_but_still_reachable:{did}:{target['item_id']}")
                if target["reachable_on_describe"]:
                    # Check if a later re_enable record lifts this disable; evaluated per session too
                    has_reenable = False
                    for r in norm_disables:
                        if (
                            r["disable_action"] == "re_enable"
                            and r["target_item_canon_id"] == target["canon_id"]
                            and r["reenable_rule"] is not None
                            and not r["reenable_rule_unknown"]
                            and r["lifts_disable_canon_id"] == dis["canon_id"]
                        ):
                            r_chain, rc, rm = place_chain_cache.get(r["place_canon_id"], ([], False, True))
                            rc_ids = [c["canon_id"] for c in r_chain]
                            if not rc and not rm and dis["place_canon_id"] in rc_ids[:-1]:
                                has_reenable = True
                                break
                    if not has_reenable:
                        contradictions.append(f"disabled_item_reachable_on_describe:{did}:{target['item_id']}")
                        disable_violations.append(f"disabled_item_reachable_on_describe:{did}:{target['item_id']}")
            elif dis["disable_action"] == "re_enable":
                if dis["lifts_disable_canon_id"] is not None:
                    lifted = disable_by_canon.get(dis["lifts_disable_canon_id"])
                    if lifted is None or lifted["disable_action"] != "disable":
                        disable_violations.append(f"reenable_missing_disable_link:{did}")
                    else:
                        lifted_target = item_by_canon.get(lifted["target_item_canon_id"])
                        same_target = lifted["target_item_canon_id"] == dis["target_item_canon_id"] or _disable_matches_item_identity(
                            lifted, lifted_target, target
                        )
                        if not same_target:
                            disable_violations.append(f"reenable_target_mismatch:{did}")
                        else:
                            lifted_chain, lc, lm = place_chain_cache.get(d_plc["canon_id"], ([], False, True))
                            lc_ids = [c["canon_id"] for c in lifted_chain]
                            if not lc and not lm and lifted["place_canon_id"] not in lc_ids[:-1]:
                                disable_violations.append(f"reenable_not_below_disable:{did}")
                else:
                    disable_violations.append(f"reenable_missing_lifts_disable_id:{did}")

            disables_by_target.setdefault(target["canon_id"], []).append(dis)

        disable_provenance.append(
            {
                "disable_id": did,
                "place_id": dis["place_id"],
                "target_item_id": dis["target_item_id"],
                "target_item_kind": dis["target_item_kind"],
                "disable_action": dis["disable_action"],
                "reenable_rule": dis["reenable_rule"],
                "lifts_disable_id": dis["lifts_disable_id"],
                "status": d_status,
                "absence_claimable": False,
            }
        )

    # Per-session effective set derivation & denominators
    per_session_effective: dict[str, list[dict[str, Any]]] = {}
    per_session_denominators: dict[str, dict[str, Any]] = {}
    per_session_prompt_denominators: dict[str, dict[str, Any]] = {}

    agg_inh = {
        "declared_total": 0,
        "effective": 0,
        "overridden": 0,
        "disabled": 0,
        "shadowed": 0,
        "private_blocked": 0,
        "unknown": 0,
    }
    agg_prompt = {
        "effective_total": 0,
        "prompt_total": 0,
        "in_both": 0,
        "effective_not_in_prompt": 0,
        "prompt_not_in_effective": 0,
        "union_total": 0,
    }

    if not norm_sessions:
        unknown_reasons.append("no_sessions")

    for ses in sorted(norm_sessions, key=lambda x: x["canon_id"]):
        sid = ses["session_id"]
        s_plc = place_by_canon.get(ses["place_canon_id"])
        if s_plc is None:
            unknown_reasons.append(f"session_unknown_place:{sid}")
            per_session_effective[sid] = []
            per_session_denominators[sid] = {
                "declared_total": 0,
                "effective": 0,
                "overridden": 0,
                "disabled": 0,
                "shadowed": 0,
                "private_blocked": 0,
                "unknown": 0,
                "reconciled": True,
            }
            per_session_prompt_denominators[sid] = {
                "effective_total": 0,
                "prompt_total": 0,
                "in_both": 0,
                "effective_not_in_prompt": 0,
                "prompt_not_in_effective": 0,
                "union_total": 0,
                "reconciled": True,
            }
            continue
        if not s_plc["place_kind_unknown"] and s_plc["place_kind"] != "session":
            hierarchy_violations.append(f"session_bound_to_non_session_place:{sid}:{s_plc['place_kind']}")

        chain, has_cyc, has_miss = place_chain_cache.get(s_plc["canon_id"], ([], False, True))
        if has_cyc or has_miss:
            unknown_reasons.append(f"session_incomplete_place_chain:{sid}")

        chain_ids = [c["canon_id"] for c in chain]
        level_index_by_place = {cid: idx for idx, cid in enumerate(chain_ids)}

        # Find highest (closest to session) private boundary in chain
        private_indices = [i for i, c in enumerate(chain) if c["visibility"] == "private"]
        private_cut_idx = max(private_indices) if private_indices else -1

        # Declared inherited_from_place_ids leak check
        if ses["declared_inherited_from_place_ids"] is not None and private_cut_idx >= 0:
            for inh_pid in ses["declared_inherited_from_place_ids"]:
                inh_cid = _canon_id(inh_pid)
                if inh_cid in level_index_by_place and level_index_by_place[inh_cid] < private_cut_idx:
                    private_boundary_leaks.append(f"session_inherits_across_private:{sid}:{inh_pid}")

        # Collect all unique items declared across the session's ancestor chain
        chain_items: list[dict[str, Any]] = []
        for c_plc in chain:
            for it in items_by_place.get(c_plc["canon_id"], []):
                chain_items.append(it)
        chain_items.sort(key=lambda x: (level_index_by_place[x["place_canon_id"]], x["canon_id"]))

        # Build valid disable / re-enable effective state per item within this chain.
        # Disables bind by exact item_id AND by (name/alias + kind/adjacent-kind) identity
        # across replacements appearing at or below the disable.
        disabled_state: dict[str, dict[str, Any]] = {}
        for it in chain_items:
            it_lvl = level_index_by_place[it["place_canon_id"]]
            exact_disables = [
                d for d in disables_by_target.get(it["canon_id"], []) if d["place_canon_id"] in level_index_by_place
            ]
            seen_dids = {d["canon_id"] for d in exact_disables}
            identity_disables: list[dict[str, Any]] = []
            for d in norm_disables:
                if d["canon_id"] in seen_dids or d["place_canon_id"] not in level_index_by_place:
                    continue
                if d["disable_action"] != "disable":
                    # A re_enable authorizes only its own target_item_id, never unrelated items by name.
                    continue
                d_target = item_by_canon.get(d["target_item_canon_id"])
                if not _disable_matches_item_identity(d, d_target, it):
                    continue
                d_lvl = level_index_by_place[d["place_canon_id"]]
                # Bind across replacement at/below disable (or sibling of disabled target)
                if d_lvl <= it_lvl or (d_target is not None and d_target["place_canon_id"] == it["place_canon_id"]):
                    identity_disables.append(d)
                    seen_dids.add(d["canon_id"])
            t_disables = exact_disables + identity_disables
            t_disables.sort(
                key=lambda d: (
                    level_index_by_place[d["place_canon_id"]],
                    0 if d["disable_action"] == "disable" else 1,
                    d["canon_id"],
                )
            )
            active_disable: dict[str, Any] | None = None
            reenabled_by: dict[str, Any] | None = None
            for d in t_disables:
                if d["disable_action"] == "disable":
                    active_disable = d
                    reenabled_by = None
                elif d["disable_action"] == "re_enable":
                    if (
                        active_disable is not None
                        and d["reenable_rule"] is not None
                        and not d["reenable_rule_unknown"]
                        and d["lifts_disable_canon_id"] == active_disable["canon_id"]
                        and level_index_by_place[d["place_canon_id"]]
                        > level_index_by_place[active_disable["place_canon_id"]]
                    ):
                        reenabled_by = d
                        active_disable = None
                    elif d["target_item_canon_id"] == it["canon_id"]:
                        disable_violations.append(f"invalid_reenable_in_session:{sid}:{d['disable_id']}")
            if active_disable is not None:
                is_replacement = active_disable["target_item_canon_id"] != it["canon_id"]
                if is_replacement:
                    disable_violations.append(
                        f"silent_reenable_by_replacement:{sid}:{it['item_id']}:dis={active_disable['disable_id']}"
                    )
                    contradictions.append(
                        f"silent_reenable_by_replacement:{sid}:{it['item_id']}:dis={active_disable['disable_id']}"
                    )
                disabled_state[it["canon_id"]] = {
                    "disabled": True,
                    "by": active_disable,
                    "reenabled_by": None,
                    "replacement": is_replacement,
                }
            elif reenabled_by is not None:
                disabled_state[it["canon_id"]] = {
                    "disabled": False,
                    "by": None,
                    "reenabled_by": reenabled_by,
                    "replacement": False,
                }

        # Group items by (canon_name, item_kind) for conflict resolution
        items_by_nk: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for it in chain_items:
            if not it["item_kind_unknown"]:
                items_by_nk.setdefault((it["canon_name"], it["item_kind"]), []).append(it)

        ses_denom = {
            "declared_total": 0,
            "effective": 0,
            "overridden": 0,
            "disabled": 0,
            "shadowed": 0,
            "private_blocked": 0,
            "unknown": 0,
        }
        ses_records: list[dict[str, Any]] = []
        effective_canon_ids: set[str] = set()
        effective_items_objs: list[dict[str, Any]] = []
        disabled_canon_ids: set[str] = set()
        private_blocked_canon_ids: set[str] = set()
        overridden_or_shadowed_canon_ids: set[str] = set()

        for it in chain_items:
            cid = it["canon_id"]
            lvl_idx = level_index_by_place[it["place_canon_id"]]
            outcome = "unknown"
            loser_prov: dict[str, Any] | None = None
            overridden_by: str | None = None
            disabled_by: str | None = None
            reenabled_by_id: str | None = None
            note = ""

            if has_cyc or has_miss or s_plc["visibility_unknown"] or place_by_canon[it["place_canon_id"]]["visibility_unknown"]:
                outcome = "unknown"
                note = "incomplete_chain_or_unknown_visibility"
            elif it["item_kind_unknown"]:
                outcome = "unknown"
                note = "unknown_item_kind"
            elif private_cut_idx >= 0 and lvl_idx < private_cut_idx:
                outcome = "private_blocked"
                private_blocked_canon_ids.add(cid)
                note = f"blocked_by_private_place:{chain[private_cut_idx]['place_id']}"
            elif cid in ambiguous_item_canons:
                outcome = "unknown"
                note = "ambiguous_same_level_duplicate"
            else:
                d_info = disabled_state.get(cid)
                # Check if overridden by a valid override record pointing at this loser
                ovs = [
                    o
                    for o in valid_overrides_by_loser.get(cid, [])
                    if o["place_canon_id"] in level_index_by_place
                ]
                ovs.sort(key=lambda o: (level_index_by_place[o["place_canon_id"]], o["canon_id"]))

                # Higher-level (closer to session) items of the same (name, kind) inside the visible boundary
                higher_same = [
                    other
                    for other in items_by_nk.get((it["canon_name"], it["item_kind"]), [])
                    if level_index_by_place[other["place_canon_id"]] > lvl_idx
                    and other["canon_id"] != cid
                    and (private_cut_idx < 0 or level_index_by_place[other["place_canon_id"]] >= private_cut_idx)
                ]

                if d_info and d_info["disabled"]:
                    outcome = "disabled"
                    disabled_by = d_info["by"]["disable_id"]
                    disabled_canon_ids.add(cid)
                    note = f"disabled_by:{disabled_by}"
                elif ovs:
                    top_ov = ovs[-1]
                    outcome = "overridden"
                    overridden_by = top_ov["override_id"]
                    overridden_or_shadowed_canon_ids.add(cid)
                    loser_prov = {
                        "loser_item_id": it["item_id"],
                        "loser_place_id": it["place_id"],
                        "loser_digest": it["item_digest"],
                        "winner_item_id": top_ov["item_id"],
                        "override_id": top_ov["override_id"],
                        "override_rule": top_ov["override_rule"],
                    }
                    note = f"overridden_by:{top_ov['item_id']}"
                elif higher_same:
                    # Same (name, kind) at descendant level without explicit override record
                    top_other = sorted(
                        higher_same,
                        key=lambda o: (level_index_by_place[o["place_canon_id"]], o["canon_id"]),
                    )[-1]
                    outcome = "shadowed"
                    overridden_or_shadowed_canon_ids.add(cid)
                    loser_prov = {
                        "loser_item_id": it["item_id"],
                        "loser_place_id": it["place_id"],
                        "loser_digest": it["item_digest"],
                        "winner_item_id": top_other["item_id"],
                        "override_id": None,
                        "override_rule": None,
                    }
                    shadow_without_override_rule.append(
                        f"shadowed_without_override:{sid}:{it['item_id']}<-{top_other['item_id']}"
                    )
                    note = f"shadowed_by:{top_other['item_id']}"
                else:
                    outcome = "effective"
                    effective_canon_ids.add(cid)
                    effective_items_objs.append(it)
                    if d_info and d_info["reenabled_by"] is not None:
                        reenabled_by_id = d_info["reenabled_by"]["disable_id"]
                        note = f"reenabled_by:{reenabled_by_id}"
                    else:
                        note = "inherited" if it["place_canon_id"] != s_plc["canon_id"] else "declared_at_session"

            # Check declared_status_claim against derived outcome (meaning-inverting flip trap!)
            if it["declared_status_claim"] is not None and it["declared_status_claim"] != outcome:
                contradictions.append(
                    f"item_status_claim_mismatch:{sid}:{it['item_id']}:claimed={it['declared_status_claim']}:actual={outcome}"
                )

            ses_denom["declared_total"] += 1
            ses_denom[outcome] += 1
            ses_records.append(
                {
                    "item_id": it["item_id"],
                    "item_name": it["item_name"],
                    "item_kind": it["item_kind"],
                    "source_place_id": it["place_id"],
                    "source_place_kind": place_by_canon[it["place_canon_id"]]["place_kind"],
                    "item_digest": it["item_digest"],
                    "outcome": outcome,
                    "overridden_by": overridden_by,
                    "disabled_by": disabled_by,
                    "reenabled_by": reenabled_by_id,
                    "loser_provenance": loser_prov,
                    "note": note,
                    "absence_claimable": False,
                }
            )

        ses_denom["reconciled"] = (
            ses_denom["effective"]
            + ses_denom["overridden"]
            + ses_denom["disabled"]
            + ses_denom["shadowed"]
            + ses_denom["private_blocked"]
            + ses_denom["unknown"]
            == ses_denom["declared_total"]
        )
        per_session_effective[sid] = ses_records
        per_session_denominators[sid] = ses_denom
        for k in agg_inh:
            agg_inh[k] += ses_denom[k]

        # Silent re-enable check: effective_set_claims or describe_surface_items contains disabled/private_blocked/overridden item
        if ses["effective_set_claims"] is not None:
            claimed_eff_set = {_canon_id(x) for x in ses["effective_set_claims"]}
            for bad_cid in sorted(claimed_eff_set & disabled_canon_ids):
                disable_violations.append(f"disabled_claimed_effective:{sid}:{bad_cid}")
                contradictions.append(f"disabled_claimed_effective:{sid}:{bad_cid}")
            for bad_cid in sorted(claimed_eff_set & private_blocked_canon_ids):
                private_boundary_leaks.append(f"private_blocked_claimed_effective:{sid}:{bad_cid}")
            for bad_cid in sorted(claimed_eff_set & overridden_or_shadowed_canon_ids):
                contradictions.append(f"overridden_or_shadowed_claimed_effective:{sid}:{bad_cid}")
            for miss_cid in sorted(effective_canon_ids - claimed_eff_set):
                contradictions.append(f"effective_missing_from_claim:{sid}:{miss_cid}")
            for ghost_cid in sorted(claimed_eff_set - {x["canon_id"] for x in chain_items}):
                unknown_reasons.append(f"claimed_effective_unknown_item:{sid}:{ghost_cid}")

        if ses["describe_surface_items"] is not None:
            desc_set = {_canon_id(x) for x in ses["describe_surface_items"]}
            for bad_cid in sorted(desc_set & disabled_canon_ids):
                disable_violations.append(f"disabled_on_describe_surface:{sid}:{bad_cid}")
                contradictions.append(f"disabled_on_describe_surface:{sid}:{bad_cid}")
            for bad_cid in sorted(desc_set & private_blocked_canon_ids):
                private_boundary_leaks.append(f"private_blocked_on_describe_surface:{sid}:{bad_cid}")
            for bad_cid in sorted(desc_set & overridden_or_shadowed_canon_ids):
                contradictions.append(f"overridden_or_shadowed_on_describe_surface:{sid}:{bad_cid}")

        # Prompt assembly denominator (both directions)
        if ses["prompt_items"] is None:
            unknown_reasons.append(f"missing_prompt_items:{sid}")
            per_session_prompt_denominators[sid] = {
                "effective_total": len(effective_canon_ids),
                "prompt_total": 0,
                "in_both": 0,
                "effective_not_in_prompt": len(effective_canon_ids),
                "prompt_not_in_effective": 0,
                "union_total": len(effective_canon_ids),
                "reconciled": True,
            }
            agg_prompt["effective_total"] += len(effective_canon_ids)
            agg_prompt["effective_not_in_prompt"] += len(effective_canon_ids)
            agg_prompt["union_total"] += len(effective_canon_ids)
        else:
            p_raw_canons = [_canon_id(x) for x in ses["prompt_items"]]
            if len(set(p_raw_canons)) != len(p_raw_canons):
                duplicate_items.append(f"duplicate_prompt_item:{sid}")
            prompt_set = set(p_raw_canons)
            in_both = sorted(effective_canon_ids & prompt_set)
            eff_not_p = sorted(effective_canon_ids - prompt_set)
            p_not_eff = sorted(prompt_set - effective_canon_ids)
            for mid in eff_not_p:
                prompt_mismatches.append(f"effective_not_in_prompt:{sid}:{mid}")
                partial_reasons.append(f"effective_not_in_prompt:{sid}:{mid}")
            for eid in p_not_eff:
                prompt_mismatches.append(f"prompt_not_in_effective:{sid}:{eid}")
                if eid in disabled_canon_ids:
                    disable_violations.append(f"disabled_in_prompt:{sid}:{eid}")
                elif eid in private_blocked_canon_ids:
                    private_boundary_leaks.append(f"private_blocked_in_prompt:{sid}:{eid}")
                else:
                    partial_reasons.append(f"prompt_not_in_effective:{sid}:{eid}")
            union_t = len(in_both) + len(eff_not_p) + len(p_not_eff)
            p_denom = {
                "effective_total": len(effective_canon_ids),
                "prompt_total": len(prompt_set),
                "in_both": len(in_both),
                "effective_not_in_prompt": len(eff_not_p),
                "prompt_not_in_effective": len(p_not_eff),
                "union_total": union_t,
                "reconciled": (
                    len(in_both) + len(eff_not_p) == len(effective_canon_ids)
                    and len(in_both) + len(p_not_eff) == len(prompt_set)
                    and len(in_both) + len(eff_not_p) + len(p_not_eff) == union_t
                ),
            }
            per_session_prompt_denominators[sid] = p_denom
            for k in agg_prompt:
                agg_prompt[k] += p_denom[k]

        # Ordering claim check (must derive from declared order rule, never list position alone)
        if ses["prompt_order_claimed"] is not None:
            claimed_order_canons = [_canon_id(x) for x in ses["prompt_order_claimed"]]
            if ses["declared_order_rule"] is None:
                ordering_violations.append(f"order_claimed_without_declared_rule:{sid}")
            elif ses["declared_order_rule_unknown"]:
                unknown_reasons.append(f"order_claimed_with_unknown_rule:{sid}")
            else:
                expected_ord = _expected_prompt_order(
                    effective_items_objs, ses["declared_order_rule"], level_index_by_place
                )
                if expected_ord is None:
                    unknown_reasons.append(f"missing_declared_order_on_item:{sid}")
                elif claimed_order_canons != expected_ord:
                    ordering_violations.append(f"prompt_order_mismatch:{sid}")

    inheritance_denominator = {
        **agg_inh,
        "reconciled": (
            agg_inh["effective"]
            + agg_inh["overridden"]
            + agg_inh["disabled"]
            + agg_inh["shadowed"]
            + agg_inh["private_blocked"]
            + agg_inh["unknown"]
            == agg_inh["declared_total"]
        ),
    }
    prompt_assembly_denominator = {
        **agg_prompt,
        "reconciled": (
            agg_prompt["in_both"] + agg_prompt["effective_not_in_prompt"] == agg_prompt["effective_total"]
            and agg_prompt["in_both"] + agg_prompt["prompt_not_in_effective"] == agg_prompt["prompt_total"]
            and agg_prompt["in_both"]
            + agg_prompt["effective_not_in_prompt"]
            + agg_prompt["prompt_not_in_effective"]
            == agg_prompt["union_total"]
        ),
    }

    # Zero/absent item denominator is unknown under EVERY scope label (bounded included)
    if not norm_items or agg_inh["declared_total"] == 0:
        unknown_reasons.append("zero_item_denominator")

    # Deduplicate lists deterministically
    private_boundary_leaks = sorted(set(private_boundary_leaks))
    override_violations = sorted(set(override_violations))
    override_chain_broken = sorted(set(override_chain_broken))
    disable_violations = sorted(set(disable_violations))
    hierarchy_violations = sorted(set(hierarchy_violations))
    ambiguous_duplicates = sorted(set(ambiguous_duplicates))
    shadow_without_override_rule = sorted(set(shadow_without_override_rule))
    prompt_mismatches = sorted(set(prompt_mismatches))
    ordering_violations = sorted(set(ordering_violations))
    binding_violations = sorted(set(binding_violations))
    contradictions = sorted(set(contradictions))
    stale_records = sorted(set(stale_records))
    out_of_inventory_items = sorted(set(out_of_inventory_items))
    duplicate_items = sorted(set(duplicate_items))
    unknown_place_kinds = sorted(set(unknown_place_kinds))
    unknown_item_kinds = sorted(set(unknown_item_kinds))
    inventory_weakening = sorted(set(inventory_weakening))

    # Favourable label vs contradictory shape check
    if safe_lbl is not None and _is_favourable_label(safe_lbl):
        if (
            private_boundary_leaks
            or override_violations
            or disable_violations
            or hierarchy_violations
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
            or ordering_violations
        ):
            contradictions.append("favourable_label_contradicts_violations")
            contradictions = sorted(set(contradictions))
        elif (
            unknown_reasons
            or override_chain_broken
            or ambiguous_duplicates
            or unknown_place_kinds
            or unknown_item_kinds
            or out_of_inventory_items
            or agg_inh["unknown"] > 0
            or ov_unknown > 0
            or ov_broken_link > 0
        ):
            unknown_reasons.append("favourable_label_with_unknown_state")

    # Determine verdict strictly from shape (shape always governs!)
    has_block = bool(
        block_reasons
        or private_boundary_leaks
        or override_violations
        or disable_violations
        or hierarchy_violations
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
        or ordering_violations
    )
    has_unknown = bool(
        unknown_reasons
        or override_chain_broken
        or ambiguous_duplicates
        or unknown_place_kinds
        or unknown_item_kinds
        or out_of_inventory_items
        or duplicate_items
        or agg_inh["unknown"] > 0
        or ov_unknown > 0
        or ov_broken_link > 0
        or not inheritance_denominator["reconciled"]
        or not override_chain_denominator["reconciled"]
        or not prompt_assembly_denominator["reconciled"]
        or not norm_places
        or not norm_sessions
        or not norm_items
        or agg_inh["declared_total"] == 0
    )
    has_partial = bool(
        partial_reasons
        or shadow_without_override_rule
        or prompt_mismatches
        or agg_inh["shadowed"] > 0
    )

    reasons: list[str] = []
    reasons.extend(block_reasons)
    reasons.extend(private_boundary_leaks)
    reasons.extend(override_violations)
    reasons.extend(override_chain_broken)
    reasons.extend(disable_violations)
    reasons.extend(hierarchy_violations)
    reasons.extend(ambiguous_duplicates)
    reasons.extend(shadow_without_override_rule)
    reasons.extend(prompt_mismatches)
    reasons.extend(ordering_violations)
    reasons.extend(binding_violations)
    reasons.extend(contradictions)
    reasons.extend(stale_records)
    reasons.extend(out_of_inventory_items)
    reasons.extend(duplicate_items)
    reasons.extend(unknown_place_kinds)
    reasons.extend(unknown_item_kinds)
    reasons.extend(inventory_weakening)
    reasons.extend(unknown_reasons)
    reasons.extend(partial_reasons)
    reasons = sorted(set(reasons))

    if has_block:
        verdict = VERDICT_BLOCKED
        inheritance_phase = "blocked"
    elif polarity_unknown:
        verdict = VERDICT_UNKNOWN_POLARITY
        inheritance_phase = "unknown"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        inheritance_phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        inheritance_phase = "partial"
    else:
        verdict = VERDICT_COMPLETE
        inheritance_phase = "reconciled"

    counts = {
        "places_total": len(norm_places),
        "items_total": len(norm_items),
        "overrides_total": len(norm_overrides),
        "disables_total": len(norm_disables),
        "sessions_total": len(norm_sessions),
        "inheritance_declared_total": inheritance_denominator["declared_total"],
        "inheritance_effective": inheritance_denominator["effective"],
        "inheritance_overridden": inheritance_denominator["overridden"],
        "inheritance_disabled": inheritance_denominator["disabled"],
        "inheritance_shadowed": inheritance_denominator["shadowed"],
        "inheritance_private_blocked": inheritance_denominator["private_blocked"],
        "inheritance_unknown": inheritance_denominator["unknown"],
        "override_declared_total": override_chain_denominator["declared_overrides_total"],
        "override_valid_resolved": override_chain_denominator["valid_resolved"],
        "override_broken_link": override_chain_denominator["broken_link"],
        "override_cycle_or_self": override_chain_denominator["cycle_or_self"],
        "override_nonexistent_target": override_chain_denominator["nonexistent_target"],
        "override_unknown": override_chain_denominator["unknown_override"],
        "prompt_effective_total": prompt_assembly_denominator["effective_total"],
        "prompt_total": prompt_assembly_denominator["prompt_total"],
        "prompt_in_both": prompt_assembly_denominator["in_both"],
        "prompt_effective_not_in_prompt": prompt_assembly_denominator["effective_not_in_prompt"],
        "prompt_not_in_effective": prompt_assembly_denominator["prompt_not_in_effective"],
        "prompt_union_total": prompt_assembly_denominator["union_total"],
        "private_boundary_leaks_count": len(private_boundary_leaks),
        "override_violations_count": len(override_violations),
        "override_chain_broken_count": len(override_chain_broken),
        "disable_violations_count": len(disable_violations),
        "hierarchy_violations_count": len(hierarchy_violations),
        "ambiguous_duplicates_count": len(ambiguous_duplicates),
        "shadow_without_override_rule_count": len(shadow_without_override_rule),
        "prompt_mismatches_count": len(prompt_mismatches),
        "ordering_violations_count": len(ordering_violations),
        "binding_violations_count": len(binding_violations),
        "contradictions_count": len(contradictions),
        "stale_records_count": len(stale_records),
        "out_of_inventory_count": len(out_of_inventory_items),
        "duplicate_items_count": len(duplicate_items),
        "unknown_place_kinds_count": len(unknown_place_kinds),
        "unknown_item_kinds_count": len(unknown_item_kinds),
        "inventory_weakening_count": len(inventory_weakening),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "inheritance_run_id": run_id,
        "surface": surf,
        "fleet_id": eff_fleet,
        "as_of_utc": as_of_str,
        "node_id": nid_root,
        "verdict": verdict,
        "inheritance_phase": inheritance_phase,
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
        "inheritance_denominator": inheritance_denominator,
        "override_chain_denominator": override_chain_denominator,
        "prompt_assembly_denominator": prompt_assembly_denominator,
        "per_session_effective": per_session_effective,
        "per_session_denominators": per_session_denominators,
        "per_session_prompt_denominators": per_session_prompt_denominators,
        "per_level_inventory_coverage": per_level_inventory_coverage,
        "override_provenance": override_provenance,
        "disable_provenance": disable_provenance,
        "private_boundary_leaks": private_boundary_leaks,
        "override_violations": override_violations,
        "override_chain_broken": override_chain_broken,
        "disable_violations": disable_violations,
        "hierarchy_violations": hierarchy_violations,
        "ambiguous_duplicates": ambiguous_duplicates,
        "shadow_without_override_rule": shadow_without_override_rule,
        "prompt_mismatches": prompt_mismatches,
        "ordering_violations": ordering_violations,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "unknown_place_kinds": unknown_place_kinds,
        "unknown_item_kinds": unknown_item_kinds,
        "inventory_weakening": inventory_weakening,
        "reasons": reasons,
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
        "places_total",
        "items_total",
        "overrides_total",
        "disables_total",
        "sessions_total",
        "inheritance_declared_total",
        "inheritance_effective",
        "inheritance_overridden",
        "inheritance_disabled",
        "inheritance_shadowed",
        "inheritance_private_blocked",
        "inheritance_unknown",
        "override_declared_total",
        "override_valid_resolved",
        "override_broken_link",
        "override_cycle_or_self",
        "override_nonexistent_target",
        "override_unknown",
        "prompt_effective_total",
        "prompt_total",
        "prompt_in_both",
        "prompt_effective_not_in_prompt",
        "prompt_not_in_effective",
        "prompt_union_total",
        "private_boundary_leaks_count",
        "override_violations_count",
        "override_chain_broken_count",
        "disable_violations_count",
        "hierarchy_violations_count",
        "ambiguous_duplicates_count",
        "shadow_without_override_rule_count",
        "prompt_mismatches_count",
        "ordering_violations_count",
        "binding_violations_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "unknown_place_kinds_count",
        "unknown_item_kinds_count",
        "inventory_weakening_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="inheritance_denominator",
        total_key="declared_total",
        component_keys=("effective", "overridden", "disabled", "shadowed", "private_blocked", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("shadowed", "unknown"),
    ),
    DenominatorSpec(
        section="override_chain_denominator",
        total_key="declared_overrides_total",
        component_keys=("valid_resolved", "broken_link", "cycle_or_self", "nonexistent_target", "unknown_override"),
        require_zero_keys_when_complete=("broken_link", "cycle_or_self", "nonexistent_target", "unknown_override"),
    ),
    DenominatorSpec(
        section="prompt_assembly_denominator",
        total_key="union_total",
        component_keys=("in_both", "effective_not_in_prompt", "prompt_not_in_effective"),
        require_zero_keys_when_complete=("effective_not_in_prompt", "prompt_not_in_effective"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("inheritance_declared_total", "inheritance_denominator", "declared_total"),
    ("inheritance_effective", "inheritance_denominator", "effective"),
    ("inheritance_overridden", "inheritance_denominator", "overridden"),
    ("inheritance_disabled", "inheritance_denominator", "disabled"),
    ("inheritance_shadowed", "inheritance_denominator", "shadowed"),
    ("inheritance_private_blocked", "inheritance_denominator", "private_blocked"),
    ("inheritance_unknown", "inheritance_denominator", "unknown"),
    ("override_declared_total", "override_chain_denominator", "declared_overrides_total"),
    ("override_valid_resolved", "override_chain_denominator", "valid_resolved"),
    ("override_broken_link", "override_chain_denominator", "broken_link"),
    ("override_cycle_or_self", "override_chain_denominator", "cycle_or_self"),
    ("override_nonexistent_target", "override_chain_denominator", "nonexistent_target"),
    ("override_unknown", "override_chain_denominator", "unknown_override"),
    ("prompt_effective_total", "prompt_assembly_denominator", "effective_total"),
    ("prompt_total", "prompt_assembly_denominator", "prompt_total"),
    ("prompt_in_both", "prompt_assembly_denominator", "in_both"),
    ("prompt_effective_not_in_prompt", "prompt_assembly_denominator", "effective_not_in_prompt"),
    ("prompt_not_in_effective", "prompt_assembly_denominator", "prompt_not_in_effective"),
    ("prompt_union_total", "prompt_assembly_denominator", "union_total"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("private_boundary_leaks_count", "private_boundary_leaks"),
    ("override_violations_count", "override_violations"),
    ("override_chain_broken_count", "override_chain_broken"),
    ("disable_violations_count", "disable_violations"),
    ("hierarchy_violations_count", "hierarchy_violations"),
    ("ambiguous_duplicates_count", "ambiguous_duplicates"),
    ("shadow_without_override_rule_count", "shadow_without_override_rule"),
    ("prompt_mismatches_count", "prompt_mismatches"),
    ("ordering_violations_count", "ordering_violations"),
    ("binding_violations_count", "binding_violations"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("unknown_place_kinds_count", "unknown_place_kinds"),
    ("unknown_item_kinds_count", "unknown_item_kinds"),
    ("inventory_weakening_count", "inventory_weakening"),
    ("secret_redactions_count", "secret_redactions"),
)


def _cross_check_report_verdict_and_shape(report: Mapping[str, Any]) -> None:
    verdict = report.get("verdict")
    psd = report.get("per_session_denominators") if isinstance(report.get("per_session_denominators"), Mapping) else {}
    pspd = (
        report.get("per_session_prompt_denominators")
        if isinstance(report.get("per_session_prompt_denominators"), Mapping)
        else {}
    )
    decl_lbl = report.get("declared_label")
    counts = report.get("counts") if isinstance(report.get("counts"), Mapping) else {}
    pad = report.get("prompt_assembly_denominator") if isinstance(report.get("prompt_assembly_denominator"), Mapping) else {}

    complete_preds: list[tuple[str, bool]] = []
    if verdict in COMPLETE_VERDICTS:
        complete_preds.extend(
            [
                (
                    "per_session_denominators_reconciled",
                    bool(psd)
                    and all(
                        isinstance(v, Mapping)
                        and v.get("reconciled") is True
                        and v.get("unknown") == 0
                        and v.get("shadowed") == 0
                        for v in psd.values()
                    )
                    and sum(v.get("declared_total", 0) for v in psd.values())
                    == counts.get("inheritance_declared_total"),
                ),
                (
                    "per_session_prompt_denominators_reconciled",
                    bool(pspd)
                    and all(
                        isinstance(v, Mapping)
                        and v.get("reconciled") is True
                        and v.get("effective_not_in_prompt") == 0
                        and v.get("prompt_not_in_effective") == 0
                        for v in pspd.values()
                    )
                    and sum(v.get("union_total", 0) for v in pspd.values())
                    == counts.get("prompt_union_total"),
                ),
                (
                    "prompt_totals_match_effective",
                    pad.get("in_both", -1) == pad.get("effective_total", -2)
                    and pad.get("in_both", -1) == pad.get("prompt_total", -3),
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
            phase_key="inheritance_phase",
            allowed_phases=INHERITANCE_PHASES,
            allowed_complete_phases_by_verdict={VERDICT_COMPLETE: frozenset({"reconciled"})},
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {"places_total", "sessions_total", "inheritance_declared_total"}
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "inheritance_shadowed",
                    "inheritance_unknown",
                    "override_broken_link",
                    "override_cycle_or_self",
                    "override_nonexistent_target",
                    "override_unknown",
                    "prompt_effective_not_in_prompt",
                    "prompt_not_in_effective",
                    "private_boundary_leaks_count",
                    "override_violations_count",
                    "override_chain_broken_count",
                    "disable_violations_count",
                    "hierarchy_violations_count",
                    "ambiguous_duplicates_count",
                    "shadow_without_override_rule_count",
                    "prompt_mismatches_count",
                    "ordering_violations_count",
                    "binding_violations_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "unknown_place_kinds_count",
                    "unknown_item_kinds_count",
                    "inventory_weakening_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "reasons",
                    "private_boundary_leaks",
                    "override_violations",
                    "override_chain_broken",
                    "disable_violations",
                    "hierarchy_violations",
                    "ambiguous_duplicates",
                    "shadow_without_override_rule",
                    "prompt_mismatches",
                    "ordering_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "unknown_place_kinds",
                    "unknown_item_kinds",
                    "inventory_weakening",
                    "secret_redactions",
                }
            ),
            require_non_null_when_complete=frozenset({"policy_seal", "inventory_seal"}),
            complete_predicates=complete_preds,
        )
    except VerdictShapeViolation as exc:
        raise PlaceInheritanceFailure(exc.code, exc.reason) from exc


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-check verdict vs shape, and re-derive when source is given."""
    if not isinstance(report, Mapping):
        raise PlaceInheritanceFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise PlaceInheritanceFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise PlaceInheritanceFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise PlaceInheritanceFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise PlaceInheritanceFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise PlaceInheritanceFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise PlaceInheritanceFailure("type_error", "source must be mapping or null")
        rederived = evaluate_place_inheritance(**dict(source))
        if (
            rederived["report_seal"] != supplied_seal
            or rederived["verdict"] != report.get("verdict")
            or rederived["counts"] != report.get("counts")
        ):
            raise PlaceInheritanceFailure(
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


def export_pip_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["inheritance_run_id"]
    subj = f"pip:{run_id}"
    counts = report["counts"]
    mode = ver["verification_mode"]
    triples: list[dict[str, Any]] = [
        {
            "subject": subj,
            "predicate": "pip:verdict",
            "object": report["verdict"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "pip:inheritance_phase",
            "object": report["inheritance_phase"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "pip:surface",
            "object": report["surface"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "pip:report_seal",
            "object": report["report_seal"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"pip:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "inheritance_run_id": run_id,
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
        "inheritance_run_id": report["inheritance_run_id"],
        "verdict": report["verdict"],
        "inheritance_phase": report["inheritance_phase"],
        "counts": dict(report["counts"]),
        "inheritance_denominator": dict(report["inheritance_denominator"]),
        "override_chain_denominator": dict(report["override_chain_denominator"]),
        "prompt_assembly_denominator": dict(report["prompt_assembly_denominator"]),
        "per_session_denominators": dict(report["per_session_denominators"]),
        "per_level_inventory_coverage": dict(report["per_level_inventory_coverage"]),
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
        "inheritance_run_id": report["inheritance_run_id"],
        "verdict": report["verdict"],
        "private_boundary_leaks": list(report["private_boundary_leaks"]),
        "override_violations": list(report["override_violations"]),
        "override_chain_broken": list(report["override_chain_broken"]),
        "disable_violations": list(report["disable_violations"]),
        "hierarchy_violations": list(report["hierarchy_violations"]),
        "ambiguous_duplicates": list(report["ambiguous_duplicates"]),
        "prompt_mismatches": list(report["prompt_mismatches"]),
        "ordering_violations": list(report["ordering_violations"]),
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
        and c["inheritance_shadowed"] == 0
        and c["inheritance_unknown"] == 0
        and c["override_broken_link"] == 0
        and c["override_cycle_or_self"] == 0
        and c["override_nonexistent_target"] == 0
        and c["override_unknown"] == 0
        and c["prompt_effective_not_in_prompt"] == 0
        and c["prompt_not_in_effective"] == 0
        and c["private_boundary_leaks_count"] == 0
        and c["override_violations_count"] == 0
        and c["override_chain_broken_count"] == 0
        and c["disable_violations_count"] == 0
        and c["hierarchy_violations_count"] == 0
        and c["ambiguous_duplicates_count"] == 0
        and c["ordering_violations_count"] == 0
        and c["binding_violations_count"] == 0
        and c["contradictions_count"] == 0
        and c["inventory_weakening_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "inheritance_run_id": report["inheritance_run_id"],
        "verdict": report["verdict"],
        "policy_gate_pass": policy_safe,
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }
