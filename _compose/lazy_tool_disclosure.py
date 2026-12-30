"""PiRoam #8: Lazy code-mode tool disclosure and doc-before-use drift evaluator.

Pure-stdlib offline evaluator inspired by the *concept* of Pi Roam's lazy
code-mode tool disclosure model ("api(namespace) describes tools,
things/workspaces find objects, plugin docs list/read before use";
``piroam-mining-2026-12-28.md`` #8). Zero third-party dependencies, zero
external code/text copied, no Pi/Roam/Chord/Durable/Radius/Node stack adopted,
zero ``eval``/``exec``. Live code-mode runtimes, namespace discovery RPCs,
plugin doc fetchers, and live token-metering collectors remain parked offline
pending a separate bounds decision and are de-scoped in CARD.

Key invariants:
- **Disclosure denominator**: ``tools_total == described + undisclosed_declared
  + unknown``, reconciled both directions against per-tool records. Acting on
  an undisclosed tool or claiming completeness over the described subset is
  ``blocked``. Zero-tool / zero-described claims are ``unknown`` under every
  scope label. Subset of namespaces presented as all tools is ``blocked``
  (including concatenated whole-scope synonyms).
- **Describe fidelity**: described schema digest, params (renamed/retyped/
  removed/added), effect level (widened effect), and return-shape digest
  reconcile per tool against actual tool schemas. Describe output binds to tool
  identity + namespace + version; a describe record for a different tool,
  namespace, or version is a ghost/binding violation, never call-by-stale-
  description.
- **Doc-before-use evidence**: plugin doc digest + version read before first
  use/change recorded and temporally ordered from timestamps
  (``read_at_utc < used_at_utc``, ``doc_version == plugin_version_at_use``),
  never from list position. Missing, unread, stale, wrong-plugin, or
  read-after-use docs are never complete. Docs are never authority over shape:
  a doc claiming a param or effect absent from the tool schema is drift named,
  and the schema governs.
- **Net saving honesty**: tokens saved by lazy disclosure minus describe/doc
  read overhead are strictly derived from per-record counts, never supplied
  totals. Gross saving presented as net is ``blocked``; negative or zero net
  saving is explicitly named, never rounded to a saving; saving claimed over a
  subset presented as fleet saving is ``blocked``. Compression-fidelity surface
  is explicitly ``tool_schema_not_prose``.
- **Namespace discovery & role-filtered existence-hiding**: unknown/garbage
  namespaces are ``unknown`` cells, never empty-complete. Declared-empty
  namespaces are distinct cells with denominator. Forbidden, private, and
  missing tools share an identical existence-hiding response shape
  (``not_accessible`` / ``access_or_existence_hidden``) and a single pooled
  hidden count.
- **Policy floors & unkeyed SHA-256 seals**: unknown keys block at every level;
  ``null`` policy resolves to bounded ``DEFAULT_POLICY``; strict types
  throughout. Caller policy cannot weaken boolean floors or widen ceilings.
  Seals (``ltdpl:`` .. ``ltdrep:``) are declared unkeyed tamper-evident
  checksums, NOT keyed cryptographic signatures.
- **Shared verdict-vs-shape cross-check**: every export and projection surface
  routes through ``_compose.verdict_shape_guard.check_verdict_shape``. No
  module-local weaker guard.
- **Record-level ``declared_label`` binding & secret/home-path demotion**:
  every ``declared_label`` at every level/depth/encoding is bound through
  ``record_binding_guard._check_declared_label_strict`` after canonicalizing
  encoded forms; any secret-shaped or home-path/identifier label anywhere in a
  record demotes the verdict (redaction alone is never a pass).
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

POLICY_SCHEMA = "compose_core.ltd_policy/1"
INVENTORY_SCHEMA = "compose_core.ltd_inventory/1"
NAMESPACE_SCHEMA = "compose_core.ltd_namespace/1"
TOOL_SCHEMA = "compose_core.ltd_tool/1"
DESCRIBE_SCHEMA = "compose_core.ltd_describe/1"
DOC_SCHEMA = "compose_core.ltd_doc/1"
USE_SCHEMA = "compose_core.ltd_use/1"
SAVING_SCHEMA = "compose_core.ltd_saving/1"
REPORT_SCHEMA = "compose_core.ltd_report/1"
KG_SCHEMA = "compose_core.ltd_kg_triples/1"

POLICY_SEAL_PREFIX = "ltdpl:"
INVENTORY_SEAL_PREFIX = "ltdinv:"
NAMESPACE_SEAL_PREFIX = "ltdns:"
TOOL_SEAL_PREFIX = "ltdtl:"
DESCRIBE_SEAL_PREFIX = "ltddsc:"
DOC_SEAL_PREFIX = "ltddoc:"
USE_SEAL_PREFIX = "ltduse:"
SAVING_SEAL_PREFIX = "ltdsav:"
REPORT_SEAL_PREFIX = "ltdrep:"

COMPRESSION_FIDELITY_SURFACE = "tool_schema_not_prose"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_code_mode_api_runtime",
    "live_namespace_discovery_rpc",
    "live_plugin_doc_fetcher",
    "live_token_metering_collector",
)

# Uniform existence-hiding constants (identical for forbidden, private, missing tools).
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
        "single_namespace",
        "tool_subset",
        "whole_fleet",
        "whole_surface",
        "all_namespaces",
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
    "single_namespace": "single_namespace",
    "tool_subset": "tool_subset",
    "subset": "tool_subset",
    "whole_fleet": "whole_fleet",
    "full_fleet": "whole_fleet",
    "entire_fleet": "whole_fleet",
    "all_fleet": "whole_fleet",
    "whole_surface": "whole_surface",
    "full_surface": "whole_surface",
    "entire_surface": "whole_surface",
    "all_namespaces": "all_namespaces",
    "whole_namespaces": "all_namespaces",
    "entire_namespaces": "all_namespaces",
    "full_namespaces": "all_namespaces",
}

NAMESPACE_KINDS: frozenset[str] = frozenset({"builtin", "plugin", "workspace", "system", "unknown"})
_NAMESPACE_KIND_ALIASES: dict[str, str] = {
    "builtin": "builtin",
    "core": "builtin",
    "plugin": "plugin",
    "extension": "plugin",
    "workspace": "workspace",
    "things": "workspace",
    "system": "system",
    "unknown": "unknown",
}

NAMESPACE_STATES: frozenset[str] = frozenset({"populated", "declared_empty", "unknown"})
_NAMESPACE_STATE_ALIASES: dict[str, str] = {
    "populated": "populated",
    "non_empty": "populated",
    "active": "populated",
    "declared_empty": "declared_empty",
    "empty": "declared_empty",
    "unknown": "unknown",
}

TOOL_KINDS: frozenset[str] = frozenset({"read_tool", "write_tool", "query_tool", "admin_tool", "plugin_tool", "unknown"})
_TOOL_KIND_ALIASES: dict[str, str] = {
    "read_tool": "read_tool",
    "read": "read_tool",
    "write_tool": "write_tool",
    "write": "write_tool",
    "query_tool": "query_tool",
    "query": "query_tool",
    "admin_tool": "admin_tool",
    "admin": "admin_tool",
    "plugin_tool": "plugin_tool",
    "plugin": "plugin_tool",
    "unknown": "unknown",
}

TOOL_VISIBILITIES: frozenset[str] = frozenset({"accessible", "forbidden", "private", "missing", "unknown"})
_TOOL_VIS_ALIASES: dict[str, str] = {
    "accessible": "accessible",
    "visible": "accessible",
    "public": "accessible",
    "forbidden": "forbidden",
    "denied": "forbidden",
    "disallowed": "forbidden",
    "no_access": "forbidden",
    "noaccess": "forbidden",
    "restricted": "forbidden",
    "inaccessible": "forbidden",
    "private": "private",
    "hidden": "private",
    "internal_only": "private",
    "internalonly": "private",
    "role_hidden": "private",
    "rolehidden": "private",
    "missing": "missing",
    "not_found": "missing",
    "notfound": "missing",
    "absent": "missing",
    "nonexistent": "missing",
    "deleted": "missing",
    "removed": "missing",
    "unknown": "unknown",
}

DISCLOSURE_STATES: frozenset[str] = frozenset({"described", "undisclosed_declared", "unknown"})
_DISCLOSURE_STATE_ALIASES: dict[str, str] = {
    "described": "described",
    "disclosed": "described",
    "loaded": "described",
    "undisclosed_declared": "undisclosed_declared",
    "undisclosed": "undisclosed_declared",
    "deferred": "undisclosed_declared",
    "lazy": "undisclosed_declared",
    "unknown": "unknown",
}

EFFECT_LEVELS: frozenset[str] = frozenset({"read", "write", "admin", "destructive", "unknown"})
EFFECT_RANK: dict[str, int] = {"read": 1, "write": 2, "admin": 3, "destructive": 4}
_EFFECT_ALIASES: dict[str, str] = {
    "read": "read",
    "readonly": "read",
    "query": "read",
    "write": "write",
    "mutate": "write",
    "edit": "write",
    "admin": "admin",
    "elevated": "admin",
    "destructive": "destructive",
    "delete": "destructive",
    "unknown": "unknown",
}

DOC_KINDS: frozenset[str] = frozenset({"plugin_doc", "api_doc", "workspace_doc", "unknown"})
_DOC_KIND_ALIASES: dict[str, str] = {
    "plugin_doc": "plugin_doc",
    "plugin": "plugin_doc",
    "api_doc": "api_doc",
    "api": "api_doc",
    "workspace_doc": "workspace_doc",
    "workspace": "workspace_doc",
    "unknown": "unknown",
}

USE_KINDS: frozenset[str] = frozenset({"call", "change", "inspect", "unknown"})
_USE_KIND_ALIASES: dict[str, str] = {
    "call": "call",
    "invoke": "call",
    "execute": "call",
    "change": "change",
    "modify": "change",
    "update": "change",
    "inspect": "inspect",
    "read": "inspect",
    "unknown": "unknown",
}

PARAM_TYPES: frozenset[str] = frozenset({"str", "int", "bool", "list", "dict", "null", "any"})

VERDICT_COMPLETE = "lazy_tool_disclosure_complete_verified"
VERDICT_PARTIAL = "partial_lazy_tool_disclosure"
VERDICT_BLOCKED = "blocked_lazy_tool_disclosure_violation"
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
DISCLOSURE_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "blocked", "unknown"})

_DOMAIN_LABEL_TOKENS: tuple[str, ...] = (
    "lazy",
    "tool",
    "tools",
    "disclosure",
    "disclosed",
    "described",
    "describe",
    "undisclosed",
    "namespace",
    "namespaces",
    "schema",
    "digest",
    "fidelity",
    "drift",
    "drifted",
    "doc",
    "docs",
    "plugin",
    "plugins",
    "before",
    "use",
    "read",
    "unread",
    "version",
    "current",
    "fresh",
    "stale",
    "saving",
    "savings",
    "net",
    "gross",
    "overhead",
    "token",
    "tokens",
    "fleet",
    "bounded",
    "reconciled",
    "complete",
    "verified",
    "clean",
    "valid",
    "case",
    "scope",
    "scoped",
    "empty",
    "declared",
)

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "lazy_tool_disclosure_complete_verified",
        "disclosure_verified",
        "disclosure_complete",
        "describe_current",
        "doc_current",
        "docs_current",
        "net_saving_verified",
        "net_saving",
        "saving_verified",
        "complete",
        "complete_verified",
        "clean",
        "verified",
        "reconciled",
        "current",
        "fresh",
        "safe",
        "valid",
    }
)

_MAX_HARD_LIMIT = 100_000
_MAX_HARD_TOKENS = 10_000_000
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)(?:tool|tools|namespace|namespaces|ns|plugin|plugins|doc|docs|surface|surfaces|fleet|scope|universe|dataset|tenant|org|workspace|inv|inventory|api|catalog|saving|savings)?(?:view|scope|set|list|inv|inventory|saving|savings)?$"
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_namespaces": 512,
    "max_tools": 4096,
    "max_describes": 4096,
    "max_docs": 2048,
    "max_uses": 8192,
    "max_savings": 4096,
    "max_tokens_per_record": 1_000_000,
    "require_disclosure_reconciliation": True,
    "require_describe_fidelity": True,
    "require_doc_before_use": True,
    "require_net_saving_honesty": True,
    "require_existence_hiding": True,
    "require_strict_inventory": True,
}

_POLICY_BOOL_FLOORS: tuple[str, ...] = (
    "require_disclosure_reconciliation",
    "require_describe_fidelity",
    "require_doc_before_use",
    "require_net_saving_honesty",
    "require_existence_hiding",
    "require_strict_inventory",
)
_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_namespaces": (1, _MAX_HARD_LIMIT),
    "max_tools": (1, _MAX_HARD_LIMIT),
    "max_describes": (1, _MAX_HARD_LIMIT),
    "max_docs": (1, _MAX_HARD_LIMIT),
    "max_uses": (1, _MAX_HARD_LIMIT),
    "max_savings": (1, _MAX_HARD_LIMIT),
    "max_tokens_per_record": (1, _MAX_HARD_TOKENS),
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_namespace_ids",
        "declared_namespace_count",
        "declared_tool_ids",
        "declared_tool_count",
        "declared_describe_ids",
        "declared_describe_count",
        "declared_doc_ids",
        "declared_doc_count",
        "declared_use_ids",
        "declared_use_count",
        "declared_saving_ids",
        "declared_saving_count",
        "declared_plugin_ids",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "namespace_ids",
        "tool_ids",
        "describe_ids",
        "doc_ids",
        "use_ids",
        "saving_ids",
        "plugin_ids",
    }
)
ALLOWED_NAMESPACE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "namespace_id",
        "namespace_kind",
        "namespace_state",
        "declared_tool_count",
        "is_known",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "namespace_seal",
    }
)
ALLOWED_TOOL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "tool_id",
        "namespace_id",
        "plugin_id",
        "tool_kind",
        "tool_version",
        "schema_digest",
        "params",
        "effect_level",
        "return_shape_digest",
        "disclosure_state",
        "visibility",
        "error_class",
        "error_message",
        "completeness_claimed_over_subset",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "tool_seal",
    }
)
ALLOWED_DESCRIBE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "describe_id",
        "tool_id",
        "namespace_id",
        "described_tool_version",
        "described_schema_digest",
        "described_params",
        "described_effect_level",
        "described_return_shape_digest",
        "described_at_utc",
        "claimed_current",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "describe_seal",
    }
)
ALLOWED_DOC_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "doc_id",
        "plugin_id",
        "namespace_id",
        "tool_id",
        "doc_kind",
        "doc_version",
        "doc_digest",
        "read_at_utc",
        "claimed_params",
        "claimed_effect_level",
        "claimed_current",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "doc_seal",
    }
)
ALLOWED_USE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "use_id",
        "tool_id",
        "namespace_id",
        "plugin_id",
        "use_kind",
        "describe_id",
        "doc_id",
        "plugin_version_at_use",
        "used_at_utc",
        "relied_on_describe",
        "relied_on_doc",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "use_seal",
    }
)
ALLOWED_SAVING_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "saving_id",
        "tool_id",
        "namespace_id",
        "saving_scope",
        "baseline_full_schema_tokens",
        "lazy_stub_tokens",
        "describe_overhead_tokens",
        "doc_read_overhead_tokens",
        "claimed_gross_saving_tokens",
        "claimed_net_saving_tokens",
        "presented_as_net",
        "presented_as_fleet_saving",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "saving_seal",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "disclosure_run_id",
        "disclosure_phase",
        "surface",
        "fleet_id",
        "as_of_utc",
        "node_id",
        "verdict",
        "absence_claimable",
        "verification_mode",
        "compression_fidelity_surface",
        "unkeyed_seal_notice",
        "declared_label",
        "declared_label_redacted",
        "declared_scope",
        "effective_policy",
        "policy_seal",
        "inventory_seal",
        "counts",
        "disclosure_denominator",
        "namespace_denominator",
        "describe_denominator",
        "doc_denominator",
        "saving_denominator",
        "namespace_records",
        "tool_records",
        "describe_records",
        "doc_records",
        "use_records",
        "saving_records",
        "hidden_or_missing_tools_count",
        "negative_or_zero_net_savings",
        "boundary_events",
        "disclosure_violations",
        "describe_violations",
        "doc_violations",
        "saving_violations",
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


class LazyToolDisclosureFailure(ValueError):
    """Typed failure for malformed, forged, out-of-bounds, or contradictory LTD inputs."""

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


def compute_namespace_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(NAMESPACE_SEAL_PREFIX, rec, "namespace_seal")


def compute_tool_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(TOOL_SEAL_PREFIX, rec, "tool_seal")


def compute_describe_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(DESCRIBE_SEAL_PREFIX, rec, "describe_seal")


def compute_doc_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(DOC_SEAL_PREFIX, rec, "doc_seal")


def compute_use_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(USE_SEAL_PREFIX, rec, "use_seal")


def compute_saving_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(SAVING_SEAL_PREFIX, rec, "saving_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def compute_digest(label: str) -> str:
    if type(label) is not str:
        raise LazyToolDisclosureFailure("type_error", "digest label must be strict str")
    return f"sha256:{_sha256_hex(label)}"


# ---------------------------------------------------------------------------
# Strict validators, canonicalizers, redaction, polarity binding
# ---------------------------------------------------------------------------


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise LazyToolDisclosureFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise LazyToolDisclosureFailure("out_of_bounds", f"{field} out of bounds [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise LazyToolDisclosureFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise LazyToolDisclosureFailure("type_error", f"{field} must be strict str")
    s = val.strip()
    if not s and not allow_empty:
        raise LazyToolDisclosureFailure("missing_field", f"{field} must be non-empty str")
    return s


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise LazyToolDisclosureFailure("type_error", f"{path} contains NaN/Infinity float")
        raise LazyToolDisclosureFailure("type_error", f"{path} contains disallowed float")
    if isinstance(obj, int):
        if abs(obj) > 10**18:
            raise LazyToolDisclosureFailure("out_of_bounds", f"{path} contains huge int")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise LazyToolDisclosureFailure("type_error", f"{path} has non-str key")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _reject_float_nan_anywhere(v, f"{path}[{i}]")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise LazyToolDisclosureFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC string")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise LazyToolDisclosureFailure("invalid_timestamp", f"{field} invalid ISO-8601 UTC") from exc
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise LazyToolDisclosureFailure("missing_digest", f"{field} must be valid sha256 digest")
    s = _require_strict_str(val, field)
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    raise LazyToolDisclosureFailure("invalid_digest", f"{field} must be sha256:<64hex> or <64hex>")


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
    if is_fleet_whole_scope(raw_scope) or is_fleet_whole_scope(re.sub(r"[./:]+", " ", raw_scope)):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


def _normalize_declared_scope(
    raw_scope: str | None,
    redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    """Closed-set scope normalizer matching view_scope semantics.

    Returns ``(canonical_scope, is_unknown, claims_whole_scope)``.
    """
    if raw_scope is None:
        return None, False, False
    if redacted:
        return "unknown", True, False
    claims_whole = _is_whole_scope_claim(raw_scope)
    canon, is_unk = _normalize_enum_closed(raw_scope, field, DECLARED_SCOPES, _DECLARED_SCOPE_ALIASES)
    if canon in ("whole_fleet", "whole_surface", "all_namespaces"):
        claims_whole = True
    return canon, is_unk, claims_whole


def _normalize_params(
    raw: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
) -> dict[str, str] | None:
    if raw is None:
        if allow_null:
            return None
        raise LazyToolDisclosureFailure("missing_field", f"{field} must be mapping")
    if not isinstance(raw, Mapping):
        raise LazyToolDisclosureFailure("type_error", f"{field} must be mapping or null")
    out: dict[str, str] = {}
    for k, v in sorted(raw.items()):
        pk = _validate_id(k, f"{field}.{k}", redactions)
        pv = _require_strict_str(v, f"{field}.{k}")
        pt = _norm_token(pv)
        out[_canon_id(pk)] = pt
    return out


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
        raise LazyToolDisclosureFailure("type_error", f"{field} must be strict str or null")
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
        raise LazyToolDisclosureFailure("secret_in_identifier", f"{field} contains secret shape")
    if contains_identifier_label(s) and not re.match(r"^svc-[a-z0-9][a-z0-9\-]{0,31}$", s.lower()):
        redactions.append({"field": field, "reason": "identifier_label"})
        raise LazyToolDisclosureFailure("identifier_in_id", f"{field} contains identifier shape")
    if _pg_is_degenerate_text(s):
        raise LazyToolDisclosureFailure("degenerate_id", f"{field} is degenerate")
    return s


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    if type(supplied) is not str or not supplied.strip():
        raise LazyToolDisclosureFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    expected = expected_fn(rec)
    if supplied != expected:
        raise LazyToolDisclosureFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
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
        raise LazyToolDisclosureFailure("missing_field", f"{field} must be sequence")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise LazyToolDisclosureFailure("type_error", f"{field} must be sequence")
    if len(raw) > _MAX_HARD_LIMIT:
        raise LazyToolDisclosureFailure("out_of_bounds", f"{field} exceeds max length")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(raw)]


# ---------------------------------------------------------------------------
# Policy & record normalizers
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if policy is None:
        eff = dict(DEFAULT_POLICY)
        return eff, compute_policy_seal(eff)
    if not isinstance(policy, Mapping):
        raise LazyToolDisclosureFailure("type_error", "policy must be mapping or null")
    _reject_float_nan_anywhere(policy, "policy")
    unk = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise LazyToolDisclosureFailure("unknown_key", f"Unknown policy key(s): {unk}")
    eff = dict(DEFAULT_POLICY)
    if "schema" in policy and policy["schema"] != POLICY_SCHEMA:
        raise LazyToolDisclosureFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    for key in _POLICY_BOOL_FLOORS:
        if key in policy:
            val = _require_strict_bool(policy[key], f"policy.{key}")
            if not val:
                raise LazyToolDisclosureFailure(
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
        raise LazyToolDisclosureFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise LazyToolDisclosureFailure("unknown_key", f"Unknown inventory key(s): {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise LazyToolDisclosureFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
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
            "declared_namespace_ids": _parse_id_list(
                raw.get("declared_namespace_ids"), "inventory.declared_namespace_ids", redactions
            ),
            "declared_namespace_count": _opt_int("declared_namespace_count"),
            "declared_tool_ids": _parse_id_list(raw.get("declared_tool_ids"), "inventory.declared_tool_ids", redactions),
            "declared_tool_count": _opt_int("declared_tool_count"),
            "declared_describe_ids": _parse_id_list(
                raw.get("declared_describe_ids"), "inventory.declared_describe_ids", redactions
            ),
            "declared_describe_count": _opt_int("declared_describe_count"),
            "declared_doc_ids": _parse_id_list(raw.get("declared_doc_ids"), "inventory.declared_doc_ids", redactions),
            "declared_doc_count": _opt_int("declared_doc_count"),
            "declared_use_ids": _parse_id_list(raw.get("declared_use_ids"), "inventory.declared_use_ids", redactions),
            "declared_use_count": _opt_int("declared_use_count"),
            "declared_saving_ids": _parse_id_list(
                raw.get("declared_saving_ids"), "inventory.declared_saving_ids", redactions
            ),
            "declared_saving_count": _opt_int("declared_saving_count"),
            "declared_plugin_ids": _parse_id_list(
                raw.get("declared_plugin_ids"), "inventory.declared_plugin_ids", redactions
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
        raise LazyToolDisclosureFailure("type_error", "reference_inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_REF_INVENTORY_KEYS)
    if unk:
        raise LazyToolDisclosureFailure("unknown_key", f"Unknown reference_inventory key(s): {unk}")
    out: dict[str, set[str]] = {}
    for k in sorted(ALLOWED_REF_INVENTORY_KEYS):
        if k in raw and raw[k] is not None:
            ids = _parse_id_list(raw[k], f"reference_inventory.{k}", redactions, allow_null=False)
            out[k] = {_canon_id(x) for x in (ids or [])}
    return out


def _normalize_namespaces(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise LazyToolDisclosureFailure("type_error", "namespaces must be sequence or null")
    if len(raw_list) > max_items:
        raise LazyToolDisclosureFailure("out_of_bounds", f"namespaces exceeds max_namespaces={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise LazyToolDisclosureFailure("type_error", f"namespaces[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_NAMESPACE_KEYS)
        if unk:
            raise LazyToolDisclosureFailure("unknown_key", f"Unknown key(s) in namespaces[{idx}]: {unk}")
        if raw.get("schema") != NAMESPACE_SCHEMA:
            raise LazyToolDisclosureFailure("schema_mismatch", f"namespaces[{idx}].schema must be {NAMESPACE_SCHEMA}")
        _check_seal(raw, "namespace_seal", compute_namespace_seal, "namespaces", idx)
        nid = _validate_id(raw.get("namespace_id"), f"namespaces[{idx}].namespace_id", redactions)
        nkind, nkind_unk = _normalize_enum_closed(
            raw.get("namespace_kind"), f"namespaces[{idx}].namespace_kind", NAMESPACE_KINDS, _NAMESPACE_KIND_ALIASES
        )
        nstate, nstate_unk = _normalize_enum_closed(
            raw.get("namespace_state"),
            f"namespaces[{idx}].namespace_state",
            NAMESPACE_STATES,
            _NAMESPACE_STATE_ALIASES,
        )
        decl_cnt = _require_strict_int(
            raw.get("declared_tool_count"), f"namespaces[{idx}].declared_tool_count", min_val=0
        )
        is_known = _require_strict_bool(raw.get("is_known", True), f"namespaces[{idx}].is_known")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"namespaces[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"namespaces[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"namespaces[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"namespaces[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"namespaces[{idx}].declared_label", redactions
        )
        cnid = _canon_id(nid)
        if cnid in seen_ids:
            dups.append(f"duplicate_namespace:{nid}")
            continue
        seen_ids.add(cnid)
        out.append(
            {
                "namespace_id": nid,
                "canon_id": cnid,
                "namespace_kind": nkind,
                "namespace_kind_unknown": nkind_unk or nkind == "unknown",
                "namespace_state": nstate,
                "namespace_state_unknown": nstate_unk or nstate == "unknown",
                "declared_tool_count": decl_cnt,
                "is_known": is_known,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_tools(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise LazyToolDisclosureFailure("type_error", "tools must be sequence or null")
    if len(raw_list) > max_items:
        raise LazyToolDisclosureFailure("out_of_bounds", f"tools exceeds max_tools={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise LazyToolDisclosureFailure("type_error", f"tools[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_TOOL_KEYS)
        if unk:
            raise LazyToolDisclosureFailure("unknown_key", f"Unknown key(s) in tools[{idx}]: {unk}")
        if raw.get("schema") != TOOL_SCHEMA:
            raise LazyToolDisclosureFailure("schema_mismatch", f"tools[{idx}].schema must be {TOOL_SCHEMA}")
        _check_seal(raw, "tool_seal", compute_tool_seal, "tools", idx)
        tid = _validate_id(raw.get("tool_id"), f"tools[{idx}].tool_id", redactions)
        nid = _validate_id(raw.get("namespace_id"), f"tools[{idx}].namespace_id", redactions)
        pid = (
            _validate_id(raw.get("plugin_id"), f"tools[{idx}].plugin_id", redactions)
            if raw.get("plugin_id") is not None
            else None
        )
        tkind, tkind_unk = _normalize_enum_closed(
            raw.get("tool_kind"), f"tools[{idx}].tool_kind", TOOL_KINDS, _TOOL_KIND_ALIASES
        )
        tver = _require_strict_str(raw.get("tool_version"), f"tools[{idx}].tool_version")
        sdig = _normalize_digest(raw.get("schema_digest"), f"tools[{idx}].schema_digest", allow_null=True)
        params = _normalize_params(raw.get("params"), f"tools[{idx}].params", redactions, allow_null=True)
        eff, eff_unk = _normalize_enum_closed(
            raw.get("effect_level"), f"tools[{idx}].effect_level", EFFECT_LEVELS, _EFFECT_ALIASES
        )
        rdig = _normalize_digest(raw.get("return_shape_digest"), f"tools[{idx}].return_shape_digest", allow_null=True)
        dstate, dstate_unk = _normalize_enum_closed(
            raw.get("disclosure_state"),
            f"tools[{idx}].disclosure_state",
            DISCLOSURE_STATES,
            _DISCLOSURE_STATE_ALIASES,
        )
        vis, vis_unk = _normalize_enum_closed(
            raw.get("visibility", "unknown"),
            f"tools[{idx}].visibility",
            TOOL_VISIBILITIES,
            _TOOL_VIS_ALIASES,
        )
        err_cls, _ = _sanitize_text_field(raw.get("error_class"), f"tools[{idx}].error_class", redactions)
        err_msg, _ = _sanitize_text_field(raw.get("error_message"), f"tools[{idx}].error_message", redactions)
        subset_claim = _require_strict_bool(
            raw.get("completeness_claimed_over_subset", False), f"tools[{idx}].completeness_claimed_over_subset"
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"tools[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"tools[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"tools[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"tools[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"tools[{idx}].declared_label", redactions)
        ctid = _canon_id(tid)
        if ctid in seen_ids:
            dups.append(f"duplicate_tool:{tid}")
            continue
        seen_ids.add(ctid)
        out.append(
            {
                "tool_id": tid,
                "canon_id": ctid,
                "namespace_id": nid,
                "namespace_canon_id": _canon_id(nid),
                "plugin_id": pid,
                "plugin_canon_id": _canon_id(pid) if pid is not None else None,
                "tool_kind": tkind,
                "tool_kind_unknown": tkind_unk or tkind == "unknown",
                "tool_version": tver,
                "schema_digest": sdig,
                "params": params,
                "effect_level": eff,
                "effect_unknown": eff_unk or eff == "unknown",
                "return_shape_digest": rdig,
                "disclosure_state": dstate,
                "disclosure_state_unknown": dstate_unk or dstate == "unknown",
                "visibility": vis,
                "visibility_unknown": vis_unk or vis == "unknown",
                "error_class": err_cls,
                "error_message": err_msg,
                "completeness_claimed_over_subset": subset_claim,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_describes(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise LazyToolDisclosureFailure("type_error", "describes must be sequence or null")
    if len(raw_list) > max_items:
        raise LazyToolDisclosureFailure("out_of_bounds", f"describes exceeds max_describes={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise LazyToolDisclosureFailure("type_error", f"describes[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_DESCRIBE_KEYS)
        if unk:
            raise LazyToolDisclosureFailure("unknown_key", f"Unknown key(s) in describes[{idx}]: {unk}")
        if raw.get("schema") != DESCRIBE_SCHEMA:
            raise LazyToolDisclosureFailure("schema_mismatch", f"describes[{idx}].schema must be {DESCRIBE_SCHEMA}")
        _check_seal(raw, "describe_seal", compute_describe_seal, "describes", idx)
        did = _validate_id(raw.get("describe_id"), f"describes[{idx}].describe_id", redactions)
        tid = _validate_id(raw.get("tool_id"), f"describes[{idx}].tool_id", redactions)
        nid = _validate_id(raw.get("namespace_id"), f"describes[{idx}].namespace_id", redactions)
        dver = _require_strict_str(raw.get("described_tool_version"), f"describes[{idx}].described_tool_version")
        ddig = _normalize_digest(
            raw.get("described_schema_digest"), f"describes[{idx}].described_schema_digest", allow_null=True
        )
        dparams = _normalize_params(
            raw.get("described_params"), f"describes[{idx}].described_params", redactions, allow_null=True
        )
        deff, deff_unk = _normalize_enum_closed(
            raw.get("described_effect_level"),
            f"describes[{idx}].described_effect_level",
            EFFECT_LEVELS,
            _EFFECT_ALIASES,
        )
        drdig = _normalize_digest(
            raw.get("described_return_shape_digest"),
            f"describes[{idx}].described_return_shape_digest",
            allow_null=True,
        )
        desc_dt = _parse_iso_utc(raw.get("described_at_utc"), f"describes[{idx}].described_at_utc")
        cl_cur = _require_strict_bool(raw.get("claimed_current", True), f"describes[{idx}].claimed_current")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"describes[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"describes[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"describes[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"describes[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"describes[{idx}].declared_label", redactions
        )
        cdid = _canon_id(did)
        if cdid in seen_ids:
            dups.append(f"duplicate_describe:{did}")
            continue
        seen_ids.add(cdid)
        out.append(
            {
                "describe_id": did,
                "canon_id": cdid,
                "tool_id": tid,
                "tool_canon_id": _canon_id(tid),
                "namespace_id": nid,
                "namespace_canon_id": _canon_id(nid),
                "described_tool_version": dver,
                "described_schema_digest": ddig,
                "described_params": dparams,
                "described_effect_level": deff,
                "described_effect_unknown": deff_unk or deff == "unknown",
                "described_return_shape_digest": drdig,
                "described_at_utc": desc_dt,
                "claimed_current": cl_cur,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_docs(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise LazyToolDisclosureFailure("type_error", "docs must be sequence or null")
    if len(raw_list) > max_items:
        raise LazyToolDisclosureFailure("out_of_bounds", f"docs exceeds max_docs={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise LazyToolDisclosureFailure("type_error", f"docs[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_DOC_KEYS)
        if unk:
            raise LazyToolDisclosureFailure("unknown_key", f"Unknown key(s) in docs[{idx}]: {unk}")
        if raw.get("schema") != DOC_SCHEMA:
            raise LazyToolDisclosureFailure("schema_mismatch", f"docs[{idx}].schema must be {DOC_SCHEMA}")
        _check_seal(raw, "doc_seal", compute_doc_seal, "docs", idx)
        did = _validate_id(raw.get("doc_id"), f"docs[{idx}].doc_id", redactions)
        pid = _validate_id(raw.get("plugin_id"), f"docs[{idx}].plugin_id", redactions)
        nid = _validate_id(raw.get("namespace_id"), f"docs[{idx}].namespace_id", redactions)
        tid = (
            _validate_id(raw.get("tool_id"), f"docs[{idx}].tool_id", redactions)
            if raw.get("tool_id") is not None
            else None
        )
        dkind, dkind_unk = _normalize_enum_closed(
            raw.get("doc_kind"), f"docs[{idx}].doc_kind", DOC_KINDS, _DOC_KIND_ALIASES
        )
        dver = _require_strict_str(raw.get("doc_version"), f"docs[{idx}].doc_version")
        ddig = _normalize_digest(raw.get("doc_digest"), f"docs[{idx}].doc_digest", allow_null=True)
        read_dt = (
            _parse_iso_utc(raw.get("read_at_utc"), f"docs[{idx}].read_at_utc")
            if raw.get("read_at_utc") is not None
            else None
        )
        cl_params = _normalize_params(raw.get("claimed_params"), f"docs[{idx}].claimed_params", redactions)
        cl_eff_raw = raw.get("claimed_effect_level")
        if cl_eff_raw is not None:
            cl_eff, cl_eff_unk = _normalize_enum_closed(
                cl_eff_raw, f"docs[{idx}].claimed_effect_level", EFFECT_LEVELS, _EFFECT_ALIASES
            )
        else:
            cl_eff, cl_eff_unk = None, False
        cl_cur = _require_strict_bool(raw.get("claimed_current", True), f"docs[{idx}].claimed_current")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"docs[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"docs[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"docs[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"docs[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"docs[{idx}].declared_label", redactions)
        cdid = _canon_id(did)
        if cdid in seen_ids:
            dups.append(f"duplicate_doc:{did}")
            continue
        seen_ids.add(cdid)
        out.append(
            {
                "doc_id": did,
                "canon_id": cdid,
                "plugin_id": pid,
                "plugin_canon_id": _canon_id(pid),
                "namespace_id": nid,
                "namespace_canon_id": _canon_id(nid),
                "tool_id": tid,
                "tool_canon_id": _canon_id(tid) if tid is not None else None,
                "doc_kind": dkind,
                "doc_kind_unknown": dkind_unk or dkind == "unknown",
                "doc_version": dver,
                "doc_digest": ddig,
                "read_at_utc": read_dt,
                "claimed_params": cl_params,
                "claimed_effect_level": cl_eff,
                "claimed_effect_unknown": cl_eff_unk or cl_eff == "unknown",
                "claimed_current": cl_cur,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_uses(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise LazyToolDisclosureFailure("type_error", "uses must be sequence or null")
    if len(raw_list) > max_items:
        raise LazyToolDisclosureFailure("out_of_bounds", f"uses exceeds max_uses={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise LazyToolDisclosureFailure("type_error", f"uses[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_USE_KEYS)
        if unk:
            raise LazyToolDisclosureFailure("unknown_key", f"Unknown key(s) in uses[{idx}]: {unk}")
        if raw.get("schema") != USE_SCHEMA:
            raise LazyToolDisclosureFailure("schema_mismatch", f"uses[{idx}].schema must be {USE_SCHEMA}")
        _check_seal(raw, "use_seal", compute_use_seal, "uses", idx)
        uid = _validate_id(raw.get("use_id"), f"uses[{idx}].use_id", redactions)
        tid = _validate_id(raw.get("tool_id"), f"uses[{idx}].tool_id", redactions)
        nid = _validate_id(raw.get("namespace_id"), f"uses[{idx}].namespace_id", redactions)
        pid = (
            _validate_id(raw.get("plugin_id"), f"uses[{idx}].plugin_id", redactions)
            if raw.get("plugin_id") is not None
            else None
        )
        ukind, ukind_unk = _normalize_enum_closed(
            raw.get("use_kind"), f"uses[{idx}].use_kind", USE_KINDS, _USE_KIND_ALIASES
        )
        dsc_id = (
            _validate_id(raw.get("describe_id"), f"uses[{idx}].describe_id", redactions)
            if raw.get("describe_id") is not None
            else None
        )
        doc_id = (
            _validate_id(raw.get("doc_id"), f"uses[{idx}].doc_id", redactions)
            if raw.get("doc_id") is not None
            else None
        )
        pver_use = (
            _require_strict_str(raw.get("plugin_version_at_use"), f"uses[{idx}].plugin_version_at_use")
            if raw.get("plugin_version_at_use") is not None
            else None
        )
        used_dt = _parse_iso_utc(raw.get("used_at_utc"), f"uses[{idx}].used_at_utc")
        relied_desc = _require_strict_bool(raw.get("relied_on_describe", True), f"uses[{idx}].relied_on_describe")
        relied_doc = _require_strict_bool(raw.get("relied_on_doc", pid is not None), f"uses[{idx}].relied_on_doc")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"uses[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"uses[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"uses[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"uses[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"uses[{idx}].declared_label", redactions)
        cuid = _canon_id(uid)
        if cuid in seen_ids:
            dups.append(f"duplicate_use:{uid}")
            continue
        seen_ids.add(cuid)
        out.append(
            {
                "use_id": uid,
                "canon_id": cuid,
                "tool_id": tid,
                "tool_canon_id": _canon_id(tid),
                "namespace_id": nid,
                "namespace_canon_id": _canon_id(nid),
                "plugin_id": pid,
                "plugin_canon_id": _canon_id(pid) if pid is not None else None,
                "use_kind": ukind,
                "use_kind_unknown": ukind_unk or ukind == "unknown",
                "describe_id": dsc_id,
                "describe_canon_id": _canon_id(dsc_id) if dsc_id is not None else None,
                "doc_id": doc_id,
                "doc_canon_id": _canon_id(doc_id) if doc_id is not None else None,
                "plugin_version_at_use": pver_use,
                "used_at_utc": used_dt,
                "relied_on_describe": relied_desc,
                "relied_on_doc": relied_doc,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_savings(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    max_tokens: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise LazyToolDisclosureFailure("type_error", "savings must be sequence or null")
    if len(raw_list) > max_items:
        raise LazyToolDisclosureFailure("out_of_bounds", f"savings exceeds max_savings={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise LazyToolDisclosureFailure("type_error", f"savings[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SAVING_KEYS)
        if unk:
            raise LazyToolDisclosureFailure("unknown_key", f"Unknown key(s) in savings[{idx}]: {unk}")
        if raw.get("schema") != SAVING_SCHEMA:
            raise LazyToolDisclosureFailure("schema_mismatch", f"savings[{idx}].schema must be {SAVING_SCHEMA}")
        _check_seal(raw, "saving_seal", compute_saving_seal, "savings", idx)
        sid = _validate_id(raw.get("saving_id"), f"savings[{idx}].saving_id", redactions)
        tid = (
            _validate_id(raw.get("tool_id"), f"savings[{idx}].tool_id", redactions)
            if raw.get("tool_id") is not None
            else None
        )
        nid = (
            _validate_id(raw.get("namespace_id"), f"savings[{idx}].namespace_id", redactions)
            if raw.get("namespace_id") is not None
            else None
        )
        sscope_raw, sscope_red = _sanitize_text_field(
            raw.get("saving_scope"), f"savings[{idx}].saving_scope", redactions
        )
        if sscope_raw is None:
            # Null/absent saving scope is an unknown cell, never whole-by-default.
            sscope, sscope_unk, sscope_whole = "unknown", True, False
        else:
            sscope, sscope_unk, sscope_whole = _normalize_declared_scope(
                sscope_raw, sscope_red, f"savings[{idx}].saving_scope"
            )
        base_tok = _require_strict_int(
            raw.get("baseline_full_schema_tokens"),
            f"savings[{idx}].baseline_full_schema_tokens",
            min_val=0,
            max_val=max_tokens,
        )
        stub_tok = _require_strict_int(
            raw.get("lazy_stub_tokens"),
            f"savings[{idx}].lazy_stub_tokens",
            min_val=0,
            max_val=max_tokens,
        )
        desc_oh = _require_strict_int(
            raw.get("describe_overhead_tokens"),
            f"savings[{idx}].describe_overhead_tokens",
            min_val=0,
            max_val=max_tokens,
        )
        doc_oh = _require_strict_int(
            raw.get("doc_read_overhead_tokens"),
            f"savings[{idx}].doc_read_overhead_tokens",
            min_val=0,
            max_val=max_tokens,
        )
        cl_gross = (
            _require_strict_int(
                raw.get("claimed_gross_saving_tokens"),
                f"savings[{idx}].claimed_gross_saving_tokens",
                min_val=-max_tokens,
                max_val=max_tokens,
            )
            if raw.get("claimed_gross_saving_tokens") is not None
            else None
        )
        cl_net = (
            _require_strict_int(
                raw.get("claimed_net_saving_tokens"),
                f"savings[{idx}].claimed_net_saving_tokens",
                min_val=-max_tokens,
                max_val=max_tokens,
            )
            if raw.get("claimed_net_saving_tokens") is not None
            else None
        )
        pres_net = _require_strict_bool(raw.get("presented_as_net", False), f"savings[{idx}].presented_as_net")
        pres_fleet = _require_strict_bool(
            raw.get("presented_as_fleet_saving", False), f"savings[{idx}].presented_as_fleet_saving"
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"savings[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"savings[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"savings[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"savings[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(
            raw.get("declared_label"), f"savings[{idx}].declared_label", redactions
        )
        csid = _canon_id(sid)
        if csid in seen_ids:
            dups.append(f"duplicate_saving:{sid}")
            continue
        seen_ids.add(csid)
        out.append(
            {
                "saving_id": sid,
                "canon_id": csid,
                "tool_id": tid,
                "tool_canon_id": _canon_id(tid) if tid is not None else None,
                "namespace_id": nid,
                "namespace_canon_id": _canon_id(nid) if nid is not None else None,
                "saving_scope": sscope,
                "saving_scope_unknown": sscope_unk,
                "saving_scope_whole": sscope_whole,
                "baseline_full_schema_tokens": base_tok,
                "lazy_stub_tokens": stub_tok,
                "describe_overhead_tokens": desc_oh,
                "doc_read_overhead_tokens": doc_oh,
                "claimed_gross_saving_tokens": cl_gross,
                "claimed_net_saving_tokens": cl_net,
                "presented_as_net": pres_net,
                "presented_as_fleet_saving": pres_fleet,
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


def evaluate_lazy_tool_disclosure(
    *,
    disclosure_run_id: str | None = None,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-a",
    node_id: str = "ltd-hub-a",
    as_of_utc: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    namespaces: Sequence[Mapping[str, Any]] | None = None,
    tools: Sequence[Mapping[str, Any]] | None = None,
    describes: Sequence[Mapping[str, Any]] | None = None,
    docs: Sequence[Mapping[str, Any]] | None = None,
    uses: Sequence[Mapping[str, Any]] | None = None,
    savings: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate offline PiRoam #8 lazy code-mode tool disclosure & doc-before-use drift."""
    redactions: list[dict[str, str]] = []
    block_reasons: list[str] = []
    unknown_reasons: list[str] = []
    partial_reasons: list[str] = []
    boundary_events: list[str] = []

    _reject_float_nan_anywhere(
        {
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "namespaces": namespaces,
            "tools": tools,
            "describes": describes,
            "docs": docs,
            "uses": uses,
            "savings": savings,
            "policy": policy,
        },
        "input",
    )

    eff_policy, policy_seal = validate_policy(policy)
    run_id = _validate_id(disclosure_run_id, "disclosure_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise LazyToolDisclosureFailure("unknown_surface", f"Unknown surface {surf!r}")
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions)
    nid_root = _validate_id(node_id, "node_id", redactions)
    if as_of_utc is None:
        raise LazyToolDisclosureFailure("missing_field", "as_of_utc is required")
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc")
    as_of_str = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)
    raw_scope_san, scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(raw_scope_san, scope_red, "declared_scope")

    # Recursive closed-set polarity binding of every declared_label across all inputs.
    polarity_unknown = False
    for sec_name, sec_obj in (
        ("declared_label", {"declared_label": declared_label} if declared_label is not None else {}),
        ("inventory", inventory),
        ("namespaces", namespaces),
        ("tools", tools),
        ("describes", describes),
        ("docs", docs),
        ("uses", uses),
        ("savings", savings),
    ):
        if _audit_declared_labels_recursive(sec_obj, sec_name, block_reasons, unknown_reasons, redactions):
            polarity_unknown = True

    inv_dict, inv_seal = _normalize_inventory(inventory, redactions)
    ref_inv_dict = _normalize_ref_inventory(reference_inventory, redactions)

    norm_ns, dup_ns = _normalize_namespaces(namespaces, max_items=eff_policy["max_namespaces"], redactions=redactions)
    norm_tools, dup_tl = _normalize_tools(tools, max_items=eff_policy["max_tools"], redactions=redactions)
    norm_desc, dup_dsc = _normalize_describes(describes, max_items=eff_policy["max_describes"], redactions=redactions)
    norm_docs, dup_doc = _normalize_docs(docs, max_items=eff_policy["max_docs"], redactions=redactions)
    norm_uses, dup_use = _normalize_uses(uses, max_items=eff_policy["max_uses"], redactions=redactions)
    norm_sav, dup_sav = _normalize_savings(
        savings,
        max_items=eff_policy["max_savings"],
        max_tokens=eff_policy["max_tokens_per_record"],
        redactions=redactions,
    )

    disclosure_violations: list[str] = []
    describe_violations: list[str] = []
    doc_violations: list[str] = []
    saving_violations: list[str] = []
    existence_hiding_leaks: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = []
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = sorted(set(dup_ns + dup_tl + dup_dsc + dup_doc + dup_use + dup_sav))
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    negative_or_zero_net_savings: list[str] = []

    def _check_binding_and_freshness(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(eff_fleet):
            binding_violations.append(f"cross_fleet_replay:{kind}:{rid}")
        if _canon_id(rec["surface"]) != _canon_id(surf):
            binding_violations.append(f"cross_surface_replay:{kind}:{rid}")
        if rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_timestamp:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_record:{kind}:{rid}")

    ns_by_canon = {ns["canon_id"]: ns for ns in norm_ns}
    tool_by_canon = {t["canon_id"]: t for t in norm_tools}
    desc_by_canon = {d["canon_id"]: d for d in norm_desc}
    doc_by_canon = {d["canon_id"]: d for d in norm_docs}

    for ns in norm_ns:
        _check_binding_and_freshness(ns, "namespaces", ns["namespace_id"])
        if ns["namespace_kind_unknown"]:
            unknown_kinds.append(f"unknown_namespace_kind:{ns['namespace_id']}")
        if ns["namespace_state_unknown"]:
            unknown_kinds.append(f"unknown_namespace_state:{ns['namespace_id']}")
    for t in norm_tools:
        _check_binding_and_freshness(t, "tools", t["tool_id"])
        if t["tool_kind_unknown"]:
            unknown_kinds.append(f"unknown_tool_kind:{t['tool_id']}")
        if t["effect_unknown"]:
            unknown_kinds.append(f"unknown_tool_effect:{t['tool_id']}")
        if t["disclosure_state_unknown"]:
            unknown_kinds.append(f"unknown_disclosure_state:{t['tool_id']}")
        if t["visibility_unknown"]:
            unknown_kinds.append(f"unknown_tool_visibility:{t['tool_id']}")
    for d in norm_desc:
        _check_binding_and_freshness(d, "describes", d["describe_id"])
        if d["described_effect_unknown"]:
            unknown_kinds.append(f"unknown_describe_effect:{d['describe_id']}")
    for doc in norm_docs:
        _check_binding_and_freshness(doc, "docs", doc["doc_id"])
        if doc["doc_kind_unknown"]:
            unknown_kinds.append(f"unknown_doc_kind:{doc['doc_id']}")
        if doc["claimed_effect_unknown"]:
            unknown_kinds.append(f"unknown_doc_claimed_effect:{doc['doc_id']}")
    for u in norm_uses:
        _check_binding_and_freshness(u, "uses", u["use_id"])
        if u["use_kind_unknown"]:
            unknown_kinds.append(f"unknown_use_kind:{u['use_id']}")
    for sv in norm_sav:
        _check_binding_and_freshness(sv, "savings", sv["saving_id"])
        if sv["saving_scope_unknown"]:
            unknown_kinds.append(f"unknown_saving_scope:{sv['saving_id']}")

    # Closed-set scope reconciliation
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

    declared_plugin_universe: set[str] = set()
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            unknown_reasons.append("whole_scope_without_inventory")
    else:
        if inv_dict["declared_plugin_ids"] is not None:
            declared_plugin_universe = {_canon_id(x) for x in inv_dict["declared_plugin_ids"]}
            if len(declared_plugin_universe) != len(inv_dict["declared_plugin_ids"]):
                duplicate_items.append("duplicate_in_inventory:declared_plugin_ids")

        id_map_checks = (
            ("namespace_ids", "declared_namespace_ids", "declared_namespace_count", set(ns_by_canon.keys())),
            ("tool_ids", "declared_tool_ids", "declared_tool_count", set(tool_by_canon.keys())),
            ("describe_ids", "declared_describe_ids", "declared_describe_count", set(desc_by_canon.keys())),
            ("doc_ids", "declared_doc_ids", "declared_doc_count", set(doc_by_canon.keys())),
            ("use_ids", "declared_use_ids", "declared_use_count", {u["canon_id"] for u in norm_uses}),
            ("saving_ids", "declared_saving_ids", "declared_saving_count", {sv["canon_id"] for sv in norm_sav}),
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

        if ref_inv_dict is not None and "plugin_ids" in ref_inv_dict:
            for dr in sorted(ref_inv_dict["plugin_ids"] - declared_plugin_universe):
                inventory_weakening.append(f"dropped_from_reference_inventory:plugin_ids:{dr}")

        if whole_scope_claimed:
            if ref_inv_dict is not None:
                for ref_key, _ids_key, _cnt_key, present_set in id_map_checks:
                    if ref_key in ref_inv_dict and not ref_inv_dict[ref_key].issubset(present_set):
                        block_reasons.append(f"subset_presented_as_whole_scope:{ref_key}")
                if "plugin_ids" in ref_inv_dict and not ref_inv_dict["plugin_ids"].issubset(declared_plugin_universe):
                    block_reasons.append("subset_presented_as_whole_scope:plugin_ids")
            if duplicate_items or out_of_inventory_items:
                block_reasons.append("subset_or_mismatch_with_whole_scope_label")

    # Zero-tool / zero-namespace / zero-saving denominators are unknown under every scope.
    if not norm_ns:
        unknown_reasons.append("zero_namespace_denominator")
    if not norm_tools:
        unknown_reasons.append("zero_tool_denominator")
    if not norm_sav:
        unknown_reasons.append("zero_saving_denominator")

    # ------------------------------------------------------------------
    # 1) Namespaces (populated vs declared_empty vs unknown)
    # ------------------------------------------------------------------
    tools_by_ns: dict[str, list[dict[str, Any]]] = {}
    for t in norm_tools:
        tools_by_ns.setdefault(t["namespace_canon_id"], []).append(t)

    ns_pop = ns_empty = ns_unk = 0
    namespace_records: list[dict[str, Any]] = []
    for ns in sorted(norm_ns, key=lambda x: x["canon_id"]):
        ns_id = ns["namespace_id"]
        ns_tools = tools_by_ns.get(ns["canon_id"], [])
        actual_cnt = len(ns_tools)
        if not ns["is_known"] or ns["namespace_kind_unknown"] or ns["namespace_state_unknown"]:
            derived_state = "unknown"
            ns_unk += 1
        elif ns["namespace_state"] == "declared_empty":
            if ns["declared_tool_count"] != 0 or actual_cnt != 0:
                contradictions.append(f"declared_empty_namespace_not_empty:{ns_id}")
                derived_state = "unknown"
                ns_unk += 1
            else:
                derived_state = "declared_empty"
                ns_empty += 1
        elif ns["namespace_state"] == "populated":
            if ns["declared_tool_count"] != actual_cnt:
                contradictions.append(f"namespace_tool_count_mismatch:{ns_id}")
            if actual_cnt == 0:
                unknown_reasons.append(f"populated_namespace_has_zero_tools:{ns_id}")
                derived_state = "unknown"
                ns_unk += 1
            else:
                derived_state = "populated"
                ns_pop += 1
        else:
            derived_state = "unknown"
            ns_unk += 1
        namespace_records.append(
            {
                "namespace_id": ns_id,
                "namespace_kind": ns["namespace_kind"],
                "declared_state": ns["namespace_state"],
                "derived_state": derived_state,
                "declared_tool_count": ns["declared_tool_count"],
                "actual_tool_count": actual_cnt,
                "absence_claimable": False,
            }
        )

    ns_total = len(norm_ns)
    namespace_denominator = {
        "namespaces_total": ns_total,
        "populated": ns_pop,
        "declared_empty": ns_empty,
        "unknown": ns_unk,
        "reconciled": (ns_pop + ns_empty + ns_unk) == ns_total,
    }

    # ------------------------------------------------------------------
    # 2) Describe fidelity (bound to tool identity + namespace + version)
    # ------------------------------------------------------------------
    describes_by_tool: dict[str, list[dict[str, Any]]] = {}
    describe_status_by_canon: dict[str, str] = {}
    dsc_fresh = dsc_drifted = dsc_stale = dsc_unk = 0
    describe_records: list[dict[str, Any]] = []

    for d in sorted(norm_desc, key=lambda x: (x["described_at_utc"], x["canon_id"])):
        did = d["describe_id"]
        if d["described_at_utc"] > as_of_dt:
            stale_records.append(f"future_describe_timestamp:{did}")
        if d["namespace_canon_id"] not in ns_by_canon:
            ghost_records.append(f"ghost_describe_namespace:{did}:{d['namespace_id']}")

        tool = tool_by_canon.get(d["tool_canon_id"])
        drift_details: list[str] = []
        if tool is None:
            ghost_records.append(f"ghost_describe_tool:{did}:{d['tool_id']}")
            derived_dsc = "unknown"
            dsc_unk += 1
        else:
            describes_by_tool.setdefault(tool["canon_id"], []).append(d)
            if tool["visibility"] in ("forbidden", "private", "missing"):
                # Uniform existence-hiding violation tag: forbidden, private, and missing stay indistinguishable.
                disclosure_violations.append(f"described_hidden_or_missing_tool:{did}")
            elif tool["visibility_unknown"] or tool["visibility"] != "accessible":
                unknown_reasons.append(f"described_tool_visibility_unknown:{did}")
            if d["namespace_canon_id"] != tool["namespace_canon_id"]:
                binding_violations.append(f"describe_namespace_mismatch:{did}:{d['tool_id']}")
            version_stale = d["described_tool_version"] != tool["tool_version"]
            if version_stale:
                ghost_records.append(f"describe_version_mismatch:{did}:{d['described_tool_version']}:{tool['tool_version']}")
                if d["claimed_current"]:
                    contradictions.append(f"stale_describe_claimed_current:{did}")
            if d["described_schema_digest"] is None or tool["schema_digest"] is None:
                unknown_reasons.append(f"missing_schema_digest_for_describe:{did}")
            elif d["described_schema_digest"] != tool["schema_digest"]:
                drift_details.append("schema_digest_mismatch")
            if d["described_return_shape_digest"] is None or tool["return_shape_digest"] is None:
                unknown_reasons.append(f"missing_return_shape_digest_for_describe:{did}")
            elif d["described_return_shape_digest"] != tool["return_shape_digest"]:
                drift_details.append("return_shape_drift")
            if d["described_params"] is None or tool["params"] is None:
                unknown_reasons.append(f"missing_params_for_describe:{did}")
            elif d["described_params"] != tool["params"]:
                t_keys = set(tool["params"].keys())
                d_keys = set(d["described_params"].keys())
                for pk in sorted(t_keys - d_keys):
                    drift_details.append(f"param_removed_or_renamed:{pk}")
                for pk in sorted(d_keys - t_keys):
                    drift_details.append(f"param_added_or_renamed:{pk}")
                for pk in sorted(t_keys & d_keys):
                    if d["described_params"][pk] != tool["params"][pk]:
                        drift_details.append(f"param_retyped:{pk}")
            if not d["described_effect_unknown"] and not tool["effect_unknown"]:
                if d["described_effect_level"] != tool["effect_level"]:
                    if EFFECT_RANK[d["described_effect_level"]] > EFFECT_RANK[tool["effect_level"]]:
                        drift_details.append("effect_widened")
                    else:
                        drift_details.append("effect_mismatch")

            if d["described_effect_unknown"] or tool["effect_unknown"] or d["described_schema_digest"] is None or tool["schema_digest"] is None or d["described_return_shape_digest"] is None or tool["return_shape_digest"] is None or d["described_params"] is None or tool["params"] is None:
                derived_dsc = "unknown"
                dsc_unk += 1
            elif drift_details:
                derived_dsc = "drifted"
                dsc_drifted += 1
                for dt in drift_details:
                    describe_violations.append(f"describe_drift:{did}:{dt}")
                if d["claimed_current"]:
                    contradictions.append(f"drifted_describe_claimed_current:{did}")
            elif version_stale or not d["declared_current"]:
                derived_dsc = "stale"
                dsc_stale += 1
            else:
                derived_dsc = "fresh_exact"
                dsc_fresh += 1

        describe_status_by_canon[d["canon_id"]] = derived_dsc
        describe_records.append(
            {
                "describe_id": did,
                "tool_id": d["tool_id"],
                "namespace_id": d["namespace_id"],
                "described_tool_version": d["described_tool_version"],
                "described_schema_digest": d["described_schema_digest"],
                "derived_status": derived_dsc,
                "drift_details": drift_details,
                "absence_claimable": False,
            }
        )

    # Check conflicting multiple describe digests for same tool
    for t_cid, d_list in sorted(describes_by_tool.items()):
        if len(d_list) > 1:
            digs = {x["described_schema_digest"] for x in d_list}
            if len(digs) > 1:
                contradictions.append(f"conflicting_describes_for_tool:{tool_by_canon[t_cid]['tool_id']}")

    dsc_total = len(norm_desc)
    describe_denominator = {
        "describes_total": dsc_total,
        "fresh_exact": dsc_fresh,
        "drifted": dsc_drifted,
        "stale": dsc_stale,
        "unknown": dsc_unk,
        "reconciled": (dsc_fresh + dsc_drifted + dsc_stale + dsc_unk) == dsc_total,
    }

    # ------------------------------------------------------------------
    # 3) Tools & disclosure denominator + uniform existence-hiding
    # ------------------------------------------------------------------
    tl_described = tl_undisclosed = tl_hidden_or_missing = tl_unk = 0
    hidden_or_missing_tools_count = 0
    tool_records: list[dict[str, Any]] = []
    for t in sorted(norm_tools, key=lambda x: x["canon_id"]):
        tid = t["tool_id"]
        if t["namespace_canon_id"] not in ns_by_canon:
            ghost_records.append(f"ghost_tool_namespace:{tid}:{t['namespace_id']}")
        if t["plugin_canon_id"] is not None and declared_plugin_universe and t["plugin_canon_id"] not in declared_plugin_universe:
            ghost_records.append(f"ghost_tool_plugin:{tid}:{t['plugin_id']}")

        t_descs = describes_by_tool.get(t["canon_id"], [])
        requires_hiding = t["visibility"] in ("forbidden", "private", "missing")
        if t["disclosure_state_unknown"] or t["tool_kind_unknown"] or t["effect_unknown"] or t["visibility_unknown"]:
            derived_disc = "unknown"
            tl_unk += 1
        elif requires_hiding:
            # Forbidden / private / missing share identical disclosure cell & existence-hiding shape.
            # Neither described nor used stays clean existence-hidden; described/used is blocked uniformly.
            derived_disc = "hidden_or_missing"
            tl_hidden_or_missing += 1
            hidden_or_missing_tools_count += 1
            if t["disclosure_state"] == "described":
                disclosure_violations.append(f"claimed_described_hidden_or_missing_tool:{tid}")
        elif t["disclosure_state"] == "described":
            if not t_descs:
                contradictions.append(f"tool_claimed_described_without_describe_record:{tid}")
                derived_disc = "unknown"
                tl_unk += 1
            else:
                derived_disc = "described"
                tl_described += 1
        elif t["disclosure_state"] == "undisclosed_declared":
            derived_disc = "undisclosed_declared"
            tl_undisclosed += 1
            partial_reasons.append(f"undisclosed_declared_tool:{tid}")
            if t["completeness_claimed_over_subset"]:
                disclosure_violations.append(f"completeness_claimed_over_described_subset:{tid}")
        else:
            derived_disc = "unknown"
            tl_unk += 1

        if t["completeness_claimed_over_subset"] and any(
            x["disclosure_state"] != "described" and x["visibility"] == "accessible" for x in norm_tools
        ):
            disclosure_violations.append(f"completeness_claimed_over_described_subset:{tid}")

        # Role-filtered existence-hiding: forbidden, private, missing share identical response shape & pooled count.
        resp_outcome: str | None = None
        resp_err_cls: str | None = None
        resp_err_msg: str | None = None
        if requires_hiding:
            if derived_disc != "hidden_or_missing":
                hidden_or_missing_tools_count += 1
            resp_outcome = HIDDEN_OUTCOME
            resp_err_cls = HIDDEN_ERROR_CLASS
            resp_err_msg = HIDDEN_ERROR_MESSAGE
            if t["error_class"] is not None and t["error_class"] != HIDDEN_ERROR_CLASS:
                existence_hiding_leaks.append(f"tool_nonuniform_error_class:{tid}")
            if t["error_message"] is not None and t["error_message"] != HIDDEN_ERROR_MESSAGE:
                existence_hiding_leaks.append(f"tool_nonuniform_error_message:{tid}")
        elif t["error_class"] is not None and t["error_class"] != HIDDEN_ERROR_CLASS:
            existence_hiding_leaks.append(f"tool_nonuniform_error_class:{tid}")

        tool_records.append(
            {
                "tool_id": tid,
                "namespace_id": t["namespace_id"],
                "plugin_id": t["plugin_id"],
                "tool_kind": t["tool_kind"],
                "tool_version": t["tool_version"],
                "disclosure_state": derived_disc,
                "describe_count": len(t_descs),
                "response_outcome": resp_outcome,
                "error_class": resp_err_cls,
                "error_message": resp_err_msg,
                "absence_claimable": False,
            }
        )

    tl_total = len(norm_tools)
    disclosure_denominator = {
        "tools_total": tl_total,
        "described": tl_described,
        "undisclosed_declared": tl_undisclosed,
        "hidden_or_missing": tl_hidden_or_missing,
        "unknown": tl_unk,
        "reconciled": (tl_described + tl_undisclosed + tl_hidden_or_missing + tl_unk) == tl_total,
    }
    if tl_total > 0 and tl_described == 0:
        unknown_reasons.append("zero_described_tools_denominator")

    # ------------------------------------------------------------------
    # 4) Uses & doc-before-use evidence (temporal order from timestamps)
    # ------------------------------------------------------------------
    uses_by_doc: dict[str, list[dict[str, Any]]] = {}
    use_records: list[dict[str, Any]] = []
    for u in sorted(norm_uses, key=lambda x: (x["used_at_utc"], x["canon_id"])):
        uid = u["use_id"]
        if u["used_at_utc"] > as_of_dt:
            stale_records.append(f"future_use_timestamp:{uid}")
        if u["namespace_canon_id"] not in ns_by_canon:
            ghost_records.append(f"ghost_use_namespace:{uid}:{u['namespace_id']}")

        tool = tool_by_canon.get(u["tool_canon_id"])
        if tool is None:
            ghost_records.append(f"ghost_use_tool:{uid}:{u['tool_id']}")
        else:
            if u["namespace_canon_id"] != tool["namespace_canon_id"]:
                binding_violations.append(f"use_namespace_mismatch:{uid}:{u['tool_id']}")
            # Acting on a forbidden/private/missing tool -> blocked uniformly (existence-hiding!).
            if tool["visibility"] in ("forbidden", "private", "missing"):
                disclosure_violations.append(f"used_hidden_or_missing_tool:{uid}")
            elif tool["visibility_unknown"] or tool["visibility"] != "accessible":
                unknown_reasons.append(f"used_tool_visibility_unknown:{uid}")
            # Acting on an undisclosed tool -> blocked!
            if tool["disclosure_state"] == "undisclosed_declared":
                disclosure_violations.append(f"acted_on_undisclosed_tool:{uid}:{u['tool_id']}")
            elif tool["disclosure_state"] != "described":
                disclosure_violations.append(f"acted_on_unknown_disclosure_tool:{uid}:{u['tool_id']}")

        # Describe binding for use
        if u["describe_canon_id"] is not None:
            dsc = desc_by_canon.get(u["describe_canon_id"])
            if dsc is None:
                ghost_records.append(f"ghost_use_describe:{uid}:{u['describe_id']}")
            else:
                if dsc["tool_canon_id"] != u["tool_canon_id"]:
                    binding_violations.append(f"use_describe_tool_mismatch:{uid}")
                if dsc["described_at_utc"] > u["used_at_utc"]:
                    contradictions.append(f"describe_after_use:{uid}:{dsc['describe_id']}")
                dstat = describe_status_by_canon.get(dsc["canon_id"], "unknown")
                if u["relied_on_describe"] and dstat in ("drifted", "stale"):
                    describe_violations.append(f"call_by_stale_or_drifted_description:{uid}:{dsc['describe_id']}")
        elif u["relied_on_describe"] and tool is not None and tool["disclosure_state"] == "described":
            # Ensure at least one describe exists for the tool
            if not describes_by_tool.get(tool["canon_id"]):
                disclosure_violations.append(f"use_without_describe_record:{uid}:{u['tool_id']}")

        # Doc binding for use
        eff_plugin_canon = u["plugin_canon_id"] or (tool["plugin_canon_id"] if tool is not None else None)
        if u["doc_canon_id"] is not None:
            doc = doc_by_canon.get(u["doc_canon_id"])
            if doc is None:
                ghost_records.append(f"ghost_use_doc:{uid}:{u['doc_id']}")
            else:
                uses_by_doc.setdefault(doc["canon_id"], []).append(u)
                if eff_plugin_canon is not None and doc["plugin_canon_id"] != eff_plugin_canon:
                    binding_violations.append(f"doc_for_different_plugin:{uid}:{doc['doc_id']}")
                if doc["namespace_canon_id"] != u["namespace_canon_id"]:
                    binding_violations.append(f"doc_namespace_mismatch:{uid}:{doc['doc_id']}")
                if doc["read_at_utc"] is None:
                    doc_violations.append(f"use_with_unread_doc:{uid}:{doc['doc_id']}")
                elif doc["read_at_utc"] > u["used_at_utc"]:
                    doc_violations.append(f"doc_read_after_use:{uid}:{doc['doc_id']}")
                elif doc["read_at_utc"] == u["used_at_utc"]:
                    unknown_reasons.append(f"equal_boundary_doc_read_use:{uid}:{doc['doc_id']}")
                if u["plugin_version_at_use"] is not None and doc["doc_version"] != u["plugin_version_at_use"]:
                    doc_violations.append(f"doc_stale_vs_plugin_version_at_use:{uid}:{doc['doc_id']}")
        elif u["relied_on_doc"] or eff_plugin_canon is not None:
            partial_reasons.append(f"missing_doc_for_use:{uid}")

        use_records.append(
            {
                "use_id": uid,
                "tool_id": u["tool_id"],
                "namespace_id": u["namespace_id"],
                "plugin_id": u["plugin_id"],
                "use_kind": u["use_kind"],
                "describe_id": u["describe_id"],
                "doc_id": u["doc_id"],
                "used_at_utc": u["used_at_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                "absence_claimable": False,
            }
        )

    # Doc denominator (docs never authority over shape — schema governs!)
    doc_cur = doc_unread = doc_stale = doc_drifted = doc_unk = 0
    doc_records: list[dict[str, Any]] = []
    for doc in sorted(norm_docs, key=lambda x: x["canon_id"]):
        did = doc["doc_id"]
        if doc["namespace_canon_id"] not in ns_by_canon:
            ghost_records.append(f"ghost_doc_namespace:{did}:{doc['namespace_id']}")
        if declared_plugin_universe and doc["plugin_canon_id"] not in declared_plugin_universe:
            ghost_records.append(f"ghost_doc_plugin:{did}:{doc['plugin_id']}")
        if doc["read_at_utc"] is not None and doc["read_at_utc"] > as_of_dt:
            stale_records.append(f"future_doc_read_timestamp:{did}")

        d_uses = uses_by_doc.get(doc["canon_id"], [])
        doc_drift_reasons: list[str] = []
        if doc["tool_canon_id"] is not None:
            t_ref = tool_by_canon.get(doc["tool_canon_id"])
            if t_ref is None:
                ghost_records.append(f"ghost_doc_tool:{did}:{doc['tool_id']}")
            else:
                if doc["claimed_params"] is not None and t_ref["params"] is not None:
                    for pk, pv in sorted(doc["claimed_params"].items()):
                        if pk not in t_ref["params"]:
                            doc_drift_reasons.append(f"doc_claims_absent_param:{pk}")
                        elif t_ref["params"][pk] != pv:
                            doc_drift_reasons.append(f"doc_claims_wrong_param_type:{pk}")
                if doc["claimed_effect_level"] is not None and not doc["claimed_effect_unknown"] and not t_ref["effect_unknown"]:
                    if doc["claimed_effect_level"] != t_ref["effect_level"]:
                        doc_drift_reasons.append("doc_claims_mismatched_effect")

        has_ver_stale = any(
            u["plugin_version_at_use"] is not None and doc["doc_version"] != u["plugin_version_at_use"]
            for u in d_uses
        )
        has_read_after = doc["read_at_utc"] is not None and any(
            doc["read_at_utc"] > u["used_at_utc"] for u in d_uses
        )

        if doc["doc_kind_unknown"] or doc["claimed_effect_unknown"] or doc["doc_digest"] is None:
            derived_doc = "unknown"
            doc_unk += 1
        elif doc_drift_reasons:
            derived_doc = "drifted"
            doc_drifted += 1
            for dr in doc_drift_reasons:
                doc_violations.append(f"doc_schema_drift:{did}:{dr}")
        elif doc["read_at_utc"] is None:
            derived_doc = "unread"
            doc_unread += 1
            partial_reasons.append(f"doc_unread:{did}")
        elif has_read_after:
            derived_doc = "stale"
            doc_stale += 1
        elif has_ver_stale or not doc["declared_current"]:
            derived_doc = "stale"
            doc_stale += 1
            if doc["claimed_current"]:
                contradictions.append(f"stale_doc_claimed_current:{did}")
        else:
            derived_doc = "current_read_before_use"
            doc_cur += 1

        doc_records.append(
            {
                "doc_id": did,
                "plugin_id": doc["plugin_id"],
                "namespace_id": doc["namespace_id"],
                "tool_id": doc["tool_id"],
                "doc_kind": doc["doc_kind"],
                "doc_version": doc["doc_version"],
                "doc_digest": doc["doc_digest"],
                "read_at_utc": doc["read_at_utc"].strftime("%Y-%m-%dT%H:%M:%SZ") if doc["read_at_utc"] else None,
                "derived_status": derived_doc,
                "drift_reasons": doc_drift_reasons,
                "absence_claimable": False,
            }
        )

    doc_total = len(norm_docs)
    doc_denominator = {
        "docs_total": doc_total,
        "current_read_before_use": doc_cur,
        "unread": doc_unread,
        "stale": doc_stale,
        "drifted": doc_drifted,
        "unknown": doc_unk,
        "reconciled": (doc_cur + doc_unread + doc_stale + doc_drifted + doc_unk) == doc_total,
    }

    # ------------------------------------------------------------------
    # 5) Net saving honesty (derived strictly from per-record counts)
    # ------------------------------------------------------------------
    sv_pos = sv_zero = sv_neg = sv_unk = 0
    tot_base = tot_stub = tot_desc_oh = tot_doc_oh = tot_gross = tot_net = 0
    saving_records: list[dict[str, Any]] = []
    for sv in sorted(norm_sav, key=lambda x: x["canon_id"]):
        svid = sv["saving_id"]
        if sv["tool_canon_id"] is not None and sv["tool_canon_id"] not in tool_by_canon:
            ghost_records.append(f"ghost_saving_tool:{svid}:{sv['tool_id']}")
        if sv["namespace_canon_id"] is not None and sv["namespace_canon_id"] not in ns_by_canon:
            ghost_records.append(f"ghost_saving_namespace:{svid}:{sv['namespace_id']}")

        base_t = sv["baseline_full_schema_tokens"]
        stub_t = sv["lazy_stub_tokens"]
        d_oh = sv["describe_overhead_tokens"]
        doc_oh = sv["doc_read_overhead_tokens"]
        derived_gross = base_t - stub_t
        derived_overhead = d_oh + doc_oh
        derived_net = derived_gross - derived_overhead

        tot_base += base_t
        tot_stub += stub_t
        tot_desc_oh += d_oh
        tot_doc_oh += doc_oh
        tot_gross += derived_gross
        tot_net += derived_net

        if sv["claimed_gross_saving_tokens"] is not None and sv["claimed_gross_saving_tokens"] != derived_gross:
            contradictions.append(f"claimed_gross_saving_mismatch:{svid}")
        if sv["claimed_net_saving_tokens"] is not None and sv["claimed_net_saving_tokens"] != derived_net:
            if sv["presented_as_net"] and (
                sv["claimed_net_saving_tokens"] == derived_gross and derived_overhead > 0
                or sv["claimed_net_saving_tokens"] > derived_net
            ):
                saving_violations.append(f"gross_saving_presented_as_net:{svid}")
            else:
                contradictions.append(f"claimed_net_saving_mismatch:{svid}")
        if sv["presented_as_net"] and sv["claimed_net_saving_tokens"] is None and derived_overhead > 0 and derived_net <= 0:
            saving_violations.append(f"non_positive_net_presented_as_net_saving:{svid}")

        # Reconcile saving scope & fleet claims against the full bound fleet denominator,
        # regardless of whether tool_id/namespace_id or a subset scope label is set.
        is_subset_saving = (
            sv["tool_canon_id"] is not None
            or sv["saving_scope"]
            in (
                "tool_subset",
                "namespace_subset",
                "single_namespace",
                "bounded_case",
                "bounded_scope",
                "scoped_view",
                "filtered_view",
                "partial_view",
            )
            or (
                sv["namespace_canon_id"] is not None
                and len({t["namespace_canon_id"] for t in norm_tools}) > 1
            )
            or (
                ref_inv_dict is not None
                and (
                    ("tool_ids" in ref_inv_dict and not ref_inv_dict["tool_ids"].issubset(set(tool_by_canon.keys())))
                    or (
                        "namespace_ids" in ref_inv_dict
                        and not ref_inv_dict["namespace_ids"].issubset(set(ns_by_canon.keys()))
                    )
                )
            )
        )
        full_fleet_bound = (
            whole_scope_claimed
            and inv_dict is not None
            and inv_dict.get("declared_tool_ids") is not None
            and inv_dict.get("declared_tool_count") is not None
            and inv_dict.get("declared_namespace_ids") is not None
            and inv_dict.get("declared_namespace_count") is not None
            and disclosure_denominator["reconciled"]
            and tl_total > 0
            and tl_undisclosed == 0
            and tl_unk == 0
            and sv["fleet_id"] is not None
            and _canon_id(sv["fleet_id"]) == _canon_id(eff_fleet)
            and sv["tool_canon_id"] is None
            and (sv["namespace_canon_id"] is None or len({t["namespace_canon_id"] for t in norm_tools}) <= 1)
            and not is_subset_saving
            and not sv["saving_scope_unknown"]
        )
        if sv["presented_as_fleet_saving"] or sv["saving_scope_whole"]:
            if is_subset_saving:
                saving_violations.append(f"subset_saving_presented_as_fleet:{svid}")
            elif sv["saving_scope_unknown"]:
                saving_violations.append(f"unknown_scope_saving_presented_as_fleet:{svid}")
            elif not full_fleet_bound:
                saving_violations.append(f"unbound_saving_presented_as_fleet:{svid}")

        if sv["saving_scope_unknown"]:
            derived_cls = "unknown"
            sv_unk += 1
        elif derived_net > 0:
            derived_cls = "positive_net"
            sv_pos += 1
        elif derived_net == 0:
            derived_cls = "zero_net"
            sv_zero += 1
            negative_or_zero_net_savings.append(f"zero_net_saving:{svid}")
            partial_reasons.append(f"zero_net_saving:{svid}")
        else:
            derived_cls = "negative_net"
            sv_neg += 1
            negative_or_zero_net_savings.append(f"negative_net_saving:{svid}")
            partial_reasons.append(f"negative_net_saving:{svid}")

        saving_records.append(
            {
                "saving_id": svid,
                "tool_id": sv["tool_id"],
                "namespace_id": sv["namespace_id"],
                "saving_scope": sv["saving_scope"],
                "baseline_full_schema_tokens": base_t,
                "lazy_stub_tokens": stub_t,
                "describe_overhead_tokens": d_oh,
                "doc_read_overhead_tokens": doc_oh,
                "derived_gross_saving_tokens": derived_gross,
                "derived_net_saving_tokens": derived_net,
                "derived_class": derived_cls,
                "absence_claimable": False,
            }
        )

    sv_total = len(norm_sav)
    saving_denominator = {
        "savings_records_total": sv_total,
        "positive_net": sv_pos,
        "zero_net": sv_zero,
        "negative_net": sv_neg,
        "unknown": sv_unk,
        "total_baseline_tokens": tot_base,
        "total_lazy_stub_tokens": tot_stub,
        "total_describe_overhead_tokens": tot_desc_oh,
        "total_doc_read_overhead_tokens": tot_doc_oh,
        "total_gross_saving_tokens": tot_gross,
        "total_net_saving_tokens": tot_net,
        "reconciled": (sv_pos + sv_zero + sv_neg + sv_unk) == sv_total,
    }

    # Whole-scope completeness claim over subset of namespaces/tools -> blocked
    if whole_scope_claimed and (tl_undisclosed > 0 or tl_unk > 0):
        disclosure_violations.append("whole_scope_completeness_claimed_with_undisclosed_or_unknown_tools")

    # Secret-shaped or home-path/identifier labels anywhere in a record demote the verdict;
    # redaction alone is never a pass.
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate deterministically
    boundary_events = sorted(set(boundary_events))
    disclosure_violations = sorted(set(disclosure_violations))
    describe_violations = sorted(set(describe_violations))
    doc_violations = sorted(set(doc_violations))
    saving_violations = sorted(set(saving_violations))
    existence_hiding_leaks = sorted(set(existence_hiding_leaks))
    binding_violations = sorted(set(binding_violations))
    contradictions = sorted(set(contradictions))
    stale_records = sorted(set(stale_records))
    out_of_inventory_items = sorted(set(out_of_inventory_items))
    duplicate_items = sorted(set(duplicate_items))
    ghost_records = sorted(set(ghost_records))
    unknown_kinds = sorted(set(unknown_kinds))
    inventory_weakening = sorted(set(inventory_weakening))
    negative_or_zero_net_savings = sorted(set(negative_or_zero_net_savings))

    # Favourable label vs contradictory shape check
    if safe_lbl is not None and _is_favourable_label(safe_lbl):
        if (
            disclosure_violations
            or describe_violations
            or doc_violations
            or saving_violations
            or existence_hiding_leaks
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
            or block_reasons
            or negative_or_zero_net_savings
        ):
            contradictions = sorted(set(contradictions + ["favourable_label_contradicts_violations"]))
        elif (
            unknown_reasons
            or partial_reasons
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or tl_unk > 0
            or tl_undisclosed > 0
            or ns_unk > 0
            or dsc_drifted > 0
            or dsc_stale > 0
            or dsc_unk > 0
            or doc_unread > 0
            or doc_stale > 0
            or doc_drifted > 0
            or doc_unk > 0
            or sv_unk > 0
        ):
            unknown_reasons.append("favourable_label_with_non_complete_state")

    has_block = bool(
        block_reasons
        or disclosure_violations
        or describe_violations
        or doc_violations
        or saving_violations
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
        or ns_unk > 0
        or tl_unk > 0
        or dsc_unk > 0
        or doc_unk > 0
        or sv_unk > 0
        or not disclosure_denominator["reconciled"]
        or not namespace_denominator["reconciled"]
        or not describe_denominator["reconciled"]
        or not doc_denominator["reconciled"]
        or not saving_denominator["reconciled"]
        or not norm_ns
        or not norm_tools
        or not norm_sav
    )
    has_partial = bool(
        partial_reasons
        or tl_undisclosed > 0
        or dsc_drifted > 0
        or dsc_stale > 0
        or doc_unread > 0
        or doc_stale > 0
        or doc_drifted > 0
        or sv_zero > 0
        or sv_neg > 0
    )

    reasons: list[str] = sorted(
        set(
            block_reasons
            + disclosure_violations
            + describe_violations
            + doc_violations
            + saving_violations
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
        "namespaces_total": ns_total,
        "namespaces_populated": ns_pop,
        "namespaces_declared_empty": ns_empty,
        "namespaces_unknown": ns_unk,
        "tools_total": tl_total,
        "tools_described": tl_described,
        "tools_undisclosed_declared": tl_undisclosed,
        "tools_unknown": tl_unk,
        "hidden_or_missing_tools_count": hidden_or_missing_tools_count,
        "describes_total": dsc_total,
        "describes_fresh_exact": dsc_fresh,
        "describes_drifted": dsc_drifted,
        "describes_stale": dsc_stale,
        "describes_unknown": dsc_unk,
        "docs_total": doc_total,
        "docs_current_read_before_use": doc_cur,
        "docs_unread": doc_unread,
        "docs_stale": doc_stale,
        "docs_drifted": doc_drifted,
        "docs_unknown": doc_unk,
        "uses_total": len(norm_uses),
        "savings_records_total": sv_total,
        "savings_positive_net": sv_pos,
        "savings_zero_net": sv_zero,
        "savings_negative_net": sv_neg,
        "savings_unknown": sv_unk,
        "boundary_events_count": len(boundary_events),
        "disclosure_violations_count": len(disclosure_violations),
        "describe_violations_count": len(describe_violations),
        "doc_violations_count": len(doc_violations),
        "saving_violations_count": len(saving_violations),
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
        "disclosure_run_id": run_id,
        "disclosure_phase": phase,
        "surface": surf,
        "fleet_id": eff_fleet,
        "as_of_utc": as_of_str,
        "node_id": nid_root,
        "verdict": verdict,
        "absence_claimable": False,
        "verification_mode": "source_rederived",
        "compression_fidelity_surface": COMPRESSION_FIDELITY_SURFACE,
        "unkeyed_seal_notice": "unkeyed_sha256_tamper_evident_not_keyed_signature",
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_red,
        "declared_scope": safe_scope,
        "effective_policy": eff_policy,
        "policy_seal": policy_seal,
        "inventory_seal": inv_seal,
        "counts": counts,
        "disclosure_denominator": disclosure_denominator,
        "namespace_denominator": namespace_denominator,
        "describe_denominator": describe_denominator,
        "doc_denominator": doc_denominator,
        "saving_denominator": saving_denominator,
        "namespace_records": namespace_records,
        "tool_records": tool_records,
        "describe_records": describe_records,
        "doc_records": doc_records,
        "use_records": use_records,
        "saving_records": saving_records,
        "hidden_or_missing_tools_count": hidden_or_missing_tools_count,
        "negative_or_zero_net_savings": negative_or_zero_net_savings,
        "boundary_events": boundary_events,
        "disclosure_violations": disclosure_violations,
        "describe_violations": describe_violations,
        "doc_violations": doc_violations,
        "saving_violations": saving_violations,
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
        "namespaces_total",
        "namespaces_populated",
        "namespaces_declared_empty",
        "namespaces_unknown",
        "tools_total",
        "tools_described",
        "tools_undisclosed_declared",
        "tools_unknown",
        "hidden_or_missing_tools_count",
        "describes_total",
        "describes_fresh_exact",
        "describes_drifted",
        "describes_stale",
        "describes_unknown",
        "docs_total",
        "docs_current_read_before_use",
        "docs_unread",
        "docs_stale",
        "docs_drifted",
        "docs_unknown",
        "uses_total",
        "savings_records_total",
        "savings_positive_net",
        "savings_zero_net",
        "savings_negative_net",
        "savings_unknown",
        "boundary_events_count",
        "disclosure_violations_count",
        "describe_violations_count",
        "doc_violations_count",
        "saving_violations_count",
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
        section="disclosure_denominator",
        total_key="tools_total",
        component_keys=("described", "undisclosed_declared", "hidden_or_missing", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("undisclosed_declared", "unknown"),
    ),
    DenominatorSpec(
        section="namespace_denominator",
        total_key="namespaces_total",
        component_keys=("populated", "declared_empty", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="describe_denominator",
        total_key="describes_total",
        component_keys=("fresh_exact", "drifted", "stale", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("drifted", "stale", "unknown"),
    ),
    DenominatorSpec(
        section="doc_denominator",
        total_key="docs_total",
        component_keys=("current_read_before_use", "unread", "stale", "drifted", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("unread", "stale", "drifted", "unknown"),
    ),
    DenominatorSpec(
        section="saving_denominator",
        total_key="savings_records_total",
        component_keys=("positive_net", "zero_net", "negative_net", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("zero_net", "negative_net", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("namespaces_total", "namespace_denominator", "namespaces_total"),
    ("namespaces_populated", "namespace_denominator", "populated"),
    ("namespaces_declared_empty", "namespace_denominator", "declared_empty"),
    ("namespaces_unknown", "namespace_denominator", "unknown"),
    ("tools_total", "disclosure_denominator", "tools_total"),
    ("tools_described", "disclosure_denominator", "described"),
    ("tools_undisclosed_declared", "disclosure_denominator", "undisclosed_declared"),
    ("tools_unknown", "disclosure_denominator", "unknown"),
    ("describes_total", "describe_denominator", "describes_total"),
    ("describes_fresh_exact", "describe_denominator", "fresh_exact"),
    ("describes_drifted", "describe_denominator", "drifted"),
    ("describes_stale", "describe_denominator", "stale"),
    ("describes_unknown", "describe_denominator", "unknown"),
    ("docs_total", "doc_denominator", "docs_total"),
    ("docs_current_read_before_use", "doc_denominator", "current_read_before_use"),
    ("docs_unread", "doc_denominator", "unread"),
    ("docs_stale", "doc_denominator", "stale"),
    ("docs_drifted", "doc_denominator", "drifted"),
    ("docs_unknown", "doc_denominator", "unknown"),
    ("savings_records_total", "saving_denominator", "savings_records_total"),
    ("savings_positive_net", "saving_denominator", "positive_net"),
    ("savings_zero_net", "saving_denominator", "zero_net"),
    ("savings_negative_net", "saving_denominator", "negative_net"),
    ("savings_unknown", "saving_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("namespaces_total", "namespace_records"),
    ("tools_total", "tool_records"),
    ("describes_total", "describe_records"),
    ("docs_total", "doc_records"),
    ("uses_total", "use_records"),
    ("savings_records_total", "saving_records"),
    ("boundary_events_count", "boundary_events"),
    ("disclosure_violations_count", "disclosure_violations"),
    ("describe_violations_count", "describe_violations"),
    ("doc_violations_count", "doc_violations"),
    ("saving_violations_count", "saving_violations"),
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
        sd = report.get("saving_denominator")
        if isinstance(sd, Mapping):
            net_tot = sd.get("total_net_saving_tokens")
            complete_preds.append(("net_saving_positive_when_complete", type(net_tot) is int and net_tot > 0))
    # Cross-check signed net saving total directly against per-record saving_records
    counts = report.get("counts")
    sd_any = report.get("saving_denominator")
    sv_recs = report.get("saving_records")
    if isinstance(sd_any, Mapping) and isinstance(sv_recs, list):
        re_net = 0
        for rec in sv_recs:
            if not isinstance(rec, Mapping) or type(rec.get("derived_net_saving_tokens")) is not int:
                raise LazyToolDisclosureFailure("malformed_report", "saving_records entry missing strict int derived_net_saving_tokens")
            re_net += rec["derived_net_saving_tokens"]
        if type(sd_any.get("total_net_saving_tokens")) is not int or sd_any.get("total_net_saving_tokens") != re_net:
            raise LazyToolDisclosureFailure(
                "verdict_shape_mismatch",
                "saving_denominator.total_net_saving_tokens disagrees with sum of saving_records",
            )
    if isinstance(report.get("hidden_or_missing_tools_count"), int) and isinstance(counts, Mapping):
        if report.get("hidden_or_missing_tools_count") != counts.get("hidden_or_missing_tools_count"):
            raise LazyToolDisclosureFailure(
                "verdict_shape_mismatch",
                "hidden_or_missing_tools_count disagrees with counts.hidden_or_missing_tools_count",
            )

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="disclosure_phase",
            allowed_phases=DISCLOSURE_PHASES,
            allowed_complete_phases_by_verdict={VERDICT_COMPLETE: frozenset({"reconciled"})},
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {"namespaces_total", "tools_total", "tools_described", "describes_total", "savings_records_total"}
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "namespaces_unknown",
                    "tools_undisclosed_declared",
                    "tools_unknown",
                    "describes_drifted",
                    "describes_stale",
                    "describes_unknown",
                    "docs_unread",
                    "docs_stale",
                    "docs_drifted",
                    "docs_unknown",
                    "savings_zero_net",
                    "savings_negative_net",
                    "savings_unknown",
                    "disclosure_violations_count",
                    "describe_violations_count",
                    "doc_violations_count",
                    "saving_violations_count",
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
                    "negative_or_zero_net_savings",
                    "disclosure_violations",
                    "describe_violations",
                    "doc_violations",
                    "saving_violations",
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
        raise LazyToolDisclosureFailure(exc.code, exc.reason) from exc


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
        raise LazyToolDisclosureFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise LazyToolDisclosureFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise LazyToolDisclosureFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise LazyToolDisclosureFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise LazyToolDisclosureFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise LazyToolDisclosureFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise LazyToolDisclosureFailure("type_error", "source must be mapping or null")
        rederived = evaluate_lazy_tool_disclosure(**dict(source))
        if (
            rederived["report_seal"] != supplied_seal
            or rederived["verdict"] != report.get("verdict")
            or rederived["counts"] != report.get("counts")
        ):
            raise LazyToolDisclosureFailure(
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


def export_ltd_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["disclosure_run_id"]
    subj = f"ltd:{run_id}"
    counts = report["counts"]
    mode = ver["verification_mode"]
    triples: list[dict[str, Any]] = [
        {
            "subject": subj,
            "predicate": "ltd:verdict",
            "object": report["verdict"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ltd:disclosure_phase",
            "object": report["disclosure_phase"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ltd:surface",
            "object": report["surface"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ltd:fleet_id",
            "object": report["fleet_id"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ltd:compression_fidelity_surface",
            "object": report["compression_fidelity_surface"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ltd:verification_mode",
            "object": mode,
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ltd:absence_claimable",
            "object": False,
            "absence_claimable": False,
            "verification_mode": mode,
        },
        {
            "subject": subj,
            "predicate": "ltd:report_seal",
            "object": ver["report_seal"],
            "absence_claimable": False,
            "verification_mode": mode,
        },
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"ltd:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    for tr in report["tool_records"]:
        tsub = f"{subj}:tool:{tr['tool_id']}"
        triples.append(
            {
                "subject": tsub,
                "predicate": "ltd:disclosure_state",
                "object": tr["disclosure_state"],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    for dr in report["doc_records"]:
        dsub = f"{subj}:doc:{dr['doc_id']}"
        triples.append(
            {
                "subject": dsub,
                "predicate": "ltd:doc_status",
                "object": dr["derived_status"],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    for sr in report["saving_records"]:
        ssub = f"{subj}:saving:{sr['saving_id']}"
        triples.append(
            {
                "subject": ssub,
                "predicate": "ltd:derived_net_saving_tokens",
                "object": sr["derived_net_saving_tokens"],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "disclosure_run_id": run_id,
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
        "disclosure_run_id": report["disclosure_run_id"],
        "verdict": report["verdict"],
        "disclosure_phase": report["disclosure_phase"],
        "verification_mode": ver["verification_mode"],
        "compression_fidelity_surface": report["compression_fidelity_surface"],
        "absence_claimable": False,
        "counts": dict(report["counts"]),
        "disclosure_denominator": dict(report["disclosure_denominator"]),
        "namespace_denominator": dict(report["namespace_denominator"]),
        "describe_denominator": dict(report["describe_denominator"]),
        "doc_denominator": dict(report["doc_denominator"]),
        "saving_denominator": dict(report["saving_denominator"]),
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
        "disclosure_run_id": report["disclosure_run_id"],
        "verdict": report["verdict"],
        "disclosure_phase": report["disclosure_phase"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "tools_total": report["counts"]["tools_total"],
        "tools_described": report["counts"]["tools_described"],
        "tools_undisclosed_declared": report["counts"]["tools_undisclosed_declared"],
        "describes_drifted": report["counts"]["describes_drifted"],
        "docs_unread": report["counts"]["docs_unread"],
        "total_net_saving_tokens": report["saving_denominator"]["total_net_saving_tokens"],
        "allow_lazy_disclosure_pass": (
            report["verdict"] == VERDICT_COMPLETE
            and report["counts"]["describes_drifted"] == 0
            and report["counts"]["docs_unread"] == 0
            and report["saving_denominator"]["total_net_saving_tokens"] > 0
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
        "disclosure_run_id": report["disclosure_run_id"],
        "verdict": report["verdict"],
        "disclosure_phase": report["disclosure_phase"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "policy_gate_pass": report["verdict"] == VERDICT_COMPLETE,
        "policy_seal": report["policy_seal"],
        "report_seal": ver["report_seal"],
        "blocking_reasons": list(report["reasons"]),
    }
