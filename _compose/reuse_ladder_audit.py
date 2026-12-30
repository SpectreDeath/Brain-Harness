"""Pure-stdlib reuse ladder and smallest-complete-change auditor (Skills2 #3).

Original pure-stdlib implementation inspired by the *concept* of walking a
reuse/simplicity ladder (``need_eliminated`` -> ``existing_codebase_reuse`` ->
``stdlib_reuse`` -> ``platform_reuse`` -> ``installed_dep_reuse`` ->
``one_line_change`` -> ``minimum_new_code``), recording skipped items with
``add_when`` triggers, tracking deferred shortcuts with ceilings and upgrade
triggers, flagging single-implementation abstractions, and enforcing that
validation, security, and accessibility are never cuttable rungs
(``skills2-mining-2026-12-27.md`` #3; no code or text copied, no external
product adopted, no new dependencies; manifests parsed strictly as inert JSON
data and never executed):

- **Lower-rung search enforcement**: a change reaching rung ``k > 0`` must
  document searches across every lower rung ``0..k-1`` with substantive named
  references (or ``search_complete=false`` keeps verdict ``unknown_incomplete``).
- **Single-implementation abstraction flagging**: ``creates_new_abstraction=true``
  with ``implementation_count < min_abstraction_impls`` (floor ``2``) is
  flagged (``single_impl_abstraction_count``) and yields
  ``partial_deferred_or_flagged`` (never ``complete_minimal_verified``).
- **Deferred shortcuts ledger**: every shortcut declares a numeric ceiling,
  current value, upgrade trigger, and review due timestamp. Reached ceiling or
  passed due date marks ``trigger_state="expired"`` -> ``partial_deferred_or_flagged``;
  missing current value/due date stays ``unknown`` -> ``unknown_incomplete``.
- **Skipped items with ``add_when``**: every skipped item requires substantive
  ``add_when`` text (missing/placeholder refuses with ``missing_add_when_refused``).
- **Non-cuttable rungs**: ``validation``, ``security``, ``accessibility`` /
  ``a11y``, ``auth``, ``authz``, ``redaction``, and ``bounds_check`` can never
  be skipped or cut (``non_cuttable_rung_skipped_refused`` -> ``blocked_ladder_violation``).
- **Policy floors**: unknown keys block at every level; ``null`` policy
  resolves strictly to bounded ``DEFAULT_POLICY``; strict types throughout.
- **Unkeyed SHA-256 seals** (``rlapl:`` / ``rlach:`` / ``rlash:`` / ``rlask:`` /
  ``rlaev:``) are tamper-evident checksums, not keyed cryptographic signatures.
  Verifier, KG export, and projections cross-check internal consistency
  (explicitly labeled ``seal_and_shape_only_not_source_rederived`` when no
  source records are supplied) and fully re-derive when source records are
  supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, audit,
  projection, and KG triple; unknown is never safe, absent, unrestricted, or
  complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "reuse_ladder_audit.policy/1"
CHANGE_SCHEMA = "reuse_ladder_audit.change/1"
SHORTCUT_SCHEMA = "reuse_ladder_audit.shortcut/1"
SKIPPED_SCHEMA = "reuse_ladder_audit.skipped_item/1"
EVALUATION_SCHEMA = "reuse_ladder_audit.evaluation/1"
KG_TRIPLES_SCHEMA = "reuse_ladder_audit.kg_triples/1"

POLICY_SEAL_PREFIX = "rlapl:"
CHANGE_SEAL_PREFIX = "rlach:"
SHORTCUT_SEAL_PREFIX = "rlash:"
SKIPPED_SEAL_PREFIX = "rlask:"
EVAL_SEAL_PREFIX = "rlaev:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_git_diff_scanner",
    "live_pr_review_bot",
    "live_ci_complexity_hook",
    "live_ide_refactor_agent",
)

LADDER_RUNGS: tuple[str, ...] = (
    "need_eliminated",
    "existing_codebase_reuse",
    "stdlib_reuse",
    "platform_reuse",
    "installed_dep_reuse",
    "one_line_change",
    "minimum_new_code",
)
RUNG_INDEX: dict[str, int] = {r: i for i, r in enumerate(LADDER_RUNGS)}
RUNG_MAX_LINES_ADDED: dict[str, int] = {
    "need_eliminated": 0,
    "existing_codebase_reuse": 25,
    "stdlib_reuse": 50,
    "platform_reuse": 50,
    "installed_dep_reuse": 50,
    "one_line_change": 1,
    "minimum_new_code": 200,
}
ALLOWED_EVIDENCE_OUTCOMES: frozenset[str] = frozenset({"reused", "not_found", "insufficient", "unknown"})

VERDICTS: frozenset[str] = frozenset(
    {
        "complete_minimal_verified",
        "partial_deferred_or_flagged",
        "unknown_incomplete",
        "blocked_ladder_violation",
    }
)

CUTTABLE_CATEGORIES: frozenset[str] = frozenset(
    {
        "caching",
        "docs",
        "documentation",
        "optimization",
        "ui_polish",
        "formatting",
        "refactor",
        "convenience_cli",
        "benchmark",
        "reporting",
        "analytics",
        "theme",
        "animation",
        "feature_flag",
        "config_helper",
        "backfill",
        "observability_dashboard",
    }
)

NON_CUTTABLE_CATEGORIES: frozenset[str] = frozenset(
    {
        "validation",
        "input_validation",
        "security",
        "accessibility",
        "a11y",
        "auth",
        "authentication",
        "authz",
        "authorization",
        "redaction",
        "secret_redaction",
        "secret_scrubbing",
        "bounds_check",
        "bounds",
        "sanitization",
        "sanitize",
        "escaping",
        "escape",
        "encoding",
        "rate_limiting",
        "rate_limit",
        "throttling",
        "error_handling",
        "exception_handling",
        "tests",
        "test",
        "testing",
        "unit_tests",
        "integration_tests",
        "logging",
        "audit_logging",
        "audit_log",
        "integrity",
        "checksum",
        "encryption",
        "crypto",
        "csrf",
        "xss",
        "sqli",
        "injection",
        "access_control",
        "permissions",
        "timeout",
        "circuit_breaker",
        "backup",
        "recovery",
    }
)
_NON_CUTTABLE_TEXT_RX = re.compile(
    r"\b(?:validation|input[- ]?validation|security|accessibility|a11y|wcag|authz|authn|authentication|authorization|redaction|secret[- ]?(?:redaction|scrubbing)|bounds[- ]?check|sanitiz(?:e|ation|ing)|escap(?:e|ing)|rate[- ]?limit(?:ing)?|throttl(?:e|ing)|error[- ]?handling|exception[- ]?handling|unit[- ]?tests?|integration[- ]?tests?|tests|testing|audit[- ]?log(?:ging)?|logging|integrity|checksum|encryption|csrf|xss|sqli|injection|access[- ]?control|permissions?|timeout|circuit[- ]?breaker)\b",
    re.IGNORECASE,
)

PLACEHOLDER_TEXT_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "none",
        "skip",
        "skipped",
        "todo",
        "tbd",
        "fixme",
        "na",
        "placeholder",
        "nil",
        "null",
        "unknown",
        "omit",
        "omitted",
        "blank",
        "empty",
        "yes",
        "no",
        "true",
        "false",
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "temp",
        "xxx",
        "wip",
    }
)
DEGENERATE_WORD_TOKENS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "fixme",
        "xxx",
        "placeholder",
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "changeme",
        "replaceme",
        "wip",
        "hack",
    }
)
FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "minimal",
        "complete",
        "verified",
        "clean",
        "safe",
        "reused",
        "stdlib",
        "passed",
        "pass",
        "promotable",
        "unrestricted",
        "absent",
        "all",
        "fleetwide",
        "totality",
        "whole",
    }
)
WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "allchanges",
        "allfiles",
        "catalog",
        "wholechange",
        "wholecatalog",
        "fleet",
        "fleetwide",
        "totality",
        "total",
        "complete",
        "full",
        "whole",
        "entire",
        "everything",
    }
)

LADDER_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (rlapl:/rlach:/rlash:/rlask:/rlaev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Change records, ladder rungs, searched references, abstraction counts, deferred shortcuts, and skipped items are offline provenance claims, not live AST/diff or runtime execution attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, audit, projection, and KG triple; zero flagged abstractions or zero expired shortcuts never proves no unnecessary code or technical debt exists.",
    "Pure-stdlib offline evaluator only (zero new dependencies; manifests parsed as inert JSON data, never executed); live_git_diff_scanner, live_pr_review_bot, live_ci_complexity_hook, and live_ide_refactor_agent are de-scoped pending a separate bounds decision.",
    "Concept inspired by walking a reuse ladder, recording skipped items with add-when triggers, tracking deferred shortcuts with ceilings/upgrade triggers, and keeping validation/security/a11y non-cuttable; no external code or text is copied and no external product is adopted.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator, single-impl abstraction, shortcut trigger, skipped-item, policy-floor, and verdict invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs or omitted raw records cannot be distinguished without source records (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, common bare hostnames with host-prefix and digits, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in IDs, texts, refs, or labels are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections. Arbitrary single-word private hostnames without common prefixes/digits remain a heuristic residual.",
    "max_changes, max_shortcuts, and max_skipped_items are bounded to [1, 512], max_record_age_seconds to [60, 604800], min_text_len to [8, 256], and min_abstraction_impls to [2, 100]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
    "Rung-relative lines_added bounds (RUNG_MAX_LINES_ADDED: need_eliminated=0, one_line_change=1, existing_codebase_reuse=25, stdlib/platform/installed_dep_reuse=50, minimum_new_code=200): need_eliminated>0 and one_line_change>1 block as label_contradicts_shape_refused; other rungs exceeding their bound downgrade to partial_deferred_or_flagged with lines_added_exceeds_rung_bound; omitted lines_added on a known rung yields unknown_incomplete.",
    "Skipped-item categories use an explicit CUTTABLE_CATEGORIES allowlist plus expanded NON_CUTTABLE_CATEGORIES (including sanitization, escaping, rate_limiting, error_handling, tests, logging); non-cuttable categories block (blocked_ladder_violation), unknown/garbage categories yield unknown_incomplete (never complete). creates_new_abstraction=false paired with implementation_count=1 is flagged as abstraction_flag_contradicts_impl_count and yields partial_deferred_or_flagged.",
    "Declared unkeyed-seal residual (not relabeled fixed): on no-source export/verify paths, a self-consistently re-sealed report carrying a ghost run_id stays labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and cannot be distinguished without source records.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^rlapl:[0-9a-f]{64}$")
_CHANGE_SEAL_RX = re.compile(r"^rlach:[0-9a-f]{64}$")
_SHORTCUT_SEAL_RX = re.compile(r"^rlash:[0-9a-f]{64}$")
_SKIPPED_SEAL_RX = re.compile(r"^rlask:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^rlaev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:rlapl|rlach|rlash|rlask|rlaev|sha256):[0-9a-f]{64}$")
_MASKED_ID_TAG_RX = re.compile(r"^\[MASKED_IDENTIFIER:[a-z0-9_]+\]$")
_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url_authority", re.compile(r"https?://[^\s/\"'<>]+")),
    ("email", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])")),
    ("user_at_host", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z][A-Za-z0-9-]{1,62}(?:\.[A-Za-z0-9-]{1,63})*(?![A-Za-z0-9._-])")),
    (
        "hostname",
        re.compile(
            r"(?<![A-Za-z0-9._-])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
            r"\.(?:corp\.local|home\.arpa|local|internal|lan|corp|arpa|com|net|org|io|dev|co|gov|edu|cloud|svc|cluster|k8s"
            r"|xyz|app|me|info|biz|site|online|tech|prod|staging|test|box|host|node|vm|home|lab|edge|int|priv|mgmt"
            r"|systems|network|services|digital|space|live|run|top|club|pro|vip|shop|store|blog|news|link|work|team|plus|one|zone|domain)"
            r"(?![A-Za-z0-9.-])",
            re.IGNORECASE,
        ),
    ),
    ("posix_user_path", re.compile(r"(?:/home/|/Users/)[^/\s\"']+(?:/[^\s\"']*)?")),
    ("win_user_path", re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+(?:[\\/][^\s\"']*)?")),
    ("mac", re.compile(r"(?<![A-Fa-f0-9])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![A-Fa-f0-9])")),
    ("uuid", re.compile(r"(?<![A-Fa-f0-9])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![A-Fa-f0-9])")),
    ("ssn", re.compile(r"(?<![0-9-])\d{3}-\d{2}-\d{4}(?![0-9-])")),
    ("phone", re.compile(r"(?<![0-9-])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![0-9-])")),
    ("ipv4", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9.])")),
    ("ipv6", re.compile(r"(?<![A-Za-z0-9:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![A-Za-z0-9:])")),
)
_BARE_HOSTNAME_RX = re.compile(
    r"(?<![A-Za-z0-9._-])"
    r"(?:srv|server|host|node|web|db|app|api|vm|box|prod|stg|stage|staging|kube|k8s|worker|gw|gateway|proxy|bastion|jumphost|jump|laptop|desktop|wks|ws)"
    r"[-_]?\d{1,4}(?:[-_][A-Za-z0-9]+)?"
    r"(?![A-Za-z0-9._-])",
    re.IGNORECASE,
)

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_SECTION_FLOOR = 1
MAX_SECTION_CEILING = 512
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MIN_TEXT_LEN_FLOOR = 8
MIN_TEXT_LEN_CEILING = 256
MIN_ABSTRACTION_IMPLS_FLOOR = 2
MIN_ABSTRACTION_IMPLS_CEILING = 100
MAX_TEXT_LEN = 512

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_skip_lower_rung_search",
    "allow_single_impl_abstraction_pass",
    "allow_expired_shortcut_pass",
    "allow_cut_non_cuttable",
    "allow_missing_add_when",
    "allow_new_dependency",
    "allow_unsealed_record",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_skip_lower_rung_search": False,
    "allow_single_impl_abstraction_pass": False,
    "allow_expired_shortcut_pass": False,
    "allow_cut_non_cuttable": False,
    "allow_missing_add_when": False,
    "allow_new_dependency": False,
    "allow_unsealed_record": False,
    "skip_verification": False,
    "trust_label": False,
    "max_changes": 128,
    "max_shortcuts": 128,
    "max_skipped_items": 128,
    "max_record_age_seconds": 86_400,
    "min_text_len": 12,
    "min_abstraction_impls": 2,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_EVIDENCE_REF_KEYS: frozenset[str] = frozenset({"rung", "ref_name", "outcome"})

REQUIRED_CHANGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "change_id",
        "run_id",
        "target_component",
        "ladder_rung",
        "searched_rungs",
        "evidence_refs",
        "evidence_digest",
        "creates_new_abstraction",
        "implementation_count",
        "adds_new_dependency",
        "lines_added",
        "cuts_non_cuttable",
        "claimed_minimal",
        "recorded_at_utc",
        "change_seal",
    }
)
ALLOWED_CHANGE_KEYS: frozenset[str] = REQUIRED_CHANGE_KEYS | frozenset({"declared_label"})

REQUIRED_SHORTCUT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "shortcut_id",
        "run_id",
        "change_id",
        "description",
        "ceiling_metric",
        "ceiling_value",
        "current_value",
        "upgrade_trigger",
        "review_due_utc",
        "evidence_digest",
        "recorded_at_utc",
        "shortcut_seal",
    }
)
ALLOWED_SHORTCUT_KEYS: frozenset[str] = REQUIRED_SHORTCUT_KEYS | frozenset({"declared_label"})

REQUIRED_SKIPPED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "skipped_id",
        "run_id",
        "change_id",
        "item_category",
        "item_label",
        "reason",
        "add_when",
        "recorded_at_utc",
        "skipped_seal",
    }
)
ALLOWED_SKIPPED_KEYS: frozenset[str] = REQUIRED_SKIPPED_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "change_record_count",
        "unique_change_count",
        "duplicate_change_count",
        "declared_total_changes",
        "minimal_verified_change_count",
        "single_impl_abstraction_count",
        "abstraction_flag_contradiction_count",
        "rung_line_bound_exceeded_count",
        "incomplete_search_change_count",
        "unknown_rung_change_count",
        "shortcut_record_count",
        "active_shortcut_count",
        "expired_shortcut_count",
        "unknown_shortcut_count",
        "duplicate_shortcut_count",
        "skipped_item_count",
        "missing_add_when_count",
        "non_cuttable_skip_count",
        "unknown_skipped_category_count",
        "duplicate_skipped_count",
        "new_dependency_change_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_CHANGE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "change_id",
        "target_component",
        "ladder_rung",
        "rung_known",
        "search_complete",
        "evidence_digest_present",
        "creates_new_abstraction",
        "implementation_count",
        "single_impl_abstraction_flagged",
        "abstraction_flag_contradiction",
        "adds_new_dependency",
        "lines_added",
        "rung_line_bound_exceeded",
        "cuts_non_cuttable",
        "minimal_verified",
        "absence_claimable",
    }
)

REQUIRED_SHORTCUT_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "shortcut_id",
        "change_id",
        "ceiling_metric",
        "ceiling_value",
        "current_value",
        "review_due_utc",
        "trigger_state",
        "evidence_digest_present",
        "absence_claimable",
    }
)

REQUIRED_SKIPPED_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "skipped_id",
        "change_id",
        "item_category",
        "is_non_cuttable",
        "category_known",
        "add_when_valid",
        "reason_valid",
        "absence_claimable",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "change_audits",
        "shortcut_audits",
        "skipped_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_changes",
        "refusals",
        "reasons",
        "contradictions",
        "caveats",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "offline_records_only",
        "manifest_parsed_never_executed",
        "live_scanner_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class ReuseLadderFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ReuseLadderFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise ReuseLadderFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise ReuseLadderFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise ReuseLadderFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except ReuseLadderFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise ReuseLadderFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_whole_scope(scope: str | None) -> bool:
    if scope is None:
        return False
    return _norm_key(scope) in WHOLE_SCOPE_TOKENS or is_fleet_whole_scope(scope)


def _is_placeholder_text(text: str | None) -> bool:
    if text is None:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    return _norm_key(stripped) in PLACEHOLDER_TEXT_TOKENS


def _is_substantive_text(text: str | None, *, min_len: int) -> bool:
    if _is_placeholder_text(text):
        return False
    assert text is not None
    stripped = text.strip()
    if len(stripped) < min_len:
        return False
    alpha_chars = [ch.lower() for ch in stripped if ch.isascii() and ch.isalpha()]
    if len(alpha_chars) < 4:
        return False
    alnum = re.sub(r"[^a-zA-Z0-9]", "", stripped).lower()
    if len(set(alnum)) < 3 or len(set(alpha_chars)) < 4:
        return False
    if len(alnum) >= 8 and any(
        alnum == alnum[:p] * (len(alnum) // p) for p in range(1, len(alnum) // 2 + 1) if len(alnum) % p == 0
    ):
        return False
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stripped.lower()) if tok]
    if not tokens or any(tok in DEGENERATE_WORD_TOKENS for tok in tokens):
        return False
    for tok in tokens:
        if len(tok) >= 4 and len(set(tok)) <= 1:
            return False
        if re.search(r"(.)\1{3,}", tok):
            return False
    if len(tokens) >= 2:
        unique_tokens = set(tokens)
        if len(unique_tokens) == 1:
            return False
        if len(tokens) >= 3 and len(unique_tokens) * 2 < len(tokens):
            return False
        if len(tokens) >= 4 and max(tokens.count(t) for t in unique_tokens) * 2 >= len(tokens):
            return False
        if all(len(set(t)) <= 2 for t in tokens):
            return False
        if sum(len(t) for t in tokens) >= 12 and not any(ch in "aeiouy" for ch in alpha_chars):
            return False
    return True


def _is_degenerate_sha256(digest: str | None) -> bool:
    if digest is None or not _SHA256_DIGEST_RX.match(digest):
        return True
    hx = digest.split(":", 1)[1]
    if len(set(hx)) < 4:
        return True
    if any(hx == hx[:p] * (64 // p) for p in (1, 2, 4, 8)):
        return True
    return False


def _is_valid_ipv6_token(token: str) -> bool:
    if ":" not in token or len(token) < 2 or re.fullmatch(r"\d{2}:\d{2}:\d{2}", token):
        return False
    try:
        return isinstance(ipaddress.ip_address(token), ipaddress.IPv6Address)
    except ValueError:
        return False


def redact_identifiers(text: str, *, include_bare_hostnames: bool = False) -> tuple[str, list[str]]:
    """Mask identifier shapes in a string; returns ``(redacted_text, matched_kinds)``."""
    if not isinstance(text, str) or not text:
        return text, []
    stripped = text.strip()
    if _OWN_SEAL_RX.match(stripped) or _MASKED_ID_TAG_RX.match(stripped):
        return text, []
    out = text
    hits: list[str] = []
    for kind, rx in _IDENTIFIER_PATTERNS:
        if kind == "ipv6":
            found_v6 = False

            def _sub_v6(m: re.Match[str]) -> str:
                nonlocal found_v6
                tok = m.group(0)
                if _is_valid_ipv6_token(tok):
                    found_v6 = True
                    return "[MASKED_IDENTIFIER:ipv6]"
                return tok

            out = rx.sub(_sub_v6, out)
            if found_v6:
                hits.append("ipv6")
            continue
        if rx.search(out):
            hits.append(kind)
            out = rx.sub(f"[MASKED_IDENTIFIER:{kind}]", out)
    if include_bare_hostnames and _BARE_HOSTNAME_RX.search(out):
        hits.append("bare_hostname")
        out = _BARE_HOSTNAME_RX.sub("[MASKED_IDENTIFIER:bare_hostname]", out)
    return out, sorted(set(hits))


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise ReuseLadderFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise ReuseLadderFailure("non_finite_constant", f"{field} must be finite strict int")
        raise ReuseLadderFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise ReuseLadderFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise ReuseLadderFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise ReuseLadderFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise ReuseLadderFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise ReuseLadderFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise ReuseLadderFailure("invalid_text", f"{field} must be bounded printable ASCII")
    if not allow_empty and not val.strip():
        raise ReuseLadderFailure("invalid_text", f"{field} cannot be blank/whitespace")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise ReuseLadderFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise ReuseLadderFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def _check_str_list(val: Any, field: str, *, max_items: int = 32) -> list[str]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise ReuseLadderFailure("type_error", f"{field} must be a sequence of strings")
    if len(val) > max_items:
        raise ReuseLadderFailure("out_of_bounds", f"{field} exceeds {max_items} items")
    return sorted({_check_clean_id(item, f"{field}[{idx}]") for idx, item in enumerate(val)})


def _check_evidence_refs(val: Any, field: str) -> list[dict[str, str]]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise ReuseLadderFailure("type_error", f"{field} must be a sequence of mappings")
    if len(val) > 32:
        raise ReuseLadderFailure("out_of_bounds", f"{field} exceeds 32 entries")
    out: list[dict[str, str]] = []
    for idx, raw in enumerate(val):
        if not isinstance(raw, Mapping):
            raise ReuseLadderFailure("type_error", f"{field}[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - REQUIRED_EVIDENCE_REF_KEYS)
        if unk:
            raise ReuseLadderFailure("unknown_key", f"Unknown key(s) in {field}[{idx}]: {unk}")
        miss = sorted(REQUIRED_EVIDENCE_REF_KEYS - set(raw.keys()))
        if miss:
            raise ReuseLadderFailure("missing_field", f"Missing key(s) in {field}[{idx}]: {miss}")
        rung = _check_clean_id(raw["rung"], f"{field}[{idx}].rung")
        ref_name = _check_opt_text(raw["ref_name"], f"{field}[{idx}].ref_name", max_len=160, allow_empty=True)
        outcome = _check_clean_id(raw["outcome"], f"{field}[{idx}].outcome")
        if outcome not in ALLOWED_EVIDENCE_OUTCOMES:
            raise ReuseLadderFailure("invalid_outcome", f"{field}[{idx}].outcome invalid: {outcome!r}")
        out.append({"rung": rung, "ref_name": ref_name or "", "outcome": outcome})
    out.sort(key=lambda r: (r["rung"], r["ref_name"], r["outcome"]))
    return out


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise ReuseLadderFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ReuseLadderFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise ReuseLadderFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise ReuseLadderFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise ReuseLadderFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise ReuseLadderFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise ReuseLadderFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise ReuseLadderFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_changes", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_shortcuts", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_skipped_items", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
        ("min_text_len", MIN_TEXT_LEN_FLOOR, MIN_TEXT_LEN_CEILING),
        ("min_abstraction_impls", MIN_ABSTRACTION_IMPLS_FLOOR, MIN_ABSTRACTION_IMPLS_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise ReuseLadderFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_change_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "change_seal"}
    return CHANGE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_shortcut_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "shortcut_seal"}
    return SHORTCUT_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_skipped_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "skipped_seal"}
    return SKIPPED_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_change_record(
    *,
    change_id: str,
    run_id: str,
    target_component: str,
    ladder_rung: str | None,
    searched_rungs: Sequence[str],
    evidence_refs: Sequence[Mapping[str, Any]],
    recorded_at_utc: str,
    evidence_digest: str | None = None,
    creates_new_abstraction: bool = False,
    implementation_count: int | None = None,
    adds_new_dependency: bool = False,
    lines_added: int | None = None,
    cuts_non_cuttable: bool = False,
    claimed_minimal: bool | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "change.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CHANGE_SCHEMA,
        "change_id": _check_clean_id(change_id, "change.change_id"),
        "run_id": _check_clean_id(run_id, "change.run_id"),
        "target_component": _check_clean_id(target_component, "change.target_component"),
        "ladder_rung": _check_opt_clean_id(ladder_rung, "change.ladder_rung"),
        "searched_rungs": _check_str_list(searched_rungs, "change.searched_rungs"),
        "evidence_refs": _check_evidence_refs(evidence_refs, "change.evidence_refs"),
        "evidence_digest": _check_opt_sha256(evidence_digest, "change.evidence_digest"),
        "creates_new_abstraction": _require_strict_bool(creates_new_abstraction, "change.creates_new_abstraction"),
        "implementation_count": _check_opt_int(implementation_count, "change.implementation_count", lo=0, hi=1_000),
        "adds_new_dependency": _require_strict_bool(adds_new_dependency, "change.adds_new_dependency"),
        "lines_added": _check_opt_int(lines_added, "change.lines_added", lo=0, hi=100_000),
        "cuts_non_cuttable": _require_strict_bool(cuts_non_cuttable, "change.cuts_non_cuttable"),
        "claimed_minimal": None if claimed_minimal is None else _require_strict_bool(claimed_minimal, "change.claimed_minimal"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "change.declared_label", max_len=128),
    }
    rec["change_seal"] = compute_change_seal(rec)
    return rec


def build_shortcut_record(
    *,
    shortcut_id: str,
    run_id: str,
    change_id: str,
    description: str | None,
    ceiling_metric: str,
    ceiling_value: int,
    current_value: int | None,
    upgrade_trigger: str | None,
    review_due_utc: str | None,
    recorded_at_utc: str,
    evidence_digest: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "shortcut.recorded_at_utc")
    if review_due_utc is not None:
        parse_iso_utc(review_due_utc, "shortcut.review_due_utc")
    rec: dict[str, Any] = {
        "schema": SHORTCUT_SCHEMA,
        "shortcut_id": _check_clean_id(shortcut_id, "shortcut.shortcut_id"),
        "run_id": _check_clean_id(run_id, "shortcut.run_id"),
        "change_id": _check_clean_id(change_id, "shortcut.change_id"),
        "description": _check_opt_text(description, "shortcut.description", allow_empty=True),
        "ceiling_metric": _check_clean_id(ceiling_metric, "shortcut.ceiling_metric"),
        "ceiling_value": _require_strict_int(ceiling_value, "shortcut.ceiling_value", lo=1, hi=1_000_000_000),
        "current_value": _check_opt_int(current_value, "shortcut.current_value", lo=0, hi=1_000_000_000),
        "upgrade_trigger": _check_opt_text(upgrade_trigger, "shortcut.upgrade_trigger", allow_empty=True),
        "review_due_utc": review_due_utc,
        "evidence_digest": _check_opt_sha256(evidence_digest, "shortcut.evidence_digest"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "shortcut.declared_label", max_len=128),
    }
    rec["shortcut_seal"] = compute_shortcut_seal(rec)
    return rec


def build_skipped_item_record(
    *,
    skipped_id: str,
    run_id: str,
    change_id: str,
    item_category: str,
    item_label: str | None,
    reason: str | None,
    add_when: str | None,
    recorded_at_utc: str,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "skipped.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SKIPPED_SCHEMA,
        "skipped_id": _check_clean_id(skipped_id, "skipped.skipped_id"),
        "run_id": _check_clean_id(run_id, "skipped.run_id"),
        "change_id": _check_clean_id(change_id, "skipped.change_id"),
        "item_category": _check_clean_id(item_category, "skipped.item_category"),
        "item_label": _check_opt_text(item_label, "skipped.item_label", allow_empty=True),
        "reason": _check_opt_text(reason, "skipped.reason", allow_empty=True),
        "add_when": _check_opt_text(add_when, "skipped.add_when", allow_empty=True),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "skipped.declared_label", max_len=128),
    }
    rec["skipped_seal"] = compute_skipped_seal(rec)
    return rec


def _normalize_changes(raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ReuseLadderFailure("type_error", "changes must be a sequence or null")
    if len(raw_list) > max_records:
        raise ReuseLadderFailure("out_of_bounds", f"changes exceeds max_changes={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ReuseLadderFailure("type_error", f"changes[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CHANGE_KEYS)
        if unk:
            raise ReuseLadderFailure("unknown_key", f"Unknown key(s) in changes[{idx}]: {unk}")
        miss = sorted(REQUIRED_CHANGE_KEYS - set(raw.keys()))
        if miss:
            raise ReuseLadderFailure("missing_field", f"Missing key(s) in changes[{idx}]: {miss}")
        if raw["schema"] != CHANGE_SCHEMA:
            raise ReuseLadderFailure("invalid_schema", f"changes[{idx}].schema must be {CHANGE_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"changes[{idx}].recorded_at_utc")
        seal = raw["change_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _CHANGE_SEAL_RX.match(seal):
                raise ReuseLadderFailure("invalid_change_seal", f"changes[{idx}].change_seal malformed")
            if compute_change_seal(raw) != seal:
                raise ReuseLadderFailure("forged_change_seal", f"changes[{idx}].change_seal mismatch")
        cm = raw["claimed_minimal"]
        if cm is not None:
            cm = _require_strict_bool(cm, f"changes[{idx}].claimed_minimal")
        out.append(
            {
                "change_id": _check_clean_id(raw["change_id"], f"changes[{idx}].change_id"),
                "run_id": _check_clean_id(raw["run_id"], f"changes[{idx}].run_id"),
                "target_component": _check_clean_id(raw["target_component"], f"changes[{idx}].target_component"),
                "ladder_rung": _check_opt_clean_id(raw["ladder_rung"], f"changes[{idx}].ladder_rung"),
                "searched_rungs": _check_str_list(raw["searched_rungs"], f"changes[{idx}].searched_rungs"),
                "evidence_refs": _check_evidence_refs(raw["evidence_refs"], f"changes[{idx}].evidence_refs"),
                "evidence_digest": _check_opt_sha256(raw["evidence_digest"], f"changes[{idx}].evidence_digest"),
                "creates_new_abstraction": _require_strict_bool(
                    raw["creates_new_abstraction"], f"changes[{idx}].creates_new_abstraction"
                ),
                "implementation_count": _check_opt_int(
                    raw["implementation_count"], f"changes[{idx}].implementation_count", lo=0, hi=1_000
                ),
                "adds_new_dependency": _require_strict_bool(
                    raw["adds_new_dependency"], f"changes[{idx}].adds_new_dependency"
                ),
                "lines_added": _check_opt_int(raw["lines_added"], f"changes[{idx}].lines_added", lo=0, hi=100_000),
                "cuts_non_cuttable": _require_strict_bool(raw["cuts_non_cuttable"], f"changes[{idx}].cuts_non_cuttable"),
                "claimed_minimal": cm,
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"changes[{idx}].declared_label", max_len=128),
                "change_seal": seal,
            }
        )
    out.sort(key=lambda c: (c["change_id"], c["target_component"]))
    return out, unsealed


def _normalize_shortcuts(raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ReuseLadderFailure("type_error", "shortcuts must be a sequence or null")
    if len(raw_list) > max_records:
        raise ReuseLadderFailure("out_of_bounds", f"shortcuts exceeds max_shortcuts={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ReuseLadderFailure("type_error", f"shortcuts[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SHORTCUT_KEYS)
        if unk:
            raise ReuseLadderFailure("unknown_key", f"Unknown key(s) in shortcuts[{idx}]: {unk}")
        miss = sorted(REQUIRED_SHORTCUT_KEYS - set(raw.keys()))
        if miss:
            raise ReuseLadderFailure("missing_field", f"Missing key(s) in shortcuts[{idx}]: {miss}")
        if raw["schema"] != SHORTCUT_SCHEMA:
            raise ReuseLadderFailure("invalid_schema", f"shortcuts[{idx}].schema must be {SHORTCUT_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"shortcuts[{idx}].recorded_at_utc")
        due = raw["review_due_utc"]
        if due is not None:
            parse_iso_utc(due, f"shortcuts[{idx}].review_due_utc")
        seal = raw["shortcut_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _SHORTCUT_SEAL_RX.match(seal):
                raise ReuseLadderFailure("invalid_shortcut_seal", f"shortcuts[{idx}].shortcut_seal malformed")
            if compute_shortcut_seal(raw) != seal:
                raise ReuseLadderFailure("forged_shortcut_seal", f"shortcuts[{idx}].shortcut_seal mismatch")
        out.append(
            {
                "shortcut_id": _check_clean_id(raw["shortcut_id"], f"shortcuts[{idx}].shortcut_id"),
                "run_id": _check_clean_id(raw["run_id"], f"shortcuts[{idx}].run_id"),
                "change_id": _check_clean_id(raw["change_id"], f"shortcuts[{idx}].change_id"),
                "description": _check_opt_text(raw["description"], f"shortcuts[{idx}].description", allow_empty=True),
                "ceiling_metric": _check_clean_id(raw["ceiling_metric"], f"shortcuts[{idx}].ceiling_metric"),
                "ceiling_value": _require_strict_int(
                    raw["ceiling_value"], f"shortcuts[{idx}].ceiling_value", lo=1, hi=1_000_000_000
                ),
                "current_value": _check_opt_int(
                    raw["current_value"], f"shortcuts[{idx}].current_value", lo=0, hi=1_000_000_000
                ),
                "upgrade_trigger": _check_opt_text(
                    raw["upgrade_trigger"], f"shortcuts[{idx}].upgrade_trigger", allow_empty=True
                ),
                "review_due_utc": due,
                "evidence_digest": _check_opt_sha256(raw["evidence_digest"], f"shortcuts[{idx}].evidence_digest"),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"shortcuts[{idx}].declared_label", max_len=128),
                "shortcut_seal": seal,
            }
        )
    out.sort(key=lambda s: (s["shortcut_id"], s["change_id"]))
    return out, unsealed


def _normalize_skipped(raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ReuseLadderFailure("type_error", "skipped_items must be a sequence or null")
    if len(raw_list) > max_records:
        raise ReuseLadderFailure("out_of_bounds", f"skipped_items exceeds max_skipped_items={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ReuseLadderFailure("type_error", f"skipped_items[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SKIPPED_KEYS)
        if unk:
            raise ReuseLadderFailure("unknown_key", f"Unknown key(s) in skipped_items[{idx}]: {unk}")
        miss = sorted(REQUIRED_SKIPPED_KEYS - set(raw.keys()))
        if miss:
            raise ReuseLadderFailure("missing_field", f"Missing key(s) in skipped_items[{idx}]: {miss}")
        if raw["schema"] != SKIPPED_SCHEMA:
            raise ReuseLadderFailure("invalid_schema", f"skipped_items[{idx}].schema must be {SKIPPED_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"skipped_items[{idx}].recorded_at_utc")
        seal = raw["skipped_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _SKIPPED_SEAL_RX.match(seal):
                raise ReuseLadderFailure("invalid_skipped_seal", f"skipped_items[{idx}].skipped_seal malformed")
            if compute_skipped_seal(raw) != seal:
                raise ReuseLadderFailure("forged_skipped_seal", f"skipped_items[{idx}].skipped_seal mismatch")
        out.append(
            {
                "skipped_id": _check_clean_id(raw["skipped_id"], f"skipped_items[{idx}].skipped_id"),
                "run_id": _check_clean_id(raw["run_id"], f"skipped_items[{idx}].run_id"),
                "change_id": _check_clean_id(raw["change_id"], f"skipped_items[{idx}].change_id"),
                "item_category": _check_clean_id(raw["item_category"], f"skipped_items[{idx}].item_category"),
                "item_label": _check_opt_text(raw["item_label"], f"skipped_items[{idx}].item_label", allow_empty=True),
                "reason": _check_opt_text(raw["reason"], f"skipped_items[{idx}].reason", allow_empty=True),
                "add_when": _check_opt_text(raw["add_when"], f"skipped_items[{idx}].add_when", allow_empty=True),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"skipped_items[{idx}].declared_label", max_len=128),
                "skipped_seal": seal,
            }
        )
    out.sort(key=lambda s: (s["skipped_id"], s["change_id"]))
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for top_field, bare in (("run_id", False), ("node_id", False), ("declared_label", True), ("declared_scope", True)):
        val = report.get(top_field)
        if isinstance(val, str):
            _, hits = redact_identifiers(val, include_bare_hostnames=bare)
            if hits:
                leaks.append(f"{top_field}:{','.join(hits)}")
    for ca in report.get("change_audits") or ():
        if isinstance(ca, Mapping):
            for field in ("change_id", "target_component"):
                val = ca.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"change_audits.{field}:{','.join(hits)}")
    for sa in report.get("shortcut_audits") or ():
        if isinstance(sa, Mapping):
            for field in ("shortcut_id", "change_id", "ceiling_metric"):
                val = sa.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"shortcut_audits.{field}:{','.join(hits)}")
    for ka in report.get("skipped_audits") or ():
        if isinstance(ka, Mapping):
            for field in ("skipped_id", "change_id", "item_category"):
                val = ka.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"skipped_audits.{field}:{','.join(hits)}")
    for list_field in ("contradictions", "caveats"):
        for item in report.get(list_field) or ():
            if isinstance(item, str):
                _, hits = redact_identifiers(item, include_bare_hostnames=True)
                if hits:
                    leaks.append(f"{list_field}:{','.join(hits)}")
    return leaks


def evaluate_reuse_ladder(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    changes: Sequence[Mapping[str, Any]] | None = None,
    shortcuts: Sequence[Mapping[str, Any]] | None = None,
    skipped_items: Sequence[Mapping[str, Any]] | None = None,
    declared_total_changes: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Audit change records against the reuse ladder, deferred shortcut triggers, skipped add-when notes, and non-cuttable floors."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)
    decl_total = _check_opt_int(declared_total_changes, "declared_total_changes", lo=0, hi=MAX_SECTION_CEILING)

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if eff_rid is not None:
        eff_rid, rid_h = redact_identifiers(eff_rid, include_bare_hostnames=False)
        if rid_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_run_id:{eff_rid}")
    if eff_node is not None:
        eff_node, nh = redact_identifiers(eff_node, include_bare_hostnames=False)
        if nh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_node_id:{eff_node}")
    if eff_lbl is not None:
        eff_lbl, lh = redact_identifiers(eff_lbl, include_bare_hostnames=True)
        if lh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_label:{eff_lbl}")
    if eff_scope is not None:
        eff_scope, sh = redact_identifiers(eff_scope, include_bare_hostnames=True)
        if sh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_scope:{eff_scope}")

    if surface is None:
        eff_surf: str | None = None
        reasons.append("missing_surface")
    else:
        s_clean = _check_clean_id(surface, "surface")
        if s_clean in DE_SCOPED_SURFACES:
            raise ReuseLadderFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise ReuseLadderFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise ReuseLadderFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    norm_changes, ch_unsealed = _normalize_changes(changes, max_records=eff_policy["max_changes"])
    norm_shortcuts, sh_unsealed = _normalize_shortcuts(shortcuts, max_records=eff_policy["max_shortcuts"])
    norm_skipped, sk_unsealed = _normalize_skipped(skipped_items, max_records=eff_policy["max_skipped_items"])

    unsealed_record_count = ch_unsealed + sh_unsealed + sk_unsealed
    if ch_unsealed:
        reasons.append("unsealed_change_record")
    if sh_unsealed:
        reasons.append("unsealed_shortcut_record")
    if sk_unsealed:
        reasons.append("unsealed_skipped_record")

    missing_gate_count = 0
    stale_record_count = 0
    future_record_count = 0
    duplicate_change_count = 0
    duplicate_shortcut_count = 0
    duplicate_skipped_count = 0
    is_stale = False

    def _check_freshness(ts_str: str | None, label: str) -> bool:
        nonlocal future_record_count, stale_record_count, is_stale, missing_gate_count
        if ts_str is None:
            missing_gate_count += 1
            reasons.append(f"missing_timestamp_{label}")
            return False
        dt = parse_iso_utc(ts_str, label)
        if as_of_dt is not None:
            if (dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_timestamp:{label}")
                return False
            if (as_of_dt - dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append(f"stale_record_{label}")
                return False
        return True

    # 1. Audit change records.
    seen_change_ids: set[str] = set()
    change_audits: list[dict[str, Any]] = []
    single_impl_abstraction_count = 0
    abstraction_flag_contradiction_count = 0
    rung_line_bound_exceeded_count = 0
    incomplete_search_change_count = 0
    unknown_rung_change_count = 0
    new_dependency_change_count = 0

    for c in norm_changes:
        cid = c["change_id"]
        red_cid, cid_h = redact_identifiers(cid, include_bare_hostnames=True)
        red_comp, comp_h = redact_identifiers(c["target_component"], include_bare_hostnames=True)
        _, dl_h = redact_identifiers(c["declared_label"] or "", include_bare_hostnames=True)
        ref_h: list[str] = []
        for er in c["evidence_refs"]:
            _, rh = redact_identifiers(er["ref_name"], include_bare_hostnames=True)
            ref_h.extend(rh)
        if cid_h or comp_h or dl_h or ref_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_change:{red_cid}")

        if cid in seen_change_ids:
            duplicate_change_count += 1
            refusals.append("duplicate_change_refused")
            contradictions.append(f"duplicate_change:{red_cid}")
            continue
        seen_change_ids.add(cid)

        ch_fresh = _check_freshness(c["recorded_at_utc"], f"change.{cid}")
        cross_run = eff_rid is not None and c["run_id"] != eff_rid
        if cross_run:
            refusals.append("cross_run_change_refused")
            contradictions.append(f"cross_run_change:{red_cid}")

        rung = c["ladder_rung"]
        rung_known = rung is not None and rung in RUNG_INDEX
        if not rung_known:
            unknown_rung_change_count += 1
            missing_gate_count += 1
            reasons.append("unknown_ladder_rung")
            contradictions.append(f"unknown_ladder_rung:{red_cid}:{rung}")

        dig = c["evidence_digest"]
        dig_deg = dig is not None and _is_degenerate_sha256(dig)
        dig_ok = dig is not None and not dig_deg
        if dig_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_change_digest:{red_cid}")
        elif not dig_ok:
            missing_gate_count += 1
            reasons.append("missing_change_evidence_digest")

        # Validate lower-rung search completeness.
        search_complete = False
        if rung_known:
            assert rung is not None
            k = RUNG_INDEX[rung]
            required_lower = set(LADDER_RUNGS[:k])
            searched_set = set(c["searched_rungs"])
            refs_by_rung: dict[str, list[dict[str, str]]] = {}
            for er in c["evidence_refs"]:
                refs_by_rung.setdefault(er["rung"], []).append(er)

            missing_lower = sorted(required_lower - searched_set)
            has_unknown_or_bad_ref = False
            for req_r in sorted(required_lower):
                r_refs = refs_by_rung.get(req_r, [])
                if not r_refs:
                    has_unknown_or_bad_ref = True
                else:
                    for er in r_refs:
                        if er["outcome"] == "unknown" or not _is_substantive_text(er["ref_name"], min_len=4):
                            has_unknown_or_bad_ref = True
            # Check the reached rung itself has a substantive evidence ref when rung > need_eliminated.
            if k > 0:
                reached_refs = refs_by_rung.get(rung, [])
                if not reached_refs or any(
                    er["outcome"] == "unknown" or not _is_substantive_text(er["ref_name"], min_len=4)
                    for er in reached_refs
                ):
                    has_unknown_or_bad_ref = True

            if not missing_lower and not has_unknown_or_bad_ref:
                search_complete = True
            else:
                incomplete_search_change_count += 1
                missing_gate_count += 1
                reasons.append("incomplete_lower_rung_search")
                if missing_lower:
                    contradictions.append(f"skipped_lower_rungs:{red_cid}:{','.join(missing_lower)}")
        else:
            incomplete_search_change_count += 1

        # Abstraction check: new abstraction with < min_abstraction_impls flagged!
        single_impl_flagged = False
        abstraction_flag_contradiction = False
        if c["creates_new_abstraction"]:
            if c["implementation_count"] is None:
                missing_gate_count += 1
                reasons.append("missing_abstraction_implementation_count")
            elif c["implementation_count"] < eff_policy["min_abstraction_impls"]:
                single_impl_flagged = True
                single_impl_abstraction_count += 1
                contradictions.append(
                    f"single_impl_abstraction:{red_cid}:impls={c['implementation_count']}"
                )
            if rung_known and rung != "minimum_new_code":
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"abstraction_claimed_lower_rung:{red_cid}:{rung}")
        elif c["implementation_count"] == 1:
            abstraction_flag_contradiction = True
            abstraction_flag_contradiction_count += 1
            msg = f"abstraction_flag_contradicts_impl_count:{red_cid}:impls=1"
            contradictions.append(msg)
            caveats.append(msg)

        if c["adds_new_dependency"]:
            new_dependency_change_count += 1
            refusals.append("new_dependency_refused")
            contradictions.append(f"new_dependency_added:{red_cid}")

        if c["cuts_non_cuttable"]:
            refusals.append("non_cuttable_rung_skipped_refused")
            contradictions.append(f"change_cuts_non_cuttable:{red_cid}")

        rung_line_bound_exceeded = False
        if rung_known:
            assert rung is not None
            max_lines = RUNG_MAX_LINES_ADDED[rung]
            if c["lines_added"] is None:
                missing_gate_count += 1
                reasons.append("missing_lines_added")
            elif c["lines_added"] > max_lines:
                rung_line_bound_exceeded = True
                rung_line_bound_exceeded_count += 1
                if rung == "one_line_change":
                    refusals.append("label_contradicts_shape_refused")
                    contradictions.append(f"one_line_change_exceeds_one_line:{red_cid}:{c['lines_added']}")
                elif rung == "need_eliminated":
                    refusals.append("label_contradicts_shape_refused")
                    contradictions.append(f"need_eliminated_adds_code:{red_cid}:{c['lines_added']}")
                else:
                    msg = f"lines_added_exceeds_rung_bound:{red_cid}:{rung}:{c['lines_added']}>{max_lines}"
                    contradictions.append(msg)
                    caveats.append(msg)

        minimal_verified = (
            rung_known
            and search_complete
            and dig_ok
            and c["lines_added"] is not None
            and not rung_line_bound_exceeded
            and not single_impl_flagged
            and not abstraction_flag_contradiction
            and not (c["creates_new_abstraction"] and c["implementation_count"] is None)
            and not c["adds_new_dependency"]
            and not c["cuts_non_cuttable"]
            and not cross_run
            and ch_fresh
            and c["change_seal"] is not None
        )
        if c["claimed_minimal"] is True and not minimal_verified:
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"claimed_minimal_contradicts_shape:{red_cid}")

        change_audits.append(
            {
                "change_id": red_cid,
                "target_component": red_comp,
                "ladder_rung": rung,
                "rung_known": rung_known,
                "search_complete": search_complete,
                "evidence_digest_present": dig_ok,
                "creates_new_abstraction": c["creates_new_abstraction"],
                "implementation_count": c["implementation_count"],
                "single_impl_abstraction_flagged": single_impl_flagged,
                "abstraction_flag_contradiction": abstraction_flag_contradiction,
                "adds_new_dependency": c["adds_new_dependency"],
                "lines_added": c["lines_added"],
                "rung_line_bound_exceeded": rung_line_bound_exceeded,
                "cuts_non_cuttable": c["cuts_non_cuttable"],
                "minimal_verified": minimal_verified,
                "absence_claimable": False,
            }
        )

    # 2. Audit deferred shortcuts ledger (ceiling + upgrade trigger; expired = partial).
    seen_shortcut_ids: set[str] = set()
    shortcut_audits: list[dict[str, Any]] = []
    active_shortcut_count = 0
    expired_shortcut_count = 0
    unknown_shortcut_count = 0

    for s in norm_shortcuts:
        sid = s["shortcut_id"]
        red_sid, sid_h = redact_identifiers(sid, include_bare_hostnames=True)
        red_cid, cid_h = redact_identifiers(s["change_id"], include_bare_hostnames=True)
        red_met, met_h = redact_identifiers(s["ceiling_metric"], include_bare_hostnames=True)
        _, d_h = redact_identifiers(s["description"] or "", include_bare_hostnames=True)
        _, u_h = redact_identifiers(s["upgrade_trigger"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(s["declared_label"] or "", include_bare_hostnames=True)
        if sid_h or cid_h or met_h or d_h or u_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_shortcut:{red_sid}")

        if sid in seen_shortcut_ids:
            duplicate_shortcut_count += 1
            refusals.append("duplicate_shortcut_refused")
            contradictions.append(f"duplicate_shortcut:{red_sid}")
            continue
        seen_shortcut_ids.add(sid)

        sh_fresh = _check_freshness(s["recorded_at_utc"], f"shortcut.{sid}")
        if eff_rid is not None and s["run_id"] != eff_rid:
            refusals.append("cross_run_shortcut_refused")
            contradictions.append(f"cross_run_shortcut:{red_sid}")
        if s["change_id"] not in seen_change_ids:
            missing_gate_count += 1
            reasons.append("shortcut_missing_change_binding")
            contradictions.append(f"shortcut_missing_change:{red_sid}:{red_cid}")

        desc_ok = _is_substantive_text(s["description"], min_len=eff_policy["min_text_len"])
        trig_ok = _is_substantive_text(s["upgrade_trigger"], min_len=eff_policy["min_text_len"])
        if not desc_ok or not trig_ok:
            refusals.append("degenerate_shortcut_text_refused")
            contradictions.append(f"degenerate_shortcut_text:{red_sid}")

        dig = s["evidence_digest"]
        dig_deg = dig is not None and _is_degenerate_sha256(dig)
        dig_ok = dig is not None and not dig_deg
        if dig_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_shortcut_digest:{red_sid}")

        due_dt = parse_iso_utc(s["review_due_utc"], f"shortcut.{sid}.review_due_utc") if s["review_due_utc"] else None
        if s["current_value"] is not None and s["current_value"] >= s["ceiling_value"]:
            trigger_state = "expired"
            contradictions.append(f"shortcut_ceiling_reached:{red_sid}:{s['current_value']}>={s['ceiling_value']}")
        elif due_dt is not None and as_of_dt is not None and as_of_dt >= due_dt:
            trigger_state = "expired"
            contradictions.append(f"shortcut_review_due_expired:{red_sid}:{s['review_due_utc']}")
        elif (
            s["current_value"] is None
            or due_dt is None
            or not dig_ok
            or not sh_fresh
            or s["shortcut_seal"] is None
        ):
            trigger_state = "unknown"
            missing_gate_count += 1
            reasons.append("shortcut_trigger_unknown")
        else:
            trigger_state = "within_ceiling"
            caveats.append(f"active_deferred_shortcut:{red_sid}")

        if trigger_state == "expired":
            expired_shortcut_count += 1
        elif trigger_state == "unknown":
            unknown_shortcut_count += 1
        else:
            active_shortcut_count += 1

        shortcut_audits.append(
            {
                "shortcut_id": red_sid,
                "change_id": red_cid,
                "ceiling_metric": red_met,
                "ceiling_value": s["ceiling_value"],
                "current_value": s["current_value"],
                "review_due_utc": s["review_due_utc"],
                "trigger_state": trigger_state,
                "evidence_digest_present": dig_ok,
                "absence_claimable": False,
            }
        )

    # 3. Audit skipped items (must carry add_when; validation/security/a11y never cuttable).
    seen_skipped_ids: set[str] = set()
    skipped_audits: list[dict[str, Any]] = []
    missing_add_when_count = 0
    non_cuttable_skip_count = 0
    unknown_skipped_category_count = 0
    cuttable_norm = {_norm_key(x) for x in CUTTABLE_CATEGORIES}
    non_cuttable_norm = {_norm_key(x) for x in NON_CUTTABLE_CATEGORIES}

    for k in norm_skipped:
        kid = k["skipped_id"]
        red_kid, kid_h = redact_identifiers(kid, include_bare_hostnames=True)
        red_cid, cid_h = redact_identifiers(k["change_id"], include_bare_hostnames=True)
        red_cat, cat_h = redact_identifiers(k["item_category"], include_bare_hostnames=True)
        _, lbl_h = redact_identifiers(k["item_label"] or "", include_bare_hostnames=True)
        _, rsn_h = redact_identifiers(k["reason"] or "", include_bare_hostnames=True)
        _, aw_h = redact_identifiers(k["add_when"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(k["declared_label"] or "", include_bare_hostnames=True)
        if kid_h or cid_h or cat_h or lbl_h or rsn_h or aw_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_skipped_item:{red_kid}")

        if kid in seen_skipped_ids:
            duplicate_skipped_count += 1
            refusals.append("duplicate_skipped_item_refused")
            contradictions.append(f"duplicate_skipped_item:{red_kid}")
            continue
        seen_skipped_ids.add(kid)

        _check_freshness(k["recorded_at_utc"], f"skipped.{kid}")
        if eff_rid is not None and k["run_id"] != eff_rid:
            refusals.append("cross_run_skipped_item_refused")
            contradictions.append(f"cross_run_skipped_item:{red_kid}")
        if k["change_id"] not in seen_change_ids:
            missing_gate_count += 1
            reasons.append("skipped_item_missing_change_binding")
            contradictions.append(f"skipped_item_missing_change:{red_kid}:{red_cid}")

        cat_norm = _norm_key(k["item_category"])
        is_non_cuttable = (
            cat_norm in non_cuttable_norm
            or bool(_NON_CUTTABLE_TEXT_RX.search(k["item_label"] or ""))
            or bool(_NON_CUTTABLE_TEXT_RX.search(k["item_category"]))
        )
        category_known = (not is_non_cuttable) and (cat_norm in cuttable_norm)
        if is_non_cuttable:
            non_cuttable_skip_count += 1
            refusals.append("non_cuttable_rung_skipped_refused")
            contradictions.append(f"non_cuttable_item_skipped:{red_kid}:{red_cat}")
        elif not category_known:
            unknown_skipped_category_count += 1
            missing_gate_count += 1
            reasons.append("unknown_skipped_category")
            contradictions.append(f"unknown_skipped_category:{red_kid}:{red_cat}")

        aw_valid = _is_substantive_text(k["add_when"], min_len=eff_policy["min_text_len"])
        rsn_valid = _is_substantive_text(k["reason"], min_len=eff_policy["min_text_len"])
        if not aw_valid:
            missing_add_when_count += 1
            refusals.append("missing_add_when_refused")
            contradictions.append(f"skipped_item_missing_add_when:{red_kid}")
        if not rsn_valid:
            refusals.append("degenerate_skipped_reason_refused")
            contradictions.append(f"skipped_item_weak_reason:{red_kid}")

        skipped_audits.append(
            {
                "skipped_id": red_kid,
                "change_id": red_cid,
                "item_category": red_cat,
                "is_non_cuttable": is_non_cuttable,
                "category_known": category_known,
                "add_when_valid": aw_valid,
                "reason_valid": rsn_valid,
                "absence_claimable": False,
            }
        )

    # 4. Denominator & completeness-shape checks.
    unique_change_count = len(change_audits)
    if not change_audits:
        missing_gate_count += 1
        reasons.append("missing_changes")

    if decl_total is not None:
        if decl_total == 0:
            reasons.append("declared_total_changes_zero")
            contradictions.append("declared_total_changes_zero")
        elif decl_total != unique_change_count:
            refusals.append(
                "subset_presented_whole_refused"
                if (_is_whole_scope(eff_scope) and unique_change_count < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_changes_mismatch:{decl_total}!={unique_change_count}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_changes")
        if _is_whole_scope(eff_scope):
            contradictions.append("whole_scope_missing_changes_denominator")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None

    if refusals_sorted:
        verdict = "blocked_ladder_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        for ca in change_audits:
            ca["minimal_verified"] = False
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or not change_audits
        or unknown_rung_change_count > 0
        or incomplete_search_change_count > 0
        or unknown_shortcut_count > 0
        or unknown_skipped_category_count > 0
        or decl_total is None
        or decl_total == 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif (
        expired_shortcut_count > 0
        or single_impl_abstraction_count > 0
        or rung_line_bound_exceeded_count > 0
        or abstraction_flag_contradiction_count > 0
    ):
        verdict = "partial_deferred_or_flagged"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "complete_minimal_verified"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    minimal_verified_count = sum(1 for ca in change_audits if ca["minimal_verified"])

    if eff_lbl is not None:
        nl = _norm_key(eff_lbl)
        if nl in FAVOURABLE_LABELS and verdict != "complete_minimal_verified":
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")

    denom = {
        "change_record_count": len(norm_changes),
        "unique_change_count": unique_change_count,
        "duplicate_change_count": duplicate_change_count,
        "declared_total_changes": decl_total if decl_total is not None else 0,
        "minimal_verified_change_count": minimal_verified_count,
        "single_impl_abstraction_count": single_impl_abstraction_count,
        "abstraction_flag_contradiction_count": abstraction_flag_contradiction_count,
        "rung_line_bound_exceeded_count": rung_line_bound_exceeded_count,
        "incomplete_search_change_count": incomplete_search_change_count,
        "unknown_rung_change_count": unknown_rung_change_count,
        "shortcut_record_count": len(norm_shortcuts),
        "active_shortcut_count": active_shortcut_count,
        "expired_shortcut_count": expired_shortcut_count,
        "unknown_shortcut_count": unknown_shortcut_count,
        "duplicate_shortcut_count": duplicate_shortcut_count,
        "skipped_item_count": len(skipped_audits),
        "missing_add_when_count": missing_add_when_count,
        "non_cuttable_skip_count": non_cuttable_skip_count,
        "unknown_skipped_category_count": unknown_skipped_category_count,
        "duplicate_skipped_count": duplicate_skipped_count,
        "new_dependency_change_count": new_dependency_change_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="reuse_ladder_audit",
        candidate_verdict=verdict,
        records={"changes": changes, "shortcuts": shortcuts, "skipped_items": skipped_items},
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
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "change_audits": change_audits,
        "shortcut_audits": shortcut_audits,
        "skipped_audits": skipped_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_changes": decl_total,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(LADDER_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_scanner_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise ReuseLadderFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unk:
        raise ReuseLadderFailure("unknown_key", f"Unknown key(s) in report: {unk}")
    miss = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if miss:
        raise ReuseLadderFailure("missing_report_fields", f"Evaluation report missing field(s): {miss}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise ReuseLadderFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "live_scanner_executed"):
        if report[must_false] is not False:
            raise ReuseLadderFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise ReuseLadderFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise ReuseLadderFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise ReuseLadderFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise ReuseLadderFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise ReuseLadderFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise ReuseLadderFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise ReuseLadderFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise ReuseLadderFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise ReuseLadderFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise ReuseLadderFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise ReuseLadderFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise ReuseLadderFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise ReuseLadderFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise ReuseLadderFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise ReuseLadderFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    ca_list = report["change_audits"]
    sa_list = report["shortcut_audits"]
    ka_list = report["skipped_audits"]
    if not all(isinstance(x, list) for x in (ca_list, sa_list, ka_list)):
        raise ReuseLadderFailure("type_error", "audit collections must be lists")

    c_min = c_sng = c_afc = c_rlb = c_inc = c_unk = c_dep = 0
    for ca in ca_list:
        if not isinstance(ca, Mapping) or set(ca.keys()) != REQUIRED_CHANGE_AUDIT_KEYS:
            raise ReuseLadderFailure("missing_report_fields", "change_audit missing/unknown keys")
        if ca["absence_claimable"] is not False:
            raise ReuseLadderFailure("invariant_violation", "change_audit.absence_claimable must be false")
        if ca["minimal_verified"] is True:
            c_min += 1
        if ca["single_impl_abstraction_flagged"] is True:
            c_sng += 1
        if ca["abstraction_flag_contradiction"] is True:
            c_afc += 1
        if ca["rung_line_bound_exceeded"] is True:
            c_rlb += 1
        if ca["search_complete"] is False:
            c_inc += 1
        if ca["rung_known"] is False:
            c_unk += 1
        if ca["adds_new_dependency"] is True:
            c_dep += 1

    s_act = s_exp = s_unk = 0
    for sa in sa_list:
        if not isinstance(sa, Mapping) or set(sa.keys()) != REQUIRED_SHORTCUT_AUDIT_KEYS:
            raise ReuseLadderFailure("missing_report_fields", "shortcut_audit missing/unknown keys")
        if sa["absence_claimable"] is not False:
            raise ReuseLadderFailure("invariant_violation", "shortcut_audit.absence_claimable must be false")
        ts = sa["trigger_state"]
        if ts == "within_ceiling":
            s_act += 1
        elif ts == "expired":
            s_exp += 1
        elif ts == "unknown":
            s_unk += 1
        else:
            raise ReuseLadderFailure("invalid_state", f"Invalid trigger_state: {ts!r}")

    k_maw = k_nc = k_unk = 0
    for ka in ka_list:
        if not isinstance(ka, Mapping) or set(ka.keys()) != REQUIRED_SKIPPED_AUDIT_KEYS:
            raise ReuseLadderFailure("missing_report_fields", "skipped_audit missing/unknown keys")
        if ka["absence_claimable"] is not False:
            raise ReuseLadderFailure("invariant_violation", "skipped_audit.absence_claimable must be false")
        if ka["add_when_valid"] is False:
            k_maw += 1
        if ka["is_non_cuttable"] is True:
            k_nc += 1
        elif ka["category_known"] is False:
            k_unk += 1

    if len(ca_list) != denom["unique_change_count"]:
        raise ReuseLadderFailure("rederivation_mismatch", "change_audits disagrees with unique_change_count")
    if denom["unique_change_count"] + denom["duplicate_change_count"] != denom["change_record_count"]:
        raise ReuseLadderFailure("rederivation_mismatch", "change_record_count disagrees with unique + duplicate")
    if (c_min, c_sng, c_afc, c_rlb, c_inc, c_unk, c_dep) != (
        denom["minimal_verified_change_count"],
        denom["single_impl_abstraction_count"],
        denom["abstraction_flag_contradiction_count"],
        denom["rung_line_bound_exceeded_count"],
        denom["incomplete_search_change_count"],
        denom["unknown_rung_change_count"],
        denom["new_dependency_change_count"],
    ):
        raise ReuseLadderFailure("rederivation_mismatch", "change counts disagree with change_audits")
    if (s_act, s_exp, s_unk) != (
        denom["active_shortcut_count"],
        denom["expired_shortcut_count"],
        denom["unknown_shortcut_count"],
    ):
        raise ReuseLadderFailure("rederivation_mismatch", "shortcut counts disagree with shortcut_audits")
    if len(ka_list) != denom["skipped_item_count"] or (k_maw, k_nc, k_unk) != (
        denom["missing_add_when_count"],
        denom["non_cuttable_skip_count"],
        denom["unknown_skipped_category_count"],
    ):
        raise ReuseLadderFailure("rederivation_mismatch", "skipped_item counts disagree with skipped_audits")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise ReuseLadderFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    leaks = _scan_report_for_unmasked_identifiers(report)
    if leaks:
        raise ReuseLadderFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {leaks}")

    if verdict == "complete_minimal_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_changes"] is None
            or report["declared_total_changes"] <= 0
            or report["declared_total_changes"] != denom["unique_change_count"]
            or denom["minimal_verified_change_count"] != denom["unique_change_count"]
            or denom["single_impl_abstraction_count"] > 0
            or denom["abstraction_flag_contradiction_count"] > 0
            or denom["rung_line_bound_exceeded_count"] > 0
            or denom["incomplete_search_change_count"] > 0
            or denom["unknown_rung_change_count"] > 0
            or denom["expired_shortcut_count"] > 0
            or denom["unknown_shortcut_count"] > 0
            or denom["missing_add_when_count"] > 0
            or denom["non_cuttable_skip_count"] > 0
            or denom["unknown_skipped_category_count"] > 0
            or denom["new_dependency_change_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or not ca_list
        ):
            raise ReuseLadderFailure("rederivation_mismatch", "complete_minimal_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise ReuseLadderFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )
        if verdict == "partial_deferred_or_flagged":
            if (
                denom["expired_shortcut_count"]
                + denom["single_impl_abstraction_count"]
                + denom["rung_line_bound_exceeded_count"]
                + denom["abstraction_flag_contradiction_count"]
                <= 0
                or report["refusals"]
                or denom["unsealed_record_count"] > 0
                or denom["missing_gate_count"] > 0
                or denom["unknown_rung_change_count"] > 0
                or denom["incomplete_search_change_count"] > 0
                or denom["unknown_shortcut_count"] > 0
                or denom["unknown_skipped_category_count"] > 0
            ):
                raise ReuseLadderFailure("rederivation_mismatch", "partial_deferred_or_flagged invariants violated")
        if verdict == "blocked_ladder_violation":
            if denom["minimal_verified_change_count"] != 0 or any(ca["minimal_verified"] is True for ca in ca_list):
                raise ReuseLadderFailure(
                    "rederivation_mismatch", "blocked_ladder_violation cannot retain minimal_verified changes"
                )


def verify_reuse_ladder(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    changes: Sequence[Mapping[str, Any]] | None = None,
    shortcuts: Sequence[Mapping[str, Any]] | None = None,
    skipped_items: Sequence[Mapping[str, Any]] | None = None,
    declared_total_changes: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if changes is None and shortcuts is None and skipped_items is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise ReuseLadderFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_reuse_ladder(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        changes=changes,
        shortcuts=shortcuts,
        skipped_items=skipped_items,
        declared_total_changes=(
            declared_total_changes if declared_total_changes is not None else report["declared_total_changes"]
        ),
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise ReuseLadderFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise ReuseLadderFailure("type_error", "verify_source must be a mapping")
        v = verify_reuse_ladder(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_reuse_ladder_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples verbatim."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"reuse_ladder:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "rla_run_id", str(report["run_id"]))
    _add(subj, "rla_surface", str(report["surface"]))
    _add(subj, "rla_verdict", str(report["verdict"]))
    _add(subj, "rla_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "rla_partial", str(bool(report["partial"])).lower())
    _add(subj, "rla_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "rla_live_scanner_executed", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"rla_{k}", str(d[k]))
    for ca in report["change_audits"]:
        csj = f"{subj}:change:{ca['change_id']}"
        _add(csj, "rla_ladder_rung", "none" if ca["ladder_rung"] is None else str(ca["ladder_rung"]))
        _add(csj, "rla_search_complete", str(bool(ca["search_complete"])).lower())
        _add(csj, "rla_single_impl_flagged", str(bool(ca["single_impl_abstraction_flagged"])).lower())
        _add(csj, "rla_minimal_verified", str(bool(ca["minimal_verified"])).lower())
        _add(csj, "rla_change_absence_claimable", "false")
    for sa in report["shortcut_audits"]:
        ssj = f"{subj}:shortcut:{sa['shortcut_id']}"
        _add(ssj, "rla_trigger_state", str(sa["trigger_state"]))
        _add(ssj, "rla_shortcut_absence_claimable", "false")
    for ka in report["skipped_audits"]:
        ksj = f"{subj}:skipped:{ka['skipped_id']}"
        _add(ksj, "rla_is_non_cuttable", str(bool(ka["is_non_cuttable"])).lower())
        _add(ksj, "rla_add_when_valid", str(bool(ka["add_when_valid"])).lower())
        _add(ksj, "rla_skipped_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "rla_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "rla_contradiction", str(c))
    _add(subj, "rla_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "rla_export_verification", export_verification)
    _add(subj, "rla_absence_claimable", "false")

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
        "promotion_eligible": report["promotion_eligible"],
        "is_stale": report["is_stale"],
        "change_audits": list(report["change_audits"]),
        "shortcut_audits": list(report["shortcut_audits"]),
        "skipped_audits": list(report["skipped_audits"]),
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "live_scanner_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="portal_hub", verify_source=verify_source)
    proj["promotion_gate_passed"] = report["verdict"] == "complete_minimal_verified" and report["promotion_eligible"]
    proj["has_ladder_block"] = report["verdict"] == "blocked_ladder_violation"
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["safe_to_claim_minimal"] = report["verdict"] == "complete_minimal_verified" and not report["claim_blocked"]
    proj["must_disclose_shortcuts_or_flags"] = (
        report["denominator"]["expired_shortcut_count"] > 0
        or report["denominator"]["active_shortcut_count"] > 0
        or report["denominator"]["single_impl_abstraction_count"] > 0
        or report["denominator"]["skipped_item_count"] > 0
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["single_impl_abstraction_count"] = report["denominator"]["single_impl_abstraction_count"]
    proj["expired_shortcut_count"] = report["denominator"]["expired_shortcut_count"]
    proj["active_shortcut_count"] = report["denominator"]["active_shortcut_count"]
    proj["non_cuttable_skip_count"] = report["denominator"]["non_cuttable_skip_count"]
    proj["missing_add_when_count"] = report["denominator"]["missing_add_when_count"]
    proj["incomplete_search_change_count"] = report["denominator"]["incomplete_search_change_count"]
    return proj
