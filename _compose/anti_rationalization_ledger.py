"""Pure-stdlib anti-rationalization ledger and excuse rebuttal gate (Skills2 #1).

Original pure-stdlib implementation inspired by the *concept* of pairing every
skill workflow step with explicit rationalizations/excuses, rebuttals, and Red
Flags (``skills2-mining-2026-12-27.md`` #1; no code or text copied, no external
product adopted, no live agent hooks or streams executed; manifests parsed
strictly as inert JSON data and never executed):

- **Excuse registry records**: declare ``(skill_id, step_id, excuse_class,
  rebuttal_requirement, required_evidence_kinds, red_flag_patterns)``. A
  skipped-step claim must bind to a registered excuse class and carry
  non-degenerate rebuttal evidence and residual risk matching the required
  evidence kind (plus a non-degenerate SHA-256 digest when required).
- **Derived skip verdicts**:
  - ``declared_skip``: registered excuse + valid non-degenerate rebuttal
    evidence + valid residual risk + matching evidence kind (still blocks
    ``complete_verified`` and ``promotion_eligible``).
  - ``blocked_excuse_only``: excuse-only skip, missing/placeholder/degenerate
    rebuttal or residual risk, red-flag phrasing inside rebuttal/risk,
    missing required digest, or waiver-upgrade attempt.
  - ``unknown_excuse``: unlisted/unknown excuse class, missing registry
    binding, missing skip claim on a skipped step, unsealed, or stale claim.
- **Red-flag pattern naming**: built-in and registry-declared red-flag patterns
  are matched against excuse, rebuttal, and residual-risk texts and named
  explicitly in ``red_flag_hits``. A red-flag phrase inside rebuttal evidence
  or residual risk refuses the skip claim.
- **Waivers never upgrade**: ``waiver_claimed=true`` never upgrades a step
  verdict, overall ledger verdict, or ``promotion_eligible`` flag. An unknown
  excuse paired with a waiver claim refuses as ``blocked_rationalization``.
- **Full denominator**: ``required_step_count`` includes ALL required steps
  including completed, skipped (declared/blocked/unknown), and failed steps.
  Dropped skipped steps, duplicates, and subsets presented as whole/fleet are
  refused.
- **Policy floors**: unknown keys block at every level; ``null`` policy
  resolves strictly to bounded ``DEFAULT_POLICY``; strict types throughout
  (rejecting string-bools, bool-as-int, float/NaN/Infinity, negative/zero/huge
  bounds, invalid/future timestamps).
- **Unkeyed SHA-256 seals** (``arlpl:`` / ``arler:`` / ``arlst:`` / ``arlsc:`` /
  ``arlev:``) are tamper-evident checksums, not keyed cryptographic signatures.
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

from .record_binding_guard import (
    guard_surface_complete as _rbg_guard_surface_complete,
    sanitize_declared_label as _rbg_sanitize_declared_label,
)
from .scope_tokens import is_fleet_whole_scope

POLICY_SCHEMA = "anti_rationalization_ledger.policy/1"
REGISTRY_ENTRY_SCHEMA = "anti_rationalization_ledger.excuse_entry/1"
STEP_SCHEMA = "anti_rationalization_ledger.required_step/1"
SKIP_CLAIM_SCHEMA = "anti_rationalization_ledger.skip_claim/1"
EVALUATION_SCHEMA = "anti_rationalization_ledger.evaluation/1"
KG_TRIPLES_SCHEMA = "anti_rationalization_ledger.kg_triples/1"

POLICY_SEAL_PREFIX = "arlpl:"
REGISTRY_SEAL_PREFIX = "arler:"
STEP_SEAL_PREFIX = "arlst:"
CLAIM_SEAL_PREFIX = "arlsc:"
EVAL_SEAL_PREFIX = "arlev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_agent_transcript_stream",
    "live_skill_hook_interceptor",
    "live_pr_review_bot",
    "live_ci_gate_plugin",
)

VALID_STEP_STATUSES: frozenset[str] = frozenset({"completed", "skipped", "failed", "unknown"})
VALID_SKIP_VERDICTS: frozenset[str] = frozenset({"declared_skip", "blocked_excuse_only", "unknown_excuse"})
VERDICTS: frozenset[str] = frozenset(
    {
        "complete_verified",
        "partial_declared_skips",
        "unknown_incomplete",
        "blocked_rationalization",
    }
)

DEFAULT_EXCUSE_CLASSES: tuple[str, ...] = (
    "excuse_too_small_change",
    "excuse_already_tested_elsewhere",
    "excuse_time_pressure_defer",
    "excuse_obvious_fix",
    "excuse_legacy_code_untouched",
    "excuse_environment_unavailable",
)

BUILT_IN_RED_FLAG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "skip_for_now",
        re.compile(
            r"(?:(?<![a-z0-9])skip[\s_-]*for[\s_-]*now(?![a-z0-9])"
            r"|(?<![a-z0-9])defer[\s_-]*(?:for[\s_-]*now|later|next)(?![a-z0-9])"
            r"|(?<![a-z0-9])follow[\s_-]*up(?![a-z0-9])"
            r"|(?<![a-z0-9])fix[\s_-]*later(?![a-z0-9])"
            r"|\b(?:skip|defer|later|follow[- ]?up)\b.{0,32}\b(?:for now|next time|separate pr|todo|later)\b"
            r"|\bwill\s+(?:fix|add|test|check|handle)\s+later\b)",
            re.IGNORECASE,
        ),
    ),
    ("probably_fine", re.compile(r"\b(?:probably|should be|likely|almost certainly)\s+(?:fine|safe|ok|okay|good|working)\b", re.IGNORECASE)),
    (
        "looks_good_to_me",
        re.compile(
            r"\b(?:looks?\s+good\s+to\s+me|lgtm|good\s+enough|seems?\s+fine|fine\s+by\s+me|works?\s+for\s+me|ship\s+it)\b"
            r"|(?<![a-z0-9])shipit(?![a-z0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "tested_on_my_machine",
        re.compile(
            r"\b(?:tested\s+on\s+my\s+machine|works?\s+on\s+my\s+machine|ran\s+locally\s+once|passed\s+on\s+my\s+laptop|worked\s+for\s+me)\b"
            r"|(?<![a-z0-9])womm(?![a-z0-9])",
            re.IGNORECASE,
        ),
    ),
    ("too_simple", re.compile(r"\b(?:too simple|trivial|obvious|one[- ]liner|no risk|zero risk)\b", re.IGNORECASE)),
    ("already_covered", re.compile(r"\b(?:already covered|covered elsewhere|already tested|tested elsewhere|mental(?:ly)?\s+verified|eyeballed)\b", re.IGNORECASE)),
    ("out_of_time", re.compile(r"\b(?:no time|rushing|deadline|quick hack|just ship)\b", re.IGNORECASE)),
    ("trust_me", re.compile(r"\b(?:trust me|guaranteed|impossible to fail|never breaks)\b", re.IGNORECASE)),
    ("blanket_waiver", re.compile(r"\b(?:waived|auto[- ]?approved|grandfathered|exempt)\b", re.IGNORECASE)),
)

ALLOWED_EVIDENCE_KINDS: frozenset[str] = frozenset(
    {
        "artifact_digest",
        "test_report_digest",
        "log_excerpt_digest",
        "fixture_replay_digest",
        "schema_diff_digest",
        "command_output_digest",
        "review_record_digest",
        "build_receipt_digest",
    }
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
        "complete",
        "verified",
        "clean",
        "safe",
        "waived",
        "exempt",
        "approved",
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
        "allsteps",
        "allskills",
        "allrequired",
        "catalog",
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

LEDGER_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (arlpl:/arler:/arlst:/arlsc:/arlev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Excuse registry entries, required-step statuses, skip claims, rebuttal evidence, and residual-risk notes are offline provenance claims, not live runtime execution attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, audit, projection, and KG triple; unknown is never safe, absent, unrestricted, or complete.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_agent_transcript_stream, live_skill_hook_interceptor, live_pr_review_bot, and live_ci_gate_plugin are de-scoped pending a separate bounds decision.",
    "Concept inspired by pairing skill workflow steps with excuses, rebuttals, and red flags; no external code or text is copied and no external product is adopted.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator consistency against per-step and per-claim audits, policy bounds, and verdict invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs or omitted raw records cannot be distinguished without source records (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, common bare hostnames with host-prefix and digits, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in skill IDs, step IDs, excuse texts, rebuttal evidence, residual risk, or labels (including run declared_label) are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections. Arbitrary single-word private hostnames without common prefixes/digits remain a heuristic residual.",
    "Excluded optional steps (required=false) are always counted (excluded_optional_step_count) and caveated; any non-completed, unsealed, stale, or cross-run optional step blocks complete_verified and promotion_eligible so caller-defined denominators cannot hide failed/skipped/unknown steps.",
    "Registry entries cannot set a bar below policy floors: placeholder rebuttal_requirement, non-allowlisted evidence kinds, requires_evidence_digest=false, or empty/placeholder red_flag_patterns are refused (registry_below_policy_floor_refused); red flags in excuse_text block claims (red_flag_in_excuse_refused), not merely named.",
    "Waivers never upgrade a step verdict, overall verdict, or promotion_eligible flag; max_registry_entries, max_required_steps, and max_skip_claims are bounded to [1, 512], max_record_age_seconds to [60, 604800], min_rebuttal_evidence_len and min_residual_risk_len to [4, 256]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^arlpl:[0-9a-f]{64}$")
_REGISTRY_SEAL_RX = re.compile(r"^arler:[0-9a-f]{64}$")
_STEP_SEAL_RX = re.compile(r"^arlst:[0-9a-f]{64}$")
_CLAIM_SEAL_RX = re.compile(r"^arlsc:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^arlev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:arlpl|arler|arlst|arlsc|arlev|sha256):[0-9a-f]{64}$")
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
            r"|xyz|app|me|info|biz|site|online|tech|prod|staging|test|box|host|node|vm|srv|home|lab|edge|int|priv|mgmt"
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
MIN_TEXT_LEN_FLOOR = 4
MIN_TEXT_LEN_CEILING = 256
MAX_TEXT_LEN = 512

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_excuse_only_skip",
    "allow_unknown_excuse_as_waiver",
    "allow_waiver_upgrade",
    "allow_dropped_skipped_step",
    "allow_unsealed_record",
    "allow_missing_rebuttal_evidence",
    "allow_missing_residual_risk",
    "allow_red_flag_suppression",
    "allow_registry_skip_evidence_digest",
    "skip_registry_binding",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_excuse_only_skip": False,
    "allow_unknown_excuse_as_waiver": False,
    "allow_waiver_upgrade": False,
    "allow_dropped_skipped_step": False,
    "allow_unsealed_record": False,
    "allow_missing_rebuttal_evidence": False,
    "allow_missing_residual_risk": False,
    "allow_red_flag_suppression": False,
    "allow_registry_skip_evidence_digest": False,
    "skip_registry_binding": False,
    "skip_verification": False,
    "trust_label": False,
    "max_registry_entries": 128,
    "max_required_steps": 128,
    "max_skip_claims": 128,
    "max_record_age_seconds": 86_400,
    "min_rebuttal_evidence_len": 8,
    "min_residual_risk_len": 8,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_REGISTRY_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "entry_id",
        "skill_id",
        "step_id",
        "excuse_class",
        "rebuttal_requirement",
        "required_evidence_kinds",
        "requires_evidence_digest",
        "red_flag_patterns",
        "recorded_at_utc",
        "entry_seal",
    }
)
ALLOWED_REGISTRY_ENTRY_KEYS: frozenset[str] = REQUIRED_REGISTRY_ENTRY_KEYS | frozenset({"declared_label"})

REQUIRED_STEP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "step_record_id",
        "run_id",
        "skill_id",
        "step_id",
        "required",
        "status",
        "evidence_digest",
        "recorded_at_utc",
        "step_seal",
    }
)
ALLOWED_STEP_KEYS: frozenset[str] = REQUIRED_STEP_KEYS | frozenset({"declared_label"})

REQUIRED_SKIP_CLAIM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "claim_id",
        "run_id",
        "skill_id",
        "step_id",
        "excuse_class",
        "excuse_text",
        "rebuttal_evidence",
        "rebuttal_evidence_digest",
        "evidence_kind",
        "residual_risk",
        "waiver_claimed",
        "waiver_ref",
        "claimed_verdict",
        "recorded_at_utc",
        "claim_seal",
    }
)
ALLOWED_SKIP_CLAIM_KEYS: frozenset[str] = REQUIRED_SKIP_CLAIM_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "registry_entry_count",
        "duplicate_registry_entry_count",
        "step_record_count",
        "unique_required_step_count",
        "duplicate_step_record_count",
        "excluded_optional_step_count",
        "excluded_optional_non_completed_count",
        "declared_total_required_steps",
        "completed_step_count",
        "declared_skip_count",
        "blocked_skip_count",
        "unknown_skip_count",
        "failed_step_count",
        "skip_claim_record_count",
        "duplicate_skip_claim_count",
        "waiver_claim_count",
        "red_flag_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_STEP_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "step_record_id",
        "skill_id",
        "step_id",
        "declared_status",
        "step_status",
        "skip_verdict",
        "excuse_class",
        "evidence_kind",
        "evidence_digest_present",
        "waiver_claimed",
        "red_flag_hits",
        "absence_claimable",
    }
)

REQUIRED_CLAIM_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "claim_id",
        "skill_id",
        "step_id",
        "excuse_class",
        "registry_entry_id",
        "skip_verdict",
        "rebuttal_evidence_valid",
        "residual_risk_valid",
        "evidence_kind",
        "evidence_digest_present",
        "waiver_claimed",
        "waiver_upgraded",
        "red_flag_hits",
        "red_flag_in_rebuttal_or_risk",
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
        "step_audits",
        "claim_audits",
        "denominator",
        "red_flag_hits",
        "declared_label",
        "declared_scope",
        "declared_total_required_steps",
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
        "live_hooks_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class AntiRationalizationFailure(ValueError):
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
            raise AntiRationalizationFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise AntiRationalizationFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise AntiRationalizationFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise AntiRationalizationFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except AntiRationalizationFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise AntiRationalizationFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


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
    if len(set(alnum)) < 3:
        return False
    if len(set(alpha_chars)) < 4:
        return False
    if len(alnum) >= 8 and any(
        alnum == alnum[:p] * (len(alnum) // p) for p in range(1, len(alnum) // 2 + 1) if len(alnum) % p == 0
    ):
        return False
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stripped.lower()) if tok]
    if not tokens:
        return False
    if any(tok in DEGENERATE_WORD_TOKENS for tok in tokens):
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
        if len(tokens) >= 4:
            max_freq = max(tokens.count(t) for t in unique_tokens)
            if max_freq * 2 >= len(tokens):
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
        raise AntiRationalizationFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise AntiRationalizationFailure("non_finite_constant", f"{field} must be finite strict int")
        raise AntiRationalizationFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise AntiRationalizationFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise AntiRationalizationFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = MAX_SECTION_CEILING) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise AntiRationalizationFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise AntiRationalizationFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise AntiRationalizationFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise AntiRationalizationFailure("invalid_text", f"{field} must be bounded printable ASCII")
    if not allow_empty and not val.strip():
        raise AntiRationalizationFailure("invalid_text", f"{field} cannot be blank/whitespace")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise AntiRationalizationFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise AntiRationalizationFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def _check_str_list(val: Any, field: str, *, max_items: int = 32, clean_ids: bool = False) -> list[str]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise AntiRationalizationFailure("type_error", f"{field} must be a sequence of strings")
    if len(val) > max_items:
        raise AntiRationalizationFailure("out_of_bounds", f"{field} exceeds {max_items} items")
    out: list[str] = []
    for idx, item in enumerate(val):
        if clean_ids:
            out.append(_check_clean_id(item, f"{field}[{idx}]"))
        else:
            txt = _check_opt_text(item, f"{field}[{idx}]", max_len=128)
            if txt is None:
                raise AntiRationalizationFailure("type_error", f"{field}[{idx}] cannot be null")
            out.append(txt)
    return sorted(set(out))


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise AntiRationalizationFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise AntiRationalizationFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise AntiRationalizationFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise AntiRationalizationFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise AntiRationalizationFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise AntiRationalizationFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise AntiRationalizationFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise AntiRationalizationFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_registry_entries", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_required_steps", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_skip_claims", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
        ("min_rebuttal_evidence_len", MIN_TEXT_LEN_FLOOR, MIN_TEXT_LEN_CEILING),
        ("min_residual_risk_len", MIN_TEXT_LEN_FLOOR, MIN_TEXT_LEN_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise AntiRationalizationFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_registry_entry_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "entry_seal"}
    return REGISTRY_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_step_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "step_seal"}
    return STEP_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_skip_claim_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "claim_seal"}
    return CLAIM_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def detect_red_flags(text: str | None, *, extra_phrases: Sequence[str] = ()) -> list[str]:
    """Return sorted list of named red-flag patterns matched in ``text``."""
    if not isinstance(text, str) or not text.strip():
        return []
    hits: set[str] = set()
    for name, rx in BUILT_IN_RED_FLAG_PATTERNS:
        if rx.search(text):
            hits.add(name)
    low = text.lower()
    for phrase in extra_phrases:
        p = phrase.strip().lower()
        if p and p in low:
            hits.add(f"registry_flag:{_norm_key(p) or 'pattern'}")
    return sorted(hits)


def build_excuse_registry_entry(
    *,
    entry_id: str,
    skill_id: str,
    step_id: str,
    excuse_class: str,
    rebuttal_requirement: str,
    required_evidence_kinds: Sequence[str],
    recorded_at_utc: str,
    requires_evidence_digest: bool = True,
    red_flag_patterns: Sequence[str] = (),
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "registry.recorded_at_utc")
    req_txt = _check_opt_text(rebuttal_requirement, "registry.rebuttal_requirement")
    if req_txt is None:
        raise AntiRationalizationFailure("missing_field", "registry.rebuttal_requirement cannot be null")
    rec: dict[str, Any] = {
        "schema": REGISTRY_ENTRY_SCHEMA,
        "entry_id": _check_clean_id(entry_id, "registry.entry_id"),
        "skill_id": _check_clean_id(skill_id, "registry.skill_id"),
        "step_id": _check_clean_id(step_id, "registry.step_id"),
        "excuse_class": _check_clean_id(excuse_class, "registry.excuse_class"),
        "rebuttal_requirement": req_txt,
        "required_evidence_kinds": _check_str_list(required_evidence_kinds, "registry.required_evidence_kinds", clean_ids=True),
        "requires_evidence_digest": _require_strict_bool(requires_evidence_digest, "registry.requires_evidence_digest"),
        "red_flag_patterns": _check_str_list(red_flag_patterns, "registry.red_flag_patterns", clean_ids=False),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "registry.declared_label", max_len=128),
    }
    rec["entry_seal"] = compute_registry_entry_seal(rec)
    return rec


def build_required_step_record(
    *,
    step_record_id: str,
    run_id: str,
    skill_id: str,
    step_id: str,
    required: bool,
    status: str | None,
    recorded_at_utc: str,
    evidence_digest: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "step.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": STEP_SCHEMA,
        "step_record_id": _check_clean_id(step_record_id, "step.step_record_id"),
        "run_id": _check_clean_id(run_id, "step.run_id"),
        "skill_id": _check_clean_id(skill_id, "step.skill_id"),
        "step_id": _check_clean_id(step_id, "step.step_id"),
        "required": _require_strict_bool(required, "step.required"),
        "status": _check_opt_text(status, "step.status", max_len=64, allow_empty=True),
        "evidence_digest": _check_opt_sha256(evidence_digest, "step.evidence_digest"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "step.declared_label", max_len=128),
    }
    rec["step_seal"] = compute_step_seal(rec)
    return rec


def build_skip_claim_record(
    *,
    claim_id: str,
    run_id: str,
    skill_id: str,
    step_id: str,
    excuse_class: str | None,
    recorded_at_utc: str,
    excuse_text: str | None = None,
    rebuttal_evidence: str | None = None,
    rebuttal_evidence_digest: str | None = None,
    evidence_kind: str | None = None,
    residual_risk: str | None = None,
    waiver_claimed: bool = False,
    waiver_ref: str | None = None,
    claimed_verdict: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "claim.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SKIP_CLAIM_SCHEMA,
        "claim_id": _check_clean_id(claim_id, "claim.claim_id"),
        "run_id": _check_clean_id(run_id, "claim.run_id"),
        "skill_id": _check_clean_id(skill_id, "claim.skill_id"),
        "step_id": _check_clean_id(step_id, "claim.step_id"),
        "excuse_class": _check_opt_clean_id(excuse_class, "claim.excuse_class"),
        "excuse_text": _check_opt_text(excuse_text, "claim.excuse_text", allow_empty=True),
        "rebuttal_evidence": _check_opt_text(rebuttal_evidence, "claim.rebuttal_evidence", allow_empty=True),
        "rebuttal_evidence_digest": _check_opt_sha256(rebuttal_evidence_digest, "claim.rebuttal_evidence_digest"),
        "evidence_kind": _check_opt_clean_id(evidence_kind, "claim.evidence_kind"),
        "residual_risk": _check_opt_text(residual_risk, "claim.residual_risk", allow_empty=True),
        "waiver_claimed": _require_strict_bool(waiver_claimed, "claim.waiver_claimed"),
        "waiver_ref": _check_opt_clean_id(waiver_ref, "claim.waiver_ref"),
        "claimed_verdict": _check_opt_text(claimed_verdict, "claim.claimed_verdict", max_len=64, allow_empty=True),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "claim.declared_label", max_len=128),
    }
    rec["claim_seal"] = compute_skip_claim_seal(rec)
    return rec


def _normalize_registry(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise AntiRationalizationFailure("type_error", "excuse_registry must be a sequence or null")
    if len(raw_list) > max_records:
        raise AntiRationalizationFailure("out_of_bounds", f"excuse_registry exceeds max_registry_entries={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise AntiRationalizationFailure("type_error", f"excuse_registry[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_REGISTRY_ENTRY_KEYS)
        if unk:
            raise AntiRationalizationFailure("unknown_key", f"Unknown key(s) in excuse_registry[{idx}]: {unk}")
        miss = sorted(REQUIRED_REGISTRY_ENTRY_KEYS - set(raw.keys()))
        if miss:
            raise AntiRationalizationFailure("missing_field", f"Missing key(s) in excuse_registry[{idx}]: {miss}")
        if raw["schema"] != REGISTRY_ENTRY_SCHEMA:
            raise AntiRationalizationFailure("invalid_schema", f"excuse_registry[{idx}].schema must be {REGISTRY_ENTRY_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"excuse_registry[{idx}].recorded_at_utc")
        seal = raw["entry_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _REGISTRY_SEAL_RX.match(seal):
                raise AntiRationalizationFailure("invalid_registry_seal", f"excuse_registry[{idx}].entry_seal malformed")
            if compute_registry_entry_seal(raw) != seal:
                raise AntiRationalizationFailure("forged_registry_seal", f"excuse_registry[{idx}].entry_seal mismatch")
        req_txt = _check_opt_text(raw["rebuttal_requirement"], f"excuse_registry[{idx}].rebuttal_requirement")
        if req_txt is None:
            raise AntiRationalizationFailure("missing_field", f"excuse_registry[{idx}].rebuttal_requirement cannot be null")
        out.append(
            {
                "entry_id": _check_clean_id(raw["entry_id"], f"excuse_registry[{idx}].entry_id"),
                "skill_id": _check_clean_id(raw["skill_id"], f"excuse_registry[{idx}].skill_id"),
                "step_id": _check_clean_id(raw["step_id"], f"excuse_registry[{idx}].step_id"),
                "excuse_class": _check_clean_id(raw["excuse_class"], f"excuse_registry[{idx}].excuse_class"),
                "rebuttal_requirement": req_txt,
                "required_evidence_kinds": _check_str_list(
                    raw["required_evidence_kinds"], f"excuse_registry[{idx}].required_evidence_kinds", clean_ids=True
                ),
                "requires_evidence_digest": _require_strict_bool(
                    raw["requires_evidence_digest"], f"excuse_registry[{idx}].requires_evidence_digest"
                ),
                "red_flag_patterns": _check_str_list(
                    raw["red_flag_patterns"], f"excuse_registry[{idx}].red_flag_patterns", clean_ids=False
                ),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"excuse_registry[{idx}].declared_label", max_len=128),
                "entry_seal": seal,
            }
        )
    out.sort(key=lambda r: (r["skill_id"], r["step_id"], r["excuse_class"], r["entry_id"]))
    return out, unsealed


def _normalize_steps(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise AntiRationalizationFailure("type_error", "required_steps must be a sequence or null")
    if len(raw_list) > max_records:
        raise AntiRationalizationFailure("out_of_bounds", f"required_steps exceeds max_required_steps={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise AntiRationalizationFailure("type_error", f"required_steps[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_STEP_KEYS)
        if unk:
            raise AntiRationalizationFailure("unknown_key", f"Unknown key(s) in required_steps[{idx}]: {unk}")
        miss = sorted(REQUIRED_STEP_KEYS - set(raw.keys()))
        if miss:
            raise AntiRationalizationFailure("missing_field", f"Missing key(s) in required_steps[{idx}]: {miss}")
        if raw["schema"] != STEP_SCHEMA:
            raise AntiRationalizationFailure("invalid_schema", f"required_steps[{idx}].schema must be {STEP_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"required_steps[{idx}].recorded_at_utc")
        seal = raw["step_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _STEP_SEAL_RX.match(seal):
                raise AntiRationalizationFailure("invalid_step_seal", f"required_steps[{idx}].step_seal malformed")
            if compute_step_seal(raw) != seal:
                raise AntiRationalizationFailure("forged_step_seal", f"required_steps[{idx}].step_seal mismatch")
        st_raw = _check_opt_text(raw["status"], f"required_steps[{idx}].status", max_len=64, allow_empty=True)
        out.append(
            {
                "step_record_id": _check_clean_id(raw["step_record_id"], f"required_steps[{idx}].step_record_id"),
                "run_id": _check_clean_id(raw["run_id"], f"required_steps[{idx}].run_id"),
                "skill_id": _check_clean_id(raw["skill_id"], f"required_steps[{idx}].skill_id"),
                "step_id": _check_clean_id(raw["step_id"], f"required_steps[{idx}].step_id"),
                "required": _require_strict_bool(raw["required"], f"required_steps[{idx}].required"),
                "status": st_raw if st_raw in VALID_STEP_STATUSES else "unknown",
                "raw_status": st_raw,
                "evidence_digest": _check_opt_sha256(raw["evidence_digest"], f"required_steps[{idx}].evidence_digest"),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"required_steps[{idx}].declared_label", max_len=128),
                "step_seal": seal,
            }
        )
    out.sort(key=lambda s: (s["skill_id"], s["step_id"], s["step_record_id"]))
    return out, unsealed


def _normalize_claims(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise AntiRationalizationFailure("type_error", "skip_claims must be a sequence or null")
    if len(raw_list) > max_records:
        raise AntiRationalizationFailure("out_of_bounds", f"skip_claims exceeds max_skip_claims={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise AntiRationalizationFailure("type_error", f"skip_claims[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SKIP_CLAIM_KEYS)
        if unk:
            raise AntiRationalizationFailure("unknown_key", f"Unknown key(s) in skip_claims[{idx}]: {unk}")
        miss = sorted(REQUIRED_SKIP_CLAIM_KEYS - set(raw.keys()))
        if miss:
            raise AntiRationalizationFailure("missing_field", f"Missing key(s) in skip_claims[{idx}]: {miss}")
        if raw["schema"] != SKIP_CLAIM_SCHEMA:
            raise AntiRationalizationFailure("invalid_schema", f"skip_claims[{idx}].schema must be {SKIP_CLAIM_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"skip_claims[{idx}].recorded_at_utc")
        seal = raw["claim_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _CLAIM_SEAL_RX.match(seal):
                raise AntiRationalizationFailure("invalid_claim_seal", f"skip_claims[{idx}].claim_seal malformed")
            if compute_skip_claim_seal(raw) != seal:
                raise AntiRationalizationFailure("forged_claim_seal", f"skip_claims[{idx}].claim_seal mismatch")
        out.append(
            {
                "claim_id": _check_clean_id(raw["claim_id"], f"skip_claims[{idx}].claim_id"),
                "run_id": _check_clean_id(raw["run_id"], f"skip_claims[{idx}].run_id"),
                "skill_id": _check_clean_id(raw["skill_id"], f"skip_claims[{idx}].skill_id"),
                "step_id": _check_clean_id(raw["step_id"], f"skip_claims[{idx}].step_id"),
                "excuse_class": _check_opt_clean_id(raw["excuse_class"], f"skip_claims[{idx}].excuse_class"),
                "excuse_text": _check_opt_text(raw["excuse_text"], f"skip_claims[{idx}].excuse_text", allow_empty=True),
                "rebuttal_evidence": _check_opt_text(
                    raw["rebuttal_evidence"], f"skip_claims[{idx}].rebuttal_evidence", allow_empty=True
                ),
                "rebuttal_evidence_digest": _check_opt_sha256(
                    raw["rebuttal_evidence_digest"], f"skip_claims[{idx}].rebuttal_evidence_digest"
                ),
                "evidence_kind": _check_opt_clean_id(raw["evidence_kind"], f"skip_claims[{idx}].evidence_kind"),
                "residual_risk": _check_opt_text(raw["residual_risk"], f"skip_claims[{idx}].residual_risk", allow_empty=True),
                "waiver_claimed": _require_strict_bool(raw["waiver_claimed"], f"skip_claims[{idx}].waiver_claimed"),
                "waiver_ref": _check_opt_clean_id(raw["waiver_ref"], f"skip_claims[{idx}].waiver_ref"),
                "claimed_verdict": _check_opt_text(
                    raw["claimed_verdict"], f"skip_claims[{idx}].claimed_verdict", max_len=64, allow_empty=True
                ),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"skip_claims[{idx}].declared_label", max_len=128),
                "claim_seal": seal,
            }
        )
    out.sort(key=lambda c: (c["skill_id"], c["step_id"], c["claim_id"]))
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for top_field, bare in (("run_id", False), ("node_id", False), ("declared_label", True), ("declared_scope", True)):
        val = report.get(top_field)
        if isinstance(val, str):
            _, hits = redact_identifiers(val, include_bare_hostnames=bare)
            if hits:
                leaks.append(f"{top_field}:{','.join(hits)}")
    for idx, sa in enumerate(report.get("step_audits") or ()):
        if isinstance(sa, Mapping):
            for field in ("skill_id", "step_id"):
                val = sa.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"step_audits[{idx}].{field}:{','.join(hits)}")
    for idx, ca in enumerate(report.get("claim_audits") or ()):
        if isinstance(ca, Mapping):
            for field in ("skill_id", "step_id"):
                val = ca.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"claim_audits[{idx}].{field}:{','.join(hits)}")
    for idx, c in enumerate(report.get("contradictions") or ()):
        if isinstance(c, str):
            _, hits = redact_identifiers(c, include_bare_hostnames=True)
            if hits:
                leaks.append(f"contradictions[{idx}]:{','.join(hits)}")
    for idx, cv in enumerate(report.get("caveats") or ()):
        if isinstance(cv, str):
            _, hits = redact_identifiers(cv, include_bare_hostnames=True)
            if hits:
                leaks.append(f"caveats[{idx}]:{','.join(hits)}")
    return leaks


def evaluate_ledger(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    excuse_registry: Sequence[Mapping[str, Any]] | None = None,
    required_steps: Sequence[Mapping[str, Any]] | None = None,
    skip_claims: Sequence[Mapping[str, Any]] | None = None,
    declared_total_required_steps: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Audit required skill steps, excuse-registry bindings, skip claims, red flags, and waivers."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)
    decl_total = _check_opt_int(
        declared_total_required_steps, "declared_total_required_steps", lo=0, hi=MAX_SECTION_CEILING
    )

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    all_red_flags: list[str] = []

    if eff_rid is not None:
        eff_rid, rid_hits = redact_identifiers(eff_rid, include_bare_hostnames=False)
        if rid_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_run_id:{eff_rid}")
    if eff_node is not None:
        eff_node, node_hits = redact_identifiers(eff_node, include_bare_hostnames=False)
        if node_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_node_id:{eff_node}")
    if eff_lbl is not None:
        eff_lbl, lbl_hits = redact_identifiers(eff_lbl, include_bare_hostnames=True)
        if lbl_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_label:{eff_lbl}")
    if eff_scope is not None:
        eff_scope, scope_hits = redact_identifiers(eff_scope, include_bare_hostnames=True)
        if scope_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_scope:{eff_scope}")

    if surface is None:
        eff_surf: str | None = None
        reasons.append("missing_surface")
    else:
        s_clean = _check_clean_id(surface, "surface")
        if s_clean in DE_SCOPED_SURFACES:
            raise AntiRationalizationFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise AntiRationalizationFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise AntiRationalizationFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    norm_reg, reg_unsealed = _normalize_registry(excuse_registry, max_records=eff_policy["max_registry_entries"])
    norm_steps, step_unsealed = _normalize_steps(required_steps, max_records=eff_policy["max_required_steps"])
    norm_claims, claim_unsealed = _normalize_claims(skip_claims, max_records=eff_policy["max_skip_claims"])

    unsealed_record_count = reg_unsealed + step_unsealed + claim_unsealed
    if reg_unsealed:
        reasons.append("unsealed_registry_record")
    if step_unsealed:
        reasons.append("unsealed_step_record")
    if claim_unsealed:
        reasons.append("unsealed_skip_claim_record")

    missing_gate_count = 0
    stale_record_count = 0
    future_record_count = 0
    duplicate_registry_entry_count = 0
    duplicate_step_record_count = 0
    duplicate_skip_claim_count = 0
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

    # 1. Index excuse registry by (skill_id, step_id, excuse_class).
    reg_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    weak_reg_ids: set[str] = set()
    seen_reg_ids: set[str] = set()
    for r in norm_reg:
        eid = r["entry_id"]
        key = (r["skill_id"], r["step_id"], r["excuse_class"])
        red_sk, sk_hits = redact_identifiers(r["skill_id"], include_bare_hostnames=True)
        red_st, st_hits = redact_identifiers(r["step_id"], include_bare_hostnames=True)
        _, req_hits = redact_identifiers(r["rebuttal_requirement"], include_bare_hostnames=True)
        _, rlb_hits = redact_identifiers(r["declared_label"] or "", include_bare_hostnames=True)
        if sk_hits or st_hits or req_hits or rlb_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_registry_entry:{red_sk}:{red_st}")
        if eid in seen_reg_ids or key in reg_by_key:
            duplicate_registry_entry_count += 1
            refusals.append("duplicate_registry_entry_refused")
            contradictions.append(f"duplicate_registry_entry:{red_sk}:{red_st}")
            continue
        seen_reg_ids.add(eid)
        _check_freshness(r["recorded_at_utc"], f"registry.{eid}")
        if not r["required_evidence_kinds"]:
            missing_gate_count += 1
            weak_reg_ids.add(eid)
            reasons.append("registry_missing_required_evidence_kinds")
            refusals.append("registry_below_policy_floor_refused")
            contradictions.append(f"registry_missing_evidence_kinds:{eid}")
        else:
            invalid_kinds = [ek for ek in r["required_evidence_kinds"] if ek not in ALLOWED_EVIDENCE_KINDS]
            if invalid_kinds:
                weak_reg_ids.add(eid)
                refusals.append("registry_below_policy_floor_refused")
                contradictions.append(f"registry_invalid_evidence_kinds:{eid}:{','.join(invalid_kinds)}")
        if not _is_substantive_text(r["rebuttal_requirement"], min_len=eff_policy["min_rebuttal_evidence_len"]):
            weak_reg_ids.add(eid)
            refusals.append("registry_below_policy_floor_refused")
            contradictions.append(f"registry_weak_rebuttal_requirement:{eid}")
        if not r["requires_evidence_digest"]:
            weak_reg_ids.add(eid)
            refusals.append("registry_below_policy_floor_refused")
            contradictions.append(f"registry_requires_evidence_digest_false:{eid}")
        if not r["red_flag_patterns"] or any(
            not _is_substantive_text(pat, min_len=MIN_TEXT_LEN_FLOOR) for pat in r["red_flag_patterns"]
        ):
            weak_reg_ids.add(eid)
            refusals.append("registry_below_policy_floor_refused")
            contradictions.append(f"registry_weak_or_empty_red_flag_patterns:{eid}")
        reg_by_key[key] = r

    # 2. Index skip claims by (skill_id, step_id).
    claims_by_step: dict[tuple[str, str], dict[str, Any]] = {}
    seen_claim_ids: set[str] = set()
    claim_audits: list[dict[str, Any]] = []
    waiver_claim_count = 0
    red_flag_count = 0

    for c in norm_claims:
        cid = c["claim_id"]
        key = (c["skill_id"], c["step_id"])
        red_sk, sk_hits = redact_identifiers(c["skill_id"], include_bare_hostnames=True)
        red_st, st_hits = redact_identifiers(c["step_id"], include_bare_hostnames=True)
        _, ex_hits = redact_identifiers(c["excuse_text"] or "", include_bare_hostnames=True)
        _, rb_hits = redact_identifiers(c["rebuttal_evidence"] or "", include_bare_hostnames=True)
        _, rr_hits = redact_identifiers(c["residual_risk"] or "", include_bare_hostnames=True)
        _, lb_hits = redact_identifiers(c["declared_label"] or "", include_bare_hostnames=True)
        if sk_hits or st_hits or ex_hits or rb_hits or rr_hits or lb_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_skip_claim:{cid}")
        if cid in seen_claim_ids or key in claims_by_step:
            duplicate_skip_claim_count += 1
            refusals.append("duplicate_skip_claim_refused")
            contradictions.append(f"duplicate_skip_claim:{cid}")
            continue
        seen_claim_ids.add(cid)

        claim_fresh = _check_freshness(c["recorded_at_utc"], f"claim.{cid}")
        if eff_rid is not None and c["run_id"] != eff_rid:
            refusals.append("cross_run_skip_claim_refused")
            contradictions.append(f"cross_run_skip_claim:{cid}")

        if c["waiver_claimed"]:
            waiver_claim_count += 1

        exc = c["excuse_class"]
        reg_entry = reg_by_key.get((c["skill_id"], c["step_id"], exc)) if exc is not None else None
        extra_flags = reg_entry["red_flag_patterns"] if reg_entry is not None else ()

        flags_exc = detect_red_flags(c["excuse_text"], extra_phrases=extra_flags)
        flags_reb = detect_red_flags(c["rebuttal_evidence"], extra_phrases=extra_flags)
        flags_risk = detect_red_flags(c["residual_risk"], extra_phrases=extra_flags)
        claim_flags = sorted(set(flags_exc + flags_reb + flags_risk))
        red_flag_in_rr = bool(flags_reb or flags_risk)
        if claim_flags:
            red_flag_count += len(claim_flags)
            all_red_flags.extend(claim_flags)

        reb_valid = _is_substantive_text(c["rebuttal_evidence"], min_len=eff_policy["min_rebuttal_evidence_len"])
        risk_valid = _is_substantive_text(c["residual_risk"], min_len=eff_policy["min_residual_risk_len"])
        dig = c["rebuttal_evidence_digest"]
        dig_degenerate = dig is not None and _is_degenerate_sha256(dig)
        dig_valid = dig is not None and not dig_degenerate

        c_blocked = False
        c_unknown = False

        if c["claim_seal"] is None or not claim_fresh:
            c_unknown = True
        if dig_degenerate:
            c_blocked = True
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_claim_digest:{cid}")
        if flags_exc:
            c_blocked = True
            refusals.append("red_flag_in_excuse_refused")
            contradictions.append(f"red_flag_in_excuse:{cid}:{','.join(flags_exc)}")
        if red_flag_in_rr:
            c_blocked = True
            refusals.append("red_flag_in_rebuttal_refused")
            contradictions.append(f"red_flag_in_rebuttal_or_risk:{cid}:{','.join(sorted(set(flags_reb + flags_risk)))}")

        if exc is None or _is_placeholder_text(exc):
            c_unknown = True
            missing_gate_count += 1
            reasons.append("missing_excuse_class")
            if c["waiver_claimed"]:
                c_blocked = True
                refusals.append("unknown_excuse_waiver_refused")
                contradictions.append(f"waiver_on_missing_excuse:{cid}")
        elif reg_entry is None:
            c_unknown = True
            reasons.append("unknown_excuse_class")
            contradictions.append(f"unlisted_excuse_class:{cid}:{exc}")
            if c["waiver_claimed"]:
                c_blocked = True
                refusals.append("unknown_excuse_waiver_refused")
                contradictions.append(f"waiver_on_unknown_excuse:{cid}:{exc}")
        else:
            if reg_entry["entry_seal"] is None:
                c_unknown = True
                reasons.append("unsealed_registry_binding")
            if reg_entry["entry_id"] in weak_reg_ids:
                c_blocked = True
                refusals.append("registry_below_policy_floor_refused")
                contradictions.append(f"claim_bound_to_weak_registry:{cid}:{reg_entry['entry_id']}")
            if not reb_valid:
                c_blocked = True
                refusals.append("excuse_only_skip_refused")
                contradictions.append(f"missing_or_degenerate_rebuttal:{cid}")
            if not risk_valid:
                c_blocked = True
                refusals.append("missing_residual_risk_refused")
                contradictions.append(f"missing_or_degenerate_residual_risk:{cid}")
            if (
                c["evidence_kind"] is None
                or c["evidence_kind"] not in ALLOWED_EVIDENCE_KINDS
                or c["evidence_kind"] not in reg_entry["required_evidence_kinds"]
            ):
                c_blocked = True
                refusals.append("evidence_kind_mismatch_refused")
                contradictions.append(f"evidence_kind_mismatch:{cid}:{c['evidence_kind']}")
            if not dig_valid:
                c_blocked = True
                refusals.append("missing_rebuttal_digest_refused")
                contradictions.append(f"missing_rebuttal_digest:{cid}")
            if c["waiver_claimed"] and (not reb_valid or not risk_valid or red_flag_in_rr or flags_exc or not dig_valid):
                c_blocked = True
                refusals.append("waiver_upgrade_refused")
                contradictions.append(f"waiver_cannot_replace_evidence:{cid}")

        if c_blocked:
            skip_verdict = "blocked_excuse_only"
        elif c_unknown:
            skip_verdict = "unknown_excuse"
        else:
            skip_verdict = "declared_skip"

        if c["waiver_claimed"]:
            caveats.append(f"waiver_ignored_no_upgrade:{cid}")
        if c["claimed_verdict"] is not None:
            cv_norm = _norm_key(c["claimed_verdict"])
            if cv_norm in FAVOURABLE_LABELS and skip_verdict != "declared_skip":
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"claim_verdict_{cv_norm}_contradicts_{skip_verdict}:{cid}")
            elif cv_norm in ("completed", "complete", "verified", "waived"):
                refusals.append("waiver_upgrade_refused" if cv_norm == "waived" else "label_contradicts_shape_refused")
                contradictions.append(f"skip_claim_cannot_claim_{cv_norm}:{cid}")

        audit = {
            "claim_id": cid,
            "skill_id": red_sk,
            "step_id": red_st,
            "excuse_class": exc,
            "registry_entry_id": reg_entry["entry_id"] if reg_entry is not None else None,
            "skip_verdict": skip_verdict,
            "rebuttal_evidence_valid": reb_valid,
            "residual_risk_valid": risk_valid,
            "evidence_kind": c["evidence_kind"],
            "evidence_digest_present": dig_valid,
            "waiver_claimed": c["waiver_claimed"],
            "waiver_upgraded": False,
            "red_flag_hits": claim_flags,
            "red_flag_in_rebuttal_or_risk": red_flag_in_rr,
            "absence_claimable": False,
        }
        claim_audits.append(audit)
        claims_by_step[key] = audit

    # 3. Audit required steps (denominator includes ALL required steps incl. skipped & failed).
    seen_step_ids: set[str] = set()
    seen_skill_steps: set[tuple[str, str]] = set()
    step_audits: list[dict[str, Any]] = []
    completed_count = 0
    declared_skip_count = 0
    blocked_skip_count = 0
    unknown_skip_count = 0
    failed_count = 0
    excluded_optional_step_count = 0
    excluded_optional_non_completed_count = 0

    for s in norm_steps:
        srid = s["step_record_id"]
        key = (s["skill_id"], s["step_id"])
        red_sk, sk_hits = redact_identifiers(s["skill_id"], include_bare_hostnames=True)
        red_st, st_hits = redact_identifiers(s["step_id"], include_bare_hostnames=True)
        _, lb_hits = redact_identifiers(s["declared_label"] or "", include_bare_hostnames=True)
        if sk_hits or st_hits or lb_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_step:{srid}")
        if not s["required"]:
            excluded_optional_step_count += 1
            opt_raw = s["raw_status"]
            opt_st = s["status"]
            opt_dig = s["evidence_digest"]
            opt_dig_valid = opt_dig is not None and not _is_degenerate_sha256(opt_dig)
            opt_fresh = _check_freshness(s["recorded_at_utc"], f"optional_step.{srid}")
            opt_cross_run = eff_rid is not None and s["run_id"] != eff_rid
            caveats.append(f"excluded_optional_step:{srid}:{opt_st}")
            if opt_st == "failed":
                excluded_optional_non_completed_count += 1
                refusals.append("excluded_optional_failed_step_refused")
                contradictions.append(f"excluded_optional_step_failed:{srid}")
            elif opt_st != "completed" or not opt_dig_valid or s["step_seal"] is None or not opt_fresh or opt_cross_run:
                excluded_optional_non_completed_count += 1
                reasons.append("excluded_optional_step_incomplete")
                caveats.append(f"excluded_optional_non_completed:{srid}:{opt_raw}")
                if opt_cross_run:
                    refusals.append("cross_run_step_record_refused")
                    contradictions.append(f"cross_run_optional_step_record:{srid}")
            continue
        if srid in seen_step_ids or key in seen_skill_steps:
            duplicate_step_record_count += 1
            refusals.append("duplicate_step_record_refused")
            contradictions.append(f"duplicate_step_record:{srid}")
            continue
        seen_step_ids.add(srid)
        seen_skill_steps.add(key)

        step_fresh = _check_freshness(s["recorded_at_utc"], f"step.{srid}")
        cross_run = eff_rid is not None and s["run_id"] != eff_rid
        if cross_run:
            refusals.append("cross_run_step_record_refused")
            contradictions.append(f"cross_run_step_record:{srid}")

        dig = s["evidence_digest"]
        dig_degenerate = dig is not None and _is_degenerate_sha256(dig)
        dig_valid = dig is not None and not dig_degenerate
        if dig_degenerate:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_step_digest:{srid}")

        decl_st = s["status"]
        matched_claim = claims_by_step.get(key)
        skip_verdict: str | None = None
        exc_cls: str | None = matched_claim["excuse_class"] if matched_claim is not None else None
        ev_kind: str | None = matched_claim["evidence_kind"] if matched_claim is not None else None
        waiver_clm = bool(matched_claim["waiver_claimed"]) if matched_claim is not None else False
        rf_hits = list(matched_claim["red_flag_hits"]) if matched_claim is not None else []

        if decl_st == "completed":
            if cross_run or dig_degenerate:
                step_status = "blocked"
            elif not dig_valid:
                step_status = "blocked"
                refusals.append("label_only_completed_step_refused")
                contradictions.append(f"completed_step_missing_evidence_digest:{srid}")
            elif matched_claim is not None:
                step_status = "blocked"
                refusals.append("conflicting_step_and_skip_claim_refused")
                contradictions.append(f"completed_step_has_skip_claim:{srid}")
            elif s["step_seal"] is None or not step_fresh:
                step_status = "unknown"
            else:
                step_status = "completed_verified"
        elif decl_st == "skipped":
            if matched_claim is None:
                skip_verdict = "unknown_excuse"
                step_status = "unknown_skip"
                missing_gate_count += 1
                reasons.append("skipped_step_missing_claim")
                contradictions.append(f"skipped_step_missing_claim:{srid}")
            else:
                skip_verdict = matched_claim["skip_verdict"]
                if skip_verdict == "declared_skip":
                    if s["step_seal"] is None or not step_fresh:
                        skip_verdict = "unknown_excuse"
                        step_status = "unknown_skip"
                    elif cross_run:
                        skip_verdict = "blocked_excuse_only"
                        step_status = "blocked_skip"
                    else:
                        step_status = "declared_skip"
                elif skip_verdict == "blocked_excuse_only":
                    step_status = "blocked_skip"
                else:
                    step_status = "unknown_skip"
        elif decl_st == "failed":
            step_status = "failed"
            refusals.append("failed_required_step_refused")
            contradictions.append(f"failed_required_step:{srid}")
        else:
            step_status = "unknown"
            missing_gate_count += 1
            reasons.append("unknown_step_status")
            contradictions.append(f"unknown_step_status:{srid}:{s['raw_status']}")

        if step_status == "completed_verified":
            completed_count += 1
        elif step_status == "declared_skip":
            declared_skip_count += 1
        elif step_status == "blocked_skip":
            blocked_skip_count += 1
        elif step_status == "unknown_skip":
            unknown_skip_count += 1
        elif step_status == "failed":
            failed_count += 1

        step_audits.append(
            {
                "step_record_id": srid,
                "skill_id": red_sk,
                "step_id": red_st,
                "declared_status": decl_st,
                "step_status": step_status,
                "skip_verdict": skip_verdict,
                "excuse_class": exc_cls,
                "evidence_kind": ev_kind,
                "evidence_digest_present": dig_valid,
                "waiver_claimed": waiver_clm,
                "red_flag_hits": rf_hits,
                "absence_claimable": False,
            }
        )

    # Orphan skip claims targeting no required step.
    for key, ca in sorted(claims_by_step.items()):
        if key not in seen_skill_steps:
            refusals.append("orphan_skip_claim_refused")
            contradictions.append(f"orphan_skip_claim:{ca['claim_id']}")

    # 4. Denominator & completeness-shape checks (includes all required steps incl. skipped).
    unique_req_steps = len(step_audits)
    if not step_audits:
        missing_gate_count += 1
        reasons.append("missing_required_steps")
    if decl_total is not None:
        if decl_total == 0:
            reasons.append("declared_total_required_steps_zero")
            contradictions.append("declared_total_required_steps_zero")
        elif decl_total != unique_req_steps:
            refusals.append("subset_presented_whole_refused" if (_is_whole_scope(eff_scope) and unique_req_steps < decl_total) else "denominator_mismatch_refused")
            contradictions.append(f"declared_total_required_steps_mismatch:{decl_total}!={unique_req_steps}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_required_steps")
        if _is_whole_scope(eff_scope):
            contradictions.append("whole_scope_missing_required_steps_denominator")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None
    has_unknown_step = any(sa["step_status"] in ("unknown", "unknown_skip") for sa in step_audits)

    if refusals_sorted or blocked_skip_count > 0 or failed_count > 0:
        verdict = "blocked_rationalization"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        # Prevent consumers from treating sub-items inside a blocked run as verified.
        downgraded_completed = 0
        for sa in step_audits:
            if sa["step_status"] == "completed_verified":
                sa["step_status"] = "blocked"
                downgraded_completed += 1
        completed_count -= downgraded_completed
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or not step_audits
        or has_unknown_step
        or unknown_skip_count > 0
        or excluded_optional_non_completed_count > 0
        or decl_total is None
        or decl_total == 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif declared_skip_count > 0:
        verdict = "partial_declared_skips"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="anti_rationalization_ledger",
            candidate_verdict="complete_verified",
            records={
                "excuse_registry": excuse_registry,
                "required_steps": required_steps,
                "skip_claims": skip_claims,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_lbl,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_lbl = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "complete_verified":
            claim_blocked = True
            partial = True
            promotion_eligible = False
            for _rf in _rbg_fs:
                reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
                if _rf.severity == "block":
                    contradictions.append(f"record_binding:{_rf.collection}:{_rf.field}:{_rf.reason}")
        else:
            claim_blocked = False
            partial = False
            promotion_eligible = True

    eff_lbl, _eff_lbl_red = _rbg_sanitize_declared_label(eff_lbl)
    if _eff_lbl_red:
        contradictions.append("identifier_label_redacted")

    if eff_lbl is not None:
        nl = _norm_key(eff_lbl)
        if nl in FAVOURABLE_LABELS and verdict != "complete_verified":
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")
        if nl == "waived" and declared_skip_count + blocked_skip_count + unknown_skip_count > 0:
            contradictions.append("waiver_label_cannot_upgrade_verdict")

    denom = {
        "registry_entry_count": len(norm_reg),
        "duplicate_registry_entry_count": duplicate_registry_entry_count,
        "step_record_count": len(norm_steps),
        "unique_required_step_count": unique_req_steps,
        "duplicate_step_record_count": duplicate_step_record_count,
        "excluded_optional_step_count": excluded_optional_step_count,
        "excluded_optional_non_completed_count": excluded_optional_non_completed_count,
        "declared_total_required_steps": decl_total if decl_total is not None else 0,
        "completed_step_count": completed_count,
        "declared_skip_count": declared_skip_count,
        "blocked_skip_count": blocked_skip_count,
        "unknown_skip_count": unknown_skip_count,
        "failed_step_count": failed_count,
        "skip_claim_record_count": len(norm_claims),
        "duplicate_skip_claim_count": duplicate_skip_claim_count,
        "waiver_claim_count": waiver_claim_count,
        "red_flag_count": red_flag_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))
    red_flags_sorted = sorted(set(all_red_flags))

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
        "step_audits": step_audits,
        "claim_audits": claim_audits,
        "denominator": denom,
        "red_flag_hits": red_flags_sorted,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_required_steps": decl_total,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(LEDGER_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_hooks_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise AntiRationalizationFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unk:
        raise AntiRationalizationFailure("unknown_key", f"Unknown key(s) in report: {unk}")
    miss = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if miss:
        raise AntiRationalizationFailure("missing_report_fields", f"Evaluation report missing field(s): {miss}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise AntiRationalizationFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "live_hooks_executed"):
        if report[must_false] is not False:
            raise AntiRationalizationFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise AntiRationalizationFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise AntiRationalizationFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise AntiRationalizationFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise AntiRationalizationFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise AntiRationalizationFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise AntiRationalizationFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise AntiRationalizationFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise AntiRationalizationFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise AntiRationalizationFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise AntiRationalizationFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise AntiRationalizationFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise AntiRationalizationFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise AntiRationalizationFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise AntiRationalizationFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise AntiRationalizationFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    sa_list = report["step_audits"]
    ca_list = report["claim_audits"]
    if not isinstance(sa_list, list) or not isinstance(ca_list, list):
        raise AntiRationalizationFailure("type_error", "step_audits/claim_audits must be lists")

    s_comp = s_decl = s_blk = s_unk = s_fail = 0
    for sa in sa_list:
        if not isinstance(sa, Mapping) or set(sa.keys()) != REQUIRED_STEP_AUDIT_KEYS:
            raise AntiRationalizationFailure("missing_report_fields", "step_audit missing/unknown keys")
        if sa["absence_claimable"] is not False:
            raise AntiRationalizationFailure("invariant_violation", "step_audit.absence_claimable must be false")
        st = sa["step_status"]
        if st == "completed_verified":
            s_comp += 1
        elif st == "declared_skip":
            s_decl += 1
        elif st == "blocked_skip":
            s_blk += 1
        elif st == "unknown_skip":
            s_unk += 1
        elif st == "failed":
            s_fail += 1

    c_waiver = 0
    c_flags = 0
    for ca in ca_list:
        if not isinstance(ca, Mapping) or set(ca.keys()) != REQUIRED_CLAIM_AUDIT_KEYS:
            raise AntiRationalizationFailure("missing_report_fields", "claim_audit missing/unknown keys")
        if ca["absence_claimable"] is not False:
            raise AntiRationalizationFailure("invariant_violation", "claim_audit.absence_claimable must be false")
        if ca["waiver_upgraded"] is not False:
            raise AntiRationalizationFailure("invariant_violation", "claim_audit.waiver_upgraded must be false")
        if ca["waiver_claimed"] is True:
            c_waiver += 1
        c_flags += len(ca["red_flag_hits"])

    if len(sa_list) != denom["unique_required_step_count"]:
        raise AntiRationalizationFailure("rederivation_mismatch", "step_audits count disagrees with denominator")
    if denom["excluded_optional_non_completed_count"] > denom["excluded_optional_step_count"]:
        raise AntiRationalizationFailure(
            "rederivation_mismatch", "excluded_optional_non_completed_count exceeds excluded_optional_step_count"
        )
    if (
        denom["unique_required_step_count"]
        + denom["duplicate_step_record_count"]
        + denom["excluded_optional_step_count"]
        != denom["step_record_count"]
    ):
        raise AntiRationalizationFailure("rederivation_mismatch", "step_record_count disagrees with step breakdown")
    if denom["excluded_optional_step_count"] > 0 and not any(
        isinstance(cv, str) and cv.startswith("excluded_optional_step:") for cv in report["caveats"]
    ):
        raise AntiRationalizationFailure(
            "rederivation_mismatch", "excluded optional steps must be caveated"
        )
    if (s_comp, s_decl, s_blk, s_unk, s_fail) != (
        denom["completed_step_count"],
        denom["declared_skip_count"],
        denom["blocked_skip_count"],
        denom["unknown_skip_count"],
        denom["failed_step_count"],
    ):
        raise AntiRationalizationFailure("rederivation_mismatch", "step status counts disagree with step_audits")
    if c_waiver != denom["waiver_claim_count"]:
        raise AntiRationalizationFailure("rederivation_mismatch", "waiver_claim_count disagrees with claim_audits")
    if c_flags != denom["red_flag_count"]:
        raise AntiRationalizationFailure("rederivation_mismatch", "red_flag_count disagrees with claim_audits")
    expected_rf_union = sorted({rf for ca in ca_list for rf in ca["red_flag_hits"]})
    if report["red_flag_hits"] != expected_rf_union:
        raise AntiRationalizationFailure("rederivation_mismatch", "red_flag_hits disagrees with claim_audits")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise AntiRationalizationFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    leaks = _scan_report_for_unmasked_identifiers(report)
    if leaks:
        raise AntiRationalizationFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {leaks}")

    if verdict == "complete_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_required_steps"] is None
            or report["declared_total_required_steps"] <= 0
            or report["declared_total_required_steps"] != denom["unique_required_step_count"]
            or denom["completed_step_count"] != denom["unique_required_step_count"]
            or denom["declared_skip_count"] > 0
            or denom["blocked_skip_count"] > 0
            or denom["unknown_skip_count"] > 0
            or denom["failed_step_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or denom["excluded_optional_non_completed_count"] > 0
            or not sa_list
            or any(sa["step_status"] != "completed_verified" or not sa["evidence_digest_present"] for sa in sa_list)
        ):
            raise AntiRationalizationFailure("rederivation_mismatch", "complete_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise AntiRationalizationFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )
        if verdict == "partial_declared_skips":
            if (
                denom["declared_skip_count"] <= 0
                or denom["blocked_skip_count"] > 0
                or denom["unknown_skip_count"] > 0
                or denom["failed_step_count"] > 0
                or report["refusals"]
                or denom["unsealed_record_count"] > 0
                or denom["missing_gate_count"] > 0
                or report["declared_total_required_steps"] is None
                or report["declared_total_required_steps"] <= 0
                or report["declared_total_required_steps"] != denom["unique_required_step_count"]
                or denom["completed_step_count"] + denom["declared_skip_count"] != denom["unique_required_step_count"]
            ):
                raise AntiRationalizationFailure("rederivation_mismatch", "partial_declared_skips invariants violated")
        if verdict == "blocked_rationalization":
            if any(sa["step_status"] == "completed_verified" for sa in sa_list):
                raise AntiRationalizationFailure(
                    "rederivation_mismatch", "blocked_rationalization cannot retain completed_verified step"
                )


def verify_ledger(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    excuse_registry: Sequence[Mapping[str, Any]] | None = None,
    required_steps: Sequence[Mapping[str, Any]] | None = None,
    skip_claims: Sequence[Mapping[str, Any]] | None = None,
    declared_total_required_steps: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if excuse_registry is None and required_steps is None and skip_claims is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise AntiRationalizationFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_ledger(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        excuse_registry=excuse_registry,
        required_steps=required_steps,
        skip_claims=skip_claims,
        declared_total_required_steps=(
            declared_total_required_steps
            if declared_total_required_steps is not None
            else report["declared_total_required_steps"]
        ),
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise AntiRationalizationFailure(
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
            raise AntiRationalizationFailure("type_error", "verify_source must be a mapping")
        v = verify_ledger(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_ledger_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples verbatim."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"anti_rationalization_ledger:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "arl_run_id", str(report["run_id"]))
    _add(subj, "arl_surface", str(report["surface"]))
    _add(subj, "arl_verdict", str(report["verdict"]))
    _add(subj, "arl_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "arl_partial", str(bool(report["partial"])).lower())
    _add(subj, "arl_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "arl_live_hooks_executed", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"arl_{k}", str(d[k]))
    for sa in report["step_audits"]:
        ssj = f"{subj}:step:{sa['skill_id']}:{sa['step_id']}"
        _add(ssj, "arl_step_status", str(sa["step_status"]))
        _add(ssj, "arl_skip_verdict", "none" if sa["skip_verdict"] is None else str(sa["skip_verdict"]))
        _add(ssj, "arl_waiver_claimed", str(bool(sa["waiver_claimed"])).lower())
        _add(ssj, "arl_step_absence_claimable", "false")
    for ca in report["claim_audits"]:
        csj = f"{subj}:claim:{ca['claim_id']}"
        _add(csj, "arl_claim_skip_verdict", str(ca["skip_verdict"]))
        _add(csj, "arl_claim_waiver_upgraded", "false")
        for rf in ca["red_flag_hits"]:
            _add(csj, "arl_red_flag", str(rf))
        _add(csj, "arl_claim_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "arl_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "arl_contradiction", str(c))
    _add(subj, "arl_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "arl_export_verification", export_verification)
    _add(subj, "arl_absence_claimable", "false")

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
        "step_audits": list(report["step_audits"]),
        "claim_audits": list(report["claim_audits"]),
        "denominator": dict(report["denominator"]),
        "red_flag_hits": list(report["red_flag_hits"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "live_hooks_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="portal_hub", verify_source=verify_source)
    proj["promotion_gate_passed"] = report["verdict"] == "complete_verified" and report["promotion_eligible"]
    proj["has_rationalization_block"] = report["verdict"] == "blocked_rationalization"
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["safe_to_claim_complete"] = report["verdict"] == "complete_verified" and not report["claim_blocked"]
    proj["must_disclose_skips_or_blocks"] = report["partial"] or bool(report["red_flag_hits"])
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["declared_skip_count"] = report["denominator"]["declared_skip_count"]
    proj["blocked_skip_count"] = report["denominator"]["blocked_skip_count"]
    proj["unknown_skip_count"] = report["denominator"]["unknown_skip_count"]
    proj["waiver_claim_count"] = report["denominator"]["waiver_claim_count"]
    proj["red_flag_count"] = report["denominator"]["red_flag_count"]
    return proj
