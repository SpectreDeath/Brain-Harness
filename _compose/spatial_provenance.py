"""Spatial-provenance document extraction & re-location verification (Pylibs #3).

Concept mined from KDnuggets 12 Python libraries 2027 / ``run-llama/liteparse``
(``pylibs-mining-2026-12-26.md`` #3):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no library adopted, no LLM API calls. All document descriptors, page grids,
  passage records, bounding boxes, and policies are parsed strictly as inert
  JSON/text data and are NEVER executed.
- Every passage carries spatial provenance: ``source_digest``, ``page_number``,
  ``bbox`` (``{x0, y0, x1, y1}`` or explicit ``null`` -> provenance unknown,
  never fabricated), ``extraction_method`` (``native`` or ``ocr``),
  ``confidence_interval`` (``{low, high}``), and verbatim ``text`` +
  ``text_digest`` (zero summarization at ingest: ``summarized_at_ingest: false``).
- OCR and low-confidence passages are explicitly flagged ``ocr_uncertain`` and
  never presented as native verified text. Shape governs over favourable labels
  (``native``/``clean``/``verified``/``full``/``latest``/``safe``) when OCR
  signals or low confidence contradict them.
- Re-location check verifies passage ``source_digest``, ``page_number``,
  ``bbox`` (within page bounds and tolerance), verbatim ``text``,
  ``text_digest``, and ``extraction_method`` against the source document grid.
  Mismatches, out-of-page bboxes, page-count mismatches, and coordinate/text
  disagreements block completion cleanly.
- Declared formats only (``text_grid/1``, ``plain_lines/1``); unsupported
  formats (e.g. ``pdf``, ``docx``, ``png`` without an adopted parser) read
  ``unknown`` (never empty/complete).
- Duplicate passages (same ``source_digest``, ``page_number``, canonical bbox,
  ``text_digest`` under distinct IDs) are kept in the denominator and tagged
  ``duplicate_passage_no_credit`` so they never inflate distinct verified support.
- Subset presented as fleet/whole never reads ``completed_verified`` on any
  surface (core, KG export, or projections).
- Policy floors: unknown keys at every level block fail-closed; ``policy=None``
  uses bounded defaults; null policy fields, strict-type violations, non-finite
  floats, huge ints, and weakening keys (``trust_ocr_as_native``,
  ``skip_relocation``, ``allow_missing_bbox``, ``allow_unsupported_format``,
  ``trust_label``, ``allow_summarized``, ``skip_stale_check``) block.
- Unkeyed SHA-256 seals (``sppl:``, ``spdc:``, ``spps:``, ``spev:``) are
  tamper-evident checksums against accidental edits and inconsistent re-seals,
  not keyed cryptographic signatures. Every no-source surface (``verify``, KG
  export, all projections) rejects unknown/missing/null required fields, future
  timestamps, subset-as-fleet completion claims, and re-derives denominators and
  verdicts from embedded ``passage_audits``.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  passage audit, projection, and KG triple. Unknown is never safe, native,
  verified, or absent.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_spatial_fleet_whole_scope, is_whole_document_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "spatial_provenance.policy/1"
DOCUMENT_SCHEMA = "spatial_provenance.document/1"
PASSAGE_SCHEMA = "spatial_provenance.passage/1"
EVALUATION_SCHEMA = "spatial_provenance.evaluation/1"
KG_TRIPLES_SCHEMA = "spatial_provenance.kg_triples/1"

POLICY_SEAL_PREFIX = "sppl:"
DOCUMENT_SEAL_PREFIX = "spdc:"
PASSAGE_SEAL_PREFIX = "spps:"
EVAL_SEAL_PREFIX = "spev:"

SUPPORTED_FORMATS: tuple[str, ...] = ("text_grid/1", "plain_lines/1")
EXTRACTION_METHODS: tuple[str, ...] = ("native", "ocr")

PASSAGE_STATUSES: tuple[str, ...] = (
    "native_verified",
    "ocr_uncertain",
    "missing_bbox_unknown",
    "relocation_mismatch",
    "duplicate_passage_no_credit",
    "incomplete_unsealed",
    "unsupported_format_unknown",
)

VERDICTS: tuple[str, ...] = (
    "completed_verified",
    "partial_ocr_uncertain",
    "blocked_relocation_mismatch",
    "stale_record",
    "incomplete",
    "unknown",
)

WIRED_SURFACES: tuple[str, ...] = (
    "knowledge_image",
    "webxtract",
    "corpus_ingest",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_liteparse_runtime",
    "live_tesseract_ocr_engine",
    "live_pdf_raster_renderer",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "native",
        "exact",
        "complete",
        "ok",
        "accurate",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "wholefleet",
        "alldocuments",
        "allsurfaces",
        "fleetwide",
    }
)
WHOLE_DOCUMENT_SCOPES: frozenset[str] = frozenset(
    {
        "document",
        "all",
        "allpassages",
        "complete",
        "full",
        "fulldocument",
        "entiredocument",
        "wholedocument",
        "entire",
        "everything",
    }
)

SPATIAL_PROVENANCE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (sppl:/spdc:/spps:/spev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded document page grids, OCR confidence intervals, and passage coordinates are provenance claims, not physical scan attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, passage audit, document, projection, and KG triple; completed_verified never proves no unextracted text exists in the source.",
    "Pure-stdlib offline parser/verifier over declared formats (text_grid/1, plain_lines/1) only — no LLM API, no live LiteParse runtime, no live Tesseract OCR engine, and no PDF raster renderer (live_liteparse_runtime, live_tesseract_ocr_engine, and live_pdf_raster_renderer are de-scoped pending a dependency/platform bounds decision).",
    "Unsupported formats (e.g. pdf, docx, png) always read unknown (never empty/complete); missing bbox reads missing_bbox_unknown (never fabricated); OCR/low-confidence passages read ocr_uncertain (never native_verified).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SHA256_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^sppl:[0-9a-f]{64}$")
_DOC_SEAL_RX = re.compile(r"^spdc:[0-9a-f]{64}$")
_PASSAGE_SEAL_RX = re.compile(r"^spps:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^spev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 31_536_000
MAX_PAGES_CEILING = 2_000
MAX_PASSAGES_CEILING = 10_000
MAX_PAGE_DIM_CEILING = 100_000
MAX_TEXT_BYTES = 262_144

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "trust_ocr_as_native": False,
    "skip_relocation": False,
    "allow_missing_bbox": False,
    "allow_unsupported_format": False,
    "trust_label": False,
    "allow_summarized": False,
    "skip_stale_check": False,
    "min_ocr_confidence": 0.80,
    "min_native_confidence": 0.95,
    "bbox_tolerance": 0.0,
    "max_pages": 500,
    "max_passages": 2_000,
    "max_page_dim": 10_000,
    "max_record_age_seconds": 86_400,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_BBOX_KEYS: frozenset[str] = frozenset({"x0", "y0", "x1", "y1"})
ALLOWED_CONF_KEYS: frozenset[str] = frozenset({"low", "high"})
ALLOWED_SPAN_KEYS: frozenset[str] = frozenset(
    {"x0", "y0", "x1", "y1", "text", "method", "confidence_low", "confidence_high"}
)
ALLOWED_PAGE_KEYS: frozenset[str] = frozenset({"page_number", "width", "height", "spans"})
ALLOWED_DOC_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "document_id",
        "format",
        "source_digest",
        "declared_page_count",
        "pages",
        "captured_at_utc",
        "declared_label",
        "declared_scope",
        "document_seal",
    }
)
ALLOWED_PASSAGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "passage_id",
        "source_digest",
        "page_number",
        "bbox",
        "text",
        "text_digest",
        "extraction_method",
        "declared_method",
        "ocr_signal",
        "confidence_interval",
        "declared_label",
        "passage_seal",
    }
)
REQUIRED_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "passage_id",
        "source_digest",
        "page_number",
        "bbox",
        "bbox_present",
        "text_digest",
        "extraction_method",
        "confidence_interval",
        "status",
        "relocation_verified",
        "passage_seal_present",
        "reasons",
        "contradictions",
        "summarized_at_ingest",
        "absence_claimable",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "document_id",
        "source_digest",
        "format",
        "format_supported",
        "declared_page_count",
        "actual_page_count",
        "as_of_utc",
        "recorded_at_utc",
        "policy",
        "policy_hash",
        "verdict",
        "partial",
        "complete",
        "claim_blocked",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "summarized_at_ingest",
        "denominator",
        "passage_audits",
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


class SpatialProvenanceFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, bbox, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise SpatialProvenanceFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise SpatialProvenanceFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SpatialProvenanceFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise SpatialProvenanceFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise SpatialProvenanceFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise SpatialProvenanceFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except SpatialProvenanceFailure:
        raise
    except Exception as exc:
        raise SpatialProvenanceFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise SpatialProvenanceFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise SpatialProvenanceFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_num(val: Any, field: str, *, lo: float, hi: float) -> float:
    if not _is_strict_num(val):
        raise SpatialProvenanceFailure("type_error", f"{field} must be a finite int/float (got {type(val).__name__})")
    fval = float(val)
    if fval < lo or fval > hi:
        raise SpatialProvenanceFailure("out_of_bounds", f"{field}={fval} outside [{lo}, {hi}]")
    return round(fval, 6)


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise SpatialProvenanceFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise SpatialProvenanceFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    return val


def _check_sha256_ref(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SHA256_RX.match(val):
        raise SpatialProvenanceFailure("invalid_digest", f"{field} must match 'sha256:<64 lowercase hex>'")
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise SpatialProvenanceFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise SpatialProvenanceFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise SpatialProvenanceFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SpatialProvenanceFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_document_digest(pages: Sequence[Mapping[str, Any]]) -> str:
    ordered = sorted(pages, key=lambda p: p["page_number"])
    return f"sha256:{sha256_hex(canonical_json(ordered))}"


def compute_text_digest(text: str) -> str:
    return f"sha256:{sha256_hex(text)}"


def compute_document_seal(doc: Mapping[str, Any]) -> str:
    body = {k: v for k, v in doc.items() if k != "document_seal"}
    return f"{DOCUMENT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_passage_seal(passage: Mapping[str, Any]) -> str:
    body = {k: v for k, v in passage.items() if k != "passage_seal"}
    return f"{PASSAGE_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys & flips block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise SpatialProvenanceFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise SpatialProvenanceFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise SpatialProvenanceFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise SpatialProvenanceFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey in (
        "trust_ocr_as_native",
        "skip_relocation",
        "allow_missing_bbox",
        "allow_unsupported_format",
        "trust_label",
        "allow_summarized",
        "skip_stale_check",
    ):
        bval = _require_strict_bool(policy.get(bkey, False), f"policy.{bkey}")
        if bval is not False:
            raise SpatialProvenanceFailure("policy_floor_violation", f"policy.{bkey} cannot be enabled (must be false)")

    min_ocr = _require_strict_num(
        policy.get("min_ocr_confidence", DEFAULT_POLICY["min_ocr_confidence"]),
        "policy.min_ocr_confidence",
        lo=0.5,
        hi=0.99,
    )
    min_nat = _require_strict_num(
        policy.get("min_native_confidence", DEFAULT_POLICY["min_native_confidence"]),
        "policy.min_native_confidence",
        lo=0.9,
        hi=1.0,
    )
    if min_nat < min_ocr:
        raise SpatialProvenanceFailure("policy_floor_violation", "min_native_confidence must be >= min_ocr_confidence")
    return {
        "schema": POLICY_SCHEMA,
        "trust_ocr_as_native": False,
        "skip_relocation": False,
        "allow_missing_bbox": False,
        "allow_unsupported_format": False,
        "trust_label": False,
        "allow_summarized": False,
        "skip_stale_check": False,
        "min_ocr_confidence": min_ocr,
        "min_native_confidence": min_nat,
        "bbox_tolerance": _require_strict_num(
            policy.get("bbox_tolerance", DEFAULT_POLICY["bbox_tolerance"]), "policy.bbox_tolerance", lo=0.0, hi=1.0
        ),
        "max_pages": _require_strict_int(
            policy.get("max_pages", DEFAULT_POLICY["max_pages"]), "policy.max_pages", lo=1, hi=MAX_PAGES_CEILING
        ),
        "max_passages": _require_strict_int(
            policy.get("max_passages", DEFAULT_POLICY["max_passages"]), "policy.max_passages", lo=1, hi=MAX_PASSAGES_CEILING
        ),
        "max_page_dim": _require_strict_int(
            policy.get("max_page_dim", DEFAULT_POLICY["max_page_dim"]), "policy.max_page_dim", lo=1, hi=MAX_PAGE_DIM_CEILING
        ),
        "max_record_age_seconds": _require_strict_int(
            policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
            "policy.max_record_age_seconds",
            lo=MAX_RECORD_AGE_FLOOR,
            hi=MAX_RECORD_AGE_CEILING,
        ),
    }


def _normalize_bbox(raw: Any, field: str, *, max_dim: int) -> dict[str, float] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise SpatialProvenanceFailure("type_error", f"{field} must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_BBOX_KEYS)
    if uk:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in {field}: {uk}")
    missing = sorted(ALLOWED_BBOX_KEYS - set(raw.keys()))
    if missing:
        raise SpatialProvenanceFailure("missing_bbox_coord", f"{field} missing coord(s): {missing}")
    return {
        k: _require_strict_num(raw[k], f"{field}.{k}", lo=-float(max_dim), hi=float(max_dim))
        for k in ("x0", "y0", "x1", "y1")
    }


def _normalize_conf(raw: Any, field: str) -> dict[str, float] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise SpatialProvenanceFailure("type_error", f"{field} must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_CONF_KEYS)
    if uk:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in {field}: {uk}")
    if "low" not in raw or "high" not in raw:
        raise SpatialProvenanceFailure("missing_confidence_field", f"{field} requires low and high")
    lo = _require_strict_num(raw["low"], f"{field}.low", lo=0.0, hi=1.0)
    hi = _require_strict_num(raw["high"], f"{field}.high", lo=0.0, hi=1.0)
    if lo > hi:
        raise SpatialProvenanceFailure("invalid_confidence_interval", f"{field}.low={lo} > high={hi}")
    return {"low": lo, "high": hi}


def _normalize_span(raw: Any, field: str, *, max_dim: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SpatialProvenanceFailure("type_error", f"{field} must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_SPAN_KEYS)
    if uk:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in {field}: {uk}")
    text = raw.get("text")
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise SpatialProvenanceFailure("type_error", f"{field}.text must be a bounded str")
    method = raw.get("method", "native")
    if not isinstance(method, str) or method not in EXTRACTION_METHODS:
        raise SpatialProvenanceFailure("invalid_extraction_method", f"{field}.method must be one of {EXTRACTION_METHODS}")
    cl = _require_strict_num(raw.get("confidence_low", 1.0 if method == "native" else 0.7), f"{field}.confidence_low", lo=0.0, hi=1.0)
    ch = _require_strict_num(raw.get("confidence_high", 1.0 if method == "native" else 0.9), f"{field}.confidence_high", lo=0.0, hi=1.0)
    if cl > ch:
        raise SpatialProvenanceFailure("invalid_confidence_interval", f"{field} confidence_low > confidence_high")
    return {
        "x0": _require_strict_num(raw.get("x0"), f"{field}.x0", lo=0.0, hi=float(max_dim)),
        "y0": _require_strict_num(raw.get("y0"), f"{field}.y0", lo=0.0, hi=float(max_dim)),
        "x1": _require_strict_num(raw.get("x1"), f"{field}.x1", lo=0.0, hi=float(max_dim)),
        "y1": _require_strict_num(raw.get("y1"), f"{field}.y1", lo=0.0, hi=float(max_dim)),
        "text": text,
        "method": method,
        "confidence_low": cl,
        "confidence_high": ch,
    }


def _normalize_page(raw: Any, idx: int, *, max_dim: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SpatialProvenanceFailure("type_error", f"pages[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_PAGE_KEYS)
    if uk:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in pages[{idx}]: {uk}")
    pn = _require_strict_int(raw.get("page_number"), f"pages[{idx}].page_number", lo=1, hi=MAX_PAGES_CEILING)
    w = _require_strict_num(raw.get("width"), f"pages[{idx}].width", lo=1.0, hi=float(max_dim))
    h = _require_strict_num(raw.get("height"), f"pages[{idx}].height", lo=1.0, hi=float(max_dim))
    spans_raw = raw.get("spans")
    if not isinstance(spans_raw, Sequence) or isinstance(spans_raw, (str, bytes)):
        raise SpatialProvenanceFailure("type_error", f"pages[{idx}].spans must be a list")
    spans = [_normalize_span(s, f"pages[{idx}].spans[{si}]", max_dim=max_dim) for si, s in enumerate(spans_raw)]
    spans.sort(key=lambda s: (s["y0"], s["x0"], s["y1"], s["x1"], s["text"]))
    return {"page_number": pn, "width": w, "height": h, "spans": spans}


def build_source_document(
    *,
    document_id: str,
    fmt: str,
    pages: Sequence[Mapping[str, Any]],
    captured_at_utc: str,
    declared_page_count: int | None = None,
    source_digest: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    max_dim: int = 10_000,
) -> dict[str, Any]:
    """Construct and seal an inert spatial source document descriptor."""
    did = _check_clean_id(document_id, "document_id")
    if not isinstance(fmt, str) or not fmt.strip() or len(fmt) > 64:
        raise SpatialProvenanceFailure("type_error", "format must be a non-empty str")
    if not isinstance(pages, Sequence) or isinstance(pages, (str, bytes)):
        raise SpatialProvenanceFailure("type_error", "pages must be a list")
    norm_pages = [_normalize_page(p, idx, max_dim=max_dim) for idx, p in enumerate(pages)]
    seen_pn: set[int] = set()
    for p in norm_pages:
        if p["page_number"] in seen_pn:
            raise SpatialProvenanceFailure("duplicate_page_number", f"Duplicate page_number: {p['page_number']}")
        seen_pn.add(p["page_number"])
    norm_pages.sort(key=lambda p: p["page_number"])
    dpc = (
        _require_strict_int(declared_page_count, "declared_page_count", lo=0, hi=MAX_PAGES_CEILING)
        if declared_page_count is not None
        else len(norm_pages)
    )
    parse_iso_utc(captured_at_utc, "captured_at_utc")
    sdig = _check_sha256_ref(source_digest, "source_digest") if source_digest is not None else compute_document_digest(norm_pages)
    rec: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": did,
        "format": fmt.strip(),
        "source_digest": sdig,
        "declared_page_count": dpc,
        "pages": norm_pages,
        "captured_at_utc": captured_at_utc,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
        "declared_scope": _check_text_opt(declared_scope, "declared_scope", max_len=128),
    }
    rec["document_seal"] = compute_document_seal(rec)
    return rec


def build_passage(
    *,
    passage_id: str,
    source_digest: str,
    page_number: int,
    bbox: Mapping[str, Any] | None,
    text: str,
    extraction_method: str,
    confidence_interval: Mapping[str, Any] | None,
    declared_method: str | None = None,
    ocr_signal: bool = False,
    declared_label: str | None = None,
    text_digest: str | None = None,
    max_dim: int = 10_000,
) -> dict[str, Any]:
    """Construct and seal a verbatim passage record with spatial bbox provenance."""
    pid = _check_clean_id(passage_id, "passage_id")
    sdig = _check_sha256_ref(source_digest, "source_digest")
    pn = _require_strict_int(page_number, "page_number", lo=1, hi=MAX_PAGES_CEILING)
    nb = _normalize_bbox(bbox, "bbox", max_dim=max_dim)
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise SpatialProvenanceFailure("type_error", "text must be a bounded str")
    tdig = _check_sha256_ref(text_digest, "text_digest") if text_digest is not None else compute_text_digest(text)
    if not isinstance(extraction_method, str) or extraction_method not in EXTRACTION_METHODS:
        raise SpatialProvenanceFailure("invalid_extraction_method", f"extraction_method must be one of {EXTRACTION_METHODS}")
    dm: str | None = None
    if declared_method is not None:
        if not isinstance(declared_method, str) or declared_method not in EXTRACTION_METHODS:
            raise SpatialProvenanceFailure("invalid_extraction_method", f"declared_method must be one of {EXTRACTION_METHODS}")
        dm = declared_method
    osig = _require_strict_bool(ocr_signal, "ocr_signal")
    nc = _normalize_conf(confidence_interval, "confidence_interval")
    rec: dict[str, Any] = {
        "schema": PASSAGE_SCHEMA,
        "passage_id": pid,
        "source_digest": sdig,
        "page_number": pn,
        "bbox": nb,
        "text": text,
        "text_digest": tdig,
        "extraction_method": extraction_method,
        "declared_method": dm,
        "ocr_signal": osig,
        "confidence_interval": nc,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
    }
    rec["passage_seal"] = compute_passage_seal(rec)
    return rec


def parse_plain_lines_document(
    *,
    document_id: str,
    raw_text: str,
    captured_at_utc: str,
    page_width: float = 612.0,
    page_height: float = 792.0,
    line_height: float = 12.0,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Own pure-stdlib parser for declared ``plain_lines/1`` text -> sealed document + verbatim line-bbox passages."""
    if not isinstance(raw_text, str):
        raise SpatialProvenanceFailure("type_error", "raw_text must be str")
    lines = raw_text.splitlines()
    spans: list[dict[str, Any]] = []
    passages_draft: list[tuple[int, dict[str, float], str]] = []
    page_num = 1
    y = 10.0
    max_y = page_height - 20.0
    pages_spans: dict[int, list[dict[str, Any]]] = {}
    for line in lines:
        if y + line_height > max_y:
            page_num += 1
            y = 10.0
        if not line:
            y += line_height
            continue
        bbox = {"x0": 10.0, "y0": round(y, 6), "x1": round(min(page_width - 10.0, 10.0 + max(1.0, len(line) * 6.0)), 6), "y1": round(y + line_height, 6)}
        span = {**bbox, "text": line, "method": "native", "confidence_low": 1.0, "confidence_high": 1.0}
        pages_spans.setdefault(page_num, []).append(span)
        passages_draft.append((page_num, bbox, line))
        y += line_height
    pages = [
        {"page_number": pn, "width": page_width, "height": page_height, "spans": sp}
        for pn, sp in sorted(pages_spans.items())
    ]
    doc = build_source_document(document_id=document_id, fmt="plain_lines/1", pages=pages, captured_at_utc=captured_at_utc)
    passages = [
        build_passage(
            passage_id=f"{document_id}-p{pn}-l{idx + 1}",
            source_digest=doc["source_digest"],
            page_number=pn,
            bbox=bb,
            text=txt,
            extraction_method="native",
            confidence_interval={"low": 1.0, "high": 1.0},
        )
        for idx, (pn, bb, txt) in enumerate(passages_draft)
    ]
    _ = spans
    return doc, passages


def _normalize_document_raw(raw: Any, *, max_pages: int, max_dim: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise SpatialProvenanceFailure("type_error", "source_document must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_DOC_KEYS)
    if uk:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in source_document: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != DOCUMENT_SCHEMA:
        raise SpatialProvenanceFailure("invalid_schema", f"source_document.schema must be {DOCUMENT_SCHEMA!r}")
    pages_raw = raw.get("pages")
    if pages_raw is None:
        norm_pages = None
    else:
        if not isinstance(pages_raw, Sequence) or isinstance(pages_raw, (str, bytes)):
            raise SpatialProvenanceFailure("type_error", "source_document.pages must be a list or null")
        if len(pages_raw) > max_pages:
            raise SpatialProvenanceFailure("out_of_bounds", f"pages exceeds max_pages={max_pages}")
        norm_pages = [_normalize_page(p, i, max_dim=max_dim) for i, p in enumerate(pages_raw)]
        seen_pn: set[int] = set()
        for p in norm_pages:
            if p["page_number"] in seen_pn:
                raise SpatialProvenanceFailure("duplicate_page_number", f"Duplicate page_number: {p['page_number']}")
            seen_pn.add(p["page_number"])
        norm_pages.sort(key=lambda p: p["page_number"])
    did = _check_clean_id(raw.get("document_id"), "source_document.document_id")
    fmt_raw = raw.get("format")
    if fmt_raw is not None and (not isinstance(fmt_raw, str) or not fmt_raw.strip()):
        raise SpatialProvenanceFailure("type_error", "source_document.format must be a non-empty str or null")
    sdig = _check_sha256_ref(raw.get("source_digest"), "source_document.source_digest") if raw.get("source_digest") is not None else None
    dpc = (
        _require_strict_int(raw["declared_page_count"], "source_document.declared_page_count", lo=0, hi=MAX_PAGES_CEILING)
        if raw.get("declared_page_count") is not None
        else None
    )
    ts = raw.get("captured_at_utc")
    if ts is not None:
        parse_iso_utc(ts, "source_document.captured_at_utc")
    norm: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": did,
        "format": fmt_raw.strip() if fmt_raw is not None else None,
        "source_digest": sdig,
        "declared_page_count": dpc,
        "pages": norm_pages,
        "captured_at_utc": ts,
        "declared_label": _check_text_opt(raw.get("declared_label"), "source_document.declared_label", max_len=128),
        "declared_scope": _check_text_opt(raw.get("declared_scope"), "source_document.declared_scope", max_len=128),
    }
    seal = raw.get("document_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _DOC_SEAL_RX.match(seal):
            raise SpatialProvenanceFailure("invalid_document_seal", "document_seal malformed")
        if compute_document_seal(norm) != seal:
            raise SpatialProvenanceFailure("forged_document_seal", "document_seal mismatch against canonical body")
        seal_ok = True
    norm["document_seal"] = seal
    return norm, seal_ok


def _normalize_passage_raw(raw: Any, idx: int, *, max_dim: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise SpatialProvenanceFailure("type_error", f"passages[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_PASSAGE_KEYS)
    if uk:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in passages[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != PASSAGE_SCHEMA:
        raise SpatialProvenanceFailure("invalid_schema", f"passages[{idx}].schema must be {PASSAGE_SCHEMA!r}")
    pid = _check_clean_id(raw.get("passage_id"), f"passages[{idx}].passage_id")
    sdig = _check_sha256_ref(raw.get("source_digest"), f"passages[{idx}].source_digest") if raw.get("source_digest") is not None else None
    pn = _require_strict_int(raw.get("page_number"), f"passages[{idx}].page_number", lo=1, hi=MAX_PAGES_CEILING)
    bb = _normalize_bbox(raw.get("bbox"), f"passages[{idx}].bbox", max_dim=max_dim)
    text = raw.get("text")
    if text is not None and (not isinstance(text, str) or len(text.encode("utf-8")) > MAX_TEXT_BYTES):
        raise SpatialProvenanceFailure("type_error", f"passages[{idx}].text must be a bounded str or null")
    tdig = _check_sha256_ref(raw.get("text_digest"), f"passages[{idx}].text_digest") if raw.get("text_digest") is not None else None
    meth = raw.get("extraction_method")
    if meth is not None and (not isinstance(meth, str) or meth not in EXTRACTION_METHODS):
        raise SpatialProvenanceFailure("invalid_extraction_method", f"passages[{idx}].extraction_method invalid")
    dm = raw.get("declared_method")
    if dm is not None and (not isinstance(dm, str) or dm not in EXTRACTION_METHODS):
        raise SpatialProvenanceFailure("invalid_extraction_method", f"passages[{idx}].declared_method invalid")
    osig = _require_strict_bool(raw.get("ocr_signal", False), f"passages[{idx}].ocr_signal")
    conf = _normalize_conf(raw.get("confidence_interval"), f"passages[{idx}].confidence_interval")
    lbl = _check_text_opt(raw.get("declared_label"), f"passages[{idx}].declared_label", max_len=128)
    norm: dict[str, Any] = {
        "schema": PASSAGE_SCHEMA,
        "passage_id": pid,
        "source_digest": sdig,
        "page_number": pn,
        "bbox": bb,
        "text": text,
        "text_digest": tdig,
        "extraction_method": meth,
        "declared_method": dm,
        "ocr_signal": osig,
        "confidence_interval": conf,
        "declared_label": lbl,
    }
    seal = raw.get("passage_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _PASSAGE_SEAL_RX.match(seal):
            raise SpatialProvenanceFailure("invalid_passage_seal", f"passages[{idx}].passage_seal malformed")
        if compute_passage_seal(norm) != seal:
            raise SpatialProvenanceFailure("forged_passage_seal", f"passages[{idx}].passage_seal mismatch")
        seal_ok = True
    norm["passage_seal"] = seal
    return norm, seal_ok


def _bbox_close(a: Mapping[str, float], b: Mapping[str, float], tol: float) -> bool:
    return all(abs(float(a[k]) - float(b[k])) <= tol for k in ("x0", "y0", "x1", "y1"))


def _bbox_in_page(bbox: Mapping[str, float], page: Mapping[str, Any]) -> bool:
    if bbox["x0"] < 0 or bbox["y0"] < 0:
        return False
    if bbox["x1"] <= bbox["x0"] or bbox["y1"] <= bbox["y0"]:
        return False
    return bbox["x1"] <= page["width"] and bbox["y1"] <= page["height"]


def evaluate_spatial_provenance(
    *,
    run_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-gov-1",
    as_of_utc: str | None = None,
    source_document: Mapping[str, Any] | None = None,
    passages: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate spatial-provenance extraction and re-location strictly from inert JSON records."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf: str | None = None
    if surface is not None:
        eff_surf = _check_clean_id(surface, "surface")
        if eff_surf not in VALID_SURFACES:
            raise SpatialProvenanceFailure("unsupported_surface", f"Unsupported surface {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    reasons: list[str] = []
    contradictions: list[str] = []

    norm_doc: dict[str, Any] | None = None
    doc_seal_ok = False
    if source_document is not None:
        norm_doc, doc_seal_ok = _normalize_document_raw(
            source_document, max_pages=eff_policy["max_pages"], max_dim=eff_policy["max_page_dim"]
        )

    eff_lbl = eff_lbl or (norm_doc.get("declared_label") if norm_doc else None)
    eff_scope = eff_scope or (norm_doc.get("declared_scope") if norm_doc else None)

    fleet_scope_claim = is_spatial_fleet_whole_scope(eff_scope)
    whole_doc_scope_claim = is_whole_document_scope(eff_scope)
    if fleet_scope_claim:
        contradictions.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    doc_fmt = norm_doc.get("format") if norm_doc else None
    format_supported = bool(doc_fmt in SUPPORTED_FORMATS)
    if norm_doc is not None and doc_fmt is not None and not format_supported:
        reasons.append(f"unsupported_format:{doc_fmt}")
    if norm_doc is not None and not doc_seal_ok:
        reasons.append("unsealed_source_document")

    doc_pages = norm_doc["pages"] if (norm_doc and norm_doc["pages"] is not None) else None
    pages_by_num: dict[int, dict[str, Any]] = {p["page_number"]: p for p in (doc_pages or [])}
    actual_page_count = len(doc_pages) if doc_pages is not None else 0
    declared_page_count = norm_doc.get("declared_page_count") if norm_doc else None
    page_count_mismatch = bool(
        norm_doc is not None and doc_pages is not None and declared_page_count is not None and declared_page_count != actual_page_count
    )
    if page_count_mismatch:
        reasons.append("page_count_mismatch")

    recorded_at_utc = norm_doc.get("captured_at_utc") if norm_doc else None
    is_stale = False
    if recorded_at_utc is not None and as_of_dt is not None:
        rdt = parse_iso_utc(recorded_at_utc, "source_document.captured_at_utc")
        age_s = (as_of_dt - rdt).total_seconds()
        if age_s < -MAX_FUTURE_SKEW_SECONDS:
            raise SpatialProvenanceFailure("future_timestamp", "source_document.captured_at_utc exceeds as_of_utc")
        if age_s > eff_policy["max_record_age_seconds"]:
            is_stale = True
            reasons.append("stale_record")

    # Verify document digest matches pages if supplied.
    doc_digest_mismatch = False
    if norm_doc is not None and norm_doc["source_digest"] is not None and doc_pages is not None and format_supported:
        if norm_doc["source_digest"] != compute_document_digest(doc_pages):
            doc_digest_mismatch = True
            reasons.append("source_document_digest_mismatch")

    norm_passages: list[tuple[dict[str, Any], bool]] = []
    if passages is not None:
        if not isinstance(passages, Sequence) or isinstance(passages, (str, bytes)):
            raise SpatialProvenanceFailure("type_error", "passages must be a list or null")
        if len(passages) > eff_policy["max_passages"]:
            raise SpatialProvenanceFailure("out_of_bounds", f"passages exceeds max_passages={eff_policy['max_passages']}")
        seen_pids: set[str] = set()
        for idx, p in enumerate(passages):
            np, pok = _normalize_passage_raw(p, idx, max_dim=eff_policy["max_page_dim"])
            nk = _norm_key(np["passage_id"])
            if nk in seen_pids:
                raise SpatialProvenanceFailure("duplicate_passage_id", f"Duplicate or colliding passage_id: {np['passage_id']!r}")
            seen_pids.add(nk)
            norm_passages.append((np, pok))
    # Sort canonically for shuffled-input determinism!
    norm_passages.sort(key=lambda pair: (pair[0]["page_number"], pair[0]["passage_id"]))

    seen_content_keys: set[str] = set()
    matched_span_keys: set[str] = set()
    passage_audits: list[dict[str, Any]] = []
    tol = eff_policy["bbox_tolerance"]
    min_ocr_conf = eff_policy["min_ocr_confidence"]
    min_nat_conf = eff_policy["min_native_confidence"]
    source_span_count = sum(len(p["spans"]) for p in (doc_pages or []))

    for p, p_seal_ok in norm_passages:
        pid = p["passage_id"]
        pn = p["page_number"]
        bb = p["bbox"]
        txt = p["text"]
        tdig = p["text_digest"]
        meth = p["extraction_method"]
        dm = p["declared_method"]
        osig = p["ocr_signal"]
        conf = p["confidence_interval"]
        p_reasons: list[str] = []
        p_contradictions: list[str] = []
        relocation_verified = False
        bbox_present = bb is not None

        if norm_doc is not None and not format_supported:
            status = "unsupported_format_unknown"
            p_reasons.append(f"unsupported_format:{doc_fmt}")
        elif not p_seal_ok or norm_doc is None or not doc_seal_ok or txt is None or tdig is None or meth is None or p["source_digest"] is None:
            status = "incomplete_unsealed"
            if not p_seal_ok:
                p_reasons.append("unsealed_passage")
            if norm_doc is None or not doc_seal_ok:
                p_reasons.append("missing_or_unsealed_document")
            if txt is None or tdig is None or meth is None or p["source_digest"] is None:
                p_reasons.append("missing_passage_fields")
        elif p["source_digest"] != norm_doc["source_digest"]:
            status = "relocation_mismatch"
            p_reasons.append("source_digest_mismatch")
        elif tdig != compute_text_digest(txt):
            status = "relocation_mismatch"
            p_reasons.append("text_digest_mismatch")
        elif bb is None:
            status = "missing_bbox_unknown"
            p_reasons.append("missing_bbox_provenance_unknown")
        elif pn not in pages_by_num:
            status = "relocation_mismatch"
            p_reasons.append("page_not_in_source_document")
        elif not _bbox_in_page(bb, pages_by_num[pn]):
            status = "relocation_mismatch"
            p_reasons.append("bbox_out_of_page")
        else:
            page = pages_by_num[pn]
            matched_span = next((s for s in page["spans"] if _bbox_close(s, bb, tol)), None)
            if matched_span is None:
                status = "relocation_mismatch"
                p_reasons.append("passage_not_at_coordinates")
            elif matched_span["text"] != txt:
                status = "relocation_mismatch"
                p_reasons.append("span_text_mismatch_at_coordinates")
            elif (dm == "native" or meth == "native") and (matched_span["method"] == "ocr" or osig):
                status = "relocation_mismatch"
                p_reasons.append("ocr_labelled_as_native")
                p_contradictions.append(f"ocr_labelled_as_native:{pid}")
            else:
                # Duplicate passage check (distinct passage_id, identical content/coords).
                ckey = sha256_hex(
                    canonical_json(
                        {
                            "source_digest": p["source_digest"],
                            "page_number": pn,
                            "bbox": bb,
                            "text_digest": tdig,
                        }
                    )
                )
                is_dup = ckey in seen_content_keys
                seen_content_keys.add(ckey)
                skey = sha256_hex(
                    canonical_json(
                        {
                            "page_number": pn,
                            "x0": matched_span["x0"],
                            "y0": matched_span["y0"],
                            "x1": matched_span["x1"],
                            "y1": matched_span["y1"],
                            "text": matched_span["text"],
                        }
                    )
                )
                matched_span_keys.add(skey)

                # Shape governs over declared native/clean label!
                eff_method = "ocr" if (meth == "ocr" or matched_span["method"] == "ocr" or osig) else "native"
                if dm == "native" and eff_method == "ocr":
                    p_contradictions.append(f"ocr_labelled_as_native:{pid}")
                low_conf_val = conf["low"] if conf is not None else None
                span_low_conf = matched_span["confidence_low"]
                eff_low = min(low_conf_val, span_low_conf) if low_conf_val is not None else None

                if is_dup:
                    status = "duplicate_passage_no_credit"
                    p_reasons.append("duplicate_passage_no_credit")
                    relocation_verified = True
                elif eff_method == "ocr":
                    status = "ocr_uncertain"
                    relocation_verified = True
                    p_reasons.append("ocr_extraction_uncertain")
                    if eff_low is None or eff_low < min_ocr_conf:
                        p_reasons.append("low_ocr_confidence")
                elif eff_low is None or eff_low < min_nat_conf:
                    status = "ocr_uncertain"
                    relocation_verified = True
                    p_reasons.append("low_native_confidence_flagged_uncertain")
                else:
                    status = "native_verified"
                    relocation_verified = True

        if p["declared_label"] is not None and p["declared_label"].lower() in FAVOURABLE_LABELS and status != "native_verified":
            p_contradictions.append(f"favourable_label_{p['declared_label'].lower()}_contradicts_{status}:{pid}")

        contradictions.extend(p_contradictions)
        reasons.extend(p_reasons)
        passage_audits.append(
            {
                "passage_id": pid,
                "source_digest": p["source_digest"],
                "page_number": pn,
                "bbox": bb,
                "bbox_present": bbox_present,
                "text_digest": tdig,
                "extraction_method": meth,
                "confidence_interval": conf,
                "status": status,
                "relocation_verified": relocation_verified,
                "passage_seal_present": p_seal_ok,
                "reasons": sorted(set(p_reasons)),
                "contradictions": sorted(set(p_contradictions)),
                "summarized_at_ingest": False,
                "absence_claimable": False,
            }
        )

    extracted_span_count = len(matched_span_keys)
    unextracted_span_count = max(0, source_span_count - extracted_span_count)
    span_coverage_complete = bool(
        doc_pages is not None and format_supported and source_span_count > 0 and unextracted_span_count == 0
    )
    has_unextracted_spans = bool(doc_pages is not None and format_supported and unextracted_span_count > 0)
    if has_unextracted_spans:
        reasons.append("subset_unextracted_spans")
        if whole_doc_scope_claim:
            contradictions.append("subset_presented_as_whole_document")
            reasons.append("subset_presented_as_whole_document")

    denom = {
        "passage_count": len(passage_audits),
        "distinct_verified_count": sum(1 for a in passage_audits if a["status"] == "native_verified"),
        "native_verified_count": sum(1 for a in passage_audits if a["status"] == "native_verified"),
        "ocr_uncertain_count": sum(1 for a in passage_audits if a["status"] == "ocr_uncertain"),
        "missing_bbox_count": sum(1 for a in passage_audits if a["status"] == "missing_bbox_unknown"),
        "relocation_mismatch_count": sum(1 for a in passage_audits if a["status"] == "relocation_mismatch"),
        "duplicate_count": sum(1 for a in passage_audits if a["status"] == "duplicate_passage_no_credit"),
        "unsealed_count": sum(1 for a in passage_audits if a["status"] == "incomplete_unsealed"),
        "unsupported_format_count": sum(1 for a in passage_audits if a["status"] == "unsupported_format_unknown"),
        "source_span_count": source_span_count,
        "extracted_span_count": extracted_span_count,
        "unextracted_span_count": unextracted_span_count,
        "span_coverage_complete": span_coverage_complete,
    }

    missing_top = (
        eff_rid is None
        or eff_surf is None
        or as_of_dt is None
        or norm_doc is None
        or doc_fmt is None
        or norm_doc["source_digest"] is None
        or doc_pages is None
        or passages is None
        or not doc_seal_ok
    )
    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")
    if norm_doc is None:
        reasons.append("missing_source_document")
    if passages is None:
        reasons.append("missing_passages")

    if doc_digest_mismatch or page_count_mismatch or denom["relocation_mismatch_count"] > 0:
        verdict = "blocked_relocation_mismatch"
        partial = True
        complete = False
        claim_blocked = True
    elif is_stale:
        verdict = "stale_record"
        partial = True
        complete = False
        claim_blocked = True
    elif norm_doc is not None and doc_fmt is not None and not format_supported:
        verdict = "unknown"
        partial = True
        complete = False
        claim_blocked = True
    elif missing_top or denom["unsealed_count"] > 0 or denom["missing_bbox_count"] > 0 or fleet_scope_claim:
        verdict = "incomplete"
        partial = True
        complete = False
        claim_blocked = True
    elif actual_page_count == 0 or len(passage_audits) == 0:
        verdict = "unknown"
        partial = True
        complete = False
        claim_blocked = True
        reasons.append("empty_document_or_passages")
    elif has_unextracted_spans:
        verdict = "incomplete"
        partial = True
        complete = False
        claim_blocked = True
    elif denom["ocr_uncertain_count"] > 0 or denom["duplicate_count"] > 0:
        verdict = "partial_ocr_uncertain"
        partial = True
        complete = False
        claim_blocked = True
    else:
        verdict = "completed_verified"
        partial = False
        complete = True
        claim_blocked = False

    if eff_lbl is not None and eff_lbl.lower() in FAVOURABLE_LABELS and verdict != "completed_verified":
        contradictions.append(f"favourable_label_{eff_lbl.lower()}_contradicts_{verdict}")

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="spatial_provenance",
        candidate_verdict=verdict,
        records={"source_document": source_document, "passages": passages},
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
        "document_id": norm_doc["document_id"] if norm_doc else None,
        "source_digest": norm_doc["source_digest"] if norm_doc else None,
        "format": doc_fmt,
        "format_supported": format_supported,
        "declared_page_count": declared_page_count,
        "actual_page_count": actual_page_count,
        "as_of_utc": as_of_utc,
        "recorded_at_utc": recorded_at_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "partial": partial,
        "complete": complete,
        "claim_blocked": claim_blocked,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "summarized_at_ingest": False,
        "denominator": denom,
        "passage_audits": passage_audits,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SPATIAL_PROVENANCE_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Reject unknown/missing/null keys, invalid seals, future timestamps, subset-as-fleet, and re-derive counts/verdict."""
    if not isinstance(report, Mapping):
        raise SpatialProvenanceFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise SpatialProvenanceFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise SpatialProvenanceFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise SpatialProvenanceFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["summarized_at_ingest"] is not False:
        raise SpatialProvenanceFailure("summarization_violation", "report.summarized_at_ingest must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise SpatialProvenanceFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise SpatialProvenanceFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise SpatialProvenanceFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise SpatialProvenanceFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise SpatialProvenanceFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    exp_ph = compute_policy_hash(eff_policy)
    if report["policy_hash"] != exp_ph:
        raise SpatialProvenanceFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if not isinstance(report["limitations"], list) or not report["limitations"] or not all(
        isinstance(x, str) and x.strip() for x in report["limitations"]
    ):
        raise SpatialProvenanceFailure("missing_report_fields", "report.limitations must be a non-empty list of strings")
    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise SpatialProvenanceFailure("missing_report_fields", "report.wired_surfaces must match WIRED_SURFACES")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise SpatialProvenanceFailure("missing_report_fields", "report.de_scoped_surfaces must match DE_SCOPED_SURFACES")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise SpatialProvenanceFailure("missing_report_fields", "report.unwired_surfaces_status must map de-scoped surfaces to unknown")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise SpatialProvenanceFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bf in ("partial", "complete", "claim_blocked", "format_supported", "label_contradicts_shape", "fleet_wide_verified"):
        if not isinstance(report[bf], bool):
            raise SpatialProvenanceFailure("type_error", f"report.{bf} must be a strict bool")
    if report["fleet_wide_verified"] is not False:
        raise SpatialProvenanceFailure("rederivation_mismatch", "fleet_wide_verified must be false")

    for sf in ("run_id", "surface", "fleet_id"):
        if not isinstance(report[sf], str) or not report[sf].strip():
            raise SpatialProvenanceFailure("type_error", f"report.{sf} must be a non-empty str")
    if not isinstance(report["reasons"], list) or not all(isinstance(x, str) and x.strip() for x in report["reasons"]):
        raise SpatialProvenanceFailure("type_error", "report.reasons must be a list of non-empty strings")
    if not isinstance(report["contradictions"], list) or not all(isinstance(x, str) and x.strip() for x in report["contradictions"]):
        raise SpatialProvenanceFailure("type_error", "report.contradictions must be a list of non-empty strings")

    if not _is_strict_int(report["actual_page_count"]) or report["actual_page_count"] < 0:
        raise SpatialProvenanceFailure("type_error", "report.actual_page_count must be a non-negative strict int")
    if report["declared_page_count"] is not None and (
        not _is_strict_int(report["declared_page_count"]) or report["declared_page_count"] < 0
    ):
        raise SpatialProvenanceFailure("type_error", "report.declared_page_count must be a non-negative strict int or null")

    as_of_dt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
    if report["recorded_at_utc"] is not None:
        rec_dt = parse_iso_utc(report["recorded_at_utc"], "report.recorded_at_utc")
        if as_of_dt is not None and (rec_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise SpatialProvenanceFailure("future_timestamp", "report.recorded_at_utc exceeds as_of_utc")

    if report["format_supported"] is not (report["format"] in SUPPORTED_FORMATS):
        raise SpatialProvenanceFailure("rederivation_mismatch", "format_supported disagrees with format")

    audits = report["passage_audits"]
    if not isinstance(audits, list):
        raise SpatialProvenanceFailure("type_error", "passage_audits must be a list")
    seen_pids: set[str] = set()
    for a in audits:
        if not isinstance(a, Mapping):
            raise SpatialProvenanceFailure("rederivation_mismatch", "Invalid passage_audit entry")
        if set(a.keys()) != REQUIRED_AUDIT_KEYS:
            raise SpatialProvenanceFailure("missing_report_fields", f"passage_audit keys mismatch: {sorted(set(a.keys()) ^ REQUIRED_AUDIT_KEYS)}")
        if a["absence_claimable"] is not False or a["summarized_at_ingest"] is not False:
            raise SpatialProvenanceFailure("rederivation_mismatch", "Invalid passage_audit absence/summarization flag")
        pid = a["passage_id"]
        if not isinstance(pid, str) or not pid.strip() or _norm_key(pid) in seen_pids:
            raise SpatialProvenanceFailure("rederivation_mismatch", f"Duplicate or invalid passage_audit id: {pid!r}")
        seen_pids.add(_norm_key(pid))
        if not _is_strict_int(a["page_number"]) or a["page_number"] < 1 or a["page_number"] > MAX_PAGES_CEILING:
            raise SpatialProvenanceFailure("type_error", f"passage_audit[{pid}].page_number must be a positive strict int")
        for bf in ("bbox_present", "relocation_verified", "passage_seal_present"):
            if not isinstance(a[bf], bool):
                raise SpatialProvenanceFailure("type_error", f"passage_audit[{pid}].{bf} must be a strict bool")
        if a["bbox_present"] is not (a["bbox"] is not None):
            raise SpatialProvenanceFailure("rederivation_mismatch", f"passage_audit[{pid}].bbox_present disagrees with bbox")
        if a["bbox"] is not None:
            _normalize_bbox(a["bbox"], f"passage_audit[{pid}].bbox", max_dim=eff_policy["max_page_dim"])
        if a["source_digest"] is not None:
            _check_sha256_ref(a["source_digest"], f"passage_audit[{pid}].source_digest")
        if a["text_digest"] is not None:
            _check_sha256_ref(a["text_digest"], f"passage_audit[{pid}].text_digest")
        if a["extraction_method"] is not None and a["extraction_method"] not in EXTRACTION_METHODS:
            raise SpatialProvenanceFailure("invalid_extraction_method", f"passage_audit[{pid}].extraction_method invalid")
        if a["confidence_interval"] is not None:
            _normalize_conf(a["confidence_interval"], f"passage_audit[{pid}].confidence_interval")
        if not isinstance(a["reasons"], list) or not all(isinstance(x, str) and x.strip() for x in a["reasons"]):
            raise SpatialProvenanceFailure("type_error", f"passage_audit[{pid}].reasons must be a list of strings")
        if not isinstance(a["contradictions"], list) or not all(isinstance(x, str) and x.strip() for x in a["contradictions"]):
            raise SpatialProvenanceFailure("type_error", f"passage_audit[{pid}].contradictions must be a list of strings")
        st = a["status"]
        if st not in PASSAGE_STATUSES:
            raise SpatialProvenanceFailure("rederivation_mismatch", f"Invalid passage status: {st!r}")
        if st == "native_verified":
            if (
                a["bbox_present"] is not True
                or a["relocation_verified"] is not True
                or a["bbox"] is None
                or a["passage_seal_present"] is not True
                or a["source_digest"] is None
                or a["text_digest"] is None
                or a["extraction_method"] != "native"
                or a["confidence_interval"] is None
                or a["confidence_interval"]["low"] < eff_policy["min_native_confidence"]
            ):
                raise SpatialProvenanceFailure(
                    "rederivation_mismatch",
                    f"passage_audit[{pid}] native_verified missing required non-null provenance fields",
                )

    raw_denom = report["denominator"]
    if not isinstance(raw_denom, Mapping):
        raise SpatialProvenanceFailure("type_error", "report.denominator must be an object")
    span_keys = ("source_span_count", "extracted_span_count", "unextracted_span_count", "span_coverage_complete")
    missing_span = [k for k in span_keys if k not in raw_denom]
    if missing_span:
        raise SpatialProvenanceFailure("missing_report_fields", f"denominator missing span coverage fields: {missing_span}")
    ssc = raw_denom["source_span_count"]
    esc = raw_denom["extracted_span_count"]
    usc = raw_denom["unextracted_span_count"]
    scc = raw_denom["span_coverage_complete"]
    if not (_is_strict_int(ssc) and ssc >= 0 and _is_strict_int(esc) and esc >= 0 and _is_strict_int(usc) and usc >= 0):
        raise SpatialProvenanceFailure("type_error", "denominator span counts must be non-negative strict ints")
    if not isinstance(scc, bool):
        raise SpatialProvenanceFailure("type_error", "denominator.span_coverage_complete must be a strict bool")
    if esc > ssc or usc != ssc - esc or esc > len(audits):
        raise SpatialProvenanceFailure("rederivation_mismatch", "denominator span counts inconsistent")
    exp_scc = bool(report["format_supported"] and ssc > 0 and usc == 0)
    if scc is not exp_scc:
        raise SpatialProvenanceFailure("rederivation_mismatch", "denominator.span_coverage_complete disagrees with span counts")

    exp_denom = {
        "passage_count": len(audits),
        "distinct_verified_count": sum(1 for a in audits if a["status"] == "native_verified"),
        "native_verified_count": sum(1 for a in audits if a["status"] == "native_verified"),
        "ocr_uncertain_count": sum(1 for a in audits if a["status"] == "ocr_uncertain"),
        "missing_bbox_count": sum(1 for a in audits if a["status"] == "missing_bbox_unknown"),
        "relocation_mismatch_count": sum(1 for a in audits if a["status"] == "relocation_mismatch"),
        "duplicate_count": sum(1 for a in audits if a["status"] == "duplicate_passage_no_credit"),
        "unsealed_count": sum(1 for a in audits if a["status"] == "incomplete_unsealed"),
        "unsupported_format_count": sum(1 for a in audits if a["status"] == "unsupported_format_unknown"),
        "source_span_count": ssc,
        "extracted_span_count": esc,
        "unextracted_span_count": usc,
        "span_coverage_complete": scc,
    }
    if dict(raw_denom) != exp_denom:
        raise SpatialProvenanceFailure("rederivation_mismatch", "denominator disagrees with passage_audits")

    decl_scope = report["declared_scope"]
    scope_is_fleet = is_spatial_fleet_whole_scope(decl_scope)
    scope_is_whole_doc = is_whole_document_scope(decl_scope)
    has_subset_contradiction = scope_is_fleet or any("subset_presented_as_fleet_whole" in str(c) for c in report["contradictions"])
    has_unextracted_spans = bool(report["format_supported"] and usc > 0)
    if scope_is_fleet and not any("subset_presented_as_fleet_whole" in str(c) for c in report["contradictions"]):
        raise SpatialProvenanceFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    if scope_is_whole_doc and has_unextracted_spans and not any("subset_presented_as_whole_document" in str(c) for c in report["contradictions"]):
        raise SpatialProvenanceFailure("rederivation_mismatch", "dropped subset_presented_as_whole_document contradiction")

    if verdict == "completed_verified":
        if report["partial"] is not False or report["complete"] is not True or report["claim_blocked"] is not False:
            raise SpatialProvenanceFailure("rederivation_mismatch", "completed_verified flags inconsistent")
        if not report["format_supported"] or not audits or report["actual_page_count"] == 0:
            raise SpatialProvenanceFailure("rederivation_mismatch", "completed_verified requires supported format, pages, and passages")
        if not scc or usc != 0 or ssc == 0:
            raise SpatialProvenanceFailure("rederivation_mismatch", "completed_verified cannot have unextracted source spans")
        if report["declared_page_count"] != report["actual_page_count"]:
            raise SpatialProvenanceFailure("rederivation_mismatch", "completed_verified cannot have page_count_mismatch")
        if report["as_of_utc"] is None or report["recorded_at_utc"] is None or report["source_digest"] is None or report["document_id"] is None:
            raise SpatialProvenanceFailure("missing_report_fields", "completed_verified requires non-null document_id/source_digest/timestamps")
        if report["surface"] not in VALID_SURFACES:
            raise SpatialProvenanceFailure("unsupported_surface", f"Invalid surface {report['surface']!r}")
        if has_subset_contradiction or has_unextracted_spans:
            raise SpatialProvenanceFailure("rederivation_mismatch", "subset_presented_as_fleet_whole cannot read completed_verified")
        for key in ("ocr_uncertain_count", "missing_bbox_count", "relocation_mismatch_count", "duplicate_count", "unsealed_count", "unsupported_format_count"):
            if exp_denom[key] != 0:
                raise SpatialProvenanceFailure("rederivation_mismatch", f"completed_verified cannot have {key}={exp_denom[key]}")
    else:
        if report["complete"] is not False or report["claim_blocked"] is not True:
            raise SpatialProvenanceFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot be complete or unblocked")
        if not report["reasons"]:
            raise SpatialProvenanceFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot drop reasons")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise SpatialProvenanceFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")


def verify_spatial_provenance_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    as_of_utc: str | None = None,
    source_document: Mapping[str, Any] | None = None,
    passages: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = source_document is not None or passages is not None
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise SpatialProvenanceFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_spatial_provenance(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        as_of_utc=as_of_utc,
        source_document=source_document,
        passages=passages,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise SpatialProvenanceFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed evaluation disagrees with re-derived provenance/counts/verdict from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_spatial_provenance_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before KG export."""
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise SpatialProvenanceFailure("type_error", "verify_source must be a mapping or null")
        verify_spatial_provenance_evaluation(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"spatial_provenance:{report['run_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append({"subject": subject, "predicate": predicate, "object": obj, "provenance": prov, "inferred": False})

    d = report["denominator"]
    _add(subj, "spprov_run_id", str(report["run_id"]))
    _add(subj, "spprov_surface", str(report["surface"]))
    _add(subj, "spprov_verdict", str(report["verdict"]))
    _add(subj, "spprov_partial", str(bool(report["partial"])).lower())
    _add(subj, "spprov_complete", str(bool(report["complete"])).lower())
    _add(subj, "spprov_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "spprov_format", str(report["format"]))
    _add(subj, "spprov_format_supported", str(bool(report["format_supported"])).lower())
    _add(subj, "spprov_summarized_at_ingest", "false")
    for k in (
        "passage_count",
        "distinct_verified_count",
        "native_verified_count",
        "ocr_uncertain_count",
        "missing_bbox_count",
        "relocation_mismatch_count",
        "duplicate_count",
        "unsealed_count",
        "unsupported_format_count",
        "source_span_count",
        "extracted_span_count",
        "unextracted_span_count",
    ):
        _add(subj, f"spprov_{k}", str(d[k]))
    _add(subj, "spprov_span_coverage_complete", str(bool(d["span_coverage_complete"])).lower())
    _add(subj, "spprov_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "spprov_contradiction", str(c))
    _add(subj, "spprov_export_verification", export_verification)
    _add(subj, "spprov_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_knowledge_image(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified spatial-provenance counts to ``knowledge_image`` (claim_proven=false)."""
    _verify_report_internal_consistency(report)
    d = report["denominator"]
    return {
        "schema": "spatial_provenance.knowledge_image_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "distinct_verified_count": d["distinct_verified_count"],
        "ocr_uncertain_count": d["ocr_uncertain_count"],
        "relocation_mismatch_count": d["relocation_mismatch_count"],
        "fleet_wide_verified": False,
        "claim_proven": False,
        "absence_claimable": False,
    }


def project_to_webxtract(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified format & verbatim preservation metadata to ``webxtract``."""
    _verify_report_internal_consistency(report)
    d = report["denominator"]
    return {
        "schema": "spatial_provenance.webxtract_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "format": report["format"],
        "format_supported": report["format_supported"],
        "passage_count": d["passage_count"],
        "summarized_at_ingest": False,
        "absence_claimable": False,
    }


def project_to_corpus_ingest(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified native/OCR/missing-bbox/duplicate counts to ``corpus_ingest``."""
    _verify_report_internal_consistency(report)
    d = report["denominator"]
    return {
        "schema": "spatial_provenance.corpus_ingest_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "passage_count": d["passage_count"],
        "native_verified_count": d["native_verified_count"],
        "ocr_uncertain_count": d["ocr_uncertain_count"],
        "missing_bbox_count": d["missing_bbox_count"],
        "duplicate_count": d["duplicate_count"],
        "relocation_mismatch_count": d["relocation_mismatch_count"],
        "absence_claimable": False,
    }
