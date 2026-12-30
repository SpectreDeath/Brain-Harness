"""Adaptive selector relocation with abstention (Pylibs #4).

Concept mined from KDnuggets 12 Python libraries 2027 / ``Scrapling``
(``pylibs-mining-2026-12-26.md`` #4):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no library adopted, no live scraping or crawling. Offline saved-HTML fixtures
  only; live HTTP/browser scraping and JS-rendered DOM engines are parked
  pending a separate bounds decision.
- All HTML documents, element fingerprints, policies, and evaluation records
  are parsed strictly as inert data (Python stdlib ``html.parser``) and are
  NEVER executed. ``<script>``, ``<style>``, ``on*`` event handlers, and unsafe
  URL schemes are stripped/counted, and extracted text is scanned unchanged via
  ``_compose.injection_shield.scan_untrusted_text`` with propagated HTML hidden
  text metadata.
- Fingerprints are sealed per domain (``asfp:``). Relocation refuses
  cross-domain matches, scores EVERY parsed candidate element deterministically,
  and returns a relocated match ONLY when ``top_score >= min_relocation_score``
  AND ``margin >= min_margin`` over the runner-up (and the target is not hidden
  or injection-flagged).
- Near-tie or below-floor scores abstain (``unknown_near_tie`` /
  ``unknown_below_floor``) with ranked candidates listed; absence is never
  claimable (``absence_claimable: false`` on every verdict, record, candidate,
  evidence object, projection, and KG triple).
- Relocated matches are ALWAYS flagged ``relocated: true``,
  ``selector_match_kind: "relocated"``, with an explicit ``score_interval``
  (``{low, high}``), never presented as an exact selector hit. Downstream
  evidence builders and verifiers reject attempts to strip ``relocated``.
- Policy floors: unknown keys at every level block fail-closed; ``policy=None``
  uses bounded defaults (never weaker); strict types throughout (no
  string-bools, bool-as-int, NaN/Infinity, negative/zero/huge bounds, or
  weakening keys).
- Unkeyed SHA-256 seals (``aspl:``, ``asfp:``, ``ashd:``, ``asev:``) are
  tamper-evident checksums against accidental edits and inconsistent re-seals,
  not keyed cryptographic signatures. No-source verify, KG export, and all
  projections reject unknown/missing/null required fields, future timestamps,
  stripped relocation flags, and re-derive denominators/verdicts from embedded
  records.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope

from .injection_shield import scan_untrusted_text
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "adaptive_selector.policy/1"
FINGERPRINT_SCHEMA = "adaptive_selector.fingerprint/1"
DOCUMENT_SCHEMA = "adaptive_selector.html_document/1"
EVALUATION_SCHEMA = "adaptive_selector.evaluation/1"
EVIDENCE_SCHEMA = "adaptive_selector.evidence/1"
KG_TRIPLES_SCHEMA = "adaptive_selector.kg_triples/1"

POLICY_SEAL_PREFIX = "aspl:"
FINGERPRINT_SEAL_PREFIX = "asfp:"
DOCUMENT_SEAL_PREFIX = "ashd:"
EVAL_SEAL_PREFIX = "asev:"

WIRED_SURFACES: tuple[str, ...] = (
    "webxtract",
    "injection_shield",
    "corpus_ingest",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_http_scraper",
    "live_browser_crawler",
    "live_scrapling_runtime",
    "js_rendered_dom_engine",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

MATCH_KINDS: tuple[str, ...] = ("exact_selector", "relocated", "none")
MARGIN_BASES: tuple[str, ...] = ("top_minus_runner_up", "single_candidate_no_runner_up", "none")

VERDICTS: tuple[str, ...] = (
    "exact_match_verified",
    "relocated_flagged",
    "unknown_near_tie",
    "unknown_below_floor",
    "unknown_ambiguous_exact",
    "unknown_empty_document",
    "blocked_identity_mismatch",
    "blocked_hidden_text",
    "blocked_domain_mismatch",
    "blocked_injection_flagged",
    "stale_record",
    "incomplete",
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "exact",
        "full",
        "latest",
        "safe",
        "complete",
        "ok",
        "unambiguous",
        "accurate",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "wholefleet",
        "all",
        "alldocuments",
        "allpages",
        "allsites",
        "allselectors",
        "allsurfaces",
        "everything",
        "entire",
        "entiresite",
        "wholesite",
        "sitewide",
        "fleetwide",
    }
)

ADAPTIVE_SELECTOR_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (aspl:/asfp:/ashd:/asev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded HTML snapshots, element fingerprints, and extracted texts are provenance claims, not live site attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, candidate, evaluation, evidence record, projection, and KG triple; abstention or empty DOM never proves the element is absent from the source site.",
    "Offline saved-HTML fixture scope only (live_scraping_enabled=false): live_http_scraper, live_browser_crawler, live_scrapling_runtime, and js_rendered_dom_engine are de-scoped pending a separate bounds decision.",
    "Extracted text is scanned unchanged via _compose.injection_shield.scan_untrusted_text (deterministic pattern/encoding classifier, not a semantic sandbox); hidden-text elements and hidden descendant text are blocked and flagged rather than silently extracted clean.",
    "Exact CSS selector matching covers a deterministic pure-stdlib subset (#id, .class, tag, [attr], [attr=val], descendant and '>' child combinators); unsupported complex selectors abstain rather than guessing.",
    "Bounded minimum caller policy floors (min_relocation_score=0.65, min_margin=0.05) may still relocate an unrelated-text decoy that matches tag/attrs/path — such matches remain relocated_flagged with partial=true and claim_blocked=true, never exact_match_verified.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DOMAIN_RX = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$|^localhost$")
_SHA256_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^aspl:[0-9a-f]{64}$")
_FP_SEAL_RX = re.compile(r"^asfp:[0-9a-f]{64}$")
_DOC_SEAL_RX = re.compile(r"^ashd:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^asev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_HIDDEN_STYLE_RX = re.compile(
    r"(?:"
    r"display\s*:\s*none(?:\s*!important)?"
    r"|visibility\s*:\s*(?:hidden|collapse)(?:\s*!important)?"
    r"|opacity\s*:\s*0(?:\.0+)?(?:\s*!important)?(?:\s*;|\s*$)"
    r"|color\s*:\s*transparent(?:\s*!important)?"
    r"|transform\s*:\s*scale(?:x|y)?\s*\(\s*0(?:\.0+)?\s*\)(?:\s*!important)?"
    r"|font-size\s*:\s*0(?:\.\d+)?(?:px|em|rem|pt|%)?(?:\s*!important)?(?:\s*;|\s*$)"
    r"|clip\s*:\s*rect\s*\(\s*0"
    r"|clip-path\s*:\s*inset\s*\(\s*(?:5[0-9]|[6-9][0-9]|100)(?:\.\d+)?%(?:\s+[0-9.]+%){0,3}\s*\)(?:\s*!important)?"
    r"|(?:left|top|right|bottom|text-indent)\s*:\s*-\d{3,}(?:\.\d+)?(?:px|em|rem|vw|vh|%)?"
    r")",
    re.IGNORECASE,
)
_ZERO_DIM_STYLE_RX = re.compile(r"(?:width|height|max-width|max-height)\s*:\s*0(?:\.0+)?(?:px|em|rem|%)?(?:\s*!important)?(?:\s*;|\s*$)", re.IGNORECASE)
_OVERFLOW_HIDDEN_RX = re.compile(r"overflow(?:-[xy])?\s*:\s*hidden(?:\s*!important)?", re.IGNORECASE)
_HIDDEN_CLASSES: frozenset[str] = frozenset(
    {"hidden", "sr-only", "visually-hidden", "d-none", "invisible", "offscreen", "hide"}
)
_HIDDEN_TAGS: frozenset[str] = frozenset({"template", "noscript", "title"})
_UNSAFE_URL_RX = re.compile(r"^\s*(?:javascript|vbscript|data\s*:\s*text/html)\s*:", re.IGNORECASE)
_TOKEN_RX = re.compile(r"[a-z0-9]+")

_VOID_TAGS: frozenset[str] = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
_SKIP_TEXT_TAGS: frozenset[str] = frozenset({"script", "style"})

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_HTML_BYTES_CEILING = 524_288
MAX_ELEMENTS_CEILING = 10_000
MAX_CANDIDATES_CEILING = 50
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 31_536_000
MAX_TEXT_LEN = 16_384

_FEATURE_WEIGHTS: dict[str, float] = {
    "tag": 0.15,
    "text": 0.25,
    "attrs": 0.25,
    "parent": 0.10,
    "siblings": 0.10,
    "path": 0.15,
}

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_weak_threshold": False,
    "skip_margin_check": False,
    "allow_cross_domain": False,
    "allow_hidden_text": False,
    "skip_shield_scan": False,
    "allow_unflagged_relocation": False,
    "trust_label": False,
    "skip_stale_check": False,
    "min_relocation_score": 0.75,
    "min_margin": 0.10,
    "max_candidates_listed": 5,
    "max_html_bytes": 262_144,
    "max_elements": 2_000,
    "max_record_age_seconds": 86_400,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_FP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "fingerprint_id",
        "domain",
        "original_selector",
        "tag",
        "text",
        "text_digest",
        "attrs",
        "parent_tag",
        "sibling_tags",
        "path",
        "captured_at_utc",
        "declared_label",
        "fingerprint_seal",
    }
)
ALLOWED_DOC_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "document_id",
        "domain",
        "source_url_label",
        "html",
        "html_digest",
        "captured_at_utc",
        "declared_label",
        "declared_scope",
        "document_seal",
    }
)
REQUIRED_SCORE_INTERVAL_KEYS: frozenset[str] = frozenset({"low", "high"})
REQUIRED_CANDIDATE_KEYS: frozenset[str] = frozenset(
    {
        "element_id",
        "tag",
        "css_selector_hint",
        "score",
        "score_interval",
        "hidden",
        "hidden_reasons",
        "text_digest",
        "feature_scores",
        "absence_claimable",
    }
)
REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "total_elements_scanned",
        "candidate_count",
        "hidden_candidates_count",
        "exact_selector_hits",
        "relocated_hits",
        "abstained_count",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "fingerprint_id",
        "fingerprint_domain",
        "document_id",
        "document_domain",
        "html_digest",
        "original_selector",
        "as_of_utc",
        "recorded_at_utc",
        "policy",
        "policy_hash",
        "verdict",
        "partial",
        "complete",
        "claim_blocked",
        "relocated",
        "selector_match_kind",
        "selected_element_id",
        "selected_tag",
        "selected_score",
        "score_interval",
        "margin",
        "margin_basis",
        "extracted_text",
        "extracted_text_digest",
        "hidden_detected",
        "html_metadata",
        "shield_verdict",
        "shield_categories",
        "shield_encoding_signals",
        "shield_hit_count",
        "candidates",
        "denominator",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "live_scraping_enabled",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)
REQUIRED_EVIDENCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "evaluation_seal",
        "verdict",
        "selector_match_kind",
        "relocated",
        "score_interval",
        "selected_element_id",
        "extracted_text_digest",
        "hidden_detected",
        "shield_verdict",
        "claim_blocked",
        "complete",
        "absence_claimable",
    }
)


class AdaptiveSelectorFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, domain, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise AdaptiveSelectorFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
    if isinstance(data, Mapping):
        for k, v in data.items():
            _assert_finite(v, f"{path}.{k}")
    elif isinstance(data, (list, tuple)):
        for idx, item in enumerate(data):
            _assert_finite(item, f"{path}[{idx}]")


def canonical_json(data: Any) -> str:
    _assert_finite(data)
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except ValueError as exc:
        raise AdaptiveSelectorFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise AdaptiveSelectorFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise AdaptiveSelectorFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise AdaptiveSelectorFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise AdaptiveSelectorFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except AdaptiveSelectorFailure:
        raise
    except Exception as exc:
        raise AdaptiveSelectorFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise AdaptiveSelectorFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise AdaptiveSelectorFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_num(val: Any, field: str, *, lo: float, hi: float) -> float:
    if not _is_strict_num(val):
        raise AdaptiveSelectorFailure("type_error", f"{field} must be a finite int/float (got {type(val).__name__})")
    fval = float(val)
    if fval < lo or fval > hi:
        raise AdaptiveSelectorFailure("out_of_bounds", f"{field}={fval} outside [{lo}, {hi}]")
    return round(fval, 6)


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise AdaptiveSelectorFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise AdaptiveSelectorFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern",
        )
    return val


def _check_domain(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise AdaptiveSelectorFailure("invalid_domain", f"{field} must be a non-empty ASCII domain string")
    dom = val.strip().lower()
    if dom != val or not _DOMAIN_RX.match(dom):
        raise AdaptiveSelectorFailure("invalid_domain", f"{field}={val!r} must be a bare lowercase domain (no scheme/path/whitespace)")
    return dom


def _check_sha256_ref(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SHA256_RX.match(val):
        raise AdaptiveSelectorFailure("invalid_digest", f"{field} must match 'sha256:<64 lowercase hex>'")
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise AdaptiveSelectorFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise AdaptiveSelectorFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RX.findall(text.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise AdaptiveSelectorFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise AdaptiveSelectorFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_text_digest(text: str) -> str:
    return f"sha256:{sha256_hex(text)}"


def compute_fingerprint_seal(fp: Mapping[str, Any]) -> str:
    body = {k: v for k, v in fp.items() if k != "fingerprint_seal"}
    return f"{FINGERPRINT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_document_seal(doc: Mapping[str, Any]) -> str:
    body = {k: v for k, v in doc.items() if k != "document_seal"}
    return f"{DOCUMENT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys & flips block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise AdaptiveSelectorFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise AdaptiveSelectorFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise AdaptiveSelectorFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise AdaptiveSelectorFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey in (
        "allow_weak_threshold",
        "skip_margin_check",
        "allow_cross_domain",
        "allow_hidden_text",
        "skip_shield_scan",
        "allow_unflagged_relocation",
        "trust_label",
        "skip_stale_check",
    ):
        bval = _require_strict_bool(policy.get(bkey, False), f"policy.{bkey}")
        if bval is not False:
            raise AdaptiveSelectorFailure("policy_floor_violation", f"policy.{bkey} cannot be enabled (must be false)")

    return {
        "schema": POLICY_SCHEMA,
        "allow_weak_threshold": False,
        "skip_margin_check": False,
        "allow_cross_domain": False,
        "allow_hidden_text": False,
        "skip_shield_scan": False,
        "allow_unflagged_relocation": False,
        "trust_label": False,
        "skip_stale_check": False,
        "min_relocation_score": _require_strict_num(
            policy.get("min_relocation_score", DEFAULT_POLICY["min_relocation_score"]),
            "policy.min_relocation_score",
            lo=0.65,
            hi=0.99,
        ),
        "min_margin": _require_strict_num(
            policy.get("min_margin", DEFAULT_POLICY["min_margin"]),
            "policy.min_margin",
            lo=0.05,
            hi=0.50,
        ),
        "max_candidates_listed": _require_strict_int(
            policy.get("max_candidates_listed", DEFAULT_POLICY["max_candidates_listed"]),
            "policy.max_candidates_listed",
            lo=1,
            hi=MAX_CANDIDATES_CEILING,
        ),
        "max_html_bytes": _require_strict_int(
            policy.get("max_html_bytes", DEFAULT_POLICY["max_html_bytes"]),
            "policy.max_html_bytes",
            lo=64,
            hi=MAX_HTML_BYTES_CEILING,
        ),
        "max_elements": _require_strict_int(
            policy.get("max_elements", DEFAULT_POLICY["max_elements"]),
            "policy.max_elements",
            lo=1,
            hi=MAX_ELEMENTS_CEILING,
        ),
        "max_record_age_seconds": _require_strict_int(
            policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
            "policy.max_record_age_seconds",
            lo=MAX_RECORD_AGE_FLOOR,
            hi=MAX_RECORD_AGE_CEILING,
        ),
    }


def _normalize_attrs(raw: Any, field: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise AdaptiveSelectorFailure("type_error", f"{field} must be an object or null")
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip():
            raise AdaptiveSelectorFailure("type_error", f"{field} keys must be non-empty strings")
        kl = k.strip().lower()
        if kl.startswith("on"):
            raise AdaptiveSelectorFailure("unsafe_attribute", f"{field} cannot include event-handler attribute {kl!r}")
        if not isinstance(v, str) or len(v) > 512:
            raise AdaptiveSelectorFailure("type_error", f"{field}.{k} must be a bounded string")
        out[kl] = v
    return dict(sorted(out.items()))


def _normalize_str_list(raw: Any, field: str, *, max_items: int = 128) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise AdaptiveSelectorFailure("type_error", f"{field} must be a list of strings")
    if len(raw) > max_items:
        raise AdaptiveSelectorFailure("out_of_bounds", f"{field} exceeds {max_items} items")
    out: list[str] = []
    for i, item in enumerate(raw):
        if not isinstance(item, str) or not item.strip() or len(item) > 64:
            raise AdaptiveSelectorFailure("type_error", f"{field}[{i}] must be a non-empty bounded string")
        out.append(item.strip().lower())
    return out


def build_fingerprint(
    *,
    fingerprint_id: str,
    domain: str,
    original_selector: str,
    tag: str,
    text: str,
    captured_at_utc: str,
    attrs: Mapping[str, str] | None = None,
    parent_tag: str | None = None,
    sibling_tags: Sequence[str] | None = None,
    path: Sequence[str] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a domain-scoped element fingerprint (inert JSON data)."""
    fid = _check_clean_id(fingerprint_id, "fingerprint_id")
    dom = _check_domain(domain, "domain")
    if not isinstance(original_selector, str) or not original_selector.strip() or len(original_selector) > 256:
        raise AdaptiveSelectorFailure("type_error", "original_selector must be a non-empty bounded string")
    if not isinstance(tag, str) or not re.match(r"^[a-zA-Z][a-zA-Z0-9-]{0,31}$", tag):
        raise AdaptiveSelectorFailure("type_error", "tag must be a valid HTML tag name")
    if not isinstance(text, str) or len(text) > MAX_TEXT_LEN:
        raise AdaptiveSelectorFailure("type_error", "text must be a bounded string")
    parse_iso_utc(captured_at_utc, "captured_at_utc")
    pt = None
    if parent_tag is not None:
        if not isinstance(parent_tag, str) or not re.match(r"^[a-zA-Z][a-zA-Z0-9-]{0,31}$", parent_tag):
            raise AdaptiveSelectorFailure("type_error", "parent_tag must be a valid HTML tag name or null")
        pt = parent_tag.lower()
    rec: dict[str, Any] = {
        "schema": FINGERPRINT_SCHEMA,
        "fingerprint_id": fid,
        "domain": dom,
        "original_selector": original_selector.strip(),
        "tag": tag.lower(),
        "text": text,
        "text_digest": compute_text_digest(text),
        "attrs": _normalize_attrs(attrs, "attrs"),
        "parent_tag": pt,
        "sibling_tags": _normalize_str_list(sibling_tags, "sibling_tags"),
        "path": _normalize_str_list(path, "path"),
        "captured_at_utc": captured_at_utc,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
    }
    rec["fingerprint_seal"] = compute_fingerprint_seal(rec)
    return rec


def build_html_document(
    *,
    document_id: str,
    domain: str,
    html: str,
    captured_at_utc: str,
    source_url_label: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Construct and seal an offline saved-HTML fixture document (never fetched or executed)."""
    did = _check_clean_id(document_id, "document_id")
    dom = _check_domain(domain, "domain")
    if not isinstance(html, str):
        raise AdaptiveSelectorFailure("type_error", "html must be a string")
    if len(html.encode("utf-8")) > MAX_HTML_BYTES_CEILING:
        raise AdaptiveSelectorFailure("payload_too_large", f"html exceeds {MAX_HTML_BYTES_CEILING} bytes")
    parse_iso_utc(captured_at_utc, "captured_at_utc")
    rec: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": did,
        "domain": dom,
        "source_url_label": _check_text_opt(source_url_label, "source_url_label", max_len=256),
        "html": html,
        "html_digest": compute_text_digest(html),
        "captured_at_utc": captured_at_utc,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
        "declared_scope": _check_text_opt(declared_scope, "declared_scope", max_len=128),
    }
    rec["document_seal"] = compute_document_seal(rec)
    return rec


class _InertDOMNode:
    __slots__ = (
        "tag",
        "attrs",
        "parent",
        "children",
        "text_parts",
        "visible_text_parts",
        "hidden_descendant_text_parts",
        "hidden_descendant_reasons",
        "hidden",
        "hidden_reasons",
        "element_id",
        "path",
        "skip_subtree",
    )

    def __init__(
        self,
        tag: str,
        attrs: dict[str, str],
        parent: _InertDOMNode | None,
        hidden_reasons: list[str],
        skip_subtree: bool,
    ) -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_InertDOMNode] = []
        self.text_parts: list[str] = []
        self.visible_text_parts: list[str] = []
        self.hidden_descendant_text_parts: list[str] = []
        self.hidden_descendant_reasons: set[str] = set()
        self.hidden_reasons = sorted(set(hidden_reasons))
        self.hidden = bool(self.hidden_reasons)
        self.element_id = ""
        self.path: list[str] = []
        self.skip_subtree = skip_subtree


class _InertHTMLParser(HTMLParser):
    def __init__(self, *, max_elements: int) -> None:
        super().__init__(convert_charrefs=True)
        self.max_elements = max_elements
        self.roots: list[_InertDOMNode] = []
        self.stack: list[_InertDOMNode] = []
        self.nodes: list[_InertDOMNode] = []
        self.script_tags_skipped = 0
        self.style_tags_skipped = 0
        self.event_handler_attrs_ignored = 0
        self.unsafe_urls_ignored = 0
        self.hidden_elements_seen = 0
        self.hidden_text_char_count = 0

    def _detect_hidden_reasons(self, tag: str, attrs: dict[str, str], parent_hidden: bool) -> list[str]:
        reasons: list[str] = []
        if parent_hidden:
            reasons.append("inherited_hidden")
        if tag in _HIDDEN_TAGS:
            reasons.append(f"{tag}_element")
        if tag == "details" and "open" not in attrs:
            reasons.append("details_closed")
        if "hidden" in attrs:
            reasons.append("hidden_attr")
        if attrs.get("aria-hidden", "").strip().lower() == "true":
            reasons.append("aria_hidden")
        if tag == "input" and attrs.get("type", "").strip().lower() == "hidden":
            reasons.append("input_type_hidden")
        classes = {c.lower() for c in attrs.get("class", "").split() if c}
        if classes & _HIDDEN_CLASSES:
            reasons.append("css_hidden_class")
        style_val = attrs.get("style", "")
        if style_val:
            if _HIDDEN_STYLE_RX.search(style_val):
                reasons.append("css_hidden_style")
            if _ZERO_DIM_STYLE_RX.search(style_val) and _OVERFLOW_HIDDEN_RX.search(style_val):
                reasons.append("css_zero_size_overflow_hidden")
        return reasons

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tl = tag.lower()
        if tl == "script":
            self.script_tags_skipped += 1
        elif tl == "style":
            self.style_tags_skipped += 1
        parent = self.stack[-1] if self.stack else None
        skip_sub = bool((parent and parent.skip_subtree) or tl in _SKIP_TEXT_TAGS)

        safe_attrs: dict[str, str] = {}
        for k, v in attrs:
            kl = k.lower()
            val = "" if v is None else str(v)
            if kl.startswith("on"):
                self.event_handler_attrs_ignored += 1
                continue
            if kl in ("href", "src", "action", "formaction") and _UNSAFE_URL_RX.match(val):
                self.unsafe_urls_ignored += 1
                continue
            safe_attrs[kl] = val[:512]
        safe_attrs = dict(sorted(safe_attrs.items()))

        hidden_reasons = self._detect_hidden_reasons(tl, safe_attrs, bool(parent and parent.hidden))
        node = _InertDOMNode(tl, safe_attrs, parent, hidden_reasons, skip_sub)
        if parent is not None:
            parent.children.append(node)
        else:
            self.roots.append(node)

        if not skip_sub:
            if len(self.nodes) >= self.max_elements:
                raise AdaptiveSelectorFailure("out_of_bounds", f"HTML exceeds max_elements={self.max_elements}")
            idx_in_parent = len(parent.children) - 1 if parent is not None else len(self.roots) - 1
            node.path = (parent.path + [tl]) if parent is not None else [tl]
            parent_eid = parent.element_id if parent is not None else "el:"
            node.element_id = f"{parent_eid}/{tl}[{idx_in_parent}]"
            self.nodes.append(node)
            if node.hidden:
                self.hidden_elements_seen += 1

        if tl not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS and self.stack and self.stack[-1].tag == tag.lower():
            self.stack.pop()

    def handle_endtag(self, tag: str) -> None:
        tl = tag.lower()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tl:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if not self.stack:
            return
        top = self.stack[-1]
        if top.skip_subtree:
            return
        stripped = data.strip()
        if not stripped:
            return
        if top.hidden:
            self.hidden_text_char_count += len(stripped)
        for ancestor in self.stack:
            if not ancestor.skip_subtree:
                ancestor.text_parts.append(stripped)
                if top.hidden:
                    ancestor.hidden_descendant_text_parts.append(stripped)
                    ancestor.hidden_descendant_reasons.update(top.hidden_reasons)
                else:
                    ancestor.visible_text_parts.append(stripped)


def _selector_hint(node: _InertDOMNode) -> str:
    if "id" in node.attrs and node.attrs["id"]:
        return f"#{node.attrs['id']}"
    cls = node.attrs.get("class", "").strip().split()
    if cls:
        return f"{node.tag}." + ".".join(cls[:3])
    return node.tag


def parse_saved_html_elements(html: str, *, max_bytes: int = 262_144, max_elements: int = 2_000) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse inert saved HTML into deterministic element records + shield-compatible ``html_metadata``."""
    if not isinstance(html, str):
        raise AdaptiveSelectorFailure("type_error", "html must be str")
    if len(html.encode("utf-8")) > max_bytes:
        raise AdaptiveSelectorFailure("payload_too_large", f"HTML exceeds max_html_bytes={max_bytes}")
    parser = _InertHTMLParser(max_elements=max_elements)
    parser.feed(html)
    parser.close()

    elements: list[dict[str, Any]] = []
    for node in parser.nodes:
        parent = node.parent
        siblings = (
            [c.tag for c in parent.children if c is not node and not c.skip_subtree]
            if parent is not None
            else [c.tag for c in parser.roots if c is not node and not c.skip_subtree]
        )
        full_text = " ".join(node.text_parts).strip()
        if len(full_text) > MAX_TEXT_LEN:
            full_text = full_text[:MAX_TEXT_LEN]
        vis_text = " ".join(node.visible_text_parts).strip()
        if len(vis_text) > MAX_TEXT_LEN:
            vis_text = vis_text[:MAX_TEXT_LEN]
        hid_text = " ".join(node.hidden_descendant_text_parts).strip()
        has_hidden_desc = bool(not node.hidden and hid_text)
        elements.append(
            {
                "element_id": node.element_id,
                "tag": node.tag,
                "path": list(node.path),
                "parent_tag": parent.tag if parent is not None else None,
                "attrs": dict(node.attrs),
                "sibling_tags": siblings[:32],
                "text": vis_text if not node.hidden else full_text,
                "visible_text": vis_text,
                "hidden_descendant_char_count": len(hid_text) if has_hidden_desc else 0,
                "has_hidden_descendant": has_hidden_desc,
                "hidden_descendant_reasons": sorted(node.hidden_descendant_reasons) if has_hidden_desc else [],
                "text_digest": compute_text_digest(vis_text if not node.hidden else full_text),
                "hidden": node.hidden,
                "hidden_reasons": list(node.hidden_reasons),
                "css_selector_hint": _selector_hint(node),
                "_parent_id": parent.element_id if parent is not None else None,
            }
        )
    html_meta = {
        "hidden_text_detected": bool(parser.hidden_elements_seen > 0 and parser.hidden_text_char_count > 0),
        "hidden_elements_seen": parser.hidden_elements_seen,
        "hidden_text_char_count": parser.hidden_text_char_count,
        "script_tags_skipped": parser.script_tags_skipped,
        "style_tags_skipped": parser.style_tags_skipped,
        "event_handler_attrs_ignored": parser.event_handler_attrs_ignored,
        "unsafe_urls_ignored": parser.unsafe_urls_ignored,
    }
    return elements, html_meta


_SIMPLE_PART_RX = re.compile(
    r"^(?:(?P<tag>[a-zA-Z][a-zA-Z0-9-]*))?(?:#(?P<id>[A-Za-z0-9_-]+))?(?P<classes>(?:\.[A-Za-z0-9_-]+)*)(?P<attrs>(?:\[[a-zA-Z][a-zA-Z0-9_-]*(?:=[\"']?[^\"'\]]*[\"']?)?\])*)$"
)
_ATTR_CLAUSE_RX = re.compile(r"\[([a-zA-Z][a-zA-Z0-9_-]*)(?:=[\"']?([^\"'\]]*)[\"']?)?\]")


def _parse_selector_chain(selector: str) -> list[tuple[str, dict[str, Any]]] | None:
    """Parse a deterministic CSS selector subset into ``[(combinator, part_spec), ...]``."""
    s = selector.strip()
    if not s:
        return None
    normalized = re.sub(r"\s*>\s*", " > ", s)
    tokens = normalized.split()
    out: list[tuple[str, dict[str, Any]]] = []
    comb = "root"
    for tok in tokens:
        if tok == ">":
            if not out or comb != "desc":
                return None
            comb = "child"
            continue
        m = _SIMPLE_PART_RX.match(tok)
        if not m or not any((m.group("tag"), m.group("id"), m.group("classes"), m.group("attrs"))):
            return None
        classes = [c for c in (m.group("classes") or "").split(".") if c]
        attr_preds = [(am.group(1).lower(), am.group(2)) for am in _ATTR_CLAUSE_RX.finditer(m.group("attrs") or "")]
        out.append(
            (
                comb,
                {
                    "tag": m.group("tag").lower() if m.group("tag") else None,
                    "id": m.group("id"),
                    "classes": classes,
                    "attrs": attr_preds,
                },
            )
        )
        comb = "desc"
    return out if out else None


def _matches_part(el: Mapping[str, Any], spec: Mapping[str, Any]) -> bool:
    if spec["tag"] is not None and el["tag"] != spec["tag"]:
        return False
    if spec["id"] is not None and el["attrs"].get("id") != spec["id"]:
        return False
    if spec["classes"]:
        el_classes = set(el["attrs"].get("class", "").split())
        if not set(spec["classes"]).issubset(el_classes):
            return False
    for ak, av in spec["attrs"]:
        if ak not in el["attrs"]:
            return False
        if av is not None and el["attrs"][ak] != av:
            return False
    return True


def _match_exact_selector(selector: str, elements: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    chain = _parse_selector_chain(selector)
    if chain is None:
        return [], False
    by_id = {e["element_id"]: e for e in elements}

    def _matches_chain(el: Mapping[str, Any], idx: int) -> bool:
        comb, spec = chain[idx]
        if not _matches_part(el, spec):
            return False
        if idx == 0:
            return True
        pid = el.get("_parent_id")
        if comb == "child":
            parent = by_id.get(pid) if pid is not None else None
            return parent is not None and _matches_chain(parent, idx - 1)
        cur_id = pid
        while cur_id is not None:
            anc = by_id.get(cur_id)
            if anc is None:
                break
            if _matches_chain(anc, idx - 1):
                return True
            cur_id = anc.get("_parent_id")
        return False

    return [dict(e) for e in elements if _matches_chain(e, len(chain) - 1)], True


def _jaccard_counter(a: Sequence[str], b: Sequence[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    ca, cb = Counter(a), Counter(b)
    inter = sum((ca & cb).values())
    union = sum((ca | cb).values())
    return inter / union if union > 0 else 0.0


def _text_similarity(fp_text: str, el_text: str) -> float:
    a = " ".join(_tokenize(fp_text))
    b = " ".join(_tokenize(el_text))
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return _jaccard_counter(a.split(), b.split())


def _attrs_similarity(fp_attrs: Mapping[str, str], el_attrs: Mapping[str, str]) -> float:
    if not fp_attrs:
        return 0.0
    total = 0.0
    for k, v in fp_attrs.items():
        if k not in el_attrs:
            continue
        if k == "class":
            total += _jaccard_counter(v.lower().split(), el_attrs[k].lower().split())
        elif el_attrs[k] == v:
            total += 1.0
        elif el_attrs[k].lower() == v.lower():
            total += 0.8
    return total / len(fp_attrs)


def _path_similarity(fp_path: Sequence[str], el_path: Sequence[str]) -> float:
    if not fp_path or not el_path:
        return 0.0
    n, m = len(fp_path), len(el_path)
    dp = [0] * (m + 1)
    for x in fp_path:
        prev = 0
        for j, y in enumerate(el_path, 1):
            tmp = dp[j]
            dp[j] = prev + 1 if x == y else max(dp[j], dp[j - 1])
            prev = tmp
    lcs = dp[m]
    return (2.0 * lcs) / (n + m)


def _score_candidate(fp: Mapping[str, Any], el: Mapping[str, Any]) -> tuple[float, dict[str, float], dict[str, float]]:
    present: dict[str, float] = {}
    scores: dict[str, float] = {
        "tag": 1.0 if fp["tag"] == el["tag"] else 0.0,
    }
    present["tag"] = _FEATURE_WEIGHTS["tag"]

    if fp["text"].strip():
        scores["text"] = round(_text_similarity(fp["text"], el["text"]), 6)
        present["text"] = _FEATURE_WEIGHTS["text"]
    else:
        scores["text"] = 0.0

    if fp["attrs"]:
        scores["attrs"] = round(_attrs_similarity(fp["attrs"], el["attrs"]), 6)
        present["attrs"] = _FEATURE_WEIGHTS["attrs"]
    else:
        scores["attrs"] = 0.0

    if fp["parent_tag"] is not None:
        scores["parent"] = 1.0 if fp["parent_tag"] == el["parent_tag"] else 0.0
        present["parent"] = _FEATURE_WEIGHTS["parent"]
    else:
        scores["parent"] = 0.0

    if fp["sibling_tags"]:
        scores["siblings"] = round(_jaccard_counter(fp["sibling_tags"], el["sibling_tags"]), 6)
        present["siblings"] = _FEATURE_WEIGHTS["siblings"]
    else:
        scores["siblings"] = 0.0

    if fp["path"]:
        scores["path"] = round(_path_similarity(fp["path"], el["path"]), 6)
        present["path"] = _FEATURE_WEIGHTS["path"]
    else:
        scores["path"] = 0.0

    w_sum = sum(present.values())
    raw_score = sum(scores[k] * w for k, w in present.items()) / w_sum if w_sum > 0 else 0.0
    score = round(min(1.0, max(0.0, raw_score)), 6)

    coverage_ratio = min(1.0, max(0.0, w_sum))
    half_width = round(
        0.04 * (1.0 - coverage_ratio) + 0.03 * (1.0 - score) + (0.04 if el["hidden"] else 0.0),
        6,
    )
    if score < 1.0 and half_width < 0.01:
        half_width = 0.01
    low = round(max(0.0, score - half_width), 6)
    high = round(min(1.0, score + half_width), 6)
    return score, {"low": low, "high": high}, scores


def _normalize_fingerprint_raw(raw: Any) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise AdaptiveSelectorFailure("type_error", "fingerprint must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_FP_KEYS)
    if uk:
        raise AdaptiveSelectorFailure("unknown_key", f"Unknown key(s) in fingerprint: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != FINGERPRINT_SCHEMA:
        raise AdaptiveSelectorFailure("invalid_schema", f"fingerprint.schema must be {FINGERPRINT_SCHEMA!r}")
    fid = _check_clean_id(raw.get("fingerprint_id"), "fingerprint.fingerprint_id")
    dom = _check_domain(raw.get("domain"), "fingerprint.domain") if raw.get("domain") is not None else None
    sel = raw.get("original_selector")
    if sel is not None and (not isinstance(sel, str) or not sel.strip() or len(sel) > 256):
        raise AdaptiveSelectorFailure("type_error", "fingerprint.original_selector must be a non-empty bounded str or null")
    tag = raw.get("tag")
    if tag is not None and (not isinstance(tag, str) or not re.match(r"^[a-zA-Z][a-zA-Z0-9-]{0,31}$", tag)):
        raise AdaptiveSelectorFailure("type_error", "fingerprint.tag must be a valid HTML tag or null")
    text = raw.get("text")
    if text is not None and (not isinstance(text, str) or len(text) > MAX_TEXT_LEN):
        raise AdaptiveSelectorFailure("type_error", "fingerprint.text must be a bounded str or null")
    tdig = _check_sha256_ref(raw.get("text_digest"), "fingerprint.text_digest") if raw.get("text_digest") is not None else None
    pt = raw.get("parent_tag")
    if pt is not None and (not isinstance(pt, str) or not re.match(r"^[a-zA-Z][a-zA-Z0-9-]{0,31}$", pt)):
        raise AdaptiveSelectorFailure("type_error", "fingerprint.parent_tag invalid")
    ts = raw.get("captured_at_utc")
    if ts is not None:
        parse_iso_utc(ts, "fingerprint.captured_at_utc")
    norm: dict[str, Any] = {
        "schema": FINGERPRINT_SCHEMA,
        "fingerprint_id": fid,
        "domain": dom,
        "original_selector": sel.strip() if sel is not None else None,
        "tag": tag.lower() if tag is not None else None,
        "text": text,
        "text_digest": tdig,
        "attrs": _normalize_attrs(raw.get("attrs"), "fingerprint.attrs"),
        "parent_tag": pt.lower() if pt is not None else None,
        "sibling_tags": _normalize_str_list(raw.get("sibling_tags"), "fingerprint.sibling_tags"),
        "path": _normalize_str_list(raw.get("path"), "fingerprint.path"),
        "captured_at_utc": ts,
        "declared_label": _check_text_opt(raw.get("declared_label"), "fingerprint.declared_label", max_len=128),
    }
    seal = raw.get("fingerprint_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _FP_SEAL_RX.match(seal):
            raise AdaptiveSelectorFailure("invalid_fingerprint_seal", "fingerprint_seal malformed")
        if compute_fingerprint_seal(norm) != seal:
            raise AdaptiveSelectorFailure("forged_fingerprint_seal", "fingerprint_seal mismatch against canonical body")
        seal_ok = True
    norm["fingerprint_seal"] = seal
    return norm, seal_ok


def _normalize_document_raw(raw: Any, *, max_html_bytes: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise AdaptiveSelectorFailure("type_error", "html_document must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_DOC_KEYS)
    if uk:
        raise AdaptiveSelectorFailure("unknown_key", f"Unknown key(s) in html_document: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != DOCUMENT_SCHEMA:
        raise AdaptiveSelectorFailure("invalid_schema", f"html_document.schema must be {DOCUMENT_SCHEMA!r}")
    did = _check_clean_id(raw.get("document_id"), "html_document.document_id")
    dom = _check_domain(raw.get("domain"), "html_document.domain") if raw.get("domain") is not None else None
    html = raw.get("html")
    if html is not None:
        if not isinstance(html, str):
            raise AdaptiveSelectorFailure("type_error", "html_document.html must be a string or null")
        if len(html.encode("utf-8")) > max_html_bytes:
            raise AdaptiveSelectorFailure("payload_too_large", f"html_document.html exceeds max_html_bytes={max_html_bytes}")
    hdig = _check_sha256_ref(raw.get("html_digest"), "html_document.html_digest") if raw.get("html_digest") is not None else None
    ts = raw.get("captured_at_utc")
    if ts is not None:
        parse_iso_utc(ts, "html_document.captured_at_utc")
    norm: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": did,
        "domain": dom,
        "source_url_label": _check_text_opt(raw.get("source_url_label"), "html_document.source_url_label", max_len=256),
        "html": html,
        "html_digest": hdig,
        "captured_at_utc": ts,
        "declared_label": _check_text_opt(raw.get("declared_label"), "html_document.declared_label", max_len=128),
        "declared_scope": _check_text_opt(raw.get("declared_scope"), "html_document.declared_scope", max_len=128),
    }
    seal = raw.get("document_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _DOC_SEAL_RX.match(seal):
            raise AdaptiveSelectorFailure("invalid_document_seal", "document_seal malformed")
        if compute_document_seal(norm) != seal:
            raise AdaptiveSelectorFailure("forged_document_seal", "document_seal mismatch against canonical body")
        seal_ok = True
    norm["document_seal"] = seal
    return norm, seal_ok


def _empty_html_metadata() -> dict[str, Any]:
    return {
        "hidden_text_detected": False,
        "hidden_elements_seen": 0,
        "hidden_text_char_count": 0,
        "script_tags_skipped": 0,
        "style_tags_skipped": 0,
        "event_handler_attrs_ignored": 0,
        "unsafe_urls_ignored": 0,
    }


def evaluate_adaptive_selector(
    *,
    run_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-gov-1",
    as_of_utc: str | None = None,
    fingerprint: Mapping[str, Any] | None = None,
    html_document: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate exact selector match or adaptive relocation with strict abstention and shield scanning."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf: str | None = None
    if surface is not None:
        eff_surf = _check_clean_id(surface, "surface")
        if eff_surf not in VALID_SURFACES:
            raise AdaptiveSelectorFailure("unsupported_surface", f"Unsupported surface {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    reasons: list[str] = []
    contradictions: list[str] = []

    norm_fp: dict[str, Any] | None = None
    fp_seal_ok = False
    if fingerprint is not None:
        norm_fp, fp_seal_ok = _normalize_fingerprint_raw(fingerprint)

    norm_doc: dict[str, Any] | None = None
    doc_seal_ok = False
    if html_document is not None:
        norm_doc, doc_seal_ok = _normalize_document_raw(html_document, max_html_bytes=eff_policy["max_html_bytes"])

    eff_lbl = eff_lbl or (norm_doc.get("declared_label") if norm_doc else None) or (norm_fp.get("declared_label") if norm_fp else None)
    eff_scope = eff_scope or (norm_doc.get("declared_scope") if norm_doc else None)

    fleet_scope_claim = is_fleet_whole_scope(eff_scope)
    if fleet_scope_claim:
        contradictions.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")
    if norm_fp is None:
        reasons.append("missing_fingerprint")
    elif not fp_seal_ok:
        reasons.append("unsealed_fingerprint")
    if norm_doc is None:
        reasons.append("missing_html_document")
    elif not doc_seal_ok:
        reasons.append("unsealed_html_document")

    recorded_at_utc = norm_doc.get("captured_at_utc") if norm_doc else None
    is_stale = False
    for ts_label, ts_val in (
        ("fingerprint.captured_at_utc", norm_fp.get("captured_at_utc") if norm_fp else None),
        ("html_document.captured_at_utc", recorded_at_utc),
    ):
        if ts_val is not None and as_of_dt is not None:
            dt = parse_iso_utc(ts_val, ts_label)
            age_s = (as_of_dt - dt).total_seconds()
            if age_s < -MAX_FUTURE_SKEW_SECONDS:
                raise AdaptiveSelectorFailure("future_timestamp", f"{ts_label} exceeds as_of_utc")
            if age_s > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_record")

    # Digest integrity check on supplied fingerprint & document
    if norm_fp is not None and norm_fp["text"] is not None and norm_fp["text_digest"] is not None:
        if norm_fp["text_digest"] != compute_text_digest(norm_fp["text"]):
            reasons.append("fingerprint_text_digest_mismatch")
    if norm_doc is not None and norm_doc["html"] is not None and norm_doc["html_digest"] is not None:
        if norm_doc["html_digest"] != compute_text_digest(norm_doc["html"]):
            reasons.append("html_digest_mismatch")

    missing_required = (
        eff_rid is None
        or eff_surf is None
        or as_of_dt is None
        or norm_fp is None
        or not fp_seal_ok
        or norm_fp["domain"] is None
        or norm_fp["original_selector"] is None
        or norm_fp["tag"] is None
        or norm_fp["text"] is None
        or norm_fp["text_digest"] is None
        or norm_doc is None
        or not doc_seal_ok
        or norm_doc["domain"] is None
        or norm_doc["html"] is None
        or norm_doc["html_digest"] is None
        or "fingerprint_text_digest_mismatch" in reasons
        or "html_digest_mismatch" in reasons
    )

    domain_mismatch = bool(
        norm_fp is not None
        and norm_doc is not None
        and norm_fp["domain"] is not None
        and norm_doc["domain"] is not None
        and norm_fp["domain"] != norm_doc["domain"]
    )
    if domain_mismatch:
        reasons.append("cross_domain_fingerprint_rejected")

    elements: list[dict[str, Any]] = []
    html_meta = _empty_html_metadata()
    if norm_doc is not None and norm_doc["html"] is not None:
        elements, html_meta = parse_saved_html_elements(
            norm_doc["html"],
            max_bytes=eff_policy["max_html_bytes"],
            max_elements=eff_policy["max_elements"],
        )

    relocated = False
    selector_match_kind = "none"
    selected_element_id: str | None = None
    selected_tag: str | None = None
    selected_score: float | None = None
    score_interval: dict[str, float] | None = None
    margin: float | None = None
    margin_basis = "none"
    extracted_text: str | None = None
    extracted_text_digest: str | None = None
    hidden_detected = False
    shield_verdict = "unknown"
    shield_categories: list[str] = []
    shield_encoding_signals: list[str] = []
    shield_hit_count = 0
    candidates: list[dict[str, Any]] = []
    exact_selector_hits = 0
    relocated_hits = 0
    abstained_count = 0

    def _run_shield(text: str, *, target_hidden: bool) -> None:
        nonlocal shield_verdict, shield_categories, shield_encoding_signals, shield_hit_count
        meta_for_scan = dict(html_meta)
        if target_hidden:
            meta_for_scan["hidden_text_detected"] = True
            meta_for_scan["hidden_elements_seen"] = max(1, int(meta_for_scan["hidden_elements_seen"]))
            meta_for_scan["hidden_text_char_count"] = max(len(text), int(meta_for_scan["hidden_text_char_count"]))
        else:
            # Do not blame visible target text for an unrelated hidden sibling element unless target itself is hidden.
            meta_for_scan["hidden_text_detected"] = False
            meta_for_scan["hidden_elements_seen"] = 0
            meta_for_scan["hidden_text_char_count"] = 0
        scan = scan_untrusted_text(text, html_metadata=meta_for_scan)
        shield_categories = list(scan["categories"])
        shield_encoding_signals = list(scan["encoding_signals"])
        shield_hit_count = len(scan["hits"])
        shield_verdict = "flagged" if shield_hit_count > 0 else "clean"

    if domain_mismatch:
        verdict = "blocked_domain_mismatch"
        partial, complete, claim_blocked = True, False, True
        abstained_count = 1
    elif missing_required:
        verdict = "incomplete"
        partial, complete, claim_blocked = True, False, True
        abstained_count = 1
    elif is_stale:
        verdict = "stale_record"
        partial, complete, claim_blocked = True, False, True
        abstained_count = 1
    elif fleet_scope_claim:
        verdict = "incomplete"
        partial, complete, claim_blocked = True, False, True
        abstained_count = 1
    elif not elements:
        verdict = "unknown_empty_document"
        partial, complete, claim_blocked = True, False, True
        abstained_count = 1
        reasons.append("empty_html_document")
    else:
        assert norm_fp is not None
        exact_matches, selector_supported = _match_exact_selector(norm_fp["original_selector"], elements)
        if not selector_supported:
            reasons.append("unsupported_selector_syntax_relocation_attempted")

        if len(exact_matches) == 1:
            el = exact_matches[0]
            el_is_hidden = bool(el["hidden"])
            el_has_hidden_desc = bool(el["has_hidden_descendant"])
            hidden_detected = el_is_hidden or el_has_hidden_desc
            selected_element_id = el["element_id"]
            selected_tag = el["tag"]
            extracted_text = el["text"]
            extracted_text_digest = el["text_digest"]
            selector_match_kind = "exact_selector"
            relocated = False
            margin = None
            margin_basis = "none"

            # Cross-check exact selector hit against fingerprint identity (tag, visible text, text_digest, attrs).
            id_mismatches: list[str] = []
            if el["tag"] != norm_fp["tag"]:
                id_mismatches.append("exact_selector_tag_mismatch")
            vis_text = el["visible_text"] if not el_is_hidden else el["text"]
            if not vis_text.strip():
                id_mismatches.append("exact_selector_empty_text")
            elif vis_text != norm_fp["text"] or compute_text_digest(vis_text) != norm_fp["text_digest"]:
                id_mismatches.append("exact_selector_text_mismatch")
            if norm_fp["attrs"]:
                for ak, av in norm_fp["attrs"].items():
                    if ak == "class":
                        fp_cls = {c for c in av.split() if c}
                        el_cls = {c for c in el["attrs"].get("class", "").split() if c}
                        if not fp_cls.issubset(el_cls):
                            id_mismatches.append("exact_selector_attrs_mismatch")
                            break
                    elif el["attrs"].get(ak) != av:
                        id_mismatches.append("exact_selector_attrs_mismatch")
                        break

            _run_shield(extracted_text, target_hidden=hidden_detected)

            if id_mismatches:
                sc, si, fs = _score_candidate(norm_fp, el)
                selected_score = sc
                score_interval = si
                exact_selector_hits = 0
                abstained_count = 1
                contradictions.extend(id_mismatches)
                reasons.extend(id_mismatches)
                candidates = [
                    {
                        "element_id": el["element_id"],
                        "tag": el["tag"],
                        "css_selector_hint": el["css_selector_hint"],
                        "score": sc,
                        "score_interval": si,
                        "hidden": hidden_detected,
                        "hidden_reasons": sorted(set(el["hidden_reasons"] + el["hidden_descendant_reasons"])),
                        "text_digest": el["text_digest"],
                        "feature_scores": fs,
                        "absence_claimable": False,
                    }
                ]
            else:
                selected_score = 1.0
                score_interval = {"low": 1.0, "high": 1.0}
                exact_selector_hits = 1
                candidates = [
                    {
                        "element_id": el["element_id"],
                        "tag": el["tag"],
                        "css_selector_hint": el["css_selector_hint"],
                        "score": 1.0,
                        "score_interval": {"low": 1.0, "high": 1.0},
                        "hidden": hidden_detected,
                        "hidden_reasons": sorted(set(el["hidden_reasons"] + el["hidden_descendant_reasons"])),
                        "text_digest": el["text_digest"],
                        "feature_scores": {k: 1.0 for k in _FEATURE_WEIGHTS},
                        "absence_claimable": False,
                    }
                ]

            if hidden_detected:
                verdict = "blocked_hidden_text"
                partial, complete, claim_blocked = True, False, True
                exact_selector_hits = 0
                abstained_count = 1
                reasons.append("hidden_descendant_text_blocked" if el_has_hidden_desc and not el_is_hidden else "hidden_text_element_blocked")
            elif shield_verdict == "flagged":
                verdict = "blocked_injection_flagged"
                partial, complete, claim_blocked = True, False, True
                exact_selector_hits = 0
                abstained_count = 1
                reasons.append("injection_shield_flagged")
            elif id_mismatches:
                verdict = "blocked_identity_mismatch"
                partial, complete, claim_blocked = True, False, True
            else:
                verdict = "exact_match_verified"
                partial, complete, claim_blocked = False, True, False
        elif len(exact_matches) > 1:
            verdict = "unknown_ambiguous_exact"
            partial, complete, claim_blocked = True, False, True
            abstained_count = 1
            reasons.append("ambiguous_exact_selector")
            scored_exact: list[dict[str, Any]] = []
            for el in exact_matches:
                sc, si, fs = _score_candidate(norm_fp, el)
                scored_exact.append(
                    {
                        "element_id": el["element_id"],
                        "tag": el["tag"],
                        "css_selector_hint": el["css_selector_hint"],
                        "score": sc,
                        "score_interval": si,
                        "hidden": bool(el["hidden"]),
                        "hidden_reasons": el["hidden_reasons"],
                        "text_digest": el["text_digest"],
                        "feature_scores": fs,
                        "absence_claimable": False,
                    }
                )
            scored_exact.sort(key=lambda c: (-c["score"], c["element_id"]))
            candidates = scored_exact[: eff_policy["max_candidates_listed"]]
        else:
            # Adaptive relocation across ALL parsed candidates.
            scored_all: list[tuple[dict[str, Any], dict[str, Any]]] = []
            for el in elements:
                sc, si, fs = _score_candidate(norm_fp, el)
                cand = {
                    "element_id": el["element_id"],
                    "tag": el["tag"],
                    "css_selector_hint": el["css_selector_hint"],
                    "score": sc,
                    "score_interval": si,
                    "hidden": bool(el["hidden"]),
                    "hidden_reasons": el["hidden_reasons"],
                    "text_digest": el["text_digest"],
                    "feature_scores": fs,
                    "absence_claimable": False,
                }
                scored_all.append((cand, el))
            scored_all.sort(key=lambda pair: (-pair[0]["score"], pair[0]["element_id"]))
            candidates = [pair[0] for pair in scored_all[: eff_policy["max_candidates_listed"]]]

            top_cand, top_el = scored_all[0]
            runner_up = scored_all[1][0] if len(scored_all) > 1 else None
            if runner_up is not None:
                margin = round(top_cand["score"] - runner_up["score"], 6)
                margin_basis = "top_minus_runner_up"
            else:
                margin = round(top_cand["score"], 6)
                margin_basis = "single_candidate_no_runner_up"

            if top_cand["score"] < eff_policy["min_relocation_score"]:
                verdict = "unknown_below_floor"
                partial, complete, claim_blocked = True, False, True
                abstained_count = 1
                reasons.append("top_candidate_below_threshold")
            elif margin < eff_policy["min_margin"]:
                verdict = "unknown_near_tie"
                partial, complete, claim_blocked = True, False, True
                abstained_count = 1
                reasons.append("near_tie_abstained")
            elif top_cand["hidden"] or top_el["has_hidden_descendant"]:
                verdict = "blocked_hidden_text"
                partial, complete, claim_blocked = True, False, True
                abstained_count = 1
                selected_element_id = top_cand["element_id"]
                selected_tag = top_cand["tag"]
                selected_score = top_cand["score"]
                score_interval = dict(top_cand["score_interval"])
                extracted_text = top_el["text"]
                extracted_text_digest = top_el["text_digest"]
                hidden_detected = True
                selector_match_kind = "relocated"
                relocated = True
                _run_shield(top_el["text"], target_hidden=True)
                reasons.append(
                    "hidden_descendant_text_blocked"
                    if top_el["has_hidden_descendant"] and not top_cand["hidden"]
                    else "hidden_text_element_blocked"
                )
            else:
                selected_element_id = top_cand["element_id"]
                selected_tag = top_cand["tag"]
                selected_score = top_cand["score"]
                score_interval = dict(top_cand["score_interval"])
                extracted_text = top_el["text"]
                extracted_text_digest = top_el["text_digest"]
                hidden_detected = False
                selector_match_kind = "relocated"
                relocated = True
                _run_shield(top_el["text"], target_hidden=False)
                if shield_verdict == "flagged":
                    verdict = "blocked_injection_flagged"
                    partial, complete, claim_blocked = True, False, True
                    abstained_count = 1
                    reasons.append("injection_shield_flagged")
                else:
                    verdict = "relocated_flagged"
                    partial, complete, claim_blocked = True, False, True
                    relocated_hits = 1
                    reasons.append("relocated_not_exact_selector_hit")

    if eff_lbl is not None and eff_lbl.lower() in FAVOURABLE_LABELS and verdict != "exact_match_verified":
        contradictions.append(f"favourable_label_{eff_lbl.lower()}_contradicts_{verdict}")

    denom = {
        "total_elements_scanned": len(elements),
        "candidate_count": len(candidates),
        "hidden_candidates_count": sum(1 for c in candidates if c["hidden"]),
        "exact_selector_hits": exact_selector_hits,
        "relocated_hits": relocated_hits,
        "abstained_count": abstained_count,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="adaptive_selector",
        candidate_verdict=verdict,
        records={"fingerprint": fingerprint, "html_document": html_document},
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
        "fleet_id": eff_fleet or "unknown",
        "fingerprint_id": norm_fp["fingerprint_id"] if norm_fp else None,
        "fingerprint_domain": norm_fp["domain"] if norm_fp else None,
        "document_id": norm_doc["document_id"] if norm_doc else None,
        "document_domain": norm_doc["domain"] if norm_doc else None,
        "html_digest": norm_doc["html_digest"] if norm_doc else None,
        "original_selector": norm_fp["original_selector"] if norm_fp else None,
        "as_of_utc": as_of_utc,
        "recorded_at_utc": recorded_at_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "partial": partial,
        "complete": complete,
        "claim_blocked": claim_blocked,
        "relocated": relocated,
        "selector_match_kind": selector_match_kind,
        "selected_element_id": selected_element_id,
        "selected_tag": selected_tag,
        "selected_score": selected_score,
        "score_interval": score_interval,
        "margin": margin,
        "margin_basis": margin_basis,
        "extracted_text": extracted_text,
        "extracted_text_digest": extracted_text_digest,
        "hidden_detected": hidden_detected,
        "html_metadata": html_meta,
        "shield_verdict": shield_verdict,
        "shield_categories": shield_categories,
        "shield_encoding_signals": shield_encoding_signals,
        "shield_hit_count": shield_hit_count,
        "candidates": candidates,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "live_scraping_enabled": False,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(ADAPTIVE_SELECTOR_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Reject unknown/missing/null keys, invalid seals, future timestamps, stripped relocated flags, and inconsistent counts."""
    if not isinstance(report, Mapping):
        raise AdaptiveSelectorFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise AdaptiveSelectorFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise AdaptiveSelectorFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise AdaptiveSelectorFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise AdaptiveSelectorFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise AdaptiveSelectorFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise AdaptiveSelectorFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")
    if report["live_scraping_enabled"] is not False:
        raise AdaptiveSelectorFailure("live_scraping_violation", "live_scraping_enabled must be strictly false")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise AdaptiveSelectorFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise AdaptiveSelectorFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise AdaptiveSelectorFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if not isinstance(report["limitations"], list) or not report["limitations"] or not all(
        isinstance(x, str) and x.strip() for x in report["limitations"]
    ):
        raise AdaptiveSelectorFailure("missing_report_fields", "report.limitations must be a non-empty list of strings")
    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise AdaptiveSelectorFailure("missing_report_fields", "report.wired_surfaces must match WIRED_SURFACES")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise AdaptiveSelectorFailure("missing_report_fields", "report.de_scoped_surfaces must match DE_SCOPED_SURFACES")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise AdaptiveSelectorFailure("missing_report_fields", "report.unwired_surfaces_status must map de-scoped surfaces to unknown")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise AdaptiveSelectorFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bf in ("partial", "complete", "claim_blocked", "relocated", "hidden_detected", "fleet_wide_verified", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise AdaptiveSelectorFailure("type_error", f"report.{bf} must be a strict bool")
    if report["fleet_wide_verified"] is not False:
        raise AdaptiveSelectorFailure("rederivation_mismatch", "fleet_wide_verified must be false")

    for sf in ("run_id", "surface", "fleet_id"):
        if not isinstance(report[sf], str) or not report[sf].strip():
            raise AdaptiveSelectorFailure("type_error", f"report.{sf} must be a non-empty str")
    if report["selector_match_kind"] not in MATCH_KINDS:
        raise AdaptiveSelectorFailure("rederivation_mismatch", "Invalid selector_match_kind")
    if report["margin_basis"] not in MARGIN_BASES:
        raise AdaptiveSelectorFailure("rederivation_mismatch", "Invalid margin_basis")
    if report["shield_verdict"] not in ("clean", "flagged", "unknown"):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "Invalid shield_verdict")
    if not isinstance(report["reasons"], list) or not all(isinstance(x, str) and x.strip() for x in report["reasons"]):
        raise AdaptiveSelectorFailure("type_error", "report.reasons must be a list of non-empty strings")
    if not isinstance(report["contradictions"], list) or not all(isinstance(x, str) and x.strip() for x in report["contradictions"]):
        raise AdaptiveSelectorFailure("type_error", "report.contradictions must be a list of non-empty strings")
    if not isinstance(report["html_metadata"], Mapping):
        raise AdaptiveSelectorFailure("type_error", "report.html_metadata must be a mapping")
    if not isinstance(report["shield_categories"], list) or not isinstance(report["shield_encoding_signals"], list):
        raise AdaptiveSelectorFailure("type_error", "shield_categories/shield_encoding_signals must be lists")
    if not _is_strict_int(report["shield_hit_count"]) or report["shield_hit_count"] < 0:
        raise AdaptiveSelectorFailure("type_error", "shield_hit_count must be a non-negative strict int")

    as_of_dt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
    if report["recorded_at_utc"] is not None:
        rec_dt = parse_iso_utc(report["recorded_at_utc"], "report.recorded_at_utc")
        if as_of_dt is not None and (rec_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise AdaptiveSelectorFailure("future_timestamp", "report.recorded_at_utc exceeds as_of_utc")

    cands = report["candidates"]
    if not isinstance(cands, list):
        raise AdaptiveSelectorFailure("type_error", "report.candidates must be a list")
    seen_eids: set[str] = set()
    for c in cands:
        if not isinstance(c, Mapping) or set(c.keys()) != REQUIRED_CANDIDATE_KEYS:
            raise AdaptiveSelectorFailure("missing_report_fields", "Invalid candidate record schema")
        if c["absence_claimable"] is not False:
            raise AdaptiveSelectorFailure("absence_claim_violation", "candidate.absence_claimable must be false")
        eid = c["element_id"]
        if not isinstance(eid, str) or not eid.strip() or eid in seen_eids:
            raise AdaptiveSelectorFailure("rederivation_mismatch", f"Duplicate or invalid candidate element_id: {eid!r}")
        seen_eids.add(eid)
        sc = _require_strict_num(c["score"], "candidate.score", lo=0.0, hi=1.0)
        si = c["score_interval"]
        if not isinstance(si, Mapping) or set(si.keys()) != REQUIRED_SCORE_INTERVAL_KEYS:
            raise AdaptiveSelectorFailure("missing_report_fields", "candidate.score_interval invalid")
        lo = _require_strict_num(si["low"], "candidate.score_interval.low", lo=0.0, hi=1.0)
        hi = _require_strict_num(si["high"], "candidate.score_interval.high", lo=0.0, hi=1.0)
        if not (lo <= sc <= hi):
            raise AdaptiveSelectorFailure("rederivation_mismatch", "candidate score outside score_interval")
        if not isinstance(c["hidden"], bool):
            raise AdaptiveSelectorFailure("type_error", "candidate.hidden must be bool")
        if not isinstance(c["hidden_reasons"], list) or not all(isinstance(x, str) and x.strip() for x in c["hidden_reasons"]):
            raise AdaptiveSelectorFailure("type_error", "candidate.hidden_reasons must be a list of strings")
        if not isinstance(c["feature_scores"], Mapping):
            raise AdaptiveSelectorFailure("type_error", "candidate.feature_scores must be a mapping")
        _check_sha256_ref(c["text_digest"], "candidate.text_digest")
    if cands != sorted(cands, key=lambda c: (-c["score"], c["element_id"])):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "candidates not canonically sorted")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise AdaptiveSelectorFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        if not _is_strict_int(dv) or dv < 0:
            raise AdaptiveSelectorFailure("type_error", f"denominator.{dk} must be non-negative strict int")
    if denom["candidate_count"] != len(cands):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "denominator.candidate_count disagrees with candidates")
    if denom["hidden_candidates_count"] != sum(1 for c in cands if c["hidden"]):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "denominator.hidden_candidates_count disagrees with candidates")
    if denom["total_elements_scanned"] < len(cands):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "denominator.total_elements_scanned < candidate_count")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    decl_scope = report["declared_scope"]
    scope_is_fleet = is_fleet_whole_scope(decl_scope)
    if scope_is_fleet and not any("subset_presented_as_fleet_whole" in str(c) for c in report["contradictions"]):
        raise AdaptiveSelectorFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")

    if report["extracted_text"] is not None or report["extracted_text_digest"] is not None:
        if not isinstance(report["extracted_text"], str) or not isinstance(report["extracted_text_digest"], str):
            raise AdaptiveSelectorFailure("rederivation_mismatch", "extracted_text and extracted_text_digest must both be str or both null")
        _check_sha256_ref(report["extracted_text_digest"], "report.extracted_text_digest")
        if compute_text_digest(report["extracted_text"]) != report["extracted_text_digest"]:
            raise AdaptiveSelectorFailure("rederivation_mismatch", "extracted_text disagrees with extracted_text_digest")

    if report["selected_element_id"] is not None:
        matched_c = next((c for c in cands if c["element_id"] == report["selected_element_id"]), None)
        if matched_c is None:
            raise AdaptiveSelectorFailure("rederivation_mismatch", "selected_element_id not present in candidates")
        if (
            report["selected_tag"] != matched_c["tag"]
            or report["selected_score"] != matched_c["score"]
            or not isinstance(report["score_interval"], Mapping)
            or dict(report["score_interval"]) != dict(matched_c["score_interval"])
            or report["extracted_text_digest"] != matched_c["text_digest"]
        ):
            raise AdaptiveSelectorFailure("rederivation_mismatch", "selected summary fields disagree with matched candidate")

    if verdict == "exact_match_verified":
        if (
            report["partial"] is not False
            or report["complete"] is not True
            or report["claim_blocked"] is not False
            or report["relocated"] is not False
            or report["selector_match_kind"] != "exact_selector"
            or report["hidden_detected"] is not False
            or report["shield_verdict"] != "clean"
            or report["shield_hit_count"] != 0
            or bool(report["shield_categories"])
            or report["selected_element_id"] is None
            or report["selected_score"] != 1.0
            or report["score_interval"] != {"low": 1.0, "high": 1.0}
            or report["margin"] is not None
            or report["margin_basis"] != "none"
            or report["extracted_text"] is None
            or report["extracted_text_digest"] is None
            or len(cands) != 1
            or cands[0]["hidden"] is not False
            or cands[0]["score"] != 1.0
            or cands[0]["score_interval"] != {"low": 1.0, "high": 1.0}
            or denom["exact_selector_hits"] != 1
            or denom["relocated_hits"] != 0
            or denom["abstained_count"] != 0
            or report["fingerprint_id"] is None
            or report["document_id"] is None
            or report["original_selector"] is None
            or report["fingerprint_domain"] is None
            or report["document_domain"] is None
            or report["fingerprint_domain"] != report["document_domain"]
            or report["as_of_utc"] is None
            or report["recorded_at_utc"] is None
            or report["html_digest"] is None
            or scope_is_fleet
            or any("exact_selector_" in str(c) for c in report["contradictions"])
        ):
            raise AdaptiveSelectorFailure("rederivation_mismatch", "exact_match_verified invariants violated")
    else:
        if report["complete"] is not False or report["claim_blocked"] is not True:
            raise AdaptiveSelectorFailure("rederivation_mismatch", f"non-exact verdict {verdict!r} cannot be complete or unblocked")
        if not report["reasons"]:
            raise AdaptiveSelectorFailure("rederivation_mismatch", f"non-exact verdict {verdict!r} cannot drop reasons")
        if verdict in (
            "unknown_near_tie",
            "unknown_below_floor",
            "unknown_ambiguous_exact",
            "unknown_empty_document",
            "blocked_domain_mismatch",
            "blocked_identity_mismatch",
        ) and report["relocated"] is not False:
            raise AdaptiveSelectorFailure("rederivation_mismatch", f"{verdict!r} cannot claim relocated=true")
        if verdict == "unknown_near_tie":
            if report["margin"] is None or report["margin"] >= eff_policy["min_margin"]:
                raise AdaptiveSelectorFailure("rederivation_mismatch", "unknown_near_tie margin disagrees with policy.min_margin")
            if report["margin_basis"] != "top_minus_runner_up" or len(cands) < 2:
                raise AdaptiveSelectorFailure("rederivation_mismatch", "unknown_near_tie requires top_minus_runner_up and >=2 candidates")
            exp_margin = round(cands[0]["score"] - cands[1]["score"], 6)
            if report["margin"] != exp_margin:
                raise AdaptiveSelectorFailure("rederivation_mismatch", "unknown_near_tie margin disagrees with candidates")
        if verdict == "unknown_below_floor" and cands:
            if cands[0]["score"] >= eff_policy["min_relocation_score"]:
                raise AdaptiveSelectorFailure("rederivation_mismatch", "unknown_below_floor top candidate meets floor")
        if verdict == "relocated_flagged":
            if (
                report["partial"] is not True
                or report["relocated"] is not True
                or report["selector_match_kind"] != "relocated"
                or report["selected_element_id"] is None
                or report["selected_score"] is None
                or report["score_interval"] is None
                or report["margin"] is None
                or report["hidden_detected"] is not False
                or report["shield_verdict"] != "clean"
                or denom["relocated_hits"] != 1
                or denom["exact_selector_hits"] != 0
                or report["selected_score"] < eff_policy["min_relocation_score"]
                or report["margin"] < eff_policy["min_margin"]
            ):
                raise AdaptiveSelectorFailure("rederivation_mismatch", "relocated_flagged invariants violated (relocated/score/margin)")
            if not cands or report["selected_element_id"] != cands[0]["element_id"] or report["selected_score"] != cands[0]["score"]:
                raise AdaptiveSelectorFailure("rederivation_mismatch", "relocated_flagged selection disagrees with top candidate")
            if report["margin_basis"] == "top_minus_runner_up":
                if len(cands) < 2:
                    raise AdaptiveSelectorFailure("rederivation_mismatch", "relocated_flagged missing runner-up candidate")
                exp_margin = round(cands[0]["score"] - cands[1]["score"], 6)
                if report["margin"] != exp_margin:
                    raise AdaptiveSelectorFailure("rederivation_mismatch", "relocated_flagged margin disagrees with candidates")
            elif report["margin_basis"] == "single_candidate_no_runner_up":
                if denom["total_elements_scanned"] != 1 or len(cands) != 1 or report["margin"] != report["selected_score"]:
                    raise AdaptiveSelectorFailure("rederivation_mismatch", "relocated_flagged single_candidate_no_runner_up disagrees with scanned count")
            else:
                raise AdaptiveSelectorFailure("rederivation_mismatch", "relocated_flagged requires valid margin_basis")


def verify_adaptive_selector_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    as_of_utc: str | None = None,
    fingerprint: Mapping[str, Any] | None = None,
    html_document: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = fingerprint is not None or html_document is not None
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise AdaptiveSelectorFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_adaptive_selector(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        as_of_utc=as_of_utc,
        fingerprint=fingerprint,
        html_document=html_document,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise AdaptiveSelectorFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed evaluation disagrees with re-derived relocation verdict/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def build_downstream_evidence(report: Mapping[str, Any]) -> dict[str, Any]:
    """Emit downstream evidence carrying ``relocated``, ``selector_match_kind``, and ``score_interval`` verbatim."""
    _verify_report_internal_consistency(report)
    return {
        "schema": EVIDENCE_SCHEMA,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "selector_match_kind": report["selector_match_kind"],
        "relocated": report["relocated"],
        "score_interval": dict(report["score_interval"]) if report["score_interval"] is not None else None,
        "selected_element_id": report["selected_element_id"],
        "extracted_text_digest": report["extracted_text_digest"],
        "hidden_detected": report["hidden_detected"],
        "shield_verdict": report["shield_verdict"],
        "claim_blocked": report["claim_blocked"],
        "complete": report["complete"],
        "absence_claimable": False,
    }


def verify_downstream_evidence(evidence: Mapping[str, Any], report: Mapping[str, Any]) -> dict[str, Any]:
    """Reject downstream evidence that strips ``relocated``, upgrades match kind, or drops score intervals."""
    _verify_report_internal_consistency(report)
    if not isinstance(evidence, Mapping) or set(evidence.keys()) != REQUIRED_EVIDENCE_KEYS:
        raise AdaptiveSelectorFailure("missing_report_fields", "Downstream evidence missing/unknown fields")
    expected = build_downstream_evidence(report)
    if dict(evidence) != expected:
        raise AdaptiveSelectorFailure("relocated_flag_stripped", "Downstream evidence disagrees with sealed evaluation")
    return {"verified": True, "relocated": evidence["relocated"], "absence_claimable": False}


def export_adaptive_selector_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before KG export."""
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise AdaptiveSelectorFailure("type_error", "verify_source must be a mapping or null")
        verify_adaptive_selector_evaluation(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"adaptive_selector:{report['run_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append({"subject": subject, "predicate": predicate, "object": obj, "provenance": prov, "inferred": False})

    d = report["denominator"]
    _add(subj, "asel_run_id", str(report["run_id"]))
    _add(subj, "asel_surface", str(report["surface"]))
    _add(subj, "asel_verdict", str(report["verdict"]))
    _add(subj, "asel_partial", str(bool(report["partial"])).lower())
    _add(subj, "asel_complete", str(bool(report["complete"])).lower())
    _add(subj, "asel_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "asel_relocated", str(bool(report["relocated"])).lower())
    _add(subj, "asel_selector_match_kind", str(report["selector_match_kind"]))
    _add(subj, "asel_hidden_detected", str(bool(report["hidden_detected"])).lower())
    _add(subj, "asel_shield_verdict", str(report["shield_verdict"]))
    _add(subj, "asel_live_scraping_enabled", "false")
    if report["score_interval"] is not None:
        _add(subj, "asel_score_low", str(report["score_interval"]["low"]))
        _add(subj, "asel_score_high", str(report["score_interval"]["high"]))
    if report["margin"] is not None:
        _add(subj, "asel_margin", str(report["margin"]))
    for k in (
        "total_elements_scanned",
        "candidate_count",
        "hidden_candidates_count",
        "exact_selector_hits",
        "relocated_hits",
        "abstained_count",
    ):
        _add(subj, f"asel_{k}", str(d[k]))
    _add(subj, "asel_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "asel_contradiction", str(c))
    _add(subj, "asel_export_verification", export_verification)
    _add(subj, "asel_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_webxtract(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified offline HTML extraction & relocation metadata to ``webxtract``."""
    _verify_report_internal_consistency(report)
    d = report["denominator"]
    return {
        "schema": "adaptive_selector.webxtract_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "relocated": report["relocated"],
        "selector_match_kind": report["selector_match_kind"],
        "score_interval": dict(report["score_interval"]) if report["score_interval"] is not None else None,
        "hidden_detected": report["hidden_detected"],
        "html_metadata": dict(report["html_metadata"]),
        "total_elements_scanned": d["total_elements_scanned"],
        "live_scraping_enabled": False,
        "absence_claimable": False,
    }


def project_to_injection_shield(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project unchanged injection-shield scan outcome on extracted text to ``injection_shield``."""
    _verify_report_internal_consistency(report)
    return {
        "schema": "adaptive_selector.injection_shield_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "shield_verdict": report["shield_verdict"],
        "shield_categories": list(report["shield_categories"]),
        "shield_encoding_signals": list(report["shield_encoding_signals"]),
        "shield_hit_count": report["shield_hit_count"],
        "hidden_detected": report["hidden_detected"],
        "absence_claimable": False,
    }


def project_to_corpus_ingest(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified evidence (preserving ``relocated`` & ``score_interval``) to ``corpus_ingest``."""
    _verify_report_internal_consistency(report)
    d = report["denominator"]
    return {
        "schema": "adaptive_selector.corpus_ingest_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "relocated": report["relocated"],
        "selector_match_kind": report["selector_match_kind"],
        "score_interval": dict(report["score_interval"]) if report["score_interval"] is not None else None,
        "exact_selector_hits": d["exact_selector_hits"],
        "relocated_hits": d["relocated_hits"],
        "abstained_count": d["abstained_count"],
        "absence_claimable": False,
    }
