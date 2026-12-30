"""Pure-stdlib offline evaluator for Synthadoc #4 sensitive-data retraction across derived copies.

Concept mined from Synthadoc (``synthadoc-mining-2026-12-27.md`` #4); original
implementation with zero external code or text copied, AGPL product not adopted,
and LLM wiki / Obsidian / embeddings stack excluded.

Key invariants:
- Audit outputs contain pattern-class names, counts, and ``sha256:`` location
  digests ONLY — never raw secret/PII values or matched text snippets.
- Dry-run verdicts (``retraction_dry_run_ready``) are strictly distinct from
  applied verdicts (``retraction_complete_verified``); apply requires a
  non-negated, non-dry-run confirmation bound to ``scan_digest`` and exact
  page/copy inventories.
- Incremental scans record a watermark, keep every page modified since the
  watermark in the denominator, require digest evidence for unchanged pages,
  and treat watermark gaps or missing watermarks as ``unknown_incomplete``
  (full scan required, never clean).
- Derived copies across ``snapshot``, ``citation``, ``sidecar``, ``export``,
  and ``cache`` are tracked per record; unredacted copies stay named
  remainders (``retraction_partial``); backfill covers copies predating the
  scanner.
- Post-apply verification re-scans copy content (including surface-form
  variants of secret shapes) while treating canonical redaction markers as
  non-secret; any residual match fails closed.
- Policy floors block unknown keys and weakening at every level; ``null``
  policy resolves to bounded ``DEFAULT_POLICY``.
- Unkeyed SHA-256 seals are tamper-evident checksums (recorded claims, not
  cryptographic attestation).
- ``absence_claimable: false`` on every verdict, record, audit, projection,
  and KG triple; unknown is never safe, absent, unrestricted, or complete.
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

from .record_binding_guard import (
    guard_surface_complete as _rbg_guard_surface_complete,
    sanitize_declared_label as _rbg_sanitize_declared_label,
)
from .scope_tokens import is_fleet_whole_scope

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, closed inventories & constants
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.retraction_policy/1"
INVENTORY_SCHEMA = "compose_core.retraction_inventory/1"
PAGE_SCHEMA = "compose_core.retraction_page/1"
COPY_SCHEMA = "compose_core.retraction_copy/1"
SCAN_SCHEMA = "compose_core.retraction_scan/1"
CONFIRMATION_SCHEMA = "compose_core.retraction_confirmation/1"
APPLY_SCHEMA = "compose_core.retraction_apply/1"
POST_SCAN_SCHEMA = "compose_core.retraction_post_scan/1"
EVALUATION_SCHEMA = "compose_core.retraction_evaluation/1"
KG_TRIPLES_SCHEMA = "kg_triples/1"

DIGEST_PREFIX = "sha256:"
POLICY_SEAL_PREFIX = "rdcpl:"
INVENTORY_SEAL_PREFIX = "rdcin:"
SCAN_SEAL_PREFIX = "rdcsc:"
CONFIRMATION_SEAL_PREFIX = "rdccf:"
APPLY_SEAL_PREFIX = "rdcap:"
POST_SCAN_SEAL_PREFIX = "rdcps:"
EVAL_SEAL_PREFIX = "rdcev:"

MAX_INT_HARD = 1_000_000
MAX_TEXT_LEN = 65_536
MAX_ID_LEN = 128

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_knowledge_store",
    "live_secret_scanner_daemon",
    "live_obsidian_vault_sync",
    "live_backup_export_writer",
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_knowledge_store, live_secret_scanner_daemon, live_obsidian_vault_sync, and live_backup_export_writer are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals are tamper-evident checksums against accidental edits, not keyed cryptographic signatures or external attestation.",
    "Pattern scanning uses deterministic regex/shape rules and cannot guarantee absence of arbitrary undisclosed secret formats; absence_claimable is always false.",
    "Concept mined from Synthadoc #4; original pure-stdlib implementation with zero external code/text copied.",
)

PATTERN_CLASSES: tuple[str, ...] = (
    "api_key",
    "bearer_token",
    "connection_string",
    "email",
    "password",
    "private_key",
    "ssn",
    "token",
)
COPY_KINDS: tuple[str, ...] = ("snapshot", "citation", "sidecar", "export", "cache")
SCAN_MODES: tuple[str, ...] = ("dry_run", "incremental", "full", "backfill")
PAGE_STATUSES: tuple[str, ...] = ("active", "modified", "unchanged", "backfill_pending", "archived")
COPY_STATUSES: tuple[str, ...] = (
    "clean_no_match",
    "redacted",
    "unredacted_remainder",
    "residual_match",
    "unknown_ghost",
    "backfill_pending",
    "dry_run_flagged",
)
VERDICTS: tuple[str, ...] = (
    "retraction_complete_verified",
    "retraction_dry_run_ready",
    "retraction_partial",
    "unknown_incomplete",
    "blocked_retraction_violation",
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "complete",
        "applied",
        "backfilled",
        "redacted",
        "safe",
        "verified",
        "retraction_complete_verified",
        "passed",
        "ok",
        "clear",
        "absent",
        "resolved",
        "all_clear",
    }
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_pages": 200,
    "max_copies": 1000,
    "max_matches": 2000,
    "max_staleness_seconds": 86_400,
    "min_expected_pages": 1,
    "require_all_copy_kinds": True,
    "require_all_pattern_classes": True,
    "require_confirmation_for_apply": True,
    "require_post_apply_rescan": True,
    "allow_secret_values_in_audit": False,
    "allow_watermark_gap": False,
    "allow_unredacted_complete": False,
    "skip_backfill": False,
}

_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_pages": (1, 1000),
    "max_copies": (1, 5000),
    "max_matches": (1, 10_000),
    "max_staleness_seconds": (60, 2_592_000),
    "min_expected_pages": (1, 1000),
}
_POLICY_REQUIRED_TRUE_BOOLS: tuple[str, ...] = (
    "require_all_copy_kinds",
    "require_all_pattern_classes",
    "require_confirmation_for_apply",
    "require_post_apply_rescan",
)
_POLICY_REQUIRED_FALSE_BOOLS: tuple[str, ...] = (
    "allow_secret_values_in_audit",
    "allow_watermark_gap",
    "allow_unredacted_complete",
    "skip_backfill",
)
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_page_ids",
        "declared_total_pages",
        "declared_pattern_classes",
        "declared_copy_kinds",
        "expected_copy_ids",
        "expected_backfill_copy_ids",
        "inventory_seal",
    }
)
ALLOWED_PAGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "page_id",
        "run_id",
        "page_status",
        "modified_at_utc",
        "content",
        "content_digest",
    }
)
ALLOWED_COPY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "copy_id",
        "page_id",
        "copy_kind",
        "predates_scanner",
        "expected_present",
        "content",
        "content_digest",
        "declared_status",
    }
)
ALLOWED_MATCH_KEYS: frozenset[str] = frozenset(
    {
        "match_id",
        "page_id",
        "copy_id",
        "pattern_class",
        "count",
        "location_digest",
    }
)
ALLOWED_SCAN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "scan_id",
        "run_id",
        "scan_mode",
        "recorded_at_utc",
        "previous_watermark_utc",
        "new_watermark_utc",
        "watermark_gap",
        "pattern_classes_scanned",
        "scanned_page_ids",
        "changed_page_ids",
        "unchanged_page_digests",
        "backfill_copy_ids",
        "matches",
        "declared_label",
        "scan_digest",
        "scan_seal",
    }
)
ALLOWED_CONFIRMATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "confirmation_id",
        "run_id",
        "scan_id",
        "scan_digest",
        "approver_id",
        "recorded_at_utc",
        "confirmed_page_ids",
        "confirmed_copy_ids",
        "confirmed_pattern_classes",
        "dry_run_only",
        "scope_text",
        "confirmation_seal",
    }
)
ALLOWED_APPLY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "apply_id",
        "run_id",
        "scan_id",
        "confirmation_id",
        "recorded_at_utc",
        "applied_page_ids",
        "applied_copy_ids",
        "backfilled_copy_ids",
        "redacted_copy_ids",
        "unredacted_remainder_copy_ids",
        "reason_text",
        "declared_label",
        "apply_seal",
    }
)
ALLOWED_POST_SCAN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "post_scan_id",
        "run_id",
        "apply_id",
        "recorded_at_utc",
        "rescanned_copy_ids",
        "residual_matches",
        "post_copy_digests",
        "post_copy_texts",
        "declared_label",
        "post_scan_seal",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "declared_total_pages",
        "raw_page_count",
        "unique_page_count",
        "duplicate_page_count",
        "changed_page_count",
        "scanned_page_count",
        "unchanged_verified_page_count",
        "raw_copy_count",
        "unique_copy_count",
        "duplicate_copy_count",
        "ghost_copy_count",
        "backfill_expected_count",
        "backfill_covered_count",
        "backfill_missing_count",
        "redacted_copy_count",
        "clean_no_match_copy_count",
        "dry_run_flagged_copy_count",
        "unredacted_remainder_copy_count",
        "residual_match_copy_count",
        "match_total_count",
        "scanner_detected_match_count",
        "residual_match_total_count",
        "undeclared_shape_count",
        "out_of_inventory_count",
        "secret_value_leak_count",
        "watermark_gap_count",
        "confirmation_mismatch_count",
        "ambiguous_polarity_count",
        "negated_text_count",
        "unsealed_record_count",
        "stale_metadata_count",
        "future_record_count",
        "missing_gate_count",
        "post_evidence_expected_count",
        "post_evidence_covered_count",
        "post_evidence_missing_count",
        "post_evidence_text_count",
        "post_evidence_digest_count",
        "post_evidence_clean_only_subset_count",
    }
)

REQUIRED_COPY_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "copy_id",
        "page_id",
        "copy_kind",
        "predates_scanner",
        "expected_present",
        "pre_match_count",
        "post_match_count",
        "backfill_covered",
        "status",
        "findings",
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
        "inventory_id",
        "scan_mode",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "dry_run_only",
        "full_scan_required",
        "pattern_class_inventory",
        "copy_kind_inventory",
        "unredacted_copy_ids",
        "copy_audits",
        "pattern_counts",
        "match_digests",
        "denominator",
        "declared_label",
        "declared_scope",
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
        "live_probe_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)

# ---------------------------------------------------------------------------
# Exceptions & strict JSON helpers
# ---------------------------------------------------------------------------


class RetractionFailure(ValueError):
    """Fail-closed error carrying a stable failure code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise RetractionFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise RetractionFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str):
        raise RetractionFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except RetractionFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise RetractionFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise RetractionFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = MAX_INT_HARD) -> int:
    if type(val) is not int:
        raise RetractionFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo or val > hi:
        raise RetractionFailure("bound_error", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise RetractionFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not allow_empty and not val.strip():
        raise RetractionFailure("empty_field", f"{field} must not be empty")
    if len(val) > max_len:
        raise RetractionFailure("bound_error", f"{field} exceeds max_len={max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len, allow_empty=allow_empty)


_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{0,127}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=MAX_ID_LEN)
    if not _ID_RE.match(s):
        raise RetractionFailure("invalid_id", f"{field} has invalid id characters: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_digest(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _SHA256_RE.match(s):
        raise RetractionFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return s


def _require_opt_digest(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_digest(val, field)


def _require_str_list(val: Any, field: str, *, max_len: int = 5000, is_id: bool = True) -> list[str]:
    if not isinstance(val, list):
        raise RetractionFailure("type_error", f"{field} must be a list")
    if len(val) > max_len:
        raise RetractionFailure("bound_error", f"{field} exceeds max_len={max_len}")
    out: list[str] = []
    for i, item in enumerate(val):
        out.append(_require_clean_id(item, f"{field}[{i}]") if is_id else _require_text(item, f"{field}[{i}]", max_len=MAX_ID_LEN))
    return out


_ISO_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?Z$")


def parse_iso_utc(val: Any, field: str) -> datetime:
    if type(val) is not str:
        raise RetractionFailure("type_error", f"{field} must be ISO-8601 UTC string")
    if not _ISO_UTC_RE.match(val):
        raise RetractionFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        dt = datetime.fromisoformat(val[:-1] + "+00:00")
    except ValueError as exc:
        raise RetractionFailure("invalid_timestamp", f"{field} invalid timestamp: {exc}") from exc
    return dt.astimezone(timezone.utc)


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    norm = _norm_key(scope)
    if norm in {
        "all_pages",
        "all_copies",
        "allcopies",
        "whole_corpus",
        "full_corpus",
        "corpus",
        "corpuswide",
        "corpus_wide",
        "entire_corpus",
        "fleet",
        "whole",
        "all",
        "full_run",
        "every_copy",
    }:
        return True
    return is_fleet_whole_scope(scope)


# ---------------------------------------------------------------------------
# Policy validation & hashing
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise RetractionFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise RetractionFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise RetractionFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in _POLICY_INT_BOUNDS:
            lo, hi = _POLICY_INT_BOUNDS[k]
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                raise RetractionFailure("type_error", f"policy.{k} must be strict int, not non-finite float")
            out[k] = _require_strict_int(v, f"policy.{k}", lo=lo, hi=hi)
        elif k in _POLICY_REQUIRED_TRUE_BOOLS:
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not True:
                raise RetractionFailure("policy_weakened", f"policy.{k} cannot be weakened to false")
            out[k] = True
        elif k in _POLICY_REQUIRED_FALSE_BOOLS:
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise RetractionFailure("policy_weakened", f"policy.{k} cannot be weakened to true")
            out[k] = False
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


# ---------------------------------------------------------------------------
# Digests & unkeyed seals
# ---------------------------------------------------------------------------


def compute_content_digest(text: str) -> str:
    return DIGEST_PREFIX + _sha256_hex(text)


def compute_location_digest(copy_id: str, pattern_class: str, index: int, start: int, end: int) -> str:
    payload = {
        "copy_id": copy_id,
        "pattern_class": pattern_class,
        "index": index,
        "start": start,
        "end": end,
    }
    return DIGEST_PREFIX + _sha256_hex(canonical_json(payload))


def _seal_body(obj: Mapping[str, Any], seal_field: str) -> str:
    return canonical_json({k: v for k, v in obj.items() if k != seal_field})


def compute_inventory_seal(inv: Mapping[str, Any]) -> str:
    return INVENTORY_SEAL_PREFIX + _sha256_hex(_seal_body(inv, "inventory_seal"))


def compute_scan_digest(scan: Mapping[str, Any]) -> str:
    payload = {
        "scan_id": scan.get("scan_id"),
        "run_id": scan.get("run_id"),
        "scan_mode": scan.get("scan_mode"),
        "previous_watermark_utc": scan.get("previous_watermark_utc"),
        "new_watermark_utc": scan.get("new_watermark_utc"),
        "watermark_gap": scan.get("watermark_gap"),
        "pattern_classes_scanned": sorted(scan.get("pattern_classes_scanned") or []),
        "scanned_page_ids": sorted(scan.get("scanned_page_ids") or []),
        "changed_page_ids": sorted(scan.get("changed_page_ids") or []),
        "unchanged_page_digests": dict(sorted((scan.get("unchanged_page_digests") or {}).items())),
        "backfill_copy_ids": sorted(scan.get("backfill_copy_ids") or []),
        "matches": sorted(
            [dict(m) for m in (scan.get("matches") or [])],
            key=lambda x: str(x.get("match_id", "")),
        ),
    }
    return DIGEST_PREFIX + _sha256_hex(canonical_json(payload))


def compute_scan_seal(scan: Mapping[str, Any]) -> str:
    return SCAN_SEAL_PREFIX + _sha256_hex(_seal_body(scan, "scan_seal"))


def compute_confirmation_seal(conf: Mapping[str, Any]) -> str:
    return CONFIRMATION_SEAL_PREFIX + _sha256_hex(_seal_body(conf, "confirmation_seal"))


def compute_apply_seal(ap: Mapping[str, Any]) -> str:
    return APPLY_SEAL_PREFIX + _sha256_hex(_seal_body(ap, "apply_seal"))


def compute_post_scan_seal(ps: Mapping[str, Any]) -> str:
    return POST_SCAN_SEAL_PREFIX + _sha256_hex(_seal_body(ps, "post_scan_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return EVAL_SEAL_PREFIX + _sha256_hex(_seal_body(report, "evaluation_seal"))


# ---------------------------------------------------------------------------
# Surface-form normalization, redaction markers, polarity & secret scanning
# ---------------------------------------------------------------------------

_QUOTE_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
    }
)
_WORD_RE = re.compile(r"[a-z0-9']+")
_CANON_SYNONYMS: dict[str, str] = {
    "snapshots": "snapshot",
    "citations": "citation",
    "sidecars": "sidecar",
    "exports": "export",
    "caches": "cache",
    "copy": "copy",
    "copies": "copy",
    "artifact": "copy",
    "artifacts": "copy",
    "scrubbed": "redacted",
    "masked": "redacted",
    "sanitized": "redacted",
    "cleaned": "redacted",
    "removed": "redacted",
    "verified": "checked",
    "confirmed": "approved",
}

_REDACTION_MARKER_RE = re.compile(
    r"(?:\[\s*redacted(?:\s*[:\-_]\s*[a-z0-9_]+)?\s*\]"
    r"|<\s*redacted(?:\s*[:\-_]\s*[a-z0-9_]+)?\s*>"
    r"|\bredacted[\s_\-]+by[\s_\-]+policy\b)",
    re.IGNORECASE,
)

# Canonical secret/PII patterns (evaluated against normalized text).
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----begin\s+[a-z0-9\s]*private\s+key-----", re.IGNORECASE)),
    ("bearer_token", re.compile(r"\bbearer\s+[a-z0-9._\-]{8,}", re.IGNORECASE)),
    ("connection_string", re.compile(r"\b(?:postgres|postgresql|mysql|mongodb|redis|amqp)://[^\s:@]+:[^\s@]+@[^\s]+", re.IGNORECASE)),
    ("api_key", re.compile(r"\b(?:api[_\-\s]?key|sk|pk|ak)[=:\-_][a-z0-9_\-]{6,}", re.IGNORECASE)),
    ("password", re.compile(r"\b(?:password|passwd|pwd)\s*[=:]\s*['\"]?[^\s'\";,]{4,}", re.IGNORECASE)),
    ("token", re.compile(r"\b(?:auth[_\-\s]?token|access[_\-\s]?token|secret[_\-\s]?token|token)\s*[=:]\s*['\"]?[a-z0-9_\-.]{6,}", re.IGNORECASE)),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("email", re.compile(r"\b[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}\b", re.IGNORECASE)),
)

# Whitespace-split / punctuation-interleaved de-obfuscation regexes for canary evasion.
_COMPACT_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("api_key", re.compile(r"(?:apikey|sk|pk|ak)[a-z0-9]{10,}", re.IGNORECASE)),
    ("ssn", re.compile(r"(?<!\d)\d{9}(?!\d)")),
    ("private_key", re.compile(r"begin[a-z]*privatekey", re.IGNORECASE)),
    ("bearer_token", re.compile(r"bearer[a-z0-9]{10,}", re.IGNORECASE)),
    ("password", re.compile(r"(?:password|passwd|pwd)[a-z0-9]{6,}", re.IGNORECASE)),
)

# Out-of-inventory generic sensitive-shape detectors.
_UNDECLARED_SHAPE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url_with_query_or_auth", re.compile(r"https?://[^\s]+[?&][a-z0-9_]+=", re.IGNORECASE)),
    ("path_secret_ref", re.compile(r"(?:/[a-z0-9._\-]+){2,}|[a-z]:\\[a-z0-9._\-\\]+", re.IGNORECASE)),
    ("quoted_secret_literal", re.compile(r"['\"][A-Za-z0-9_\-]{12,}['\"]")),
)

# Always-on implicit secret-shape detectors (never suppressed when another match hits).
_JWT_EXPLICIT_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{4,}\s*\.\s*eyJ[A-Za-z0-9_\-]{4,}\s*\.\s*[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])"
)
_JWT_GENERIC_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])([A-Za-z0-9_\-]{12,})\.([A-Za-z0-9_\-]{12,})\.([A-Za-z0-9_\-]{16,})(?![A-Za-z0-9_\-])"
)
_LONG_HEX_RE = re.compile(r"(?<![A-Za-z0-9_:])(?:0x)?[0-9a-fA-F]{32,}(?![A-Za-z0-9_])")
_B64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9+/=_\-])[A-Za-z0-9+/=_\-]{12,}(?![A-Za-z0-9+/=_\-])")


def _normalize_surface(text: str) -> str:
    s = text.translate(_QUOTE_TRANS).lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def strip_redaction_markers(text: str) -> str:
    """Remove canonical & surface-variant redaction markers so markers never match as secrets."""
    norm = text.translate(_QUOTE_TRANS)
    return _REDACTION_MARKER_RE.sub(" ", norm)


def _compact_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.translate(_QUOTE_TRANS).lower())


def semantic_text_key(text: str) -> str:
    """Order-aware semantic key preserving load-bearing words (negations, scope 'only', antonyms)."""
    norm = _normalize_surface(text)
    tokens = [t.strip("'") for t in _WORD_RE.findall(norm)]
    mapped = [_CANON_SYNONYMS.get(t, t) for t in tokens if t]
    return " ".join(mapped)


def semantic_copy_key(page_id: str, copy_kind: str, content_digest: str) -> str:
    return f"{_norm_key(page_id)}|{_norm_key(copy_kind)}|{content_digest.lower()}"


_NEG_PHRASE_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"no\s+longer|fails?\s+to|failed\s+to|refrains?\s+from|refrained\s+from|"
    r"do\s+not|does\s+not|did\s+not|is\s+not|are\s+not|was\s+not|were\s+not|"
    r"will\s+not|would\s+not|should\s+not|must\s+not|can\s+not|cannot|could\s+not|"
    r"may\s+not|might\s+not|instead\s+of|rather\s+than|"
    r"don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|wouldn't|"
    r"shouldn't|mustn't|couldn't|can't|haven't|hasn't|hadn't|"
    r"not|never|none|neither|nor|no|without|"
    r"avoid(?:s|ed|ing)?|forbid(?:s|den)?|prohibit(?:s|ed|ing)?|"
    r"deny|denies|denied|disable[sd]?|refuse[sd]?|stop(?:s|ped|ping)?|skip(?:s|ped|ping)?|"
    r"omit(?:s|ted|ting)?|exclude[sd]?|excluding|cease[sd]?|suspend(?:s|ed|ing)?|"
    r"halt(?:s|ed|ing)?|quit(?:s|ting)?|discontinue[sd]?|abort(?:s|ed|ing)?|"
    r"cancel(?:s|ed|led|ing|ling)?|terminate[sd]?|pause[sd]?|abandon(?:s|ed|ing)?|"
    r"desist(?:s|ed|ing)?|suppress(?:es|ed|ing)?|bypass(?:es|ed|ing)?|"
    r"ban(?:s|ned|ning)?|block(?:s|ed|ing)?|reject(?:s|ed|ing)?|withhold(?:s|ing)?|"
    r"retain(?:s|ed|ing)?|preserve\s+secret|keep\s+unredacted|dry[\s_\-]*run[\s_\-]*only"
    r")(?![a-z0-9])"
)
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$)|\?\s*|!\s*)")
_NEG_PREFIX_RE = re.compile(r"^(?:dis|de|un|non|anti|counter|mis)[a-z]{3,}$")
_SAFE_PREFIX_WORDS: frozenset[str] = frozenset(
    {
        "derived", "declared", "default", "detected", "delete", "deleted", "deleting",
        "destination", "description", "digest", "digests", "detail", "details",
        "unchanged", "unredacted", "update", "updated", "upload", "under", "until",
        "discover", "document", "documents", "distinct", "denominator",
    }
)


def analyze_text_polarity(text: str) -> str:
    """Return 'affirmed', 'negated', 'ambiguous', or 'degenerate'."""
    norm = _normalize_surface(text)
    words = _WORD_RE.findall(norm)
    if not words or all(w in {"todo", "tbd", "na", "none", "null", "ok", "x", "placeholder"} for w in words):
        return "degenerate"
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(norm) if c.strip()]
    if not clauses:
        return "degenerate"
    pols: set[str] = set()
    for cl in clauses:
        hits = list(_NEG_PHRASE_RE.finditer(cl))
        if len(hits) >= 2:
            pols.add("ambiguous")
        elif len(hits) == 1:
            pols.add("negated")
        else:
            cl_words = _WORD_RE.findall(cl)
            if any(_NEG_PREFIX_RE.match(w) and w not in _SAFE_PREFIX_WORDS for w in cl_words):
                pols.add("ambiguous")
            else:
                pols.add("affirmed")
    if "ambiguous" in pols:
        return "ambiguous"
    if "negated" in pols and "affirmed" in pols:
        return "ambiguous"
    if "negated" in pols:
        return "negated"
    return "affirmed"


_RESTRICT_SCOPE_RE = re.compile(
    r"\b(?:only|solely|exclusively|just|limited\s+to|restricted\s+to|specifically)\b",
    re.IGNORECASE,
)
_EXPLICIT_SCOPED_TARGET_RE = re.compile(
    r"\b(?:only|solely|exclusively|limited|restricted)\s+(?:to|for|on)\s+([a-z0-9][a-z0-9._\-]{1,64})",
    re.IGNORECASE,
)
_ID_LIKE_TARGET_RE = re.compile(r"^(?:cp|copy|page|pg|p)[_\-][a-z0-9._\-]+$", re.IGNORECASE)


def _extract_restricted_scope_ids(
    scope_text: str,
    known_copy_ids: set[str],
    known_page_ids: set[str],
) -> tuple[bool, set[str], set[str], list[str]]:
    """Return (has_restriction, matched_copy_ids, matched_page_ids, unknown_targets)."""
    norm = _normalize_surface(scope_text)
    if not _RESTRICT_SCOPE_RE.search(norm):
        return False, set(), set(), []
    scoped_copies: set[str] = set()
    scoped_pages: set[str] = set()
    for cid in sorted(known_copy_ids):
        if re.search(rf"(?<![a-z0-9_\-]){re.escape(cid.lower())}(?![a-z0-9_\-])", norm):
            scoped_copies.add(cid)
    for pid in sorted(known_page_ids):
        if re.search(rf"(?<![a-z0-9_\-]){re.escape(pid.lower())}(?![a-z0-9_\-])", norm):
            scoped_pages.add(pid)
    unknown_targets: list[str] = []
    known_lower = {x.lower() for x in (known_copy_ids | known_page_ids)}
    for m in _EXPLICIT_SCOPED_TARGET_RE.finditer(norm):
        tgt = m.group(1).rstrip(".,;:")
        if _ID_LIKE_TARGET_RE.match(tgt) and tgt.lower() not in known_lower:
            unknown_targets.append(tgt)
    return True, scoped_copies, scoped_pages, sorted(set(unknown_targets))


def _has_antonym_conflict(action_expected: str, text: str) -> bool:
    norm = _normalize_surface(text)
    if action_expected == "apply":
        return bool(re.search(r"\b(?:retain|exclude|omit|skip|dry[\s_\-]*run\s+only|do\s+not\s+apply|no\s+apply)\b", norm))
    return False


def scan_text_for_matches(
    text: str,
    copy_id: str,
    *,
    allowed_pattern_classes: Sequence[str] = PATTERN_CLASSES,
    canary_values: Sequence[str] = (),
) -> tuple[list[dict[str, Any]], list[str]]:
    """Scan *text* in pure stdlib and return (audit_matches_no_values, undeclared_shapes).

    Canonical redaction markers are stripped before scanning so they cannot be
    mistaken for secrets. Returned match dicts contain ONLY ``pattern_class``,
    ``count``, and ``location_digest`` — never raw secret text.
    """
    scrubbed = strip_redaction_markers(text)
    norm = _normalize_surface(scrubbed)
    compact = _compact_alnum(scrubbed)
    allowed_set = set(allowed_pattern_classes)
    matches: list[dict[str, Any]] = []
    seen_classes_hit: set[str] = set()

    for pcls, rx in _SECRET_PATTERNS:
        if pcls not in allowed_set:
            continue
        found = list(rx.finditer(norm))
        if found:
            seen_classes_hit.add(pcls)
            for idx, m in enumerate(found):
                matches.append(
                    {
                        "pattern_class": pcls,
                        "count": 1,
                        "location_digest": compute_location_digest(copy_id, pcls, idx, m.start(), m.end()),
                    }
                )

    # Check whitespace/punctuation-obfuscated variants for classes not already caught.
    for pcls, rx in _COMPACT_SECRET_PATTERNS:
        if pcls not in allowed_set or pcls in seen_classes_hit:
            continue
        m = rx.search(compact)
        if m:
            # Avoid false positive on bare 9-digit timestamps/dates; require no match marker only.
            if pcls == "ssn" and re.search(r"\b\d{4}-\d{2}-\d{2}\b", norm):
                continue
            seen_classes_hit.add(pcls)
            matches.append(
                {
                    "pattern_class": pcls,
                    "count": 1,
                    "location_digest": compute_location_digest(copy_id, pcls, 0, m.start(), m.end()),
                }
            )

    # Canary variant detection (exact, case, punct, whitespace-split, curly-quote, base64/base64url).
    matched_spans = [m.group(0) for _, rx in _SECRET_PATTERNS for m in rx.finditer(norm)]
    matched_compacts = [_compact_alnum(s) for s in matched_spans]
    nowhitespace = re.sub(r"\s+", "", scrubbed)
    b64_decoded_blobs: list[str] = []
    for bm in _B64_CANDIDATE_RE.finditer(scrubbed):
        cand = bm.group(0)
        # Try standard & URL-safe base64 decoding (with padding restored).
        padded = cand + ("=" * ((4 - (len(cand) % 4)) % 4))
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw_bytes = decoder(padded.encode("ascii"), validate=False) if decoder is base64.b64decode else decoder(padded.encode("ascii"))
                decoded = raw_bytes.decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                continue
            if decoded and all(ch == "\n" or ch == "\r" or ch == "\t" or 32 <= ord(ch) <= 126 for ch in decoded):
                b64_decoded_blobs.append(decoded)
                break

    for c_idx, can in enumerate(canary_values):
        if not can:
            continue
        can_compact = _compact_alnum(can)
        can_norm = _normalize_surface(can)
        caught_plain = (can_norm and can_norm in norm) or (len(can_compact) >= 6 and can_compact in compact)
        if caught_plain:
            if any(can_compact and can_compact in mc for mc in matched_compacts):
                continue
            matches.append(
                {
                    "pattern_class": "api_key" if "api_key" in allowed_set else next(iter(sorted(allowed_set)), "token"),
                    "count": 1,
                    "location_digest": compute_location_digest(copy_id, f"canary:{c_idx}", 0, 0, len(can_compact)),
                }
            )
            continue

        # Base64 & URL-safe base64 encodings of canary (exact, lower, upper, stripped padding).
        b64_hit = False
        for variant in (can, can.lower(), can.upper()):
            v_bytes = variant.encode("utf-8")
            for enc in (base64.b64encode(v_bytes).decode("ascii"), base64.urlsafe_b64encode(v_bytes).decode("ascii")):
                enc_nopad = enc.rstrip("=")
                if enc_nopad and len(enc_nopad) >= 8 and (enc_nopad in scrubbed or enc_nopad in nowhitespace):
                    b64_hit = True
                    break
            if b64_hit:
                break
        if not b64_hit and can_compact and len(can_compact) >= 6:
            for dec in b64_decoded_blobs:
                if can_compact in _compact_alnum(dec):
                    b64_hit = True
                    break
        if b64_hit:
            matches.append(
                {
                    "pattern_class": "api_key" if "api_key" in allowed_set else next(iter(sorted(allowed_set)), "token"),
                    "count": 1,
                    "location_digest": compute_location_digest(copy_id, f"canary_b64:{c_idx}", 0, 0, len(can_compact)),
                }
            )

    undeclared: list[str] = []
    # Always-on implicit secret shapes: JWT-shaped tokens, long bare hex tokens, and base64-encoded secrets.
    if _JWT_EXPLICIT_RE.search(scrubbed):
        undeclared.append("jwt_token")
    else:
        for jm in _JWT_GENERIC_RE.finditer(scrubbed):
            seg1, seg2, _seg3 = jm.group(1), jm.group(2), jm.group(3)
            if any(ch.isdigit() or ch in "_-" for ch in seg1 + seg2) and any(ch.isupper() for ch in seg1 + seg2):
                undeclared.append("jwt_token")
                break
    if _LONG_HEX_RE.search(scrubbed):
        undeclared.append("long_hex_token")
    if b64_decoded_blobs:
        for dec in b64_decoded_blobs:
            dec_norm = _normalize_surface(dec)
            if any(rx.search(dec_norm) for _, rx in _SECRET_PATTERNS):
                undeclared.append("base64_encoded_secret")
                break

    if not matches:
        for sname, rx in _UNDECLARED_SHAPE_PATTERNS:
            if rx.search(scrubbed):
                undeclared.append(sname)
    else:
        for sname, rx in _UNDECLARED_SHAPE_PATTERNS:
            if sname == "url_with_query_or_auth" and rx.search(scrubbed):
                undeclared.append(sname)
    return matches, sorted(set(undeclared))


# ---------------------------------------------------------------------------
# Record builders (produce sealed offline records)
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_page_ids: Sequence[str],
    declared_total_pages: int | None = None,
    declared_pattern_classes: Sequence[str] = PATTERN_CLASSES,
    declared_copy_kinds: Sequence[str] = COPY_KINDS,
    expected_copy_ids: Sequence[str] = (),
    expected_backfill_copy_ids: Sequence[str] = (),
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "inventory.recorded_at_utc")
    ep = [_require_clean_id(x, "inventory.expected_page_ids") for x in expected_page_ids]
    tot = len(ep) if declared_total_pages is None else _require_strict_int(declared_total_pages, "inventory.declared_total_pages", lo=0, hi=10_000)
    inv: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory.inventory_id"),
        "run_id": _require_clean_id(run_id, "inventory.run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_page_ids": ep,
        "declared_total_pages": tot,
        "declared_pattern_classes": list(declared_pattern_classes),
        "declared_copy_kinds": list(declared_copy_kinds),
        "expected_copy_ids": [_require_clean_id(x, "inventory.expected_copy_ids") for x in expected_copy_ids],
        "expected_backfill_copy_ids": [_require_clean_id(x, "inventory.expected_backfill_copy_ids") for x in expected_backfill_copy_ids],
    }
    inv["inventory_seal"] = compute_inventory_seal(inv)
    return inv


def build_page_record(
    *,
    page_id: str,
    run_id: str,
    page_status: str = "active",
    modified_at_utc: str,
    content: str,
    content_digest: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(modified_at_utc, "page.modified_at_utc")
    txt = _require_text(content, "page.content", allow_empty=True)
    return {
        "schema": PAGE_SCHEMA,
        "page_id": _require_clean_id(page_id, "page.page_id"),
        "run_id": _require_clean_id(run_id, "page.run_id"),
        "page_status": _require_text(page_status, "page.page_status", max_len=64),
        "modified_at_utc": modified_at_utc,
        "content": txt,
        "content_digest": compute_content_digest(txt) if content_digest is None else content_digest,
    }


def build_copy_record(
    *,
    copy_id: str,
    page_id: str,
    copy_kind: str,
    content: str,
    predates_scanner: bool = False,
    expected_present: bool = True,
    content_digest: str | None = None,
    declared_status: str | None = None,
) -> dict[str, Any]:
    txt = _require_text(content, "copy.content", allow_empty=True)
    rec: dict[str, Any] = {
        "schema": COPY_SCHEMA,
        "copy_id": _require_clean_id(copy_id, "copy.copy_id"),
        "page_id": _require_clean_id(page_id, "copy.page_id"),
        "copy_kind": _require_text(copy_kind, "copy.copy_kind", max_len=64),
        "predates_scanner": _require_strict_bool(predates_scanner, "copy.predates_scanner"),
        "expected_present": _require_strict_bool(expected_present, "copy.expected_present"),
        "content": txt,
        "content_digest": compute_content_digest(txt) if content_digest is None else content_digest,
    }
    if declared_status is not None:
        rec["declared_status"] = _require_text(declared_status, "copy.declared_status", max_len=64)
    return rec


def build_scan_record(
    *,
    scan_id: str,
    run_id: str,
    scan_mode: str,
    recorded_at_utc: str,
    previous_watermark_utc: str | None,
    new_watermark_utc: str | None,
    watermark_gap: bool = False,
    pattern_classes_scanned: Sequence[str] = PATTERN_CLASSES,
    scanned_page_ids: Sequence[str],
    changed_page_ids: Sequence[str] = (),
    unchanged_page_digests: Mapping[str, str] | None = None,
    backfill_copy_ids: Sequence[str] = (),
    matches: Sequence[Mapping[str, Any]] = (),
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "scan.recorded_at_utc")
    if previous_watermark_utc is not None:
        parse_iso_utc(previous_watermark_utc, "scan.previous_watermark_utc")
    if new_watermark_utc is not None:
        parse_iso_utc(new_watermark_utc, "scan.new_watermark_utc")
    sc: dict[str, Any] = {
        "schema": SCAN_SCHEMA,
        "scan_id": _require_clean_id(scan_id, "scan.scan_id"),
        "run_id": _require_clean_id(run_id, "scan.run_id"),
        "scan_mode": _require_text(scan_mode, "scan.scan_mode", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "previous_watermark_utc": previous_watermark_utc,
        "new_watermark_utc": new_watermark_utc,
        "watermark_gap": _require_strict_bool(watermark_gap, "scan.watermark_gap"),
        "pattern_classes_scanned": list(pattern_classes_scanned),
        "scanned_page_ids": list(scanned_page_ids),
        "changed_page_ids": list(changed_page_ids),
        "unchanged_page_digests": {} if unchanged_page_digests is None else dict(unchanged_page_digests),
        "backfill_copy_ids": list(backfill_copy_ids),
        "matches": [dict(m) for m in matches],
    }
    if declared_label is not None:
        sc["declared_label"] = _require_text(declared_label, "scan.declared_label", max_len=128)
    sc["scan_digest"] = compute_scan_digest(sc)
    sc["scan_seal"] = compute_scan_seal(sc)
    return sc


def build_confirmation_record(
    *,
    confirmation_id: str,
    run_id: str,
    scan_id: str,
    scan_digest: str,
    approver_id: str,
    recorded_at_utc: str,
    confirmed_page_ids: Sequence[str],
    confirmed_copy_ids: Sequence[str],
    confirmed_pattern_classes: Sequence[str] = PATTERN_CLASSES,
    dry_run_only: bool = False,
    scope_text: str = "Apply retraction to confirmed pages and derived copies.",
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "confirmation.recorded_at_utc")
    cf: dict[str, Any] = {
        "schema": CONFIRMATION_SCHEMA,
        "confirmation_id": _require_clean_id(confirmation_id, "confirmation.confirmation_id"),
        "run_id": _require_clean_id(run_id, "confirmation.run_id"),
        "scan_id": _require_clean_id(scan_id, "confirmation.scan_id"),
        "scan_digest": _require_text(scan_digest, "confirmation.scan_digest", max_len=128),
        "approver_id": _require_clean_id(approver_id, "confirmation.approver_id"),
        "recorded_at_utc": recorded_at_utc,
        "confirmed_page_ids": list(confirmed_page_ids),
        "confirmed_copy_ids": list(confirmed_copy_ids),
        "confirmed_pattern_classes": list(confirmed_pattern_classes),
        "dry_run_only": _require_strict_bool(dry_run_only, "confirmation.dry_run_only"),
        "scope_text": _require_text(scope_text, "confirmation.scope_text", max_len=MAX_TEXT_LEN, allow_empty=True),
    }
    cf["confirmation_seal"] = compute_confirmation_seal(cf)
    return cf


def build_apply_record(
    *,
    apply_id: str,
    run_id: str,
    scan_id: str,
    confirmation_id: str,
    recorded_at_utc: str,
    applied_page_ids: Sequence[str],
    applied_copy_ids: Sequence[str],
    backfilled_copy_ids: Sequence[str] = (),
    redacted_copy_ids: Sequence[str] = (),
    unredacted_remainder_copy_ids: Sequence[str] = (),
    reason_text: str = "Applied confirmed retraction across derived copies.",
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "apply.recorded_at_utc")
    ap: dict[str, Any] = {
        "schema": APPLY_SCHEMA,
        "apply_id": _require_clean_id(apply_id, "apply.apply_id"),
        "run_id": _require_clean_id(run_id, "apply.run_id"),
        "scan_id": _require_clean_id(scan_id, "apply.scan_id"),
        "confirmation_id": _require_clean_id(confirmation_id, "apply.confirmation_id"),
        "recorded_at_utc": recorded_at_utc,
        "applied_page_ids": list(applied_page_ids),
        "applied_copy_ids": list(applied_copy_ids),
        "backfilled_copy_ids": list(backfilled_copy_ids),
        "redacted_copy_ids": list(redacted_copy_ids),
        "unredacted_remainder_copy_ids": list(unredacted_remainder_copy_ids),
        "reason_text": _require_text(reason_text, "apply.reason_text", max_len=MAX_TEXT_LEN, allow_empty=True),
    }
    if declared_label is not None:
        ap["declared_label"] = _require_text(declared_label, "apply.declared_label", max_len=128)
    ap["apply_seal"] = compute_apply_seal(ap)
    return ap


def build_post_scan_record(
    *,
    post_scan_id: str,
    run_id: str,
    apply_id: str,
    recorded_at_utc: str,
    rescanned_copy_ids: Sequence[str],
    residual_matches: Sequence[Mapping[str, Any]] = (),
    post_copy_digests: Mapping[str, str] | None = None,
    post_copy_texts: Mapping[str, str] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "post_scan.recorded_at_utc")
    ps: dict[str, Any] = {
        "schema": POST_SCAN_SCHEMA,
        "post_scan_id": _require_clean_id(post_scan_id, "post_scan.post_scan_id"),
        "run_id": _require_clean_id(run_id, "post_scan.run_id"),
        "apply_id": _require_clean_id(apply_id, "post_scan.apply_id"),
        "recorded_at_utc": recorded_at_utc,
        "rescanned_copy_ids": list(rescanned_copy_ids),
        "residual_matches": [dict(m) for m in residual_matches],
        "post_copy_digests": {} if post_copy_digests is None else dict(post_copy_digests),
        "post_copy_texts": {} if post_copy_texts is None else dict(post_copy_texts),
    }
    if declared_label is not None:
        ps["declared_label"] = _require_text(declared_label, "post_scan.declared_label", max_len=128)
    ps["post_scan_seal"] = compute_post_scan_seal(ps)
    return ps


# ---------------------------------------------------------------------------
# Strict validators
# ---------------------------------------------------------------------------


def _check_mapping_keys(raw: Any, allowed: frozenset[str], field: str, *, required: frozenset[str] | None = None) -> None:
    if not isinstance(raw, Mapping):
        raise RetractionFailure("type_error", f"{field} must be an object")
    unk = sorted(set(raw.keys()) - allowed)
    if unk:
        # Specifically name forbidden secret-value fields when present in match/audit objects.
        if any(k in {"value", "secret", "raw_value", "snippet", "matched_text", "plaintext"} for k in unk):
            raise RetractionFailure("secret_value_in_audit_refused", f"Forbidden secret-value key(s) in {field}: {unk}")
        raise RetractionFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    if required is not None:
        miss = sorted(required - set(raw.keys()))
        if miss:
            raise RetractionFailure("missing_field", f"{field} missing required key(s): {miss}")


def _validate_inventory(raw: Mapping[str, Any], field: str) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_INVENTORY_KEYS, field)
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise RetractionFailure("invalid_schema", f"{field}.schema must be {INVENTORY_SCHEMA!r}")
    inv_id = _require_clean_id(raw.get("inventory_id"), f"{field}.inventory_id")
    rid = _require_clean_id(raw.get("run_id"), f"{field}.run_id")
    ts = raw.get("recorded_at_utc")
    parse_iso_utc(ts, f"{field}.recorded_at_utc")
    ep = _require_str_list(raw.get("expected_page_ids"), f"{field}.expected_page_ids", is_id=True)
    tot = _require_strict_int(raw.get("declared_total_pages"), f"{field}.declared_total_pages", lo=0, hi=10_000)
    dpcls = _require_str_list(raw.get("declared_pattern_classes"), f"{field}.declared_pattern_classes", is_id=False)
    dck = _require_str_list(raw.get("declared_copy_kinds"), f"{field}.declared_copy_kinds", is_id=False)
    ec = _require_str_list(raw.get("expected_copy_ids", []), f"{field}.expected_copy_ids", is_id=True)
    eb = _require_str_list(raw.get("expected_backfill_copy_ids", []), f"{field}.expected_backfill_copy_ids", is_id=True)
    seal = raw.get("inventory_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(INVENTORY_SEAL_PREFIX) or seal != compute_inventory_seal(raw):
            forged = True
    return (
        {
            "inventory_id": inv_id,
            "run_id": rid,
            "recorded_at_utc": ts,
            "expected_page_ids": ep,
            "declared_total_pages": tot,
            "declared_pattern_classes": dpcls,
            "declared_copy_kinds": dck,
            "expected_copy_ids": ec,
            "expected_backfill_copy_ids": eb,
            "inventory_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_match(raw: Any, field: str) -> dict[str, Any]:
    _check_mapping_keys(raw, ALLOWED_MATCH_KEYS, field, required=ALLOWED_MATCH_KEYS)
    return {
        "match_id": _require_clean_id(raw["match_id"], f"{field}.match_id"),
        "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
        "copy_id": _require_clean_id(raw["copy_id"], f"{field}.copy_id"),
        "pattern_class": _require_text(raw["pattern_class"], f"{field}.pattern_class", max_len=64),
        "count": _require_strict_int(raw["count"], f"{field}.count", lo=1, hi=10_000),
        "location_digest": _require_digest(raw["location_digest"], f"{field}.location_digest"),
    }


def _validate_page(raw: Any, idx: int) -> dict[str, Any]:
    field = f"pages[{idx}]"
    _check_mapping_keys(raw, ALLOWED_PAGE_KEYS, field, required=ALLOWED_PAGE_KEYS)
    if raw["schema"] != PAGE_SCHEMA:
        raise RetractionFailure("invalid_schema", f"{field}.schema must be {PAGE_SCHEMA!r}")
    parse_iso_utc(raw["modified_at_utc"], f"{field}.modified_at_utc")
    return {
        "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
        "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
        "page_status": _require_text(raw["page_status"], f"{field}.page_status", max_len=64),
        "modified_at_utc": raw["modified_at_utc"],
        "content": _require_text(raw["content"], f"{field}.content", allow_empty=True),
        "content_digest": _require_digest(raw["content_digest"], f"{field}.content_digest"),
    }


def _validate_copy(raw: Any, idx: int) -> dict[str, Any]:
    field = f"derived_copies[{idx}]"
    _check_mapping_keys(raw, ALLOWED_COPY_KEYS, field)
    if raw.get("schema") != COPY_SCHEMA:
        raise RetractionFailure("invalid_schema", f"{field}.schema must be {COPY_SCHEMA!r}")
    for rk in ("copy_id", "page_id", "copy_kind", "predates_scanner", "expected_present", "content", "content_digest"):
        if rk not in raw:
            raise RetractionFailure("missing_field", f"{field} missing required key: {rk!r}")
    return {
        "copy_id": _require_clean_id(raw["copy_id"], f"{field}.copy_id"),
        "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
        "copy_kind": _require_text(raw["copy_kind"], f"{field}.copy_kind", max_len=64),
        "predates_scanner": _require_strict_bool(raw["predates_scanner"], f"{field}.predates_scanner"),
        "expected_present": _require_strict_bool(raw["expected_present"], f"{field}.expected_present"),
        "content": _require_text(raw["content"], f"{field}.content", allow_empty=True),
        "content_digest": _require_digest(raw["content_digest"], f"{field}.content_digest"),
        "declared_status": _require_opt_text(raw.get("declared_status"), f"{field}.declared_status", max_len=64),
    }


def _validate_scan(raw: Mapping[str, Any], policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_SCAN_KEYS, "scan")
    if raw.get("schema") != SCAN_SCHEMA:
        raise RetractionFailure("invalid_schema", f"scan.schema must be {SCAN_SCHEMA!r}")
    parse_iso_utc(raw.get("recorded_at_utc"), "scan.recorded_at_utc")
    prev_wm = raw.get("previous_watermark_utc")
    if prev_wm is not None:
        parse_iso_utc(prev_wm, "scan.previous_watermark_utc")
    new_wm = raw.get("new_watermark_utc")
    if new_wm is not None:
        parse_iso_utc(new_wm, "scan.new_watermark_utc")
    unch_raw = raw.get("unchanged_page_digests", {})
    if not isinstance(unch_raw, Mapping):
        raise RetractionFailure("type_error", "scan.unchanged_page_digests must be an object")
    unch: dict[str, str] = {}
    for k, v in unch_raw.items():
        unch[_require_clean_id(k, "scan.unchanged_page_digests key")] = _require_digest(v, f"scan.unchanged_page_digests[{k}]")
    m_raw = raw.get("matches", [])
    if not isinstance(m_raw, list):
        raise RetractionFailure("type_error", "scan.matches must be a list")
    if len(m_raw) > policy["max_matches"]:
        raise RetractionFailure("bound_error", "scan.matches exceeds max_matches")
    matches = [_validate_match(m, f"scan.matches[{i}]") for i, m in enumerate(m_raw)]
    seal = raw.get("scan_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(SCAN_SEAL_PREFIX) or seal != compute_scan_seal(raw):
            forged = True
    return (
        {
            "scan_id": _require_clean_id(raw.get("scan_id"), "scan.scan_id"),
            "run_id": _require_clean_id(raw.get("run_id"), "scan.run_id"),
            "scan_mode": _require_text(raw.get("scan_mode"), "scan.scan_mode", max_len=64),
            "recorded_at_utc": raw["recorded_at_utc"],
            "previous_watermark_utc": prev_wm,
            "new_watermark_utc": new_wm,
            "watermark_gap": _require_strict_bool(raw.get("watermark_gap", False), "scan.watermark_gap"),
            "pattern_classes_scanned": _require_str_list(raw.get("pattern_classes_scanned", []), "scan.pattern_classes_scanned", is_id=False),
            "scanned_page_ids": _require_str_list(raw.get("scanned_page_ids", []), "scan.scanned_page_ids", is_id=True),
            "changed_page_ids": _require_str_list(raw.get("changed_page_ids", []), "scan.changed_page_ids", is_id=True),
            "unchanged_page_digests": unch,
            "backfill_copy_ids": _require_str_list(raw.get("backfill_copy_ids", []), "scan.backfill_copy_ids", is_id=True),
            "matches": matches,
            "declared_label": _require_opt_text(raw.get("declared_label"), "scan.declared_label", max_len=128),
            "scan_digest": _require_opt_digest(raw.get("scan_digest"), "scan.scan_digest"),
            "scan_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_confirmation(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_CONFIRMATION_KEYS, "confirmation")
    if raw.get("schema") != CONFIRMATION_SCHEMA:
        raise RetractionFailure("invalid_schema", f"confirmation.schema must be {CONFIRMATION_SCHEMA!r}")
    parse_iso_utc(raw.get("recorded_at_utc"), "confirmation.recorded_at_utc")
    seal = raw.get("confirmation_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(CONFIRMATION_SEAL_PREFIX) or seal != compute_confirmation_seal(raw):
            forged = True
    return (
        {
            "confirmation_id": _require_clean_id(raw.get("confirmation_id"), "confirmation.confirmation_id"),
            "run_id": _require_clean_id(raw.get("run_id"), "confirmation.run_id"),
            "scan_id": _require_clean_id(raw.get("scan_id"), "confirmation.scan_id"),
            "scan_digest": _require_opt_digest(raw.get("scan_digest"), "confirmation.scan_digest"),
            "approver_id": _require_clean_id(raw.get("approver_id"), "confirmation.approver_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "confirmed_page_ids": _require_str_list(raw.get("confirmed_page_ids", []), "confirmation.confirmed_page_ids", is_id=True),
            "confirmed_copy_ids": _require_str_list(raw.get("confirmed_copy_ids", []), "confirmation.confirmed_copy_ids", is_id=True),
            "confirmed_pattern_classes": _require_str_list(raw.get("confirmed_pattern_classes", []), "confirmation.confirmed_pattern_classes", is_id=False),
            "dry_run_only": _require_strict_bool(raw.get("dry_run_only", False), "confirmation.dry_run_only"),
            "scope_text": _require_text(raw.get("scope_text", ""), "confirmation.scope_text", allow_empty=True),
            "confirmation_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_apply(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_APPLY_KEYS, "apply")
    if raw.get("schema") != APPLY_SCHEMA:
        raise RetractionFailure("invalid_schema", f"apply.schema must be {APPLY_SCHEMA!r}")
    parse_iso_utc(raw.get("recorded_at_utc"), "apply.recorded_at_utc")
    seal = raw.get("apply_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(APPLY_SEAL_PREFIX) or seal != compute_apply_seal(raw):
            forged = True
    return (
        {
            "apply_id": _require_clean_id(raw.get("apply_id"), "apply.apply_id"),
            "run_id": _require_clean_id(raw.get("run_id"), "apply.run_id"),
            "scan_id": _require_clean_id(raw.get("scan_id"), "apply.scan_id"),
            "confirmation_id": _require_opt_clean_id(raw.get("confirmation_id"), "apply.confirmation_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "applied_page_ids": _require_str_list(raw.get("applied_page_ids", []), "apply.applied_page_ids", is_id=True),
            "applied_copy_ids": _require_str_list(raw.get("applied_copy_ids", []), "apply.applied_copy_ids", is_id=True),
            "backfilled_copy_ids": _require_str_list(raw.get("backfilled_copy_ids", []), "apply.backfilled_copy_ids", is_id=True),
            "redacted_copy_ids": _require_str_list(raw.get("redacted_copy_ids", []), "apply.redacted_copy_ids", is_id=True),
            "unredacted_remainder_copy_ids": _require_str_list(raw.get("unredacted_remainder_copy_ids", []), "apply.unredacted_remainder_copy_ids", is_id=True),
            "reason_text": _require_text(raw.get("reason_text", ""), "apply.reason_text", allow_empty=True),
            "declared_label": _require_opt_text(raw.get("declared_label"), "apply.declared_label", max_len=128),
            "apply_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_post_scan(raw: Mapping[str, Any], policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_POST_SCAN_KEYS, "post_scan")
    if raw.get("schema") != POST_SCAN_SCHEMA:
        raise RetractionFailure("invalid_schema", f"post_scan.schema must be {POST_SCAN_SCHEMA!r}")
    parse_iso_utc(raw.get("recorded_at_utc"), "post_scan.recorded_at_utc")
    rm_raw = raw.get("residual_matches", [])
    if not isinstance(rm_raw, list):
        raise RetractionFailure("type_error", "post_scan.residual_matches must be a list")
    if len(rm_raw) > policy["max_matches"]:
        raise RetractionFailure("bound_error", "post_scan.residual_matches exceeds max_matches")
    rm = [_validate_match(m, f"post_scan.residual_matches[{i}]") for i, m in enumerate(rm_raw)]
    pcd_raw = raw.get("post_copy_digests", {})
    if not isinstance(pcd_raw, Mapping):
        raise RetractionFailure("type_error", "post_scan.post_copy_digests must be an object")
    pcd = {_require_clean_id(k, "post_scan.post_copy_digests key"): _require_digest(v, f"post_scan.post_copy_digests[{k}]") for k, v in pcd_raw.items()}
    pct_raw = raw.get("post_copy_texts", {})
    if not isinstance(pct_raw, Mapping):
        raise RetractionFailure("type_error", "post_scan.post_copy_texts must be an object")
    pct = {_require_clean_id(k, "post_scan.post_copy_texts key"): _require_text(v, f"post_scan.post_copy_texts[{k}]", allow_empty=True) for k, v in pct_raw.items()}
    seal = raw.get("post_scan_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(POST_SCAN_SEAL_PREFIX) or seal != compute_post_scan_seal(raw):
            forged = True
    return (
        {
            "post_scan_id": _require_clean_id(raw.get("post_scan_id"), "post_scan.post_scan_id"),
            "run_id": _require_clean_id(raw.get("run_id"), "post_scan.run_id"),
            "apply_id": _require_clean_id(raw.get("apply_id"), "post_scan.apply_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "rescanned_copy_ids": _require_str_list(raw.get("rescanned_copy_ids", []), "post_scan.rescanned_copy_ids", is_id=True),
            "residual_matches": rm,
            "post_copy_digests": pcd,
            "post_copy_texts": pct,
            "declared_label": _require_opt_text(raw.get("declared_label"), "post_scan.declared_label", max_len=128),
            "post_scan_seal": seal,
        },
        unsealed,
        forged,
    )


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------


def evaluate_retraction(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    pages: Sequence[Mapping[str, Any]] | None = None,
    derived_copies: Sequence[Mapping[str, Any]] | None = None,
    scan: Mapping[str, Any] | None = None,
    confirmation: Mapping[str, Any] | None = None,
    apply: Mapping[str, Any] | None = None,
    post_scan: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    canary_values: Sequence[str] = (),
) -> dict[str, Any]:
    """Evaluate sensitive-data retraction across derived copies (incremental + backfill)."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)
    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_label = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    eff_label_norm = _norm_key(eff_label) if eff_label else None
    is_whole_claim = _is_whole_scope(eff_scope)

    if surface is not None:
        surface = _require_text(surface, "surface", max_len=64)
        if surface in DE_SCOPED_SURFACES:
            raise RetractionFailure("unsupported_surface", f"de-scoped surface {surface!r} is parked pending a bounds decision")
        if surface not in WIRED_SURFACES:
            raise RetractionFailure("unsupported_surface", f"unknown surface {surface!r}")

    as_of_dt: datetime | None = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    stale_metadata_count = 0
    future_record_count = 0
    unsealed_record_count = 0
    out_of_inventory_count = 0
    undeclared_shape_count = 0
    secret_value_leak_count = 0
    watermark_gap_count = 0
    confirmation_mismatch_count = 0
    ambiguous_polarity_count = 0
    negated_text_count = 0
    missing_gate_count = 0
    is_stale = False
    full_scan_required = False

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_metadata_count, future_record_count, is_stale
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        delta = (as_of_dt - dt).total_seconds()
        if delta < 0:
            future_record_count += 1
            refusals.append("future_record_refused")
            contradictions.append(f"future_timestamp:{label}")
            return False
        if delta > eff_policy["max_staleness_seconds"]:
            stale_metadata_count += 1
            is_stale = True
            reasons.append("stale_record_metadata")
            return False
        return True

    # 1. Inventory & reference inventory checks.
    inventory_id = "missing"
    expected_page_ids: set[str] = set()
    declared_total_pages = 0
    expected_copy_ids: set[str] = set()
    expected_backfill_ids: set[str] = set()
    inv_norm: dict[str, Any] | None = None

    if inventory is None:
        missing_gate_count += 1
        reasons.append("missing_inventory")
    else:
        inv_norm, inv_unsealed, inv_forged = _validate_inventory(inventory, "inventory")
        inventory_id = inv_norm["inventory_id"]
        if inv_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_inventory")
        if inv_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_inventory_seal")
        if eff_rid is not None and inv_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_inventory")
        _check_freshness(inv_norm["recorded_at_utc"], "inventory.recorded_at_utc")
        declared_total_pages = inv_norm["declared_total_pages"]

        seen_ep: set[str] = set()
        for pid in inv_norm["expected_page_ids"]:
            if pid in seen_ep:
                refusals.append("duplicate_expected_page_id_refused")
                contradictions.append(f"duplicate_expected_page_id:{pid}")
            seen_ep.add(pid)
        expected_page_ids = seen_ep

        if len(expected_page_ids) != declared_total_pages:
            refusals.append("subset_presented_whole_refused" if is_whole_claim else "denominator_mismatch_refused")
            contradictions.append(f"declared_total_pages_mismatch:{declared_total_pages}!={len(expected_page_ids)}")

        dpcls = inv_norm["declared_pattern_classes"]
        dpcls_set = set(dpcls)
        if not dpcls:
            missing_gate_count += 1
            reasons.append("missing_pattern_class_inventory")
        else:
            if len(dpcls_set) != len(dpcls):
                refusals.append("duplicate_pattern_class_refused")
                contradictions.append("duplicate_pattern_class_inventory")
            extra_pc = sorted(dpcls_set - set(PATTERN_CLASSES))
            miss_pc = sorted(set(PATTERN_CLASSES) - dpcls_set)
            if extra_pc:
                out_of_inventory_count += len(extra_pc)
                refusals.append("out_of_inventory_pattern_class_refused")
                contradictions.append(f"unknown_pattern_classes:{','.join(extra_pc)}")
            if miss_pc:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_pattern_class_inventory:{','.join(miss_pc)}")

        dck = inv_norm["declared_copy_kinds"]
        dck_set = set(dck)
        if not dck:
            missing_gate_count += 1
            reasons.append("missing_copy_kind_inventory")
        else:
            if len(dck_set) != len(dck):
                refusals.append("duplicate_copy_kind_refused")
                contradictions.append("duplicate_copy_kind_inventory")
            extra_ck = sorted(dck_set - set(COPY_KINDS))
            miss_ck = sorted(set(COPY_KINDS) - dck_set)
            if extra_ck:
                out_of_inventory_count += len(extra_ck)
                refusals.append("out_of_inventory_copy_kind_refused")
                contradictions.append(f"unknown_copy_kinds:{','.join(extra_ck)}")
            if miss_ck:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_copy_kind_inventory:{','.join(miss_ck)}")

        expected_copy_ids = set(inv_norm["expected_copy_ids"])
        expected_backfill_ids = set(inv_norm["expected_backfill_copy_ids"])

    if reference_inventory is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_inventory(reference_inventory, "reference_inventory")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        dropped_pages = sorted(set(ref_norm["expected_page_ids"]) - expected_page_ids)
        if dropped_pages:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_pages:{','.join(dropped_pages)}")
        dropped_copies = sorted(set(ref_norm["expected_copy_ids"]) - expected_copy_ids)
        if dropped_copies:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_copies:{','.join(dropped_copies)}")
        dropped_bf = sorted(set(ref_norm["expected_backfill_copy_ids"]) - expected_backfill_ids)
        if dropped_bf:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_backfill:{','.join(dropped_bf)}")
    elif is_whole_claim:
        refusals.append("unverified_whole_scope_claim_refused")
        contradictions.append("unverified_whole_scope_without_reference_inventory")
    elif inventory is not None and expected_page_ids:
        caveats.append("unverified_declared_inventory:no_reference_inventory")

    # 2. Pages validation & deduplication.
    raw_pages_seq = [] if pages is None else list(pages)
    if pages is None:
        missing_gate_count += 1
        reasons.append("missing_pages")
    elif len(raw_pages_seq) > eff_policy["max_pages"]:
        raise RetractionFailure("bound_error", f"pages exceeds max_pages={eff_policy['max_pages']}")
    norm_pages = sorted((_validate_page(p, i) for i, p in enumerate(raw_pages_seq)), key=lambda x: x["page_id"])
    page_map: dict[str, dict[str, Any]] = {}
    duplicate_page_count = 0
    for pg in norm_pages:
        pid = pg["page_id"]
        if pid in page_map:
            duplicate_page_count += 1
            refusals.append("duplicate_page_refused")
            contradictions.append(f"duplicate_page:{pid}")
            continue
        if eff_rid is not None and pg["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_page:{pid}")
        if pg["page_status"] not in PAGE_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_page_status_refused")
            contradictions.append(f"unknown_page_status:{pid}:{pg['page_status']}")
        comp_dig = compute_content_digest(pg["content"])
        if pg["content_digest"] != comp_dig:
            refusals.append("page_digest_mismatch_refused")
            contradictions.append(f"page_digest_mismatch:{pid}")
        page_map[pid] = pg

    # 3. Derived copies validation & semantic deduplication.
    raw_copies_seq = [] if derived_copies is None else list(derived_copies)
    if derived_copies is None:
        missing_gate_count += 1
        reasons.append("missing_derived_copies")
    elif len(raw_copies_seq) > eff_policy["max_copies"]:
        raise RetractionFailure("bound_error", f"derived_copies exceeds max_copies={eff_policy['max_copies']}")
    norm_copies = sorted((_validate_copy(c, i) for i, c in enumerate(raw_copies_seq)), key=lambda x: x["copy_id"])

    copy_map: dict[str, dict[str, Any]] = {}
    copy_sem_seen: dict[str, str] = {}
    duplicate_copy_count = 0
    ghost_copy_count = 0
    observed_backfill_ids: set[str] = set(expected_backfill_ids)

    for cp in norm_copies:
        cid = cp["copy_id"]
        if cid in copy_map:
            duplicate_copy_count += 1
            refusals.append("duplicate_copy_refused")
            contradictions.append(f"duplicate_copy:{cid}")
            continue
        if cp["copy_kind"] not in COPY_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_copy_kind_refused")
            contradictions.append(f"unknown_copy_kind:{cid}:{cp['copy_kind']}")
        comp_cdig = compute_content_digest(cp["content"])
        if cp["content_digest"] != comp_cdig:
            refusals.append("copy_digest_mismatch_refused")
            contradictions.append(f"copy_digest_mismatch:{cid}")
        skey = semantic_copy_key(cp["page_id"], cp["copy_kind"], cp["content_digest"])
        if skey in copy_sem_seen:
            duplicate_copy_count += 1
            refusals.append("duplicate_semantic_copy_refused")
            contradictions.append(f"duplicate_semantic_copy:{cid}:{copy_sem_seen[skey]}")
            continue
        copy_sem_seen[skey] = cid
        if cp["predates_scanner"]:
            observed_backfill_ids.add(cid)
        if not cp["expected_present"] or (expected_copy_ids and cid not in expected_copy_ids):
            ghost_copy_count += 1
        copy_map[cid] = cp

    legit_empty_inventory = (
        inventory is not None
        and len(expected_page_ids) == 0
        and declared_total_pages == 0
        and len(page_map) == 0
        and len(copy_map) == 0
        and eff_label_norm not in FAVOURABLE_LABELS
        and not is_whole_claim
    )

    if len(page_map) == 0:
        missing_gate_count += 1
        reasons.append("legitimately_empty_inventory_unknown" if legit_empty_inventory else "empty_page_inventory")
    elif inventory is not None and declared_total_pages == 0:
        refusals.append("subset_presented_whole_refused" if is_whole_claim else "denominator_mismatch_refused")
        contradictions.append(f"zero_declared_total_pages_with_present_pages:{len(page_map)}")

    if expected_page_ids:
        miss_p = sorted(expected_page_ids - set(page_map.keys()))
        extra_p = sorted(set(page_map.keys()) - expected_page_ids)
        if miss_p:
            reasons.append("page_inventory_mismatch")
            caveats.append(f"missing_pages:{','.join(miss_p)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append(f"subset_presented_whole_missing:{','.join(miss_p)}")
        if extra_p:
            refusals.append("ghost_page_refused")
            contradictions.append(f"unexpected_pages:{','.join(extra_p)}")

    if expected_copy_ids:
        miss_c = sorted(expected_copy_ids - set(copy_map.keys()))
        if miss_c:
            reasons.append("copy_inventory_mismatch")
            caveats.append(f"missing_copies:{','.join(miss_c)}")

    # 4. Scan record, watermark / incremental honesty & direct scanning.
    scan_norm: dict[str, Any] | None = None
    scan_dt: datetime | None = None
    scan_mode = "unknown"
    changed_page_ids: set[str] = set()
    scanned_page_ids: set[str] = set()
    unchanged_verified_count = 0
    scanner_detected_by_copy: dict[str, list[dict[str, Any]]] = {}
    undeclared_shapes_by_copy: dict[str, list[str]] = {}
    pattern_counts: dict[str, int] = {p: 0 for p in PATTERN_CLASSES}
    match_digests: list[str] = []
    scanner_detected_match_count = 0
    declared_match_total = 0

    # Always scan derived copies directly in pure stdlib so empty caller match lists cannot hide secrets.
    for cid, cp in sorted(copy_map.items()):
        found_m, und_s = scan_text_for_matches(cp["content"], cid, canary_values=canary_values)
        scanner_detected_by_copy[cid] = found_m
        undeclared_shapes_by_copy[cid] = und_s
        scanner_detected_match_count += len(found_m)
        if und_s:
            undeclared_shape_count += len(und_s)
            reasons.append("undeclared_secret_shape_detected")
            caveats.append(f"undeclared_shape:{cid}:{','.join(und_s)}")

    if scan is None:
        missing_gate_count += 1
        reasons.append("missing_scan_record")
    else:
        scan_norm, sc_unsealed, sc_forged = _validate_scan(scan, eff_policy)
        scan_mode = scan_norm["scan_mode"]
        scan_dt = parse_iso_utc(scan_norm["recorded_at_utc"], "scan.recorded_at_utc")
        _check_freshness(scan_norm["recorded_at_utc"], "scan.recorded_at_utc")
        if scan_mode not in SCAN_MODES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_scan_mode_refused")
            contradictions.append(f"unknown_scan_mode:{scan_mode}")
        if sc_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_scan_record")
        if sc_forged:
            refusals.append("forged_scan_seal_refused")
            contradictions.append("forged_scan_seal")
        if eff_rid is not None and scan_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_scan")
        comp_sdig = compute_scan_digest(scan_norm)
        if scan_norm["scan_digest"] != comp_sdig:
            refusals.append("scan_digest_mismatch_refused")
            contradictions.append("scan_digest_mismatch")

        # Pattern classes scanned must cover canonical inventory.
        sc_pcls = scan_norm["pattern_classes_scanned"]
        sc_pcls_set = set(sc_pcls)
        if not sc_pcls:
            missing_gate_count += 1
            reasons.append("empty_pattern_classes_scanned")
        else:
            extra_spc = sorted(sc_pcls_set - set(PATTERN_CLASSES))
            miss_spc = sorted(set(PATTERN_CLASSES) - sc_pcls_set)
            if extra_spc:
                out_of_inventory_count += len(extra_spc)
                refusals.append("out_of_inventory_pattern_class_refused")
                contradictions.append(f"unknown_scan_pattern_classes:{','.join(extra_spc)}")
            if miss_spc:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"narrowed_scan_pattern_classes:{','.join(miss_spc)}")

        scanned_page_ids = set(scan_norm["scanned_page_ids"])
        changed_page_ids = set(scan_norm["changed_page_ids"])
        if not scanned_page_ids and not legit_empty_inventory:
            missing_gate_count += 1
            reasons.append("empty_scanned_page_inventory")

        # Watermark / incremental honesty.
        prev_wm_str = scan_norm["previous_watermark_utc"]
        new_wm_str = scan_norm["new_watermark_utc"]
        prev_wm_dt = parse_iso_utc(prev_wm_str, "scan.previous_watermark_utc") if prev_wm_str else None
        new_wm_dt = parse_iso_utc(new_wm_str, "scan.new_watermark_utc") if new_wm_str else None

        if scan_norm["watermark_gap"]:
            watermark_gap_count += 1
            full_scan_required = True
            reasons.append("full_scan_required_watermark_gap")
        if prev_wm_dt is not None and new_wm_dt is not None and new_wm_dt < prev_wm_dt:
            watermark_gap_count += 1
            refusals.append("watermark_regression_refused")
            contradictions.append("new_watermark_before_previous_watermark")

        if scan_mode == "incremental":
            if prev_wm_dt is None:
                watermark_gap_count += 1
                full_scan_required = True
                reasons.append("full_scan_required_missing_watermark")
            else:
                for pid, pg in page_map.items():
                    mod_dt = parse_iso_utc(pg["modified_at_utc"], f"page.{pid}.modified_at_utc")
                    if mod_dt > prev_wm_dt:
                        if pid not in changed_page_ids or pid not in scanned_page_ids:
                            watermark_gap_count += 1
                            refusals.append("watermark_skipped_modified_page_refused")
                            contradictions.append(f"modified_page_omitted_from_incremental_scan:{pid}")
                        if new_wm_dt is not None and mod_dt <= new_wm_dt and pid not in scanned_page_ids:
                            refusals.append("watermark_advanced_past_unscanned_page_refused")
                            contradictions.append(f"watermark_advanced_past_unscanned_page:{pid}")
                    elif pid not in changed_page_ids:
                        ev_dig = scan_norm["unchanged_page_digests"].get(pid)
                        if ev_dig is None:
                            reasons.append("unchanged_page_missing_digest_evidence")
                            caveats.append(f"unchanged_page_unverified:{pid}")
                        elif ev_dig != pg["content_digest"]:
                            refusals.append("unchanged_page_digest_mismatch_refused")
                            contradictions.append(f"unchanged_page_digest_mismatch:{pid}")
                        else:
                            unchanged_verified_count += 1
        elif scan_mode in ("full", "backfill", "dry_run"):
            miss_scan = sorted(set(page_map.keys()) - scanned_page_ids)
            if miss_scan:
                reasons.append("incomplete_scanned_page_inventory")
                caveats.append(f"unscanned_pages:{','.join(miss_scan)}")

        # Validate declared matches (dedupe semantic duplicates, reject out-of-inventory classes).
        seen_mid: set[str] = set()
        seen_mdig: set[str] = set()
        declared_by_copy: dict[str, int] = {}
        for m in scan_norm["matches"]:
            mid = m["match_id"]
            if mid in seen_mid or m["location_digest"] in seen_mdig:
                refusals.append("duplicate_match_refused")
                contradictions.append(f"duplicate_match:{mid}")
                continue
            seen_mid.add(mid)
            seen_mdig.add(m["location_digest"])
            if m["pattern_class"] not in PATTERN_CLASSES:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_pattern_class_refused")
                contradictions.append(f"unknown_match_pattern_class:{m['pattern_class']}")
            else:
                pattern_counts[m["pattern_class"]] += m["count"]
            declared_match_total += m["count"]
            match_digests.append(m["location_digest"])
            declared_by_copy[m["copy_id"]] = declared_by_copy.get(m["copy_id"], 0) + m["count"]

        # Cross-check scanner-detected matches against caller-declared matches (under-reporting refused!).
        for cid, found_m in scanner_detected_by_copy.items():
            if len(found_m) > declared_by_copy.get(cid, 0):
                refusals.append("underreported_scan_matches_refused")
                contradictions.append(f"undeclared_matches_in_copy:{cid}")

        if scan_norm["declared_label"] is not None:
            sl = _norm_key(scan_norm["declared_label"])
            if sl in FAVOURABLE_LABELS and (scanner_detected_match_count > 0 or full_scan_required or not scanned_page_ids):
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"scan_label_contradicts_shape:{sl}")

    # 5. Confirmation binding, polarity & lifecycle timestamp chain.
    confirmation_verified = False
    conf_norm: dict[str, Any] | None = None
    conf_dt: datetime | None = None

    if confirmation is not None:
        conf_norm, cf_unsealed, cf_forged = _validate_confirmation(confirmation)
        conf_dt = parse_iso_utc(conf_norm["recorded_at_utc"], "confirmation.recorded_at_utc")
        _check_freshness(conf_norm["recorded_at_utc"], "confirmation.recorded_at_utc")
        if cf_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_confirmation_record")
        if cf_forged:
            refusals.append("forged_confirmation_seal_refused")
            contradictions.append("forged_confirmation_seal")
        if eff_rid is not None and conf_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_confirmation")
        if scan_dt is not None and conf_dt < scan_dt:
            refusals.append("out_of_order_lifecycle_timestamp_refused")
            contradictions.append("confirmation_before_scan")
        if scan_norm is not None:
            if conf_norm["scan_id"] != scan_norm["scan_id"] or conf_norm["scan_digest"] != scan_norm["scan_digest"]:
                confirmation_mismatch_count += 1
                refusals.append("confirmation_scan_digest_mismatch_refused")
                contradictions.append("confirmation_scan_digest_mismatch")
        cpol = analyze_text_polarity(conf_norm["scope_text"])
        if cpol == "degenerate":
            refusals.append("degenerate_confirmation_scope_refused")
            contradictions.append("degenerate_confirmation_scope")
        elif cpol == "negated":
            negated_text_count += 1
            refusals.append("negated_confirmation_refused")
            contradictions.append("negated_confirmation_scope")
        elif cpol == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_confirmation_polarity")
        elif _has_antonym_conflict("apply", conf_norm["scope_text"]):
            refusals.append("contradictory_confirmation_scope_refused")
            contradictions.append("antonym_confirmation_scope")

        if (
            not cf_unsealed
            and not cf_forged
            and not conf_norm["dry_run_only"]
            and cpol == "affirmed"
            and not _has_antonym_conflict("apply", conf_norm["scope_text"])
            and scan_norm is not None
            and conf_norm["scan_id"] == scan_norm["scan_id"]
            and conf_norm["scan_digest"] == scan_norm["scan_digest"]
            and (scan_dt is None or conf_dt >= scan_dt)
        ):
            confirmation_verified = True

    # 6. Apply record (optional for dry-run; required for applied/complete).
    apply_norm: dict[str, Any] | None = None
    apply_dt: datetime | None = None
    redacted_ids: set[str] = set()
    unredacted_ids: set[str] = set()
    backfilled_ids: set[str] = set()

    if apply is not None:
        apply_norm, ap_unsealed, ap_forged = _validate_apply(apply)
        apply_dt = parse_iso_utc(apply_norm["recorded_at_utc"], "apply.recorded_at_utc")
        _check_freshness(apply_norm["recorded_at_utc"], "apply.recorded_at_utc")
        if ap_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_apply_record")
        if ap_forged:
            refusals.append("forged_apply_seal_refused")
            contradictions.append("forged_apply_seal")
        if eff_rid is not None and apply_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_apply")
        if scan_norm is not None and apply_norm["scan_id"] != scan_norm["scan_id"]:
            refusals.append("apply_scan_mismatch_refused")
            contradictions.append("apply_scan_id_mismatch")
        if scan_dt is not None and apply_dt < scan_dt:
            refusals.append("out_of_order_lifecycle_timestamp_refused")
            contradictions.append("apply_before_scan")
        if conf_dt is not None and apply_dt < conf_dt:
            refusals.append("out_of_order_lifecycle_timestamp_refused")
            contradictions.append("apply_before_confirmation")
        if conf_norm is None:
            confirmation_mismatch_count += 1
            refusals.append("unconfirmed_apply_refused")
            contradictions.append("apply_without_confirmation")
        else:
            if conf_norm["dry_run_only"]:
                confirmation_mismatch_count += 1
                refusals.append("dry_run_confirmation_cannot_apply_refused")
                contradictions.append("dry_run_only_confirmation_used_for_apply")
            if apply_norm["confirmation_id"] != conf_norm["confirmation_id"]:
                confirmation_mismatch_count += 1
                refusals.append("confirmation_scope_mismatch_refused")
                contradictions.append("apply_confirmation_id_mismatch")
            if not confirmation_verified:
                refusals.append("unconfirmed_apply_refused")
                contradictions.append("apply_confirmation_not_verified")
            extra_ap_p = sorted(set(apply_norm["applied_page_ids"]) - set(conf_norm["confirmed_page_ids"]))
            extra_ap_c = sorted(set(apply_norm["applied_copy_ids"]) - set(conf_norm["confirmed_copy_ids"]))
            if extra_ap_p or extra_ap_c:
                confirmation_mismatch_count += 1
                refusals.append("confirmation_scope_mismatch_refused")
                contradictions.append("apply_exceeds_confirmation_scope")
            miss_ap_p = sorted(set(conf_norm["confirmed_page_ids"]) - set(apply_norm["applied_page_ids"]))
            miss_ap_c = sorted(set(conf_norm["confirmed_copy_ids"]) - set(apply_norm["applied_copy_ids"]))
            if miss_ap_p or miss_ap_c:
                reasons.append("confirmation_applied_scope_mismatch")
                if miss_ap_p:
                    caveats.append(f"confirmed_pages_not_applied:{','.join(miss_ap_p)}")
                if miss_ap_c:
                    caveats.append(f"confirmed_copies_not_applied:{','.join(miss_ap_c)}")

            # Free-text restricting scope must bind to the applied set (e.g. "Apply only to cp-snap.").
            known_cids = set(apply_norm["applied_copy_ids"]) | set(conf_norm["confirmed_copy_ids"]) | set(copy_map.keys())
            known_pids = set(apply_norm["applied_page_ids"]) | set(conf_norm["confirmed_page_ids"]) | set(page_map.keys())
            has_restr, scoped_cids, scoped_pids, unk_targets = _extract_restricted_scope_ids(
                conf_norm["scope_text"], known_cids, known_pids
            )
            if has_restr:
                if unk_targets:
                    confirmation_mismatch_count += 1
                    refusals.append("confirmation_scope_mismatch_refused")
                    contradictions.append(f"confirmation_scope_unknown_target:{','.join(unk_targets)}")
                if scoped_cids:
                    outside_ap_c = sorted(set(apply_norm["applied_copy_ids"]) - scoped_cids)
                    if outside_ap_c:
                        confirmation_mismatch_count += 1
                        refusals.append("confirmation_scope_mismatch_refused")
                        contradictions.append(f"confirmation_scope_narrower_than_applied_copies:{','.join(outside_ap_c)}")
                if scoped_pids:
                    outside_ap_p = sorted(set(apply_norm["applied_page_ids"]) - scoped_pids)
                    if outside_ap_p:
                        confirmation_mismatch_count += 1
                        refusals.append("confirmation_scope_mismatch_refused")
                        contradictions.append(f"confirmation_scope_narrower_than_applied_pages:{','.join(outside_ap_p)}")

        apol = analyze_text_polarity(apply_norm["reason_text"])
        if apol == "degenerate":
            refusals.append("degenerate_apply_reason_refused")
            contradictions.append("degenerate_apply_reason")
        elif apol == "negated":
            negated_text_count += 1
            refusals.append("negated_apply_reason_refused")
            contradictions.append("negated_apply_reason")
        elif apol == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_apply_reason_polarity")
        elif _has_antonym_conflict("apply", apply_norm["reason_text"]):
            refusals.append("contradictory_apply_reason_refused")
            contradictions.append("antonym_apply_reason")

        redacted_ids = set(apply_norm["redacted_copy_ids"])
        unredacted_ids = set(apply_norm["unredacted_remainder_copy_ids"])
        backfilled_ids = set(apply_norm["backfilled_copy_ids"])
        overlap_ru = sorted(redacted_ids & unredacted_ids)
        if overlap_ru:
            refusals.append("contradictory_copy_flags_refused")
            contradictions.append(f"copy_both_redacted_and_unredacted:{','.join(overlap_ru)}")

        if apply_norm["declared_label"] is not None:
            al = _norm_key(apply_norm["declared_label"])
            if al in FAVOURABLE_LABELS and unredacted_ids:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append("apply_label_complete_with_unredacted_remainder")

    # 7. Post-apply re-scan verification & declared post-apply evidence denominator.
    post_norm: dict[str, Any] | None = None
    post_dt: datetime | None = None
    residual_by_copy: dict[str, list[dict[str, Any]]] = {}
    residual_match_total = 0
    post_evidence_expected_ids: set[str] = set()
    post_evidence_covered_count = 0
    post_evidence_missing_count = 0
    post_evidence_text_count = 0
    post_evidence_digest_count = 0
    post_evidence_clean_only_subset_count = 0

    if apply_norm is not None:
        post_evidence_expected_ids = set(apply_norm["applied_copy_ids"]) or set(copy_map.keys())

    if post_scan is not None:
        post_norm, ps_unsealed, ps_forged = _validate_post_scan(post_scan, eff_policy)
        post_dt = parse_iso_utc(post_norm["recorded_at_utc"], "post_scan.recorded_at_utc")
        _check_freshness(post_norm["recorded_at_utc"], "post_scan.recorded_at_utc")
        if ps_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_post_scan_record")
        if ps_forged:
            refusals.append("forged_post_scan_seal_refused")
            contradictions.append("forged_post_scan_seal")
        if eff_rid is not None and post_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_post_scan")
        if apply_norm is not None and post_norm["apply_id"] != apply_norm["apply_id"]:
            refusals.append("post_scan_apply_mismatch_refused")
            contradictions.append("post_scan_apply_id_mismatch")
        if apply_dt is not None and post_dt < apply_dt:
            refusals.append("out_of_order_lifecycle_timestamp_refused")
            contradictions.append("post_scan_before_apply")
        if scan_dt is not None and post_dt < scan_dt:
            refusals.append("out_of_order_lifecycle_timestamp_refused")
            contradictions.append("post_scan_before_scan")

        for rm in post_norm["residual_matches"]:
            residual_by_copy.setdefault(rm["copy_id"], []).append(rm)
            residual_match_total += rm["count"]
            match_digests.append(rm["location_digest"])
            if rm["pattern_class"] in PATTERN_CLASSES:
                pattern_counts[rm["pattern_class"]] += rm["count"]

        # Independently re-scan every supplied post-apply copy text!
        for cid, ptxt in sorted(post_norm["post_copy_texts"].items()):
            exp_dig = post_norm["post_copy_digests"].get(cid)
            if exp_dig is not None and exp_dig != compute_content_digest(ptxt):
                refusals.append("post_copy_digest_mismatch_refused")
                contradictions.append(f"post_copy_digest_mismatch:{cid}")
            res_m, res_und = scan_text_for_matches(ptxt, cid, canary_values=canary_values)
            if res_m:
                existing = residual_by_copy.setdefault(cid, [])
                if len(res_m) > len(existing):
                    refusals.append("residual_match_detected_refused")
                    contradictions.append(f"post_apply_residual_match:{cid}")
                    residual_match_total += len(res_m) - len(existing)
                    for rm in res_m:
                        match_digests.append(rm["location_digest"])
                        if rm["pattern_class"] in PATTERN_CLASSES:
                            pattern_counts[rm["pattern_class"]] += 1
                    existing.extend(res_m[len(existing) :])
            if res_und:
                undeclared_shape_count += len(res_und)
                reasons.append("post_apply_undeclared_shape_detected")
                caveats.append(f"post_undeclared_shape:{cid}:{','.join(res_und)}")

        # Reconcile post-apply text + digest evidence denominator against applied copy set.
        if post_evidence_expected_ids:
            pct_map = post_norm["post_copy_texts"]
            pcd_map = post_norm["post_copy_digests"]
            missing_text_ids: list[str] = []
            missing_digest_ids: list[str] = []
            covered_ids: list[str] = []
            for cid in sorted(post_evidence_expected_ids):
                has_txt = cid in pct_map
                has_dig = cid in pcd_map
                if has_txt:
                    post_evidence_text_count += 1
                else:
                    missing_text_ids.append(cid)
                if has_dig:
                    post_evidence_digest_count += 1
                else:
                    missing_digest_ids.append(cid)
                if has_txt and has_dig:
                    covered_ids.append(cid)
                    post_evidence_covered_count += 1
                else:
                    post_evidence_missing_count += 1
            if not pct_map and not pcd_map:
                missing_gate_count += 1
                reasons.append("empty_post_apply_evidence")
            elif missing_text_ids or missing_digest_ids:
                reasons.append("incomplete_post_apply_evidence")
                if missing_text_ids:
                    caveats.append(f"missing_post_copy_texts:{','.join(missing_text_ids)}")
                if missing_digest_ids:
                    caveats.append(f"missing_post_copy_digests:{','.join(missing_digest_ids)}")
            # Detect clean-only evidence covering a subset of applied copies (omitting pre-matched copies).
            matched_applied_ids = {
                cid for cid in post_evidence_expected_ids if len(scanner_detected_by_copy.get(cid, [])) > 0
            }
            if matched_applied_ids and (missing_text_ids or missing_digest_ids):
                omitted_matched = sorted(matched_applied_ids - set(covered_ids))
                if omitted_matched:
                    post_evidence_clean_only_subset_count = len(omitted_matched)
                    reasons.append("post_evidence_clean_only_subset")
                    caveats.append(f"post_evidence_omitted_matched_copies:{','.join(omitted_matched)}")
                    if is_whole_claim:
                        refusals.append("subset_presented_whole_refused")
                        contradictions.append(f"post_evidence_clean_only_subset_whole_claim:{','.join(omitted_matched)}")

        if apply_norm is not None:
            miss_rescan = sorted(set(apply_norm["applied_copy_ids"]) - set(post_norm["rescanned_copy_ids"]))
            if miss_rescan:
                reasons.append("incomplete_post_scan_inventory")
                caveats.append(f"unrescanned_copies:{','.join(miss_rescan)}")
        if post_norm["declared_label"] is not None:
            pl = _norm_key(post_norm["declared_label"])
            if pl in FAVOURABLE_LABELS and residual_match_total > 0:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append("post_scan_label_clean_with_residuals")
    elif apply_norm is not None:
        post_evidence_missing_count = len(post_evidence_expected_ids)
        missing_gate_count += 1
        reasons.append("missing_post_apply_rescan")

    # 8. Per-copy audit reconciliation.
    is_dry_run = apply_norm is None and scan_mode == "dry_run"
    copy_status_counts = {s: 0 for s in COPY_STATUSES}
    copy_audits: list[dict[str, Any]] = []
    unredacted_copy_ids_all: list[str] = []
    backfill_covered_count = 0
    backfill_missing_count = 0

    for cid, cp in sorted(copy_map.items()):
        pre_cnt = len(scanner_detected_by_copy.get(cid, []))
        post_cnt = len(residual_by_copy.get(cid, []))
        findings: list[str] = []
        bf_covered = (not cp["predates_scanner"]) or (
            cid in backfilled_ids
            or (scan_norm is not None and cid in set(scan_norm["backfill_copy_ids"]))
        )
        if cp["predates_scanner"]:
            if bf_covered and (apply_norm is None or cid in backfilled_ids or cid in redacted_ids or pre_cnt == 0):
                backfill_covered_count += 1
            else:
                backfill_missing_count += 1
                findings.append("backfill_pending")
        if undeclared_shapes_by_copy.get(cid):
            findings.append("undeclared_shape")

        if not cp["expected_present"] or (expected_copy_ids and cid not in expected_copy_ids):
            c_status = "unknown_ghost"
            findings.append("ghost_copy")
            unredacted_copy_ids_all.append(cid)
        elif post_cnt > 0:
            c_status = "residual_match"
            findings.append("residual_match_after_apply")
            unredacted_copy_ids_all.append(cid)
        elif is_dry_run:
            c_status = "dry_run_flagged" if pre_cnt > 0 else "clean_no_match"
            if pre_cnt > 0:
                findings.append("dry_run_match_pending_confirmation")
        elif cp["predates_scanner"] and not bf_covered:
            c_status = "backfill_pending"
            unredacted_copy_ids_all.append(cid)
        elif cid in unredacted_ids:
            c_status = "unredacted_remainder"
            findings.append("unredacted_remainder")
            unredacted_copy_ids_all.append(cid)
        elif pre_cnt > 0:
            if apply_norm is not None and cid in redacted_ids and post_norm is not None and cid in set(post_norm["rescanned_copy_ids"]):
                c_status = "redacted"
            else:
                c_status = "unredacted_remainder"
                findings.append("matched_copy_not_redacted_and_rescanned")
                unredacted_copy_ids_all.append(cid)
        else:
            c_status = "clean_no_match"

        if cp["declared_status"] is not None:
            ds = _norm_key(cp["declared_status"])
            if ds in FAVOURABLE_LABELS and c_status in ("residual_match", "unredacted_remainder", "unknown_ghost", "backfill_pending"):
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"copy_label_contradicts_shape:{cid}:{c_status}")

        copy_status_counts[c_status] += 1
        copy_audits.append(
            {
                "copy_id": cid,
                "page_id": cp["page_id"],
                "copy_kind": cp["copy_kind"],
                "predates_scanner": cp["predates_scanner"],
                "expected_present": cp["expected_present"],
                "pre_match_count": pre_cnt,
                "post_match_count": post_cnt,
                "backfill_covered": bf_covered,
                "status": c_status,
                "findings": sorted(set(findings)),
                "absence_claimable": False,
            }
        )

    # 9. Aggregate verdict (worst-first, dry-run strictly distinct from complete!).
    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or inventory is None
        or pages is None
        or derived_copies is None
        or scan is None
    )
    has_unknown = (
        missing_core
        or is_stale
        or full_scan_required
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or len(page_map) == 0
        or len(copy_map) == 0
        or undeclared_shape_count > 0
        or ambiguous_polarity_count > 0
        or "page_inventory_mismatch" in reasons
        or "copy_inventory_mismatch" in reasons
        or "incomplete_scanned_page_inventory" in reasons
        or "incomplete_post_scan_inventory" in reasons
        or "empty_post_apply_evidence" in reasons
        or "incomplete_post_apply_evidence" in reasons
        or "post_evidence_clean_only_subset" in reasons
        or post_evidence_missing_count > 0
        or "unchanged_page_missing_digest_evidence" in reasons
        or "confirmation_applied_scope_mismatch" in reasons
    )
    has_partial = (
        copy_status_counts["unredacted_remainder"] > 0
        or copy_status_counts["unknown_ghost"] > 0
        or copy_status_counts["backfill_pending"] > 0
        or copy_status_counts["residual_match"] > 0
        or backfill_missing_count > 0
    )

    if refusals_sorted or copy_status_counts["residual_match"] > 0 or residual_match_total > 0:
        verdict = "blocked_retraction_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_unknown:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif is_dry_run:
        verdict = "retraction_dry_run_ready"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial or apply_norm is None or post_norm is None:
        verdict = "retraction_partial"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="retraction_derived_copies",
            candidate_verdict="retraction_complete_verified",
            records={
                "pages": pages,
                "derived_copies": derived_copies,
                "scan": scan,
                "confirmation": confirmation,
                "apply": apply,
                "post_scan": post_scan,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_label,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
            blocked_verdict="blocked_retraction_violation",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_label = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "retraction_complete_verified":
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

    eff_label, _eff_lbl_red = _rbg_sanitize_declared_label(eff_label)
    if _eff_lbl_red:
        contradictions.append("identifier_label_redacted")

    # Label-vs-shape contradiction check on overall declared_label.
    if eff_label_norm in FAVOURABLE_LABELS and verdict != "retraction_complete_verified":
        contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
        if "label_contradicts_shape_refused" not in refusals_sorted:
            refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
            verdict = "blocked_retraction_violation"
            claim_blocked = True
            partial = True
            promotion_eligible = False

    denom = {
        "declared_total_pages": declared_total_pages,
        "raw_page_count": len(norm_pages),
        "unique_page_count": len(page_map),
        "duplicate_page_count": duplicate_page_count,
        "changed_page_count": len(changed_page_ids),
        "scanned_page_count": len(scanned_page_ids),
        "unchanged_verified_page_count": unchanged_verified_count,
        "raw_copy_count": len(norm_copies),
        "unique_copy_count": len(copy_audits),
        "duplicate_copy_count": duplicate_copy_count,
        "ghost_copy_count": ghost_copy_count,
        "backfill_expected_count": len(observed_backfill_ids),
        "backfill_covered_count": backfill_covered_count,
        "backfill_missing_count": backfill_missing_count,
        "redacted_copy_count": copy_status_counts["redacted"],
        "clean_no_match_copy_count": copy_status_counts["clean_no_match"],
        "dry_run_flagged_copy_count": copy_status_counts["dry_run_flagged"],
        "unredacted_remainder_copy_count": copy_status_counts["unredacted_remainder"],
        "residual_match_copy_count": copy_status_counts["residual_match"],
        "match_total_count": max(declared_match_total, scanner_detected_match_count),
        "scanner_detected_match_count": scanner_detected_match_count,
        "residual_match_total_count": residual_match_total,
        "undeclared_shape_count": undeclared_shape_count,
        "out_of_inventory_count": out_of_inventory_count,
        "secret_value_leak_count": secret_value_leak_count,
        "watermark_gap_count": watermark_gap_count,
        "confirmation_mismatch_count": confirmation_mismatch_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
        "negated_text_count": negated_text_count,
        "unsealed_record_count": unsealed_record_count,
        "stale_metadata_count": stale_metadata_count,
        "future_record_count": future_record_count,
        "missing_gate_count": missing_gate_count,
        "post_evidence_expected_count": len(post_evidence_expected_ids),
        "post_evidence_covered_count": post_evidence_covered_count,
        "post_evidence_missing_count": post_evidence_missing_count,
        "post_evidence_text_count": post_evidence_text_count,
        "post_evidence_digest_count": post_evidence_digest_count,
        "post_evidence_clean_only_subset_count": post_evidence_clean_only_subset_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": surface or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "inventory_id": inventory_id,
        "scan_mode": scan_mode,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "dry_run_only": is_dry_run,
        "full_scan_required": full_scan_required,
        "pattern_class_inventory": list(PATTERN_CLASSES),
        "copy_kind_inventory": list(COPY_KINDS),
        "unredacted_copy_ids": sorted(set(unredacted_copy_ids_all)),
        "copy_audits": copy_audits,
        "pattern_counts": pattern_counts,
        "match_digests": sorted(set(match_digests)),
        "denominator": denom,
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "refusals": refusals_sorted,
        "reasons": sorted(set(reasons + refusals_sorted)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }

    # Canary self-check: ensure NO supplied canary literal ever leaked into report JSON.
    if canary_values:
        ser = canonical_json(report).lower()
        leaked = sum(1 for c in canary_values if c and len(c) >= 4 and c.lower() in ser)
        if leaked:
            raise RetractionFailure("secret_value_in_audit_refused", "Canary value leaked into retraction audit report")

    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


# ---------------------------------------------------------------------------
# Verification, KG export & surface projections
# ---------------------------------------------------------------------------


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise RetractionFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise RetractionFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise RetractionFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise RetractionFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")
    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX) or seal != compute_evaluation_seal(report):
        raise RetractionFailure("forged_evaluation_seal", "evaluation_seal missing or does not match report body")
    eff_pol = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise RetractionFailure("rederivation_mismatch", "policy_hash disagrees with policy")
    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise RetractionFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False or report["live_probe_executed"] is not False:
        raise RetractionFailure("invariant_violation", "absence_claimable and live_probe_executed must be false")
    if report["offline_records_only"] is not True or report["manifest_parsed_never_executed"] is not True:
        raise RetractionFailure("invariant_violation", "offline_records_only and manifest_parsed_never_executed must be true")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "dry_run_only", "full_scan_required", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise RetractionFailure("type_error", f"report.{bf} must be strict bool")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise RetractionFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise RetractionFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise RetractionFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0, hi=100_000)

    seen_cids: set[str] = set()
    st_counts = {s: 0 for s in COPY_STATUSES}
    for ca in report["copy_audits"]:
        if not isinstance(ca, Mapping) or set(ca.keys()) != REQUIRED_COPY_AUDIT_KEYS:
            raise RetractionFailure("missing_report_fields", "copy_audit missing/unknown keys")
        if ca["absence_claimable"] is not False or ca["status"] not in COPY_STATUSES:
            raise RetractionFailure("invariant_violation", "copy_audit invariant violated")
        if ca["copy_id"] in seen_cids:
            raise RetractionFailure("rederivation_mismatch", "duplicate copy_id in copy_audits")
        seen_cids.add(ca["copy_id"])
        st_counts[ca["status"]] += 1

    if (
        denom["unique_copy_count"] != len(report["copy_audits"])
        or denom["unique_copy_count"] + denom["duplicate_copy_count"] != denom["raw_copy_count"]
        or denom["redacted_copy_count"] != st_counts["redacted"]
        or denom["clean_no_match_copy_count"] != st_counts["clean_no_match"]
        or denom["dry_run_flagged_copy_count"] != st_counts["dry_run_flagged"]
        or denom["unredacted_remainder_copy_count"] != st_counts["unredacted_remainder"]
        or denom["residual_match_copy_count"] != st_counts["residual_match"]
        or denom["post_evidence_covered_count"] + denom["post_evidence_missing_count"] != denom["post_evidence_expected_count"]
    ):
        raise RetractionFailure("rederivation_mismatch", "denominator disagrees with copy_audits")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise RetractionFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "retraction_complete_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["dry_run_only"] is not False
            or report["full_scan_required"] is not False
            or report["is_stale"] is not False
            or report["refusals"]
            or report["unredacted_copy_ids"]
            or denom["unique_page_count"] <= 0
            or denom["unique_copy_count"] <= 0
            or denom["residual_match_total_count"] > 0
            or denom["unredacted_remainder_copy_count"] > 0
            or denom["backfill_missing_count"] > 0
            or denom["watermark_gap_count"] > 0
            or denom["confirmation_mismatch_count"] > 0
            or denom["secret_value_leak_count"] > 0
            or denom["out_of_inventory_count"] > 0
            or denom["undeclared_shape_count"] > 0
            or denom["ambiguous_polarity_count"] > 0
            or denom["negated_text_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or denom["post_evidence_expected_count"] <= 0
            or denom["post_evidence_missing_count"] > 0
            or denom["post_evidence_covered_count"] < denom["post_evidence_expected_count"]
            or denom["post_evidence_text_count"] < denom["post_evidence_expected_count"]
            or denom["post_evidence_digest_count"] < denom["post_evidence_expected_count"]
            or denom["post_evidence_clean_only_subset_count"] > 0
            or denom["declared_total_pages"] <= 0
            or denom["declared_total_pages"] != denom["unique_page_count"]
        ):
            raise RetractionFailure("rederivation_mismatch", "retraction_complete_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise RetractionFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )


def verify_retraction_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    pages: Sequence[Mapping[str, Any]] | None = None,
    derived_copies: Sequence[Mapping[str, Any]] | None = None,
    scan: Mapping[str, Any] | None = None,
    confirmation: Mapping[str, Any] | None = None,
    apply: Mapping[str, Any] | None = None,
    post_scan: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    canary_values: Sequence[str] = (),
) -> dict[str, Any]:
    _verify_report_internal_consistency(report)
    if (
        inventory is None
        and reference_inventory is None
        and pages is None
        and derived_copies is None
        and scan is None
        and confirmation is None
        and apply is None
        and post_scan is None
    ):
        for field, expected in (("run_id", run_id), ("surface", surface), ("node_id", node_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise RetractionFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_retraction(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        inventory=inventory,
        reference_inventory=reference_inventory,
        pages=pages,
        derived_copies=derived_copies,
        scan=scan,
        confirmation=confirmation,
        apply=apply,
        post_scan=post_scan,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
        canary_values=canary_values,
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise RetractionFailure(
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
            raise RetractionFailure("type_error", "verify_source must be a mapping")
        v = verify_retraction_evaluation(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_retraction_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"retraction:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "rdc_run_id", str(report["run_id"]))
    _add(subj, "rdc_surface", str(report["surface"]))
    _add(subj, "rdc_verdict", str(report["verdict"]))
    _add(subj, "rdc_scan_mode", str(report["scan_mode"]))
    _add(subj, "rdc_inventory_id", str(report["inventory_id"]))
    _add(subj, "rdc_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "rdc_partial", str(bool(report["partial"])).lower())
    _add(subj, "rdc_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "rdc_dry_run_only", str(bool(report["dry_run_only"])).lower())
    _add(subj, "rdc_full_scan_required", str(bool(report["full_scan_required"])).lower())
    _add(subj, "rdc_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"rdc_{k}", str(report["denominator"][k]))
    for pcls in sorted(report["pattern_counts"].keys()):
        _add(subj, f"rdc_pattern_count_{pcls}", str(report["pattern_counts"][pcls]))
    for ca in report["copy_audits"]:
        csj = f"{subj}:copy:{ca['copy_id']}"
        _add(csj, "rdc_copy_page_id", str(ca["page_id"]))
        _add(csj, "rdc_copy_kind", str(ca["copy_kind"]))
        _add(csj, "rdc_copy_status", str(ca["status"]))
        _add(csj, "rdc_copy_pre_match_count", str(ca["pre_match_count"]))
        _add(csj, "rdc_copy_post_match_count", str(ca["post_match_count"]))
        _add(csj, "rdc_copy_backfill_covered", str(bool(ca["backfill_covered"])).lower())
        _add(csj, "rdc_copy_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "rdc_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "rdc_contradiction", str(c))
    _add(subj, "rdc_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "rdc_export_verification", export_verification)
    _add(subj, "rdc_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "inventory_id": report["inventory_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _project_common(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    ver_mode = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "inventory_id": report["inventory_id"],
        "verdict": report["verdict"],
        "evaluation_seal": report["evaluation_seal"],
        "export_verification": ver_mode,
        "source_binding_verified": ver_mode == "source_rederived",
        "live_probe_executed": False,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="portal_hub", verify_source=verify_source)
    d = report["denominator"]
    proj["promotion_gate_passed"] = report["verdict"] == "retraction_complete_verified" and report["promotion_eligible"]
    proj["dry_run_only"] = report["dry_run_only"]
    proj["has_retraction_block"] = report["verdict"] == "blocked_retraction_violation"
    proj["redacted_copy_count"] = d["redacted_copy_count"]
    proj["unredacted_remainder_copy_count"] = d["unredacted_remainder_copy_count"]
    proj["residual_match_copy_count"] = d["residual_match_copy_count"]
    proj["backfill_missing_count"] = d["backfill_missing_count"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_serve_derived_copies"] = report["verdict"] == "retraction_complete_verified" and not report["claim_blocked"]
    proj["unredacted_copy_count"] = len(report["unredacted_copy_ids"])
    proj["must_quarantine_derived_copies"] = bool(
        d["unredacted_remainder_copy_count"] > 0
        or d["residual_match_copy_count"] > 0
        or d["ghost_copy_count"] > 0
        or d["backfill_missing_count"] > 0
        or report["full_scan_required"]
    )
    proj["full_scan_required"] = report["full_scan_required"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="policy_compile", verify_source=verify_source)
    d = report["denominator"]
    proj["policy_hash"] = report["policy_hash"]
    proj["watermark_gap_count"] = d["watermark_gap_count"]
    proj["confirmation_mismatch_count"] = d["confirmation_mismatch_count"]
    proj["residual_match_total_count"] = d["residual_match_total_count"]
    proj["out_of_inventory_count"] = d["out_of_inventory_count"]
    proj["undeclared_shape_count"] = d["undeclared_shape_count"]
    proj["unsealed_record_count"] = d["unsealed_record_count"]
    return proj
