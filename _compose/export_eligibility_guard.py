"""Synthadoc #8: Offline export eligibility + self-ingest loop guard.

Concept mined from Synthadoc (synthadoc-mining-2026-12-27.md #8): pure-stdlib,
original implementation; no external code or text copied, AGPL product not
adopted, LLM wiki / Obsidian / embeddings stack excluded, zero new dependencies.

Every status-filtered export bundle is evaluated strictly from shape, lifecycle
state, provenance lineage, format honesty, and destination/source-root topology:
- Lifecycle eligibility: default exports include only declared eligible states
  (``active``, ``reviewed``); excluded states (``draft``, ``stale``,
  ``contradicted``, ``archived``, ``retracted``) stay counted by state in the
  denominator. Contradicted inclusion requires explicit policy opt-in,
  relabeling to ``draft``, and an affirmed contradiction banner.
- Provenance preservation: required fields (``citations``, ``lifecycle``,
  ``cost``) carried verbatim or named dropped (= ``export_partial``); silent
  drops are refused. ``export_digest`` binds to sorted source page digests and
  entry seals; stale exports presented current are refused.
- Self-ingest loop guard: destinations inside any declared ingest source root
  (or narrowed vs ``reference_inventory``) are refused; re-ingesting an export
  bundle is detected by marker, digest, bundle id, or path and refused/flagged,
  never counted as new source evidence (independence collapse).
- Format honesty: ``context_text``, ``full_dump``, ``graph``, and
  ``json_bundle`` each declare mandatory drops; unknown format or status filter
  raises ``ExportEligibilityFailure``; empty eligible set yields
  ``unknown_empty_export`` (never complete).
- Shared guards: delegates closed-set polarity to ``_compose.polarity_guard``,
  secret-shape scanning to ``_compose.secret_shape_guard``, and whole-scope
  synonyms to ``_compose.scope_tokens``.

Seals (``eegpl:``, ``eegin:``, ``eegpg:``, ``eegfm:``, ``eegds:``, ``eegbe:``,
``eegie:``, ``eegbn:``, ``eegrp:``) are **unkeyed SHA-256 checksums** for
tamper-evidence against accidental edits, not keyed cryptographic signatures.
Offline records are claims, not live attestation. ``absence_claimable: false``
strictly on every verdict, record, audit, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import posixpath
import re
from typing import Any
from urllib.parse import unquote

from .polarity_guard import (
    analyze_closed_polarity,
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
    normalize_surface as _pg_normalize_surface,
)
from .record_binding_guard import (
    guard_surface_complete as _rbg_guard_surface_complete,
    sanitize_declared_label as _rbg_sanitize_declared_label,
)
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import scan_secret_shapes as _shared_scan_secret_shapes

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, inventories, and bounds
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.export_eligibility_policy/1"
INVENTORY_SCHEMA = "compose_core.export_eligibility_inventory/1"
PAGE_SCHEMA = "compose_core.export_source_page/1"
FORMAT_SPEC_SCHEMA = "compose_core.export_format_spec/1"
DESTINATION_SCHEMA = "compose_core.export_destination/1"
BUNDLE_ENTRY_SCHEMA = "compose_core.export_bundle_entry/1"
INGEST_EVENT_SCHEMA = "compose_core.export_ingest_event/1"
BUNDLE_SCHEMA = "compose_core.export_bundle_record/1"
EVALUATION_SCHEMA = "compose_core.export_eligibility_evaluation/1"

POLICY_SEAL_PREFIX = "eegpl:"
INVENTORY_SEAL_PREFIX = "eegin:"
PAGE_SEAL_PREFIX = "eegpg:"
FORMAT_SEAL_PREFIX = "eegfm:"
DESTINATION_SEAL_PREFIX = "eegds:"
BUNDLE_ENTRY_SEAL_PREFIX = "eegbe:"
INGEST_EVENT_SEAL_PREFIX = "eegie:"
BUNDLE_SEAL_PREFIX = "eegbn:"
EVALUATION_SEAL_PREFIX = "eegrp:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_bundle_filesystem_exporter",
    "live_llm_export_summarizer",
    "live_obsidian_vault_exporter",
    "live_embedding_sync_hook",
)

LIFECYCLE_STATES: tuple[str, ...] = (
    "active",
    "reviewed",
    "draft",
    "stale",
    "contradicted",
    "archived",
    "retracted",
)
DEFAULT_ELIGIBLE_STATES: tuple[str, ...] = ("active", "reviewed")
DEFAULT_EXCLUDED_STATES: tuple[str, ...] = ("draft", "stale", "contradicted", "archived", "retracted")
REQUIRED_PROVENANCE_FIELDS: tuple[str, ...] = ("citations", "lifecycle", "cost")

LIFECYCLE_SYNONYMS: dict[str, str] = {
    "active": "active",
    "published": "active",
    "live": "active",
    "approved": "active",
    "reviewed": "reviewed",
    "verified": "reviewed",
    "attested": "reviewed",
    "draft": "draft",
    "wip": "draft",
    "unpublished": "draft",
    "provisional": "draft",
    "stale": "stale",
    "outdated": "stale",
    "expired": "stale",
    "superseded": "stale",
    "contradicted": "contradicted",
    "conflicting": "contradicted",
    "disputed": "contradicted",
    "flagged": "contradicted",
    "archived": "archived",
    "deprecated": "archived",
    "retired": "archived",
    "retracted": "retracted",
    "withdrawn": "retracted",
    "revoked": "retracted",
}

EXPORT_FORMATS: dict[str, tuple[str, ...]] = {
    "context_text": ("graph_edges", "raw_metadata", "binary_attachments"),
    "full_dump": ("graph_edges",),
    "graph": ("full_prose_body", "raw_formatting"),
    "json_bundle": (),
}

FORMAT_SYNONYMS: dict[str, str] = {
    "context_text": "context_text",
    "context": "context_text",
    "text": "context_text",
    "full_dump": "full_dump",
    "dump": "full_dump",
    "markdown_dump": "full_dump",
    "graph": "graph",
    "kg": "graph",
    "json_bundle": "json_bundle",
    "json": "json_bundle",
    "bundle": "json_bundle",
}

VALID_STATUS_FILTERS: frozenset[str] = frozenset({"default_eligible", "eligible_plus_contradicted_draft"})

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "fully_exported",
        "all_exported",
        "clean",
        "eligible",
        "verified_complete",
        "loop_free",
        "no_loop",
        "no_loops",
        "no_reingest",
        "current",
        "fresh",
        "independent",
        "provenance_complete",
        "all_provenance_preserved",
    }
)

_MAX_COUNT_CEILING = 10_000
_MAX_AGE_MIN_SECONDS = 60
_MAX_AGE_MAX_SECONDS = 31_536_000
_MAX_JSON_DEPTH = 32
_MAX_JSON_BYTES = 2_000_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "eligible_states": list(DEFAULT_ELIGIBLE_STATES),
    "excluded_states": list(DEFAULT_EXCLUDED_STATES),
    "allow_contradicted_relabelled": False,
    "required_provenance_fields": list(REQUIRED_PROVENANCE_FIELDS),
    "loop_guard_enabled": True,
    "max_pages": 500,
    "max_entries": 500,
    "max_ingest_events": 500,
    "max_age_seconds": 86_400 * 30,
}

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (eegpl:/eegin:/eegpg:/eegfm:/eegds:/eegbe:/eegie:/eegbn:/eegrp:) are tamper-evident checksums against accidental edits, not keyed cryptographic signatures; source re-derivation rejects forged or re-sealed disagreements when source records are supplied.",
    "Offline records and fixtures only: live_bundle_filesystem_exporter, live_llm_export_summarizer, live_obsidian_vault_exporter, and live_embedding_sync_hook are de-scoped pending a separate bounds decision; no LLM/model calls and zero extra dependencies.",
    "Path loop-guard normalizes POSIX/Windows slashes, percent-decoding, and drive casing offline; OS-level symlinks, bind-mounts, and hardlinks are outside offline string inspection.",
    "absence_claimable is strictly false on every verdict, record, audit, projection, and KG triple; empty eligible sets yield unknown_empty_export (never complete).",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard.",
    "Re-ingest detection relies on declared bundle markers, export digests, bundle IDs, and ingest paths; an unrecorded copy stripped of markers outside observed ingest events remains undetectable offline.",
)

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_page_ids",
        "expected_eligible_page_ids",
        "expected_excluded_page_ids",
        "expected_exported_page_ids",
        "expected_format_names",
        "expected_source_roots",
        "expected_destination_ids",
        "expected_bundle_markers",
        "expected_provenance_fields",
        "declared_total_pages",
        "inventory_label",
        "inventory_seal",
    }
)
_ALLOWED_PAGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "page_id",
        "run_id",
        "lifecycle_state",
        "content",
        "content_digest",
        "citations",
        "cost_record",
        "provenance_fields_present",
        "recorded_at_utc",
        "declared_label",
        "expected_present",
        "page_seal",
    }
)
_ALLOWED_FORMAT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "format_id",
        "run_id",
        "format_name",
        "declared_drops",
        "recorded_at_utc",
        "expected_present",
        "format_seal",
    }
)
_ALLOWED_DESTINATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "destination_id",
        "run_id",
        "destination_path",
        "source_roots",
        "recorded_at_utc",
        "expected_present",
        "destination_seal",
    }
)
_ALLOWED_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "entry_id",
        "run_id",
        "page_id",
        "source_page_digest",
        "exported_lifecycle_status",
        "contradiction_banner",
        "provenance_carried",
        "provenance_dropped",
        "citations_carried",
        "lifecycle_carried",
        "cost_carried",
        "recorded_at_utc",
        "expected_present",
        "entry_seal",
    }
)
_ALLOWED_INGEST_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "event_id",
        "run_id",
        "ingest_path",
        "content_digest",
        "bundle_marker",
        "export_bundle_id",
        "counted_as_new_evidence",
        "recorded_at_utc",
        "expected_present",
        "event_seal",
    }
)
_ALLOWED_BUNDLE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "bundle_id",
        "run_id",
        "format_name",
        "status_filter",
        "bundle_marker",
        "export_digest",
        "entry_ids",
        "destination_id",
        "exported_at_utc",
        "rationale_text",
        "declared_verdict",
        "declared_label",
        "declared_scope",
        "bundle_seal",
    }
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "verdict",
        "claim_blocked",
        "partial",
        "complete_eligible",
        "empty_export",
        "loop_detected",
        "reingest_detected",
        "provenance_incomplete",
        "stale_export",
        "contradicted_included",
        "format_name",
        "format_declared_drops",
        "status_filter",
        "bundle_id",
        "bundle_marker",
        "export_digest",
        "policy",
        "policy_hash",
        "policy_defaulted",
        "declared_label",
        "declared_scope",
        "denominator",
        "page_audits",
        "entry_audits",
        "ingest_event_audits",
        "excluded_by_state",
        "exported_page_ids",
        "named_dropped_provenance",
        "reingested_event_ids",
        "refusals",
        "reasons",
        "contradictions",
        "caveats",
        "limitations",
        "wired_surfaces",
        "de_scoped_surfaces",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "offline_records_only",
        "absence_claimable",
        "evaluation_seal",
    }
)

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ISO_Z_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:(?:/|$)")
_REDACTED_LABEL = "[REDACTED_IDENTIFIER_LABEL]"
_IDENTIFIER_RE = re.compile(
    r"(?:[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}"
    r"|https?://[^\s]+"
    r"|\bCVE-\d{4}-\d{4,}\b)",
    re.IGNORECASE,
)
_CONTRADICTION_CUE_RE = re.compile(
    r"\b(?:contradict(?:ed|ion|s|ory)?|conflict(?:ing|s|ed)?|disputed|relabelled|draft)\b",
    re.IGNORECASE,
)
_NO_CONTRADICTION_RE = re.compile(
    r"\b(?:no\s+contradiction|contradiction[\s\-]?free|clean\s+active|fully\s+clean|no\s+conflict)\b",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-z0-9']+")
_CANON_SYNONYMS: dict[str, str] = {
    "published": "active",
    "verified": "reviewed",
    "outdated": "stale",
    "superseded": "stale",
    "conflicting": "contradicted",
    "flagged": "contradicted",
    "wip": "draft",
    "withdrawn": "retracted",
    "deprecated": "archived",
    "exportable": "eligible",
    "omitted": "excluded",
    "reingested": "reingest",
}


class ExportEligibilityFailure(ValueError):
    """Structured failure raised on invalid types, bounds, unknown keys, formats, filters, or seals."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.failure_kind = kind
        self.message = message


# ---------------------------------------------------------------------------
# Strict helpers, hashing, and JSON loading
# ---------------------------------------------------------------------------


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seal(prefix: str, body: Mapping[str, Any]) -> str:
    return prefix + _sha256_hex(canonical_json(body))


def _strip_key(obj: Mapping[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in obj.items() if k != key}


def _check_json_depth(val: Any, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise ExportEligibilityFailure("bound_error", f"JSON nesting exceeds {_MAX_JSON_DEPTH}")
    if isinstance(val, dict):
        for v in val.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(val, list):
        for item in val:
            _check_json_depth(item, depth + 1)


def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ExportEligibilityFailure("parse_error", f"duplicate JSON key {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(val: str) -> Any:
    raise ExportEligibilityFailure("type_error", f"non-finite JSON constant {val!r} rejected")


def strict_loads(raw: str | bytes) -> Any:
    if isinstance(raw, bytes):
        if len(raw) > _MAX_JSON_BYTES:
            raise ExportEligibilityFailure("bound_error", "JSON byte length exceeds limit")
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ExportEligibilityFailure("parse_error", "invalid UTF-8 input") from exc
    elif isinstance(raw, str):
        if len(raw.encode("utf-8")) > _MAX_JSON_BYTES:
            raise ExportEligibilityFailure("bound_error", "JSON byte length exceeds limit")
        text = raw
    else:
        raise ExportEligibilityFailure("type_error", "JSON input must be str or bytes")
    try:
        parsed = json.loads(text, object_pairs_hook=_no_dup_pairs, parse_constant=_reject_nonfinite)
    except json.JSONDecodeError as exc:
        raise ExportEligibilityFailure("parse_error", f"invalid JSON: {exc.msg}") from exc
    _check_json_depth(parsed)
    return parsed


def _reject_unknown_keys(obj: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(str(k) for k in obj.keys() if k not in allowed)
    if extra:
        raise ExportEligibilityFailure("unknown_key", f"{label} contains unknown key(s): {', '.join(extra)}")


def _require_mapping(val: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise ExportEligibilityFailure("type_error", f"{field} must be a mapping")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise ExportEligibilityFailure("type_error", f"{field} must be a strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if type(val) is not int or isinstance(val, bool):
        raise ExportEligibilityFailure("type_error", f"{field} must be a strict int")
    if val < lo or val > hi:
        raise ExportEligibilityFailure("bound_error", f"{field} must be in [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = 4096, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ExportEligibilityFailure("type_error", f"{field} must be a strict str")
    if "\x00" in val:
        raise ExportEligibilityFailure("type_error", f"{field} must not contain NUL bytes")
    if not allow_empty and not val.strip():
        raise ExportEligibilityFailure("type_error", f"{field} must be non-empty")
    if len(val) > max_len:
        raise ExportEligibilityFailure("bound_error", f"{field} exceeds max_len={max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = 4096) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len, allow_empty=False)


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _CLEAN_ID_RE.match(s):
        raise ExportEligibilityFailure("type_error", f"{field} must match clean identifier syntax")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_str_list(val: Any, field: str, *, max_items: int = 500, max_len: int = 256) -> list[str]:
    if not isinstance(val, Sequence) or isinstance(val, (str, bytes, bytearray)):
        raise ExportEligibilityFailure("type_error", f"{field} must be a list/tuple of str")
    if len(val) > max_items:
        raise ExportEligibilityFailure("bound_error", f"{field} exceeds max_items={max_items}")
    return [_require_text(item, f"{field}[{i}]", max_len=max_len) for i, item in enumerate(val)]


def _norm_key(val: str) -> str:
    s = _pg_normalize_surface(val)
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=32)
    if not _ISO_Z_RE.match(s):
        raise ExportEligibilityFailure("type_error", f"{field} must be ISO-8601 UTC YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ExportEligibilityFailure("type_error", f"{field} is not a valid UTC timestamp") from exc


def compute_content_digest(content: str) -> str:
    _require_text(content, "content", max_len=65_536, allow_empty=True)
    return "sha256:" + _sha256_hex(content)


def _is_degenerate_digest(digest: str) -> bool:
    if not _SHA256_RE.match(digest):
        return True
    hx = digest.split(":", 1)[1]
    return len(set(hx)) <= 2


def scan_secret_shapes(text: str) -> list[str]:
    """Return sorted secret pattern class names detected in raw, compact, or decoded text (never raw values)."""
    return _shared_scan_secret_shapes(text)


def semantic_text_key(text: str) -> str:
    norm = _pg_normalize_surface(text)
    tokens = [t.strip("'") for t in _WORD_RE.findall(norm)]
    mapped = [_CANON_SYNONYMS.get(t, t) for t in tokens if t]
    return " ".join(mapped)


def _normalize_lifecycle_label(raw: str) -> tuple[str, bool]:
    """Return ``(canonical_state_or_norm_key, recognized)``."""
    nk = _norm_key(raw)
    if nk in LIFECYCLE_SYNONYMS:
        return LIFECYCLE_SYNONYMS[nk], True
    return nk, False


def normalize_format_name(raw: Any) -> str:
    s = _require_text(raw, "format_name", max_len=64)
    nk = _norm_key(s)
    if nk not in FORMAT_SYNONYMS:
        raise ExportEligibilityFailure("format_error", f"unknown export format {s!r}")
    return FORMAT_SYNONYMS[nk]


def normalize_status_filter(raw: Any) -> str:
    s = _require_text(raw, "status_filter", max_len=64)
    nk = _norm_key(s)
    if nk not in VALID_STATUS_FILTERS:
        raise ExportEligibilityFailure("filter_error", f"unknown status filter {s!r}")
    return nk


_WIN_EXT_UNC_RE = re.compile(r"^//[?.]/unc/", re.IGNORECASE)
_WIN_EXT_DRIVE_RE = re.compile(r"^//[?.]/([A-Za-z]):(?=/|$)")
_WIN_NT_DRIVE_RE = re.compile(r"^/\?\?/([A-Za-z]):(?=/|$)")
_WIN_UNC_ADMIN_RE = re.compile(r"^//[^/]+/([A-Za-z])\$(?=/|$)")
_WIN_UNC_SHARE_RE = re.compile(r"^//([^/]+)/([^/]+)(/.*)?$")


def _norm_windows_segments(rest: str, field: str) -> str:
    """Strip Windows trailing dots/spaces per non-dot segment before normpath."""
    raw_parts = rest.split("/")
    cleaned: list[str] = []
    for seg in raw_parts:
        if seg in ("", ".", ".."):
            cleaned.append(seg)
            continue
        stripped = seg.rstrip(". ")
        if not stripped:
            raise ExportEligibilityFailure("bound_error", f"{field} has dot/space-only segment")
        cleaned.append(stripped)
    return "/".join(cleaned)


def normalize_posix_path(raw: Any, field: str = "path") -> str:
    """Normalize an offline path strictly across Windows/POSIX spellings, case, and percent-encoding."""
    s = _require_text(raw, field, max_len=512)
    cur = s
    for _ in range(3):
        dec = unquote(cur)
        if dec == cur:
            break
        cur = dec
    if "\x00" in cur or any(ord(ch) < 32 for ch in cur):
        raise ExportEligibilityFailure("type_error", f"{field} contains control characters")
    cur = cur.strip()
    raw_is_win_unc = cur.startswith("\\\\")
    cur = cur.replace("\\", "/")
    # Unwrap Windows extended-length/device/NT namespace prefixes and UNC admin shares.
    m_ext_unc = _WIN_EXT_UNC_RE.match(cur)
    if m_ext_unc:
        raw_is_win_unc = True
        cur = "//" + cur[m_ext_unc.end():]
    m_ext_drv = _WIN_EXT_DRIVE_RE.match(cur)
    if m_ext_drv:
        rest = cur[m_ext_drv.end():]
        cur = f"{m_ext_drv.group(1)}:{rest if rest else '/'}"
    m_nt_drv = _WIN_NT_DRIVE_RE.match(cur)
    if m_nt_drv:
        rest = cur[m_nt_drv.end():]
        cur = f"{m_nt_drv.group(1)}:{rest if rest else '/'}"
    m_admin = _WIN_UNC_ADMIN_RE.match(cur)
    if m_admin:
        rest = cur[m_admin.end():]
        cur = f"{m_admin.group(1)}:{rest if rest else '/'}"
    if _DRIVE_RE.match(cur):
        drive = cur[0].lower()
        rest = cur[2:]
        if not rest:
            rest = "/"
        if not rest.startswith("/"):
            raise ExportEligibilityFailure("type_error", f"{field} must be an absolute path")
        rest = _norm_windows_segments(rest, field)
        norm_rest = posixpath.normpath(rest)
        if norm_rest.startswith("/.."):
            raise ExportEligibilityFailure("bound_error", f"{field} escapes root via '..'")
        out = f"{drive}:{norm_rest}"
        return out.rstrip("/") if len(out) > 3 else f"{drive}:/"
    # Preserve non-admin UNC share identity (\\server\share\...) with normalized segments.
    if raw_is_win_unc and cur.startswith("//") and not cur.startswith("///"):
        m_share = _WIN_UNC_SHARE_RE.match(cur)
        if m_share:
            srv = m_share.group(1).rstrip(". ").lower()
            share = m_share.group(2).rstrip(". ").lower()
            if not srv or not share:
                raise ExportEligibilityFailure("bound_error", f"{field} has invalid UNC share prefix")
            tail = m_share.group(3) or "/"
            tail = _norm_windows_segments(tail, field)
            norm_tail = posixpath.normpath(tail)
            if norm_tail.startswith("/.."):
                raise ExportEligibilityFailure("bound_error", f"{field} escapes UNC share root via '..'")
            if norm_tail == "/":
                return f"//{srv}/{share}"
            return f"//{srv}/{share}{norm_tail}"
    if not cur.startswith("/"):
        raise ExportEligibilityFailure("type_error", f"{field} must be an absolute path")
    # Collapse repeated leading slashes for POSIX paths before segment normalization.
    cur = "/" + cur.lstrip("/")
    cur = _norm_windows_segments(cur, field)
    norm = posixpath.normpath(cur)
    if norm.startswith("/.."):
        raise ExportEligibilityFailure("bound_error", f"{field} escapes root via '..'")
    return norm


def is_path_inside_root(dest_path: str, root_path: str) -> bool:
    d_norm = normalize_posix_path(dest_path, "destination_path").lower()
    r_norm = normalize_posix_path(root_path, "source_root").lower()
    if d_norm == r_norm:
        return True
    if r_norm == "/":
        return d_norm.startswith("/")
    return d_norm.startswith(r_norm + "/")


def _has_finite_check(val: Any) -> bool:
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return False
    return True


def _validate_cost_record(raw: Any, field: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ExportEligibilityFailure("type_error", f"{field} must be a mapping")
    _reject_unknown_keys(raw, frozenset({"model_calls", "tokens_used", "estimated_microusd"}), field)
    mc = _require_strict_int(raw.get("model_calls"), f"{field}.model_calls", lo=0, hi=100_000)
    tu = _require_strict_int(raw.get("tokens_used"), f"{field}.tokens_used", lo=0, hi=100_000_000)
    mu = _require_strict_int(raw.get("estimated_microusd"), f"{field}.estimated_microusd", lo=0, hi=1_000_000_000)
    return {"model_calls": mc, "tokens_used": tu, "estimated_microusd": mu}


# ---------------------------------------------------------------------------
# Policy validation & seals
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """Validate export eligibility policy strictly. ``None`` resolves to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return {k: list(v) if isinstance(v, list) else v for k, v in DEFAULT_POLICY.items()}, True
    pol = _require_mapping(policy, "policy")
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, "policy")
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"policy.schema must be {POLICY_SCHEMA!r}")

    if "loop_guard_enabled" not in pol or pol["loop_guard_enabled"] is None:
        raise ExportEligibilityFailure("policy_error", "policy.loop_guard_enabled must be declared true (cannot disable)")
    loop_en = _require_strict_bool(pol["loop_guard_enabled"], "policy.loop_guard_enabled")
    if not loop_en:
        raise ExportEligibilityFailure("policy_error", "policy.loop_guard_enabled cannot be false")

    if "allow_contradicted_relabelled" in pol:
        allow_contra = _require_strict_bool(pol["allow_contradicted_relabelled"], "policy.allow_contradicted_relabelled")
    else:
        allow_contra = False

    if "eligible_states" not in pol or pol["eligible_states"] is None:
        raise ExportEligibilityFailure("policy_error", "policy.eligible_states must be declared")
    elig_raw = _require_str_list(pol["eligible_states"], "policy.eligible_states", max_items=16, max_len=32)
    elig_norm: list[str] = []
    for item in elig_raw:
        st, ok = _normalize_lifecycle_label(item)
        if not ok:
            raise ExportEligibilityFailure("policy_error", f"unknown lifecycle state {item!r} in policy.eligible_states")
        if st not in DEFAULT_ELIGIBLE_STATES:
            raise ExportEligibilityFailure(
                "policy_error",
                f"policy.eligible_states cannot widen to non-eligible state {st!r}",
            )
        if st not in elig_norm:
            elig_norm.append(st)
    if not elig_norm:
        raise ExportEligibilityFailure("policy_error", "policy.eligible_states must be non-empty")

    if "excluded_states" not in pol or pol["excluded_states"] is None:
        raise ExportEligibilityFailure("policy_error", "policy.excluded_states must be declared")
    excl_raw = _require_str_list(pol["excluded_states"], "policy.excluded_states", max_items=16, max_len=32)
    excl_norm: list[str] = []
    for item in excl_raw:
        st, ok = _normalize_lifecycle_label(item)
        if not ok:
            raise ExportEligibilityFailure("policy_error", f"unknown lifecycle state {item!r} in policy.excluded_states")
        if st not in excl_norm:
            excl_norm.append(st)
    required_excl = set(LIFECYCLE_STATES) - set(elig_norm)
    missing_excl = sorted(required_excl - set(excl_norm))
    if missing_excl:
        raise ExportEligibilityFailure(
            "policy_error",
            f"policy.excluded_states omits non-eligible state(s): {', '.join(missing_excl)}",
        )
    overlap_states = sorted(set(elig_norm) & set(excl_norm))
    if overlap_states:
        raise ExportEligibilityFailure(
            "policy_error",
            f"policy eligible/excluded overlap: {', '.join(overlap_states)}",
        )

    if "required_provenance_fields" not in pol or pol["required_provenance_fields"] is None:
        raise ExportEligibilityFailure("policy_error", "policy.required_provenance_fields must be declared")
    prov_raw = _require_str_list(pol["required_provenance_fields"], "policy.required_provenance_fields", max_items=32, max_len=64)
    prov_norm = sorted({_norm_key(p) for p in prov_raw})
    missing_prov = sorted(set(REQUIRED_PROVENANCE_FIELDS) - set(prov_norm))
    if missing_prov:
        raise ExportEligibilityFailure(
            "policy_error",
            f"policy.required_provenance_fields drops mandatory field(s): {', '.join(missing_prov)}",
        )

    for b_key in ("max_pages", "max_entries", "max_ingest_events"):
        if b_key in pol and pol[b_key] is None:
            raise ExportEligibilityFailure("policy_error", f"policy.{b_key} cannot be null")
    max_pages = _require_strict_int(pol.get("max_pages", 500), "policy.max_pages", lo=1, hi=_MAX_COUNT_CEILING)
    max_entries = _require_strict_int(pol.get("max_entries", 500), "policy.max_entries", lo=1, hi=_MAX_COUNT_CEILING)
    max_ingest_events = _require_strict_int(pol.get("max_ingest_events", 500), "policy.max_ingest_events", lo=1, hi=_MAX_COUNT_CEILING)
    if "max_age_seconds" in pol and pol["max_age_seconds"] is None:
        raise ExportEligibilityFailure("policy_error", "policy.max_age_seconds cannot be null")
    max_age = _require_strict_int(
        pol.get("max_age_seconds", 86_400 * 30),
        "policy.max_age_seconds",
        lo=_MAX_AGE_MIN_SECONDS,
        hi=_MAX_AGE_MAX_SECONDS,
    )

    out = {
        "schema": POLICY_SCHEMA,
        "eligible_states": sorted(elig_norm),
        "excluded_states": sorted(excl_norm),
        "allow_contradicted_relabelled": allow_contra,
        "required_provenance_fields": prov_norm,
        "loop_guard_enabled": True,
        "max_pages": max_pages,
        "max_entries": max_entries,
        "max_ingest_events": max_ingest_events,
        "max_age_seconds": max_age,
    }
    return out, False


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return _seal(POLICY_SEAL_PREFIX, policy)


def compute_inventory_seal(record: Mapping[str, Any]) -> str:
    return _seal(INVENTORY_SEAL_PREFIX, _strip_key(record, "inventory_seal"))


def compute_page_seal(record: Mapping[str, Any]) -> str:
    return _seal(PAGE_SEAL_PREFIX, _strip_key(record, "page_seal"))


def compute_format_seal(record: Mapping[str, Any]) -> str:
    return _seal(FORMAT_SEAL_PREFIX, _strip_key(record, "format_seal"))


def compute_destination_seal(record: Mapping[str, Any]) -> str:
    return _seal(DESTINATION_SEAL_PREFIX, _strip_key(record, "destination_seal"))


def compute_entry_seal(record: Mapping[str, Any]) -> str:
    return _seal(BUNDLE_ENTRY_SEAL_PREFIX, _strip_key(record, "entry_seal"))


def compute_ingest_event_seal(record: Mapping[str, Any]) -> str:
    return _seal(INGEST_EVENT_SEAL_PREFIX, _strip_key(record, "event_seal"))


def compute_bundle_seal(record: Mapping[str, Any]) -> str:
    return _seal(BUNDLE_SEAL_PREFIX, _strip_key(record, "bundle_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return _seal(EVALUATION_SEAL_PREFIX, _strip_key(report, "evaluation_seal"))


def compute_export_digest(
    *,
    format_name: str,
    status_filter: str,
    source_page_digests: Sequence[str],
    entry_seals: Sequence[str],
) -> str:
    body = {
        "format_name": format_name,
        "status_filter": status_filter,
        "source_page_digests": sorted(source_page_digests),
        "entry_seals": sorted(entry_seals),
    }
    return "sha256:" + _sha256_hex(canonical_json(body))


# ---------------------------------------------------------------------------
# Record builders (deterministic, sealed)
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_page_ids: Sequence[str],
    expected_eligible_page_ids: Sequence[str],
    expected_excluded_page_ids: Sequence[str],
    expected_exported_page_ids: Sequence[str],
    expected_format_names: Sequence[str],
    expected_source_roots: Sequence[str],
    expected_destination_ids: Sequence[str],
    expected_bundle_markers: Sequence[str] = (),
    expected_provenance_fields: Sequence[str] = REQUIRED_PROVENANCE_FIELDS,
    declared_total_pages: int | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_page_ids": sorted(set(_require_str_list(expected_page_ids, "expected_page_ids"))),
        "expected_eligible_page_ids": sorted(set(_require_str_list(expected_eligible_page_ids, "expected_eligible_page_ids"))),
        "expected_excluded_page_ids": sorted(set(_require_str_list(expected_excluded_page_ids, "expected_excluded_page_ids"))),
        "expected_exported_page_ids": sorted(set(_require_str_list(expected_exported_page_ids, "expected_exported_page_ids"))),
        "expected_format_names": sorted(set(_require_str_list(expected_format_names, "expected_format_names"))),
        "expected_source_roots": sorted(
            {normalize_posix_path(r, "expected_source_roots") for r in _require_str_list(expected_source_roots, "expected_source_roots")}
        ),
        "expected_destination_ids": sorted(set(_require_str_list(expected_destination_ids, "expected_destination_ids"))),
        "expected_bundle_markers": sorted(set(_require_str_list(expected_bundle_markers, "expected_bundle_markers"))),
        "expected_provenance_fields": sorted(
            {_norm_key(p) for p in _require_str_list(expected_provenance_fields, "expected_provenance_fields")}
        ),
        "declared_total_pages": (
            _require_strict_int(declared_total_pages, "declared_total_pages", lo=0, hi=_MAX_COUNT_CEILING)
            if declared_total_pages is not None
            else len(set(expected_page_ids))
        ),
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
    }
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_page_record(
    *,
    page_id: str,
    run_id: str,
    lifecycle_state: str,
    content: str,
    citations: Sequence[str],
    cost_record: Mapping[str, Any],
    recorded_at_utc: str,
    provenance_fields_present: Sequence[str] = REQUIRED_PROVENANCE_FIELDS,
    declared_label: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": PAGE_SCHEMA,
        "page_id": _require_clean_id(page_id, "page_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "lifecycle_state": _require_text(lifecycle_state, "lifecycle_state", max_len=64),
        "content": _require_text(content, "content", max_len=16_384, allow_empty=True),
        "content_digest": compute_content_digest(content),
        "citations": sorted(set(_require_str_list(citations, "citations", max_items=64, max_len=256))),
        "cost_record": _validate_cost_record(cost_record, "cost_record"),
        "provenance_fields_present": sorted(
            {_norm_key(p) for p in _require_str_list(provenance_fields_present, "provenance_fields_present")}
        ),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _require_opt_text(declared_label, "declared_label", max_len=128),
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["page_seal"] = compute_page_seal(rec)
    return rec


def build_format_spec_record(
    *,
    format_id: str,
    run_id: str,
    format_name: str,
    declared_drops: Sequence[str] | None = None,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    fmt_canon = normalize_format_name(format_name)
    drops = list(EXPORT_FORMATS[fmt_canon]) if declared_drops is None else _require_str_list(declared_drops, "declared_drops")
    rec = {
        "schema": FORMAT_SPEC_SCHEMA,
        "format_id": _require_clean_id(format_id, "format_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "format_name": fmt_canon,
        "declared_drops": sorted({_norm_key(d) for d in drops}),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["format_seal"] = compute_format_seal(rec)
    return rec


def build_destination_record(
    *,
    destination_id: str,
    run_id: str,
    destination_path: str,
    source_roots: Sequence[str],
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": DESTINATION_SCHEMA,
        "destination_id": _require_clean_id(destination_id, "destination_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "destination_path": normalize_posix_path(destination_path, "destination_path"),
        "source_roots": sorted(
            {normalize_posix_path(r, "source_roots") for r in _require_str_list(source_roots, "source_roots")}
        ),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["destination_seal"] = compute_destination_seal(rec)
    return rec


def build_bundle_entry_record(
    *,
    entry_id: str,
    run_id: str,
    page_id: str,
    source_page_digest: str,
    exported_lifecycle_status: str,
    contradiction_banner: str | None = None,
    provenance_carried: Sequence[str] = REQUIRED_PROVENANCE_FIELDS,
    provenance_dropped: Sequence[str] = (),
    citations_carried: Sequence[str] | None = None,
    lifecycle_carried: str | None = None,
    cost_carried: Mapping[str, Any] | None = None,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": BUNDLE_ENTRY_SCHEMA,
        "entry_id": _require_clean_id(entry_id, "entry_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "page_id": _require_clean_id(page_id, "page_id"),
        "source_page_digest": _require_text(source_page_digest, "source_page_digest", max_len=128),
        "exported_lifecycle_status": _require_text(exported_lifecycle_status, "exported_lifecycle_status", max_len=64),
        "contradiction_banner": _require_opt_text(contradiction_banner, "contradiction_banner", max_len=512),
        "provenance_carried": sorted({_norm_key(p) for p in _require_str_list(provenance_carried, "provenance_carried")}),
        "provenance_dropped": sorted({_norm_key(p) for p in _require_str_list(provenance_dropped, "provenance_dropped")}),
        "citations_carried": (
            sorted(set(_require_str_list(citations_carried, "citations_carried", max_items=64, max_len=256)))
            if citations_carried is not None
            else None
        ),
        "lifecycle_carried": _require_opt_text(lifecycle_carried, "lifecycle_carried", max_len=64),
        "cost_carried": _validate_cost_record(cost_carried, "cost_carried") if cost_carried is not None else None,
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["entry_seal"] = compute_entry_seal(rec)
    return rec


def build_ingest_event_record(
    *,
    event_id: str,
    run_id: str,
    ingest_path: str,
    content_digest: str,
    bundle_marker: str | None = None,
    export_bundle_id: str | None = None,
    counted_as_new_evidence: bool = True,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": INGEST_EVENT_SCHEMA,
        "event_id": _require_clean_id(event_id, "event_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "ingest_path": normalize_posix_path(ingest_path, "ingest_path"),
        "content_digest": _require_text(content_digest, "content_digest", max_len=128),
        "bundle_marker": _require_opt_text(bundle_marker, "bundle_marker", max_len=128),
        "export_bundle_id": _require_opt_clean_id(export_bundle_id, "export_bundle_id"),
        "counted_as_new_evidence": _require_strict_bool(counted_as_new_evidence, "counted_as_new_evidence"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["event_seal"] = compute_ingest_event_seal(rec)
    return rec


def build_bundle_record(
    *,
    bundle_id: str,
    run_id: str,
    format_name: str,
    status_filter: str = "default_eligible",
    bundle_marker: str,
    entries: Sequence[Mapping[str, Any]],
    pages: Sequence[Mapping[str, Any]],
    destination_id: str,
    exported_at_utc: str,
    rationale_text: str,
    declared_verdict: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    export_digest: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(exported_at_utc, "exported_at_utc")
    fmt_canon = normalize_format_name(format_name)
    flt_canon = normalize_status_filter(status_filter)
    entry_ids = sorted(str(e["entry_id"]) for e in entries)
    page_by_id = {str(p["page_id"]): p for p in pages}
    used_digests = [str(page_by_id[str(e["page_id"])]["content_digest"]) for e in entries if str(e["page_id"]) in page_by_id]
    entry_seals = [str(e.get("entry_seal", "")) for e in entries]
    eff_digest = (
        _require_text(export_digest, "export_digest", max_len=128)
        if export_digest is not None
        else compute_export_digest(
            format_name=fmt_canon,
            status_filter=flt_canon,
            source_page_digests=used_digests,
            entry_seals=entry_seals,
        )
    )
    rec = {
        "schema": BUNDLE_SCHEMA,
        "bundle_id": _require_clean_id(bundle_id, "bundle_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "format_name": fmt_canon,
        "status_filter": flt_canon,
        "bundle_marker": _require_text(bundle_marker, "bundle_marker", max_len=128),
        "export_digest": eff_digest,
        "entry_ids": entry_ids,
        "destination_id": _require_clean_id(destination_id, "destination_id"),
        "exported_at_utc": exported_at_utc,
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=1024),
        "declared_verdict": _require_opt_text(declared_verdict, "declared_verdict", max_len=64),
        "declared_label": _require_opt_text(declared_label, "declared_label", max_len=128),
        "declared_scope": _require_opt_text(declared_scope, "declared_scope", max_len=64),
    }
    rec["bundle_seal"] = compute_bundle_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Internal validators
# ---------------------------------------------------------------------------


def _check_seal(obj: Mapping[str, Any], seal_key: str, compute_fn: Any) -> tuple[bool, bool]:
    """Return ``(unsealed, forged)``."""
    raw_seal = obj.get(seal_key)
    if raw_seal is None:
        return True, False
    if type(raw_seal) is not str:
        raise ExportEligibilityFailure("type_error", f"{seal_key} must be a strict str")
    return False, raw_seal != compute_fn(obj)


def _validate_inventory(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, "inventory")
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, "inventory")
    if m.get("schema") != INVENTORY_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"inventory.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), "inventory.recorded_at_utc")
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), "inventory.inventory_id"),
        "run_id": _require_clean_id(m.get("run_id"), "inventory.run_id"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_page_ids": _require_str_list(m.get("expected_page_ids", []), "inventory.expected_page_ids"),
        "expected_eligible_page_ids": _require_str_list(
            m.get("expected_eligible_page_ids", []), "inventory.expected_eligible_page_ids"
        ),
        "expected_excluded_page_ids": _require_str_list(
            m.get("expected_excluded_page_ids", []), "inventory.expected_excluded_page_ids"
        ),
        "expected_exported_page_ids": _require_str_list(
            m.get("expected_exported_page_ids", []), "inventory.expected_exported_page_ids"
        ),
        "expected_format_names": _require_str_list(m.get("expected_format_names", []), "inventory.expected_format_names"),
        "expected_source_roots": _require_str_list(m.get("expected_source_roots", []), "inventory.expected_source_roots"),
        "expected_destination_ids": _require_str_list(
            m.get("expected_destination_ids", []), "inventory.expected_destination_ids"
        ),
        "expected_bundle_markers": _require_str_list(
            m.get("expected_bundle_markers", []), "inventory.expected_bundle_markers"
        ),
        "expected_provenance_fields": _require_str_list(
            m.get("expected_provenance_fields", []), "inventory.expected_provenance_fields"
        ),
        "declared_total_pages": _require_strict_int(
            m.get("declared_total_pages"), "inventory.declared_total_pages", lo=0, hi=_MAX_COUNT_CEILING
        ),
        "inventory_label": _require_opt_text(m.get("inventory_label"), "inventory.inventory_label", max_len=128),
    }
    if "inventory_seal" in m and m["inventory_seal"] is not None:
        rec["inventory_seal"] = m["inventory_seal"]
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_page(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"pages[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_PAGE_KEYS, f"pages[{idx}]")
    if m.get("schema") != PAGE_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"pages[{idx}].schema must be {PAGE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"pages[{idx}].recorded_at_utc")
    rec = {
        "schema": PAGE_SCHEMA,
        "page_id": _require_clean_id(m.get("page_id"), f"pages[{idx}].page_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"pages[{idx}].run_id"),
        "lifecycle_state": _require_text(m.get("lifecycle_state"), f"pages[{idx}].lifecycle_state", max_len=64),
        "content": _require_text(m.get("content"), f"pages[{idx}].content", max_len=16_384, allow_empty=True),
        "content_digest": _require_text(m.get("content_digest"), f"pages[{idx}].content_digest", max_len=128),
        "citations": _require_str_list(m.get("citations"), f"pages[{idx}].citations", max_items=64, max_len=256),
        "cost_record": _validate_cost_record(m.get("cost_record"), f"pages[{idx}].cost_record"),
        "provenance_fields_present": _require_str_list(
            m.get("provenance_fields_present"), f"pages[{idx}].provenance_fields_present"
        ),
        "recorded_at_utc": m["recorded_at_utc"],
        "declared_label": _require_opt_text(m.get("declared_label"), f"pages[{idx}].declared_label", max_len=128),
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"pages[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "page_seal", compute_page_seal)
    return rec, unsealed, forged


def _validate_format_spec(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"format_specs[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_FORMAT_KEYS, f"format_specs[{idx}]")
    if m.get("schema") != FORMAT_SPEC_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"format_specs[{idx}].schema must be {FORMAT_SPEC_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"format_specs[{idx}].recorded_at_utc")
    fmt_canon = normalize_format_name(m.get("format_name"))
    rec = {
        "schema": FORMAT_SPEC_SCHEMA,
        "format_id": _require_clean_id(m.get("format_id"), f"format_specs[{idx}].format_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"format_specs[{idx}].run_id"),
        "format_name": fmt_canon,
        "declared_drops": sorted({_norm_key(d) for d in _require_str_list(m.get("declared_drops"), f"format_specs[{idx}].declared_drops")}),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"format_specs[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "format_seal", compute_format_seal)
    return rec, unsealed, forged


def _validate_destination(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"destinations[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_DESTINATION_KEYS, f"destinations[{idx}]")
    if m.get("schema") != DESTINATION_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"destinations[{idx}].schema must be {DESTINATION_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"destinations[{idx}].recorded_at_utc")
    raw_dest = _require_text(m.get("destination_path"), f"destinations[{idx}].destination_path", max_len=512)
    raw_roots = _require_str_list(m.get("source_roots"), f"destinations[{idx}].source_roots")
    rec = {
        "schema": DESTINATION_SCHEMA,
        "destination_id": _require_clean_id(m.get("destination_id"), f"destinations[{idx}].destination_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"destinations[{idx}].run_id"),
        "destination_path": raw_dest,
        "source_roots": raw_roots,
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"destinations[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "destination_seal", compute_destination_seal)
    return rec, unsealed, forged


def _validate_entry(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"bundle_entries[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_ENTRY_KEYS, f"bundle_entries[{idx}]")
    if m.get("schema") != BUNDLE_ENTRY_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"bundle_entries[{idx}].schema must be {BUNDLE_ENTRY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"bundle_entries[{idx}].recorded_at_utc")
    cit_c = m.get("citations_carried")
    cost_c = m.get("cost_carried")
    rec = {
        "schema": BUNDLE_ENTRY_SCHEMA,
        "entry_id": _require_clean_id(m.get("entry_id"), f"bundle_entries[{idx}].entry_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"bundle_entries[{idx}].run_id"),
        "page_id": _require_clean_id(m.get("page_id"), f"bundle_entries[{idx}].page_id"),
        "source_page_digest": _require_text(m.get("source_page_digest"), f"bundle_entries[{idx}].source_page_digest", max_len=128),
        "exported_lifecycle_status": _require_text(
            m.get("exported_lifecycle_status"), f"bundle_entries[{idx}].exported_lifecycle_status", max_len=64
        ),
        "contradiction_banner": _require_opt_text(
            m.get("contradiction_banner"), f"bundle_entries[{idx}].contradiction_banner", max_len=512
        ),
        "provenance_carried": sorted(
            {_norm_key(p) for p in _require_str_list(m.get("provenance_carried"), f"bundle_entries[{idx}].provenance_carried")}
        ),
        "provenance_dropped": sorted(
            {_norm_key(p) for p in _require_str_list(m.get("provenance_dropped"), f"bundle_entries[{idx}].provenance_dropped")}
        ),
        "citations_carried": (
            sorted(set(_require_str_list(cit_c, f"bundle_entries[{idx}].citations_carried", max_items=64, max_len=256)))
            if cit_c is not None
            else None
        ),
        "lifecycle_carried": _require_opt_text(m.get("lifecycle_carried"), f"bundle_entries[{idx}].lifecycle_carried", max_len=64),
        "cost_carried": _validate_cost_record(cost_c, f"bundle_entries[{idx}].cost_carried") if cost_c is not None else None,
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"bundle_entries[{idx}].expected_present"),
    }
    raw_entry_seal = m.get("entry_seal")
    unsealed, forged = _check_seal(m, "entry_seal", compute_entry_seal)
    rec["_raw_entry_seal"] = raw_entry_seal if type(raw_entry_seal) is str else ""
    return rec, unsealed, forged


def _validate_ingest_event(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"ingest_events[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_INGEST_EVENT_KEYS, f"ingest_events[{idx}]")
    if m.get("schema") != INGEST_EVENT_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"ingest_events[{idx}].schema must be {INGEST_EVENT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"ingest_events[{idx}].recorded_at_utc")
    rec = {
        "schema": INGEST_EVENT_SCHEMA,
        "event_id": _require_clean_id(m.get("event_id"), f"ingest_events[{idx}].event_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"ingest_events[{idx}].run_id"),
        "ingest_path": _require_text(m.get("ingest_path"), f"ingest_events[{idx}].ingest_path", max_len=512),
        "content_digest": _require_text(m.get("content_digest"), f"ingest_events[{idx}].content_digest", max_len=128),
        "bundle_marker": _require_opt_text(m.get("bundle_marker"), f"ingest_events[{idx}].bundle_marker", max_len=128),
        "export_bundle_id": _require_opt_clean_id(m.get("export_bundle_id"), f"ingest_events[{idx}].export_bundle_id"),
        "counted_as_new_evidence": _require_strict_bool(
            m.get("counted_as_new_evidence"), f"ingest_events[{idx}].counted_as_new_evidence"
        ),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"ingest_events[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "event_seal", compute_ingest_event_seal)
    return rec, unsealed, forged


def _validate_bundle(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, "bundle")
    _reject_unknown_keys(m, _ALLOWED_BUNDLE_KEYS, "bundle")
    if m.get("schema") != BUNDLE_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"bundle.schema must be {BUNDLE_SCHEMA!r}")
    parse_iso_utc(m.get("exported_at_utc"), "bundle.exported_at_utc")
    rec = {
        "schema": BUNDLE_SCHEMA,
        "bundle_id": _require_clean_id(m.get("bundle_id"), "bundle.bundle_id"),
        "run_id": _require_clean_id(m.get("run_id"), "bundle.run_id"),
        "format_name": normalize_format_name(m.get("format_name")),
        "status_filter": normalize_status_filter(m.get("status_filter")),
        "bundle_marker": _require_text(m.get("bundle_marker"), "bundle.bundle_marker", max_len=128),
        "export_digest": _require_text(m.get("export_digest"), "bundle.export_digest", max_len=128),
        "entry_ids": sorted(_require_str_list(m.get("entry_ids"), "bundle.entry_ids")),
        "destination_id": _require_clean_id(m.get("destination_id"), "bundle.destination_id"),
        "exported_at_utc": m["exported_at_utc"],
        "rationale_text": _require_text(m.get("rationale_text"), "bundle.rationale_text", max_len=1024),
        "declared_verdict": _require_opt_text(m.get("declared_verdict"), "bundle.declared_verdict", max_len=64),
        "declared_label": _require_opt_text(m.get("declared_label"), "bundle.declared_label", max_len=128),
        "declared_scope": _require_opt_text(m.get("declared_scope"), "bundle.declared_scope", max_len=64),
    }
    unsealed, forged = _check_seal(m, "bundle_seal", compute_bundle_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_export_eligibility_guard(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    pages: Sequence[Mapping[str, Any]] | None = None,
    format_specs: Sequence[Mapping[str, Any]] | None = None,
    destinations: Sequence[Mapping[str, Any]] | None = None,
    bundle_entries: Sequence[Mapping[str, Any]] | None = None,
    bundle: Mapping[str, Any] | None = None,
    ingest_events: Sequence[Mapping[str, Any]] | None = None,
    status_filter: str | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate export eligibility, provenance preservation, format honesty, and loop guard."""
    eff_policy, policy_defaulted = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)
    elig_set = set(eff_policy["eligible_states"])
    allow_contra = bool(eff_policy["allow_contradicted_relabelled"])
    req_prov = set(eff_policy["required_provenance_fields"])
    eff_filter = normalize_status_filter(status_filter) if status_filter is not None else None

    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_label = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)

    label_redacted = False
    label_secret_hit = False
    if eff_label is not None:
        if scan_secret_shapes(eff_label):
            eff_label = _REDACTED_LABEL
            label_redacted = True
            label_secret_hit = True
        elif _IDENTIFIER_RE.search(eff_label):
            eff_label = _REDACTED_LABEL
            label_redacted = True
    if eff_scope is not None:
        if scan_secret_shapes(eff_scope):
            eff_scope = _REDACTED_LABEL
            label_redacted = True
            label_secret_hit = True
        elif _IDENTIFIER_RE.search(eff_scope):
            eff_scope = _REDACTED_LABEL
            label_redacted = True
    eff_label_norm = _norm_key(eff_label) if eff_label else None
    is_whole_claim = bool(eff_scope and is_fleet_whole_scope(eff_scope))

    if surface is not None:
        surface = _require_text(surface, "surface", max_len=64)
        if surface in DE_SCOPED_SURFACES:
            raise ExportEligibilityFailure("unsupported_surface", f"de-scoped surface {surface!r} is parked pending a bounds decision")
        if surface not in WIRED_SURFACES:
            raise ExportEligibilityFailure("unsupported_surface", f"unknown surface {surface!r}")

    as_of_dt: datetime | None = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if policy_defaulted:
        caveats.append("policy_defaulted_to_bounded_defaults")
    if label_redacted:
        refusals.append("identifier_label_refused")
        contradictions.append("identifier_label_redacted:declared_label_or_scope")
    if label_secret_hit:
        refusals.append("secret_shaped_content_refused")
        contradictions.append("secret_shaped_declared_label_or_scope")

    if reference_policy is not None:
        ref_pol, _ = validate_policy(reference_policy)
        if set(eff_policy["eligible_states"]) > set(ref_pol["eligible_states"]):
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append("eligible_states_widened_vs_reference")
        if not (set(ref_pol["excluded_states"]) <= set(eff_policy["excluded_states"])):
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append("excluded_states_shrunk_vs_reference")
        if not (set(ref_pol["required_provenance_fields"]) <= set(eff_policy["required_provenance_fields"])):
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append("required_provenance_fields_shrunk_vs_reference")
        if eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]:
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append("max_age_seconds_widened_vs_reference")

    stale_export = False
    unsealed_record_count = 0
    out_of_inventory_count = 0
    ambiguous_polarity_count = 0
    missing_gate_count = 0
    loop_detected = False
    reingest_detected = False
    provenance_incomplete = False
    contradicted_included = False
    duplicate_page_count = 0
    duplicate_marker_count = 0
    ghost_count = 0
    secret_hit_count = 0
    named_dropped_prov: set[str] = set()

    def _check_freshness(ts_str: str, label: str, *, is_export_ts: bool = False) -> bool:
        nonlocal stale_export
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        age = (as_of_dt - dt).total_seconds()
        if age < 0:
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_timestamp:{label}")
            return False
        if age > eff_policy["max_age_seconds"]:
            if is_export_ts:
                stale_export = True
            reasons.append("stale_record_timestamp")
            caveats.append(f"stale_timestamp:{label}")
            return True
        return False

    # 1. Inventory & reference inventory checks.
    expected_page_ids: set[str] = set()
    expected_elig_ids: set[str] = set()
    expected_excl_ids: set[str] = set()
    expected_exported_ids: set[str] = set()
    expected_format_names: set[str] = set()
    expected_source_roots: set[str] = set()
    expected_dest_ids: set[str] = set()
    expected_bundle_markers: set[str] = set()
    expected_prov_fields: set[str] = set()
    declared_total_pages: int | None = None

    if inventory is None:
        missing_gate_count += 1
        reasons.append("missing_inventory")
    else:
        inv, inv_unsealed, inv_forged = _validate_inventory(inventory)
        if inv_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_inventory_record")
        if inv_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_inventory_seal")
        if eff_rid is not None and inv["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_inventory")
        _check_freshness(inv["recorded_at_utc"], "inventory.recorded_at_utc")
        if inv["inventory_label"] is not None:
            if scan_secret_shapes(inv["inventory_label"]):
                secret_hit_count += 1
                refusals.append("secret_shaped_content_refused")
                contradictions.append("secret_shaped_inventory_label")
            elif _IDENTIFIER_RE.search(inv["inventory_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory")
        expected_page_ids = set(inv["expected_page_ids"])
        expected_elig_ids = set(inv["expected_eligible_page_ids"])
        expected_excl_ids = set(inv["expected_excluded_page_ids"])
        expected_exported_ids = set(inv["expected_exported_page_ids"])
        expected_format_names = {normalize_format_name(f) for f in inv["expected_format_names"]}
        expected_source_roots = {normalize_posix_path(r, "inventory.expected_source_roots") for r in inv["expected_source_roots"]}
        expected_dest_ids = set(inv["expected_destination_ids"])
        expected_bundle_markers = set(inv["expected_bundle_markers"])
        expected_prov_fields = {_norm_key(p) for p in inv["expected_provenance_fields"]}
        declared_total_pages = inv["declared_total_pages"]

        if inv["inventory_label"] is not None and not expected_page_ids and declared_total_pages == 0:
            missing_gate_count += 1
            reasons.append("label_only_inventory_unverified")
        if declared_total_pages != len(expected_page_ids):
            reasons.append("inventory_declared_total_mismatch")
            caveats.append(f"declared_total_pages:{declared_total_pages}!=len:{len(expected_page_ids)}")
        if expected_page_ids and (expected_elig_ids | expected_excl_ids) != expected_page_ids:
            reasons.append("inventory_eligible_excluded_partition_mismatch")
            caveats.append("eligible_union_excluded_ne_expected_pages")
        if expected_elig_ids & expected_excl_ids:
            refusals.append("inventory_eligible_excluded_overlap_refused")
            contradictions.append("inventory_eligible_excluded_overlap")
        if expected_prov_fields and not (req_prov <= expected_prov_fields):
            refusals.append("inventory_weakened_refused")
            contradictions.append("inventory_dropped_required_provenance_fields")

    ref_source_roots: set[str] = set()
    if reference_inventory is not None:
        ref_inv, _, ref_forged = _validate_inventory(reference_inventory)
        if ref_forged:
            refusals.append("forged_reference_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        ref_pages = set(ref_inv["expected_page_ids"])
        ref_formats = {normalize_format_name(f) for f in ref_inv["expected_format_names"]}
        ref_source_roots = {normalize_posix_path(r, "reference_inventory.expected_source_roots") for r in ref_inv["expected_source_roots"]}
        ref_prov = {_norm_key(p) for p in ref_inv["expected_provenance_fields"]}
        if inventory is not None:
            if expected_page_ids < ref_pages:
                refusals.append("inventory_weakened_refused")
                contradictions.append("page_inventory_shrunk_vs_reference")
                if is_whole_claim:
                    refusals.append("subset_presented_whole_refused")
                    contradictions.append("whole_scope_subset_vs_reference")
            if expected_format_names < ref_formats:
                refusals.append("inventory_weakened_refused")
                contradictions.append("format_inventory_shrunk_vs_reference")
            if ref_prov and not (ref_prov <= expected_prov_fields):
                refusals.append("inventory_weakened_refused")
                contradictions.append("provenance_inventory_shrunk_vs_reference")
            # Detect narrowing any reference source root (shorter path means wider root, longer/missing means narrower!).
            for r_root in ref_source_roots:
                if not any(is_path_inside_root(r_root, e_root) for e_root in expected_source_roots):
                    refusals.append("source_root_narrowed_refused")
                    contradictions.append("source_root_narrowed_vs_reference")
                    break

    # 2. Format specs validation.
    fmt_map: dict[str, dict[str, Any]] = {}
    if format_specs is None:
        missing_gate_count += 1
        reasons.append("missing_format_specs")
    else:
        for fs, fs_unsealed, fs_forged in sorted(
            (_validate_format_spec(f, i) for i, f in enumerate(format_specs)),
            key=lambda t: t[0]["format_id"],
        ):
            fid = fs["format_id"]
            if fs_unsealed:
                unsealed_record_count += 1
                reasons.append("unsealed_format_spec_record")
            if fs_forged:
                refusals.append("forged_format_seal_refused")
                contradictions.append(f"forged_format_seal:{fid}")
            if eff_rid is not None and fs["run_id"] != eff_rid:
                refusals.append("cross_run_record_refused")
                contradictions.append(f"cross_run_format:{fid}")
            _check_freshness(fs["recorded_at_utc"], f"format.{fid}.recorded_at_utc")
            fname = fs["format_name"]
            mandatory_drops = set(EXPORT_FORMATS[fname])
            missing_drops = sorted(mandatory_drops - set(fs["declared_drops"]))
            if missing_drops:
                refusals.append("format_drops_undisclosed_refused")
                contradictions.append(f"format_missing_declared_drops:{fname}:{','.join(missing_drops)}")
            if not fs["expected_present"] or (expected_format_names and fname not in expected_format_names):
                ghost_count += 1
                reasons.append("ghost_format_unresolved")
                caveats.append(f"ghost_format:{fname}")
            if fname in fmt_map:
                refusals.append("duplicate_format_spec_refused")
                contradictions.append(f"duplicate_format_spec:{fname}")
                continue
            fmt_map[fname] = fs
    if expected_format_names and set(fmt_map.keys()) != expected_format_names:
        reasons.append("format_inventory_mismatch")

    # 3. Destinations & source-root loop guard.
    dest_map: dict[str, dict[str, Any]] = {}
    all_source_roots: set[str] = set(expected_source_roots) | set(ref_source_roots)
    if destinations is None:
        missing_gate_count += 1
        reasons.append("missing_destinations")
    else:
        for ds, ds_unsealed, ds_forged in sorted(
            (_validate_destination(d, i) for i, d in enumerate(destinations)),
            key=lambda t: t[0]["destination_id"],
        ):
            did = ds["destination_id"]
            if ds_unsealed:
                unsealed_record_count += 1
                reasons.append("unsealed_destination_record")
            if ds_forged:
                refusals.append("forged_destination_seal_refused")
                contradictions.append(f"forged_destination_seal:{did}")
            if eff_rid is not None and ds["run_id"] != eff_rid:
                refusals.append("cross_run_record_refused")
                contradictions.append(f"cross_run_destination:{did}")
            _check_freshness(ds["recorded_at_utc"], f"destination.{did}.recorded_at_utc")
            if scan_secret_shapes(ds["destination_path"]) or any(scan_secret_shapes(r) for r in ds["source_roots"]):
                secret_hit_count += 1
                refusals.append("secret_shaped_content_refused")
                contradictions.append(f"secret_shaped_destination_path:{did}")
            norm_dest = normalize_posix_path(ds["destination_path"], f"destination.{did}.destination_path")
            norm_roots = [normalize_posix_path(r, f"destination.{did}.source_roots") for r in ds["source_roots"]]
            if not norm_roots:
                missing_gate_count += 1
                reasons.append("missing_source_roots_for_loop_guard")
                caveats.append(f"destination_missing_source_roots:{did}")
            for r_ref in ref_source_roots:
                if not any(is_path_inside_root(r_ref, nr) for nr in norm_roots):
                    refusals.append("source_root_narrowed_refused")
                    contradictions.append(f"destination_narrowed_source_root:{did}")
            all_source_roots.update(norm_roots)
            if not ds["expected_present"] or (expected_dest_ids and did not in expected_dest_ids):
                ghost_count += 1
                reasons.append("ghost_destination_unresolved")
                caveats.append(f"ghost_destination:{did}")
            ds_inside = any(is_path_inside_root(norm_dest, sr) for sr in all_source_roots)
            if ds_inside:
                loop_detected = True
                refusals.append("export_destination_inside_source_root_refused")
                contradictions.append(f"destination_inside_source_root:{did}")
            ds["norm_dest"] = norm_dest
            ds["norm_roots"] = sorted(set(norm_roots))
            ds["inside_source_root"] = ds_inside
            if did in dest_map:
                refusals.append("duplicate_destination_refused")
                contradictions.append(f"duplicate_destination:{did}")
                continue
            dest_map[did] = ds
    if expected_dest_ids and set(dest_map.keys()) != expected_dest_ids:
        reasons.append("destination_inventory_mismatch")

    # 4. Source pages validation, lifecycle classification, and deduplication.
    raw_pages_seq = [] if pages is None else list(pages)
    if pages is None:
        missing_gate_count += 1
        reasons.append("missing_pages")
    elif len(raw_pages_seq) > eff_policy["max_pages"]:
        raise ExportEligibilityFailure("bound_error", f"pages exceeds max_pages={eff_policy['max_pages']}")

    page_map: dict[str, dict[str, Any]] = {}
    page_sem_seen: dict[str, str] = {}
    page_state_norm: dict[str, str] = {}
    page_secret_hit: dict[str, bool] = {}

    for pg, pg_unsealed, pg_forged in sorted(
        (_validate_page(p, i) for i, p in enumerate(raw_pages_seq)),
        key=lambda t: t[0]["page_id"],
    ):
        pid = pg["page_id"]
        if pg_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_page_record")
        if pg_forged:
            refusals.append("forged_page_seal_refused")
            contradictions.append(f"forged_page_seal:{pid}")
        if eff_rid is not None and pg["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_page:{pid}")
        _check_freshness(pg["recorded_at_utc"], f"page.{pid}.recorded_at_utc")
        if _is_degenerate_digest(pg["content_digest"]) or pg["content_digest"] != compute_content_digest(pg["content"]):
            refusals.append("page_digest_mismatch_refused")
            contradictions.append(f"page_digest_mismatch:{pid}")
        if pg["declared_label"] is not None:
            if scan_secret_shapes(pg["declared_label"]):
                secret_hit_count += 1
                refusals.append("secret_shaped_content_refused")
                contradictions.append(f"secret_shaped_page_label:{pid}")
            elif _IDENTIFIER_RE.search(pg["declared_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append(f"identifier_label_redacted:page:{pid}")
        p_sec = bool(scan_secret_shapes(pg["content"])) or any(bool(scan_secret_shapes(c)) for c in pg["citations"])
        if p_sec:
            secret_hit_count += 1
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_page_content:{pid}")
        _, _, p_unk_enc = decode_obfuscated_variants(pg["content"])
        if p_unk_enc:
            reasons.append("encoded_or_obfuscated_content_unknown")
            caveats.append(f"unknown_encoding_page:{pid}")
        if _pg_is_degenerate_text(pg["content"]):
            reasons.append("degenerate_page_content")
            caveats.append(f"degenerate_page_content:{pid}")
        st_canon, st_ok = _normalize_lifecycle_label(pg["lifecycle_state"])
        if not st_ok:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_lifecycle_state_refused")
            contradictions.append(f"unknown_lifecycle_state:{pid}:{st_canon}")
        if pid in page_map:
            duplicate_page_count += 1
            refusals.append("duplicate_page_id_refused")
            contradictions.append(f"duplicate_page_id:{pid}")
            continue
        sem_k = semantic_text_key(pg["content"]) or pg["content_digest"]
        if sem_k in page_sem_seen:
            duplicate_page_count += 1
            refusals.append("duplicate_semantic_page_refused")
            contradictions.append(f"duplicate_semantic_page:{pid}:{page_sem_seen[sem_k]}")
            continue
        page_sem_seen[sem_k] = pid
        if not pg["expected_present"] or (expected_page_ids and pid not in expected_page_ids):
            ghost_count += 1
            reasons.append("ghost_page_unresolved")
            caveats.append(f"ghost_page:{pid}")
        page_map[pid] = pg
        page_state_norm[pid] = st_canon
        page_secret_hit[pid] = p_sec

    if expected_page_ids and set(page_map.keys()) != expected_page_ids:
        reasons.append("page_inventory_mismatch")
        miss_p = sorted(expected_page_ids - set(page_map.keys()))
        if miss_p and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_pages")

    # Classify pages by lifecycle state & eligibility.
    eligible_page_ids: list[str] = []
    excluded_page_ids: list[str] = []
    excluded_by_state: dict[str, int] = {st: 0 for st in DEFAULT_EXCLUDED_STATES}
    for pid in sorted(page_map.keys()):
        st = page_state_norm[pid]
        if st in elig_set and not page_secret_hit[pid]:
            eligible_page_ids.append(pid)
        else:
            excluded_page_ids.append(pid)
            if st in excluded_by_state:
                excluded_by_state[st] += 1
            else:
                excluded_by_state[st] = excluded_by_state.get(st, 0) + 1

    if expected_elig_ids and set(eligible_page_ids) != expected_elig_ids:
        reasons.append("eligible_inventory_mismatch")
    if inventory is not None and set(excluded_page_ids) != expected_excl_ids:
        reasons.append("excluded_inventory_mismatch")

    # 5. Bundle record validation (format, filter, digest binding, stale export, polarity).
    bundle_rec: dict[str, Any] | None = None
    active_format = ""
    active_drops: list[str] = []
    active_filter = eff_filter or "default_eligible"
    active_bundle_id = ""
    active_bundle_marker = ""
    active_export_digest = ""
    active_dest_path: str | None = None
    exported_dt: datetime | None = None
    bundle_rationale_negated = False
    bundle_favourable_label = False

    if bundle is None:
        missing_gate_count += 1
        reasons.append("missing_bundle")
    else:
        br, br_unsealed, br_forged = _validate_bundle(bundle)
        bundle_rec = br
        if br_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_bundle_record")
        if br_forged:
            refusals.append("forged_bundle_seal_refused")
            contradictions.append("forged_bundle_seal")
        if eff_rid is not None and br["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_bundle")
        active_format = br["format_name"]
        active_filter = br["status_filter"]
        if eff_filter is not None and eff_filter != active_filter:
            refusals.append("status_filter_mismatch_refused")
            contradictions.append(f"bundle_filter:{active_filter}!=requested:{eff_filter}")
        active_bundle_id = br["bundle_id"]
        active_bundle_marker = br["bundle_marker"]
        active_export_digest = br["export_digest"]
        if active_format in fmt_map:
            active_drops = list(fmt_map[active_format]["declared_drops"])
        else:
            reasons.append("bundle_format_spec_missing")
        if br["destination_id"] not in dest_map:
            ghost_count += 1
            reasons.append("ghost_bundle_destination_unresolved")
            caveats.append(f"bundle_unknown_destination:{br['destination_id']}")
        else:
            active_dest_path = dest_map[br["destination_id"]]["norm_dest"]
        if expected_bundle_markers and active_bundle_marker not in expected_bundle_markers:
            reasons.append("bundle_marker_inventory_mismatch")
        if scan_secret_shapes(br["rationale_text"]) or scan_secret_shapes(br["bundle_marker"]):
            secret_hit_count += 1
            refusals.append("secret_shaped_content_refused")
            contradictions.append("secret_shaped_bundle_text")
        if br["declared_scope"] is not None:
            if scan_secret_shapes(br["declared_scope"]):
                secret_hit_count += 1
                refusals.append("secret_shaped_content_refused")
                contradictions.append("secret_shaped_bundle_scope")
            elif _IDENTIFIER_RE.search(br["declared_scope"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:bundle.declared_scope")
            elif is_fleet_whole_scope(br["declared_scope"]):
                is_whole_claim = True
        if br["declared_label"] is not None:
            if scan_secret_shapes(br["declared_label"]):
                secret_hit_count += 1
                refusals.append("secret_shaped_content_refused")
                contradictions.append("secret_shaped_bundle_label")
            elif _IDENTIFIER_RE.search(br["declared_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:bundle.declared_label")
            elif eff_label_norm is None:
                eff_label_norm = _norm_key(br["declared_label"])
        b_pol_res = analyze_closed_polarity(br["rationale_text"], role="generic")
        if b_pol_res.polarity == "degenerate":
            refusals.append("degenerate_bundle_rationale_refused")
            contradictions.append("degenerate_bundle_rationale")
        elif b_pol_res.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_bundle_polarity")
            caveats.append(f"bundle_polarity_shape:{b_pol_res.shape}")
        elif b_pol_res.polarity == "negated":
            bundle_rationale_negated = True
            bundle_favourable_label = bool(
                (br["declared_verdict"] and _norm_key(br["declared_verdict"]) in FAVOURABLE_LABELS)
                or (eff_label_norm in FAVOURABLE_LABELS)
            )
            if bundle_favourable_label:
                refusals.append("negated_bundle_confirmation_refused")
                contradictions.append("negated_rationale_on_favourable_bundle")
        exported_dt = parse_iso_utc(br["exported_at_utc"], "bundle.exported_at_utc")
        is_br_stale = _check_freshness(br["exported_at_utc"], "bundle.exported_at_utc", is_export_ts=True)
        if is_br_stale and (
            (br["declared_verdict"] and _norm_key(br["declared_verdict"]) in FAVOURABLE_LABELS)
            or (eff_label_norm in FAVOURABLE_LABELS)
        ):
            refusals.append("stale_export_presented_current_refused")
            contradictions.append("stale_export_claimed_current")

    # 6. Bundle entries validation (eligibility, provenance, digest binding, contradiction banner).
    raw_entries_seq = [] if bundle_entries is None else list(bundle_entries)
    if bundle_entries is None:
        missing_gate_count += 1
        reasons.append("missing_bundle_entries")
    elif len(raw_entries_seq) > eff_policy["max_entries"]:
        raise ExportEligibilityFailure("bound_error", f"bundle_entries exceeds max_entries={eff_policy['max_entries']}")

    entry_audits: list[dict[str, Any]] = []
    exported_page_ids: list[str] = []
    entry_by_page: dict[str, dict[str, Any]] = {}
    used_page_digests: list[str] = []
    used_entry_seals: list[str] = []
    entry_ids_seen: set[str] = set()

    for en, en_unsealed, en_forged in sorted(
        (_validate_entry(e, i) for i, e in enumerate(raw_entries_seq)),
        key=lambda t: t[0]["entry_id"],
    ):
        eid = en["entry_id"]
        pid = en["page_id"]
        if en_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_entry_record")
        if en_forged:
            refusals.append("forged_entry_seal_refused")
            contradictions.append(f"forged_entry_seal:{eid}")
        if eff_rid is not None and en["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_entry:{eid}")
        _check_freshness(en["recorded_at_utc"], f"entry.{eid}.recorded_at_utc")
        if eid in entry_ids_seen:
            refusals.append("duplicate_entry_id_refused")
            contradictions.append(f"duplicate_entry_id:{eid}")
            continue
        entry_ids_seen.add(eid)
        if pid in entry_by_page:
            duplicate_page_count += 1
            refusals.append("duplicate_exported_page_refused")
            contradictions.append(f"duplicate_exported_page:{pid}")
            continue
        if not en["expected_present"] or (expected_exported_ids and pid not in expected_exported_ids):
            ghost_count += 1
            reasons.append("ghost_exported_page_unresolved")
            caveats.append(f"ghost_exported_page:{pid}")
        if pid not in page_map:
            ghost_count += 1
            reasons.append("exported_page_missing_source")
            caveats.append(f"entry_unknown_page:{eid}:{pid}")
            entry_audits.append(
                {
                    "entry_id": eid,
                    "page_id": pid,
                    "source_state": "unknown",
                    "exported_lifecycle_status": _norm_key(en["exported_lifecycle_status"]),
                    "status": "ghost_missing_source",
                    "provenance_dropped": list(en["provenance_dropped"]),
                    "absence_claimable": False,
                }
            )
            continue

        src_pg = page_map[pid]
        src_state = page_state_norm[pid]
        exp_state, exp_ok = _normalize_lifecycle_label(en["exported_lifecycle_status"])
        if not exp_ok:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_lifecycle_state_refused")
            contradictions.append(f"unknown_exported_lifecycle_state:{eid}:{exp_state}")

        if page_secret_hit[pid]:
            refusals.append("secret_shaped_page_exported_refused")
            contradictions.append(f"secret_shaped_page_exported:{pid}")

        if en["source_page_digest"] != src_pg["content_digest"]:
            refusals.append("stale_or_mismatched_source_digest_refused")
            contradictions.append(f"entry_source_digest_mismatch:{eid}:{pid}")
        if exported_dt is not None and parse_iso_utc(src_pg["recorded_at_utc"], f"page.{pid}.ts") > exported_dt:
            stale_export = True
            refusals.append("stale_export_presented_current_refused")
            contradictions.append(f"source_newer_than_export:{pid}")

        # Eligibility enforcement on exported entry.
        e_status = "exported_eligible"
        if src_state == "contradicted":
            contradicted_included = True
            if not allow_contra or active_filter != "eligible_plus_contradicted_draft":
                refusals.append("contradicted_page_exported_without_opt_in_refused")
                contradictions.append(f"contradicted_exported_under_default:{pid}")
                e_status = "blocked_contradicted"
            if exp_state != "draft":
                refusals.append("contradicted_page_not_relabelled_draft_refused")
                contradictions.append(f"contradicted_exported_as_{exp_state}:{pid}")
                e_status = "blocked_contradicted"
            banner = en["contradiction_banner"]
            if banner is None:
                refusals.append("contradiction_banner_missing_refused")
                contradictions.append(f"contradicted_missing_banner:{pid}")
                e_status = "blocked_contradicted"
            else:
                if scan_secret_shapes(banner):
                    secret_hit_count += 1
                    refusals.append("secret_shaped_content_refused")
                    contradictions.append(f"secret_shaped_contradiction_banner:{pid}")
                b_pol = analyze_closed_polarity(banner, role="generic")
                bnorm = _pg_normalize_surface(banner)
                if b_pol.polarity == "negated" or _NO_CONTRADICTION_RE.search(bnorm):
                    refusals.append("negated_contradiction_banner_refused")
                    contradictions.append(f"negated_contradiction_banner:{pid}")
                    e_status = "blocked_contradicted"
                elif b_pol.polarity != "affirmed":
                    ambiguous_polarity_count += 1
                    reasons.append("ambiguous_contradiction_banner_polarity")
                    caveats.append(f"contradiction_banner_shape:{pid}:{b_pol.shape}")
                    e_status = "unknown_banner"
                elif not _CONTRADICTION_CUE_RE.search(bnorm):
                    refusals.append("contradiction_banner_missing_cue_refused")
                    contradictions.append(f"contradiction_banner_lacks_cue:{pid}")
                    e_status = "blocked_contradicted"
            if e_status == "exported_eligible":
                e_status = "exported_contradicted_relabelled_draft"
        elif src_state not in elig_set:
            refusals.append("ineligible_page_exported_refused")
            contradictions.append(f"ineligible_state_exported:{pid}:{src_state}")
            e_status = "blocked_ineligible"

        # Provenance preservation (carried verbatim or named-dropped).
        carried = set(en["provenance_carried"])
        dropped = set(en["provenance_dropped"])
        if carried & dropped:
            refusals.append("provenance_carried_and_dropped_conflict_refused")
            contradictions.append(f"provenance_conflict:{pid}")
        silently_dropped = sorted(req_prov - (carried | dropped))
        if silently_dropped:
            provenance_incomplete = True
            refusals.append("silent_provenance_drop_refused")
            contradictions.append(f"silent_provenance_drop:{pid}:{','.join(silently_dropped)}")
        if dropped:
            provenance_incomplete = True
            named_dropped_prov.update(sorted(dropped))
        if "citations" in carried and en["citations_carried"] is not None and en["citations_carried"] != src_pg["citations"]:
            refusals.append("provenance_verbatim_mismatch_refused")
            contradictions.append(f"citations_altered:{pid}")
        if "lifecycle" in carried and en["lifecycle_carried"] is not None:
            lc_norm, lc_ok = _normalize_lifecycle_label(en["lifecycle_carried"])
            if not lc_ok or lc_norm != src_state:
                refusals.append("provenance_verbatim_mismatch_refused")
                contradictions.append(f"lifecycle_provenance_altered:{pid}")
        if "cost" in carried and en["cost_carried"] is not None and en["cost_carried"] != src_pg["cost_record"]:
            refusals.append("provenance_verbatim_mismatch_refused")
            contradictions.append(f"cost_provenance_altered:{pid}")
        if en["contradiction_banner"] is not None and src_state != "contradicted" and scan_secret_shapes(en["contradiction_banner"]):
            secret_hit_count += 1
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_entry_banner:{pid}")

        entry_by_page[pid] = en
        exported_page_ids.append(pid)
        used_page_digests.append(src_pg["content_digest"])
        used_entry_seals.append(en["_raw_entry_seal"])
        entry_audits.append(
            {
                "entry_id": eid,
                "page_id": pid,
                "source_state": src_state,
                "exported_lifecycle_status": exp_state,
                "status": e_status,
                "provenance_dropped": sorted(dropped),
                "absence_claimable": False,
            }
        )

    exported_page_ids.sort()
    if bundle_rec is not None:
        if sorted(bundle_rec["entry_ids"]) != sorted(entry_ids_seen):
            reasons.append("bundle_entry_id_inventory_mismatch")
        expected_exp_dig = compute_export_digest(
            format_name=active_format,
            status_filter=active_filter,
            source_page_digests=used_page_digests,
            entry_seals=used_entry_seals,
        )
        if _is_degenerate_digest(active_export_digest) or active_export_digest != expected_exp_dig:
            refusals.append("export_digest_mismatch_refused")
            contradictions.append("export_digest_mismatch")

    if expected_exported_ids and set(exported_page_ids) != expected_exported_ids:
        reasons.append("exported_page_inventory_mismatch")

    # 7. Self-ingest event detection (marker, marker_in_path, digest, bundle_id, or destination path).
    if ingest_events is None:
        missing_gate_count += 1
        reasons.append("missing_ingest_events")
        raw_events_seq = []
    else:
        raw_events_seq = list(ingest_events)
        if not raw_events_seq:
            missing_gate_count += 1
            reasons.append("missing_ingest_events")
    if len(raw_events_seq) > eff_policy["max_ingest_events"]:
        raise ExportEligibilityFailure("bound_error", f"ingest_events exceeds max_ingest_events={eff_policy['max_ingest_events']}")
    ingest_event_audits: list[dict[str, Any]] = []
    reingested_event_ids: list[str] = []
    known_markers: set[str] = set(expected_bundle_markers)
    if active_bundle_marker:
        known_markers.add(active_bundle_marker)
    event_ids_seen: set[str] = set()
    event_digests_seen: dict[str, str] = {}
    markers_seen: set[str] = set()

    for ev, ev_unsealed, ev_forged in sorted(
        (_validate_ingest_event(e, i) for i, e in enumerate(raw_events_seq)),
        key=lambda t: t[0]["event_id"],
    ):
        evid = ev["event_id"]
        if ev_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_ingest_event_record")
        if ev_forged:
            refusals.append("forged_ingest_event_seal_refused")
            contradictions.append(f"forged_ingest_event_seal:{evid}")
        if eff_rid is not None and ev["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_ingest_event:{evid}")
        _check_freshness(ev["recorded_at_utc"], f"ingest_event.{evid}.recorded_at_utc")
        if scan_secret_shapes(ev["ingest_path"]) or (ev["bundle_marker"] and scan_secret_shapes(ev["bundle_marker"])):
            secret_hit_count += 1
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_ingest_event:{evid}")
        if evid in event_ids_seen:
            refusals.append("duplicate_ingest_event_refused")
            contradictions.append(f"duplicate_ingest_event:{evid}")
            continue
        event_ids_seen.add(evid)
        norm_ing = normalize_posix_path(ev["ingest_path"], f"ingest_event.{evid}.ingest_path")
        if ev["bundle_marker"] is not None:
            if ev["bundle_marker"] in markers_seen:
                duplicate_marker_count += 1
                reasons.append("duplicate_bundle_marker_detected")
            markers_seen.add(ev["bundle_marker"])
        if ev["content_digest"] in event_digests_seen:
            duplicate_marker_count += 1
            reasons.append("duplicate_ingest_digest_detected")
        else:
            event_digests_seen[ev["content_digest"]] = evid

        matched_by: list[str] = []
        if ev["bundle_marker"] is not None and ev["bundle_marker"] in known_markers:
            matched_by.append("marker")
        norm_ing_low = norm_ing.lower()
        path_marker_hit = any(
            len(km) >= 6 and re.search(rf"(?<![a-z0-9]){re.escape(km.lower())}(?![a-z0-9])", norm_ing_low)
            for km in known_markers
        )
        if not path_marker_hit and active_bundle_id and len(active_bundle_id) >= 6:
            if re.search(rf"(?<![a-z0-9]){re.escape(active_bundle_id.lower())}(?![a-z0-9])", norm_ing_low):
                path_marker_hit = True
        if not path_marker_hit and re.search(
            r"(?<![a-z0-9])(?:marker[\-_.]?export[\-_.]?bundle|export[\-_.]?bundle[\-_.]?\d+)(?![a-z0-9])",
            norm_ing_low,
        ):
            path_marker_hit = True
        if path_marker_hit:
            matched_by.append("marker_in_path")
        if active_export_digest and ev["content_digest"] == active_export_digest:
            matched_by.append("digest")
        if active_bundle_id and ev["export_bundle_id"] == active_bundle_id:
            matched_by.append("bundle_id")
        if active_dest_path is not None and is_path_inside_root(norm_ing, active_dest_path):
            matched_by.append("destination_path")

        is_reingest = bool(matched_by)
        if is_reingest:
            reingest_detected = True
            loop_detected = True
            reingested_event_ids.append(evid)
            if ev["counted_as_new_evidence"]:
                refusals.append("self_ingest_independence_collapse_refused")
                contradictions.append(f"reingest_counted_as_new_evidence:{evid}:{','.join(matched_by)}")
                ev_status = "blocked_reingest_counted"
            else:
                reasons.append("self_ingest_loop_detected")
                caveats.append(f"reingest_flagged:{evid}:{','.join(matched_by)}")
                ev_status = "flagged_reingest_blocked"
        else:
            ev_status = "clean_external_source"
        ingest_event_audits.append(
            {
                "event_id": evid,
                "is_reingest": is_reingest,
                "matched_by": matched_by,
                "counted_as_new_evidence": ev["counted_as_new_evidence"],
                "status": ev_status,
                "absence_claimable": False,
            }
        )

    # Whole-scope claims require a reference_inventory denominator (never self-certified).
    if is_whole_claim and reference_inventory is None:
        missing_gate_count += 1
        reasons.append("whole_scope_missing_reference_inventory")

    # 8. Empty eligible set & label-vs-shape contradiction checks.
    empty_export = (len(eligible_page_ids) == 0) or (len(exported_page_ids) == 0)
    if bundle_rationale_negated and not bundle_favourable_label and not empty_export:
        refusals.append("negated_bundle_rationale_refused")
        contradictions.append("negated_bundle_rationale")
    if empty_export and eff_label_norm in FAVOURABLE_LABELS:
        refusals.append("empty_export_claimed_complete_refused")
        contradictions.append("empty_export_claimed_favourable")
    if bundle_rec is not None and bundle_rec["declared_verdict"] is not None:
        dv = _norm_key(bundle_rec["declared_verdict"])
        if dv in FAVOURABLE_LABELS and (
            empty_export
            or loop_detected
            or reingest_detected
            or provenance_incomplete
            or contradicted_included
            or stale_export
            or bool(refusals)
        ):
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"bundle_declared_verdict_contradicts_shape:{dv}")

    # Build per-page audits.
    page_audits: list[dict[str, Any]] = []
    for pid in sorted(page_map.keys()):
        st = page_state_norm[pid]
        is_elig = pid in eligible_page_ids
        is_exp = pid in entry_by_page
        page_audits.append(
            {
                "page_id": pid,
                "lifecycle_state": st,
                "eligible": is_elig,
                "exported": is_exp,
                "secret_shaped": page_secret_hit[pid],
                "content_digest": pg["content_digest"],
                "absence_claimable": False,
            }
        )

    refusals = sorted(set(refusals))
    reasons = sorted(set(reasons))
    contradictions = sorted(set(contradictions))
    caveats = sorted(set(caveats))

    # Verdict precedence (fail closed).
    if refusals:
        verdict = "blocked_export_eligibility_violation"
        claim_blocked = True
        partial = False
        complete_eligible = False
    elif empty_export:
        verdict = "unknown_empty_export"
        claim_blocked = False
        partial = False
        complete_eligible = False
    elif missing_gate_count > 0 or unsealed_record_count > 0 or ambiguous_polarity_count > 0 or stale_export or (
        "label_only_inventory_unverified" in reasons
        or "encoded_or_obfuscated_content_unknown" in reasons
        or "degenerate_page_content" in reasons
    ):
        verdict = "unknown_incomplete"
        claim_blocked = False
        partial = False
        complete_eligible = False
    elif (
        provenance_incomplete
        or contradicted_included
        or reingest_detected
        or ghost_count > 0
        or bool(reasons)
    ):
        verdict = "export_partial"
        claim_blocked = False
        partial = True
        complete_eligible = False
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="export_eligibility_guard",
            candidate_verdict="export_complete_verified",
            records={
                "pages": pages,
                "format_specs": format_specs,
                "destinations": destinations,
                "bundle_entries": bundle_entries,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_label,
            unknown_verdict="export_partial",
            polarity_unknown_verdict="export_partial",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_label = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "export_complete_verified":
            claim_blocked = True
            partial = True
            complete_eligible = False
            for _rf in _rbg_fs:
                reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
                if _rf.severity == "block":
                    contradictions.append(f"record_binding:{_rf.collection}:{_rf.field}:{_rf.reason}")
        else:
            claim_blocked = False
            partial = False
            complete_eligible = True

    eff_label, _eff_lbl_red = _rbg_sanitize_declared_label(eff_label)
    if _eff_lbl_red:
        contradictions.append("identifier_label_redacted")

    denominator = {
        "total_pages": len(page_map),
        "declared_total_pages": declared_total_pages,
        "eligible_page_count": len(eligible_page_ids),
        "excluded_page_count": len(excluded_page_ids),
        "exported_page_count": len(exported_page_ids),
        "entry_count": len(entry_audits),
        "format_spec_count": len(fmt_map),
        "destination_count": len(dest_map),
        "ingest_event_count": len(ingest_event_audits),
        "reingested_event_count": len(reingested_event_ids),
        "named_dropped_provenance_count": len(named_dropped_prov),
        "duplicate_page_count": duplicate_page_count,
        "duplicate_marker_count": duplicate_marker_count,
        "ghost_count": ghost_count,
        "unsealed_record_count": unsealed_record_count,
        "out_of_inventory_count": out_of_inventory_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
        "secret_hit_count": secret_hit_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or (bundle_rec["run_id"] if bundle_rec else "unknown"),
        "surface": surface or "unset",
        "node_id": eff_node or "unset",
        "as_of_utc": as_of_utc,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "complete_eligible": complete_eligible,
        "empty_export": empty_export,
        "loop_detected": loop_detected,
        "reingest_detected": reingest_detected,
        "provenance_incomplete": provenance_incomplete,
        "stale_export": stale_export,
        "contradicted_included": contradicted_included,
        "format_name": active_format or "unknown",
        "format_declared_drops": active_drops,
        "status_filter": active_filter,
        "bundle_id": active_bundle_id or "unknown",
        "bundle_marker": active_bundle_marker or "unknown",
        "export_digest": active_export_digest or "unknown",
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "policy_defaulted": policy_defaulted,
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "denominator": denominator,
        "page_audits": page_audits,
        "entry_audits": entry_audits,
        "ingest_event_audits": ingest_event_audits,
        "excluded_by_state": excluded_by_state,
        "exported_page_ids": exported_page_ids,
        "named_dropped_provenance": sorted(named_dropped_prov),
        "reingested_event_ids": sorted(reingested_event_ids),
        "refusals": refusals,
        "reasons": reasons,
        "contradictions": contradictions,
        "caveats": caveats,
        "limitations": list(DETECTOR_LIMITATIONS),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "offline_records_only": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


# ---------------------------------------------------------------------------
# Verification, KG export, and wired surface projections
# ---------------------------------------------------------------------------


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise ExportEligibilityFailure("type_error", "report must be a mapping")
    _reject_unknown_keys(report, _ALLOWED_REPORT_KEYS, "report")
    if report.get("schema") != EVALUATION_SCHEMA:
        raise ExportEligibilityFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if "evaluation_seal" not in report or type(report["evaluation_seal"]) is not str:
        raise ExportEligibilityFailure("seal_error", "report missing strict string evaluation_seal")
    if report["evaluation_seal"] != compute_evaluation_seal(report):
        raise ExportEligibilityFailure("seal_mismatch", "report evaluation_seal does not match recomputed seal")
    if report.get("absence_claimable") is not False:
        raise ExportEligibilityFailure("invariant_error", "absence_claimable must be strictly false")

    denom = _require_mapping(report.get("denominator"), "report.denominator")
    page_audits = report.get("page_audits")
    entry_audits = report.get("entry_audits")
    ev_audits = report.get("ingest_event_audits")
    if not (isinstance(page_audits, list) and isinstance(entry_audits, list) and isinstance(ev_audits, list)):
        raise ExportEligibilityFailure("type_error", "audit lists must be lists")

    # Cross-check summary counts against per-item audits (even without verify_source).
    actual_total = len(page_audits)
    actual_elig = sum(1 for a in page_audits if a.get("eligible") is True)
    actual_excl = sum(1 for a in page_audits if a.get("eligible") is False)
    actual_exp = sum(1 for a in page_audits if a.get("exported") is True)
    actual_reing = sum(1 for a in ev_audits if a.get("is_reingest") is True)
    if (
        denom.get("total_pages") != actual_total
        or denom.get("eligible_page_count") != actual_elig
        or denom.get("excluded_page_count") != actual_excl
        or denom.get("exported_page_count") != actual_exp
        or denom.get("entry_count") != len(entry_audits)
        or denom.get("ingest_event_count") != len(ev_audits)
        or denom.get("reingested_event_count") != actual_reing
    ):
        raise ExportEligibilityFailure("rederivation_mismatch", "report denominator disagrees with per-item audits")
    verdict = report.get("verdict")
    complete_eligible = report.get("complete_eligible")
    partial = report.get("partial")
    claim_blocked = report.get("claim_blocked")
    refusals = report.get("refusals")
    reasons = report.get("reasons")
    contradictions = report.get("contradictions")
    if not (isinstance(refusals, list) and isinstance(reasons, list) and isinstance(contradictions, list)):
        raise ExportEligibilityFailure("type_error", "refusals, reasons, and contradictions must be lists")

    if verdict == "export_complete_verified":
        if (
            complete_eligible is not True
            or partial is not False
            or claim_blocked is not False
            or report.get("empty_export") is not False
            or report.get("loop_detected") is not False
            or report.get("reingest_detected") is not False
            or report.get("provenance_incomplete") is not False
            or report.get("contradicted_included") is not False
            or report.get("stale_export") is not False
            or bool(refusals)
            or bool(reasons)
            or bool(contradictions)
            or any(
                denom.get(k, 0) != 0
                for k in (
                    "secret_hit_count",
                    "unsealed_record_count",
                    "ghost_count",
                    "out_of_inventory_count",
                    "ambiguous_polarity_count",
                    "duplicate_page_count",
                    "duplicate_marker_count",
                    "named_dropped_provenance_count",
                )
            )
            or denom.get("ingest_event_count", 0) == 0
            or any(a.get("secret_shaped") is True for a in page_audits)
            or any(a.get("status") != "exported_eligible" or bool(a.get("provenance_dropped")) for a in entry_audits)
            or any(a.get("is_reingest") is True or a.get("status") != "clean_external_source" for a in ev_audits)
        ):
            raise ExportEligibilityFailure(
                "rederivation_mismatch",
                "export_complete_verified contradicts summary flags, counts, or per-item audit records",
            )
    elif verdict == "export_partial":
        if complete_eligible is not False or partial is not True or claim_blocked is not False or bool(refusals):
            raise ExportEligibilityFailure(
                "rederivation_mismatch",
                "export_partial must set complete_eligible=false, partial=true, claim_blocked=false, and no refusals",
            )
    elif verdict == "blocked_export_eligibility_violation":
        if complete_eligible is not False or partial is not False or claim_blocked is not True or not refusals:
            raise ExportEligibilityFailure(
                "rederivation_mismatch",
                "blocked_export_eligibility_violation must set complete_eligible=false, partial=false, claim_blocked=true, and non-empty refusals",
            )
    elif verdict in ("unknown_empty_export", "unknown_incomplete"):
        if complete_eligible is not False or partial is not False or claim_blocked is not False or bool(refusals):
            raise ExportEligibilityFailure(
                "rederivation_mismatch",
                f"{verdict!r} must set complete_eligible=false, partial=false, claim_blocked=false, and no refusals",
            )
    else:
        raise ExportEligibilityFailure("rederivation_mismatch", f"unknown report verdict: {verdict!r}")

    if denom.get("declared_total_pages") is not None and denom["declared_total_pages"] != actual_total and verdict == "export_complete_verified":
        raise ExportEligibilityFailure("rederivation_mismatch", "declared_total_pages disagrees with observed page_audits on complete verdict")
    if denom.get("eligible_page_count") == 0 and verdict == "export_complete_verified":
        raise ExportEligibilityFailure("rederivation_mismatch", "empty eligible set cannot carry export_complete_verified verdict")
    if report.get("loop_detected") is True and verdict == "export_complete_verified":
        raise ExportEligibilityFailure("rederivation_mismatch", "loop_detected=true cannot carry export_complete_verified verdict")
    if refusals and verdict != "blocked_export_eligibility_violation":
        raise ExportEligibilityFailure("rederivation_mismatch", "non-empty refusals require blocked_export_eligibility_violation")


def verify_export_eligibility_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    pages: Sequence[Mapping[str, Any]] | None = None,
    format_specs: Sequence[Mapping[str, Any]] | None = None,
    destinations: Sequence[Mapping[str, Any]] | None = None,
    bundle_entries: Sequence[Mapping[str, Any]] | None = None,
    bundle: Mapping[str, Any] | None = None,
    ingest_events: Sequence[Mapping[str, Any]] | None = None,
    status_filter: str | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify report seal, internal audit consistency, and re-derive when source records are supplied."""
    _verify_report_internal_consistency(report)
    if (
        inventory is None
        and reference_inventory is None
        and pages is None
        and format_specs is None
        and destinations is None
        and bundle_entries is None
        and bundle is None
        and ingest_events is None
    ):
        for field, expected in (("run_id", run_id), ("surface", surface), ("node_id", node_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report.get(field) != expected:
                raise ExportEligibilityFailure("replay_mismatch", f"{field} mismatch")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_export_eligibility_guard(
        run_id=run_id if run_id is not None else (None if report["run_id"] == "unknown" else report["run_id"]),
        surface=surface if surface is not None else (None if report["surface"] == "unset" else report["surface"]),
        node_id=node_id if node_id is not None else (None if report["node_id"] == "unset" else report["node_id"]),
        inventory=inventory,
        reference_inventory=reference_inventory,
        pages=pages,
        format_specs=format_specs,
        destinations=destinations,
        bundle_entries=bundle_entries,
        bundle=bundle,
        ingest_events=ingest_events,
        status_filter=status_filter,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=(policy if policy is not None else (None if report["policy_defaulted"] else report["policy"])),
        reference_policy=reference_policy,
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise ExportEligibilityFailure(
            "rederivation_mismatch",
            f"report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is None:
        v = verify_export_eligibility_evaluation(report)
        return str(v["verification_mode"])
    if not isinstance(verify_source, Mapping):
        raise ExportEligibilityFailure("type_error", "verify_source must be a mapping")
    v = verify_export_eligibility_evaluation(report, **verify_source)
    return str(v["verification_mode"])


def export_export_eligibility_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified report summary, verdicts, counts, and named exclusions/drops as KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"export_eligibility:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "eeg_run_id", str(report["run_id"]))
    _add(subj, "eeg_surface", str(report["surface"]))
    _add(subj, "eeg_verdict", str(report["verdict"]))
    _add(subj, "eeg_format_name", str(report["format_name"]))
    _add(subj, "eeg_status_filter", str(report["status_filter"]))
    _add(subj, "eeg_export_digest", str(report["export_digest"]))
    _add(subj, "eeg_loop_detected", str(report["loop_detected"]).lower())
    _add(subj, "eeg_reingest_detected", str(report["reingest_detected"]).lower())
    _add(subj, "eeg_provenance_incomplete", str(report["provenance_incomplete"]).lower())
    _add(subj, "eeg_stale_export", str(report["stale_export"]).lower())
    _add(subj, "eeg_contradicted_included", str(report["contradicted_included"]).lower())
    _add(subj, "eeg_empty_export", str(report["empty_export"]).lower())
    _add(subj, "eeg_complete_eligible", str(bool(report["complete_eligible"]) and export_verification == "source_rederived").lower())
    _add(subj, "eeg_claim_blocked", str(report["claim_blocked"]).lower())
    _add(subj, "eeg_absence_claimable", "false")
    _add(subj, "eeg_evaluation_seal", str(report["evaluation_seal"]))
    for key in (
        "total_pages",
        "eligible_page_count",
        "excluded_page_count",
        "exported_page_count",
        "reingested_event_count",
        "named_dropped_provenance_count",
    ):
        _add(subj, f"eeg_{key}", str(report["denominator"][key]))
    for st, cnt in sorted(report["excluded_by_state"].items()):
        _add(subj, f"eeg_excluded_state_{st}", str(cnt))
    for drop in report["named_dropped_provenance"]:
        _add(subj, "eeg_named_dropped_provenance", drop)
    for fdrop in report["format_declared_drops"]:
        _add(subj, "eeg_format_declared_drop", fdrop)
    for ev_id in report["reingested_event_ids"]:
        _add(subj, "eeg_reingested_event", ev_id)
    for r in report["refusals"]:
        _add(subj, "eeg_refusal", r)
    return {
        "schema": "compose_core.export_eligibility_kg_export/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triple_count": len(triples),
        "triples": triples,
        "loop_detected": report["loop_detected"],
        "reingest_detected": report["reingest_detected"],
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _project_common(
    report: Mapping[str, Any],
    *,
    surface: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    mode = _verify_for_export(report, verify_source=verify_source)
    source_verified = mode == "source_rederived"
    return {
        "surface": surface,
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        # Seal-only / no-source projections never emit a favourable promotion flag.
        "complete_eligible": bool(report["complete_eligible"]) if source_verified else False,
        "empty_export": report["empty_export"],
        "loop_detected": report["loop_detected"],
        "reingest_detected": report["reingest_detected"],
        "provenance_incomplete": report["provenance_incomplete"],
        "stale_export": report["stale_export"],
        "contradicted_included": report["contradicted_included"],
        "format_name": report["format_name"],
        "format_declared_drops": list(report["format_declared_drops"]),
        "evaluation_seal": report["evaluation_seal"],
        "verification_mode": mode,
        "source_binding_verified": source_verified,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="portal_hub", verify_source=verify_source)
    base["complete_export_gate_passed"] = (
        bool(base["source_binding_verified"])
        and bool(base["complete_eligible"])
        and not report["loop_detected"]
        and not report["reingest_detected"]
        and not report["empty_export"]
    )
    base["eligible_page_count"] = report["denominator"]["eligible_page_count"]
    base["excluded_page_count"] = report["denominator"]["excluded_page_count"]
    base["exported_page_count"] = report["denominator"]["exported_page_count"]
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="model_gateway", verify_source=verify_source)
    base["must_surface_contradiction_banner"] = bool(report["contradicted_included"])
    base["must_surface_drop_notice"] = bool(report["provenance_incomplete"]) or bool(report["format_declared_drops"])
    base["must_quarantine_unverified"] = bool(report["claim_blocked"]) or bool(report["loop_detected"])
    base["named_dropped_provenance"] = list(report["named_dropped_provenance"])
    return base


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="policy_compile", verify_source=verify_source)
    base["policy_hash"] = report["policy_hash"]
    base["refusal_count"] = len(report["refusals"])
    base["reingested_event_count"] = report["denominator"]["reingested_event_count"]
    base["duplicate_page_count"] = report["denominator"]["duplicate_page_count"]
    base["secret_hit_count"] = report["denominator"]["secret_hit_count"]
    return base
