"""Pure-stdlib shared whole-record binding guard for ``*_complete_verified`` verdicts.

Why one shared guard instead of per-surface patches:
Across onto #1-#8, individual surfaces repeatedly passed local checks while
leaving one record field unbound (candidate provenance -> model term -> ladder
term -> question text -> import target -> overlap term -> constraint/fact ->
CQS privatives). This module centralizes whole-record reconciliation across all
five axes so every retrofitted surface declares its record shape rather than
re-implementing ad-hoc checks:

1. **Identity**: non-degenerate, secret-free, obfuscation-free IDs/labels/IRIs/
   digests/formats; copied identity fields must equal the referenced record;
   ``label`` and ``iri`` local names must bind to the record's own identity.
2. **References**: every declared reference (single or list) must resolve
   inside the declared target inventory; ghost refs fail closed as ``unknown``.
3. **Text binding & closed-set polarity**: every declared text field is checked
   for secrets, obfuscation, degeneracy, closed-set polarity (via
   ``_compose.polarity_guard`` with ``strict_affirmed=True``), and optional
   entity/subject/object/element token binding.
4. **State consistency**: strict enum checks, strict ISO-8601 UTC timestamp
   parsing, intra-record and cross-record timestamp ordering, and ``<= as_of``.
5. **Inventory denominator**: deduped actual record IDs must equal the declared
   expected inventory set; duplicates, missing items, or extra undeclared items
   fail closed so a subset beside a complete label reads ``unknown``.

A surface calling ``guard_complete_verdict`` without a matching, passing
``RecordBindingResult`` (bound to both ``surface`` and ``input_digest``)
**cannot** emit a ``*_complete_verified`` verdict — it fails closed.

Zero third-party dependencies. Never executes input data.
"""

from __future__ import annotations

import array
import codecs
from collections import Counter, UserString
from collections.abc import Collection, Iterable, Mapping, Sequence
import collections.abc as _collections_abc
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from .polarity_guard import (
    STRICT_DISALLOWED_WORDS,
    _PLAIN_NEG_RE,
    _WORD_RE,
    analyze_closed_polarity,
    decode_declared_transfer_encoding,
    decode_obfuscated_variants,
    has_hedge_or_privative_modifier,
    is_degenerate_text,
    normalize_surface,
)
from .secret_shape_guard import (
    REDACTED_IDENTIFIER_LABEL,
    contains_identifier_label,
    redact_identifier_label,
    scan_secret_shapes,
)

GUARD_VERSION = "record_binding_guard/1"

_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_BIND_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "by", "for",
        "from", "with", "into", "as", "is", "are", "was", "were", "be", "been",
        "has", "have", "had", "does", "do", "did", "must", "each", "every",
        "all", "both", "this", "that", "these", "those", "its", "their", "it",
        "not", "no", "never", "declared", "record", "records", "model", "item",
        "items", "id", "ref", "src", "tgt", "el", "chk", "pk", "cd", "cn", "sp",
        "run", "sess", "bsk", "vom", "gcp", "rpe", "conv", "doc", "case", "sub",
        "subject", "object", "bound", "verified", "primary", "source", "sources",
        "data", "value", "values", "field", "fields", "status", "state", "kind",
        "type", "types", "class", "classes", "name", "label", "term", "terms",
        "https", "http", "example", "org", "com", "net", "onto", "schema", "ns",
        "vocab", "vocabulary", "local", "domain", "capability", "capable",
        "performing", "represented", "definition", "description", "text",
        "rationale", "note", "evidence", "provenance", "activity", "agent",
    }
)
_GENERIC_ID_PREFIXES: frozenset[str] = frozenset(
    {
        "el", "q", "a", "g", "u", "b", "c", "s", "t", "p", "r", "v", "m", "e",
        "id", "src", "tgt", "doc", "run", "sess", "bsk", "vom", "gcp", "rpe",
        "term", "cand", "pick", "span", "conc", "vocab", "bor", "coin", "ov",
        "sr", "dr", "rel", "prop", "con", "inst", "prv", "chk", "syn", "ans",
        "gap", "unk", "bud", "cls", "elem", "map", "ev", "st", "tt", "sv", "tv",
        "pl", "cc", "cf", "mf", "card", "mc", "bnd", "act", "ag", "vt", "lt",
        "ed", "ret", "tc", "conv", "loss", "rt", "fd", "node", "fmt", "case",
        "subj", "obj", "ref", "imp", "rej", "role", "dig", "ver", "conflict",
        "edge", "audit", "rule", "check", "fact", "place", "cardin", "merge",
        "boundary", "action", "constraint", "provenance", "activity", "agent",
    }
)

# All *_complete_verified surfaces in _compose are now retrofitted through the
# shared record-binding guard. Retained as an empty tuple for backwards imports.
UNRETROFITTED_DESCOPED_SURFACES: tuple[str, ...] = ()


@dataclass(frozen=True)
class RefFieldSpec:
    """Declares a reference field resolving into one or more declared collections."""

    field: str
    target_collection: str
    required: bool = False
    is_list: bool = False
    allow_null: bool = True
    alt_target_collections: tuple[str, ...] = ()
    iri_alias_field: str | None = None


@dataclass(frozen=True)
class IdentityMatchSpec:
    """Requires ``record[self_field]`` to equal ``target[target_field]`` verbatim."""

    self_field: str
    ref_field: str
    target_collection: str
    target_field: str
    required: bool = False
    normalize_case_ws: bool = False


@dataclass(frozen=True)
class TextFieldSpec:
    """Declares polarity and binding policy for a text field."""

    field: str
    # "strict_affirmed" | "question_strict" | "descriptive_bound"
    mode: str = "strict_affirmed"
    bind_ref_fields: tuple[str, ...] = ()
    bind_self_fields: tuple[str, ...] = ()
    extra_allowed_terms: tuple[str, ...] = ()
    allow_empty: bool = False
    # If set, closed-set polarity check activates only when record[cond_field] in cond_values.
    active_when: tuple[str, frozenset[str]] | None = None
    # Optional extra closed tokens allowed only when record[cond_field] in cond_values
    # (never bypasses STRICT_DISALLOWED_WORDS except explicitly listed structural tokens).
    allow_question_mark: bool = False
    skip_when_class_neg: tuple[str, frozenset[str]] | None = None


@dataclass(frozen=True)
class StateEnumSpec:
    """Declares allowed values for a state/lifecycle/status field."""

    field: str
    allowed: frozenset[str]
    required: bool = False


@dataclass(frozen=True)
class TimeOrderSpec:
    """Requires ``earlier_field <= later_field`` (strict ISO-8601 UTC)."""

    earlier_field: str
    later_field: str
    strict: bool = False


@dataclass(frozen=True)
class RefTimeOrderSpec:
    """Requires ``record[self_ts]`` ordered against ``target[target_ts]``."""

    self_ts: str
    ref_field: str
    target_collection: str
    target_ts: str
    # "ge" means self_ts >= target_ts; "le" means self_ts <= target_ts
    op: str = "ge"


@dataclass(frozen=True)
class RecordShapeSpec:
    """Declarative shape of one record collection inside a surface."""

    collection: str
    id_field: str
    identity_fields: tuple[str, ...] = ()
    optional_identity_fields: tuple[str, ...] = ()
    label_field: str | None = None
    iri_field: str | None = None
    definition_field: str | None = None
    ref_fields: tuple[RefFieldSpec, ...] = ()
    identity_matches: tuple[IdentityMatchSpec, ...] = ()
    text_fields: tuple[TextFieldSpec, ...] = ()
    state_enums: tuple[StateEnumSpec, ...] = ()
    timestamp_fields: tuple[str, ...] = ()
    time_orders: tuple[TimeOrderSpec, ...] = ()
    ref_time_orders: tuple[RefTimeOrderSpec, ...] = ()
    expected_inventory_field: str | None = None
    is_singleton: bool = False
    # Optional collection-level filter: only enforce strict record checks when matched.
    active_when: tuple[str, frozenset[str]] | None = None
    check_label_iri_binding: bool = True
    label_anchor_fields: tuple[str, ...] = ()
    closed_fields: bool = False
    allowed_extra_fields: frozenset[str] = field(default_factory=frozenset)
    descriptive_fields: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class SurfaceBindingContract:
    """Declarative whole-record binding contract registered by one surface."""

    surface: str
    complete_verdicts: frozenset[str]
    collections: tuple[RecordShapeSpec, ...]
    inventory_key: str = "inventory"
    require_inventory: bool = True
    require_non_empty_collections: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecordBindingFinding:
    axis: str  # identity | reference | text_binding | polarity | state | inventory | contract
    severity: str  # block | unknown
    collection: str
    record_id: str
    field: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {
            "axis": self.axis,
            "severity": self.severity,
            "collection": self.collection,
            "record_id": self.record_id,
            "field": self.field,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class RecordBindingResult:
    surface: str
    input_digest: str
    guard_version: str
    ok: bool
    has_block: bool
    has_unknown: bool
    findings: tuple[RecordBindingFinding, ...] = field(default_factory=tuple)
    checked_counts: dict[str, int] = field(default_factory=dict)
    declared_counts: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "surface": self.surface,
            "guard_version": self.guard_version,
            "input_digest": self.input_digest,
            "ok": self.ok,
            "has_block": self.has_block,
            "has_unknown": self.has_unknown,
            "finding_count": len(self.findings),
            "findings": [f.as_dict() for f in self.findings],
            "checked_counts": dict(self.checked_counts),
            "declared_counts": dict(self.declared_counts),
        }


def _is_bytes_like(val: Any) -> bool:
    """Shape-driven check for bytes, bytearray, memoryview, array.array, and buffer-protocol objects."""
    if isinstance(val, (bytes, bytearray, memoryview, array.array)):
        return True
    if val is None or isinstance(val, (bool, int, float, str, UserString, Mapping, Collection)):
        return False
    buf_abc = getattr(_collections_abc, "Buffer", None)
    if buf_abc is not None and isinstance(val, buf_abc):
        return True
    try:
        mv = memoryview(val)
        mv.release()
        return True
    except TypeError:
        return False
    except (BufferError, ValueError):
        # Released/locked buffer-like object still qualifies so caller fails closed.
        return True


def _extract_bytes_raw(val: Any) -> tuple[bytes | None, str | None]:
    """Return ``(raw_bytes, error_reason)`` for any bytes-like/buffer object."""
    if isinstance(val, (bytes, bytearray)):
        return bytes(val), None
    try:
        mv = memoryview(val)
        try:
            return mv.tobytes(), None
        finally:
            if not isinstance(val, memoryview):
                mv.release()
    except (BufferError, TypeError, ValueError):
        return None, "unreadable_bytes_like"


def _canonicalize_for_digest(val: Any, _active: frozenset[int] = frozenset()) -> Any:
    """Recursively canonicalize mappings, sets, multisets, strings, bytes-like, and collections."""
    if val is None or type(val) in (bool, int, float):
        return val
    if isinstance(val, (str, UserString)):
        return str(val)
    if _is_bytes_like(val):
        raw, err = _extract_bytes_raw(val)
        if err is not None or raw is None:
            return {"__bytes_error__": err or "unreadable_bytes_like", "type": type(val).__name__}
        return {"__bytes__": hashlib.sha256(raw).hexdigest(), "type": type(val).__name__}
    if isinstance(val, Mapping):
        vid = id(val)
        if vid in _active:
            raise ValueError("cyclic container")
        nxt = _active | {vid}
        pairs = []
        for k, v in val.items():
            ck = _canonicalize_for_digest(k, nxt)
            cv = _canonicalize_for_digest(v, nxt)
            pairs.append((json.dumps(ck, sort_keys=True, separators=(",", ":"), default=str), cv))
        pairs.sort(key=lambda item: item[0])
        return {"__map__": pairs}
    if isinstance(val, Collection):
        vid = id(val)
        if vid in _active:
            raise ValueError("cyclic container")
        nxt = _active | {vid}
        elems = [_canonicalize_for_digest(x, nxt) for x in val]
        if isinstance(val, Sequence):
            return elems
        elems_json = sorted(
            json.dumps(e, sort_keys=True, separators=(",", ":"), default=str) for e in elems
        )
        return {"__unordered__": type(val).__name__, "items": elems_json}
    if isinstance(val, Iterable):
        return {"__unmaterialized__": type(val).__name__}
    return {"__unknown_type__": type(val).__qualname__, "repr": repr(val)[:64]}


def canonical_input_digest(payload: Mapping[str, Any]) -> str:
    """Compute canonical ``sha256:<hex>`` digest binding a guard result to its input."""
    canon = _canonicalize_for_digest(payload)
    raw = json.dumps(canon, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _parse_iso_utc(raw: Any) -> datetime | None:
    if type(raw) is not str:
        return None
    s = raw.strip()
    if not _ISO_UTC_RE.match(s):
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _norm_id(raw: Any) -> str:
    if type(raw) is not str:
        return ""
    return raw.strip()


_COMPOUND_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]+(?:\+[A-Za-z0-9_.\-]+)+$")


def _is_degenerate_identity(val: str) -> bool:
    s = val.strip()
    if _COMPOUND_KEY_RE.match(s):
        parts = s.split("+")
        if len(parts) != len(set(parts)):
            return True
        return any(is_degenerate_text(p.replace("_", " ")) for p in parts)
    return is_degenerate_text(val)


_URL_SCHEME_RE = re.compile(r"^(?:https?|urn):", re.IGNORECASE)
_EXPLICIT_ESC_RE = re.compile(r"(?:%[0-9a-fA-F]{2}|\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}|&#(?:x[0-9a-fA-F]+|\d+);|&[a-zA-Z]{2,8};)")


_PLAIN_ASCII_ID_RE = re.compile(r"^\$?[A-Za-z0-9._:/+\-\[\]]+$")


def _check_identity_obfuscation(val: str) -> bool:
    """Return True if an identity/IRI string contains unknown obfuscation."""
    if any(ord(ch) > 127 for ch in val):
        return True
    s = val.strip()
    if _EXPLICIT_ESC_RE.search(s):
        return True
    if _URL_SCHEME_RE.match(s):
        return False
    # Benign ASCII slugs, file paths (landing/case_a/batch_01.jsonl), and compound
    # key expressions (subject_id+event_id) are never base64-obfuscated payloads.
    if _PLAIN_ASCII_ID_RE.match(s) and ("_" in s or "/" in s or "+" in s or "." in s or "-" in s):
        return False
    _, _, unk_enc = decode_obfuscated_variants(val)
    return unk_enc


def _target_has_id(id_maps: dict[str, dict[str, Mapping[str, Any]]], rspec: RefFieldSpec, ref_id: str) -> bool:
    if ref_id in id_maps.get(rspec.target_collection, {}):
        return True
    if any(ref_id in id_maps.get(alt, {}) for alt in rspec.alt_target_collections):
        return True
    if rspec.iri_alias_field:
        ref_norm = ref_id.strip().lower()
        for col in (rspec.target_collection, *rspec.alt_target_collections):
            for rec in id_maps.get(col, {}).values():
                av = rec.get(rspec.iri_alias_field)
                if type(av) is str and av.strip().lower() == ref_norm:
                    return True
    return False


def _norm_token(tok: str) -> str:
    t = tok.lower().strip("'-_")
    if len(t) > 6 and t.endswith("ation"):
        return t[:-5]
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith("ing"):
        return t[:-3]
    if len(t) > 3 and t.endswith("ed"):
        return t[:-2]
    if len(t) > 3 and t.endswith("es"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def _split_camel_and_words(text: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    norm = normalize_surface(spaced)
    raw_toks = re.findall(r"[a-z0-9]+", norm)
    out: set[str] = set()
    for t in raw_toks:
        if len(t) <= 1 or t.isdigit():
            continue
        if t in _BIND_STOPWORDS or t in _GENERIC_ID_PREFIXES:
            continue
        out.add(_norm_token(t))
        out.add(t)
    return out


_IRI_NOISE: frozenset[str] = frozenset({"http", "https", "urn", "org", "com", "net", "www", "example", "onto", "schema", "ns"})


def _raw_identity_tokens(text: str) -> set[str]:
    """Tokenize an identity string (label/ID/IRI local name) without dropping domain nouns like 'subject' or 'entity'."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    norm = normalize_surface(spaced)
    out: set[str] = set()
    for t in re.findall(r"[a-z0-9]+", norm):
        if len(t) <= 1 or t.isdigit() or t in _IRI_NOISE:
            continue
        out.add(_norm_token(t))
        out.add(t)
    return out


def _iri_local_name(iri: str) -> str:
    s = iri.strip().rstrip("/#")
    if "#" in s:
        return s.rsplit("#", 1)[-1]
    if "/" in s:
        return s.rsplit("/", 1)[-1]
    if ":" in s:
        return s.rsplit(":", 1)[-1]
    return s


def _record_identity_tokens(rec: Mapping[str, Any], *, fields: Sequence[str]) -> set[str]:
    toks: set[str] = set()
    for fld in fields:
        val = rec.get(fld)
        if type(val) is str and val.strip():
            if "://" in val or val.startswith("urn:"):
                toks.update(_split_camel_and_words(_iri_local_name(val)))
            else:
                toks.update(_split_camel_and_words(val))
        elif isinstance(val, (list, tuple)):
            for item in val:
                if type(item) is str and item.strip():
                    toks.update(_split_camel_and_words(item))
    return toks


def _extract_collection(records: Mapping[str, Any], spec: RecordShapeSpec) -> tuple[list[Mapping[str, Any]], bool]:
    raw = records.get(spec.collection)
    if raw is None:
        return [], False
    if spec.is_singleton:
        if isinstance(raw, Mapping):
            return [raw], True
        return [], False
    if isinstance(raw, (list, tuple)):
        return [r for r in raw if isinstance(r, Mapping)], True
    return [], False


def _matches_active_when(rec: Mapping[str, Any], cond: tuple[str, frozenset[str]] | None) -> bool:
    if cond is None:
        return True
    fld, vals = cond
    v = rec.get(fld)
    if type(v) is not str:
        return False
    return v.strip().lower() in vals


def _record_all_label_tokens(rec: Mapping[str, Any], spec: RecordShapeSpec | None) -> set[str]:
    toks: set[str] = set()
    if spec is None:
        return toks
    for fld in (spec.id_field, spec.label_field, spec.iri_field, spec.definition_field):
        if not fld:
            continue
        val = rec.get(fld)
        if type(val) is str and val.strip():
            if fld == spec.iri_field:
                toks.update(_split_camel_and_words(_iri_local_name(val)))
            else:
                toks.update(_split_camel_and_words(val))
    return toks


def _record_label_raw_words(rec: Mapping[str, Any], spec: RecordShapeSpec | None) -> list[str]:
    out: list[str] = []
    if spec is None:
        return out
    for fld in (spec.label_field, spec.id_field):
        if not fld:
            continue
        val = rec.get(fld)
        if type(val) is str and val.strip():
            out.append(val)
    return out


_CLOSED_LABEL_SLUG_TOKENS: tuple[str, ...] = (
    "all", "steps", "ingest", "complete", "datasets", "sources", "records",
    "fleet", "wide", "bounded", "case", "subject", "consumption", "validated",
    "raw", "gold", "silver", "bronze", "verified", "clean", "tier", "scope",
    "ledger", "audit", "report", "summary", "full", "transform", "aggregate",
    "validate", "extract", "load", "stage", "curated", "primary", "secondary",
    "resolved", "active", "exported", "federated", "union", "retracted",
    "backfilled", "checked", "portal", "hub", "model", "gateway", "policy",
)


_EVIDENCE_BY_LABEL_RE = re.compile(
    r"\b(?:by\s+(?:label|alias|assertion|claim|declaration|assumption|fiat|default|proxy|convention|name|title|tag)"
    r"|self\s+(?:declared|certified|attested|approved|verified|passed|validated|cleared)"
    r"|label\s+(?:only|alone|based)|asserted\s+only|assumed\s+only|declared\s+(?:only|done|clean|complete|pass|passed|valid|ok|safe))\b",
    re.IGNORECASE,
)


def _check_declared_label_strict(
    raw_txt: str,
    *,
    allow_slug_id: bool = False,
    extra_allowed_tokens: tuple[str, ...] = (),
) -> tuple[str, str] | None:
    """Closed-set polarity + identifier + degenerate check for labels. Returns ``(severity, reason)`` or None."""
    if contains_identifier_label(raw_txt):
        return ("block", "identifier_shaped_label")
    if scan_secret_shapes(raw_txt):
        return ("block", "secret_shape_in_label")
    if is_degenerate_text(raw_txt):
        return ("block", "degenerate_label")
    decoded_parts, enc_detected, unk_enc = decode_obfuscated_variants(raw_txt)
    if unk_enc:
        return ("unknown", "obfuscated_label_unknown")
    for cand in [raw_txt] + decoded_parts:
        if scan_secret_shapes(cand):
            return ("block", "secret_shape_in_label")
        if is_degenerate_text(cand):
            return ("block", "degenerate_label")
        norm_cand = normalize_surface(cand)
        if _PLAIN_NEG_RE.search(norm_cand):
            return ("block", "negated_label")
        if _EVIDENCE_BY_LABEL_RE.search(norm_cand.replace("_", " ").replace("-", " ")):
            return ("block", "evidence_by_label_refused")
    if enc_detected:
        return ("unknown", "encoded_label_refused")
    norm_lbl = normalize_surface(raw_txt)
    if _PLAIN_NEG_RE.search(norm_lbl):
        return ("block", "negated_label")
    is_slug = bool(re.match(r"^[a-z0-9]+(?:[_\-][a-z0-9]+)+$", raw_txt.strip().lower())) and not enc_detected
    mod_txt = raw_txt.replace("_", " ").replace("-", " ") if is_slug else raw_txt
    mod = has_hedge_or_privative_modifier(mod_txt, allow_question_mark=False)
    if mod is not None:
        return ("unknown", f"label_modifier:{mod}")
    base_extra = _CLOSED_LABEL_SLUG_TOKENS if (is_slug or allow_slug_id) else ()
    extra = base_extra + tuple(extra_allowed_tokens)
    for cand in [mod_txt] + decoded_parts:
        pol = analyze_closed_polarity(
            cand,
            role="generic",
            extra_allowed_terms=extra,
            strict_affirmed=True,
            allow_question_mark=False,
        )
        if pol.polarity == "negated":
            return ("block", f"negated_label:{pol.shape}")
        if pol.polarity == "degenerate":
            return ("block", "degenerate_label")
        if pol.polarity != "affirmed":
            return ("unknown", f"unknown_label_polarity:{pol.shape}")
    return None


_ACTOR_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:[._\-][A-Za-z0-9]+)*$")


def _check_actor_id_strict(raw_txt: str, *, allow_service_prefix: bool = False) -> tuple[str, str] | None:
    """Strict structured-ID check for actor/approver identity fields.

    Rejects multi-word prose (e.g. ``Quantum Banana``), degenerate placeholders,
    secrets, identifier shapes (emails/IPs/paths), obfuscation, and negated,
    hedged, or privative tokens.
    """
    s = raw_txt.strip()
    if not s:
        return ("block", "empty_actor_id")
    if contains_identifier_label(s):
        # Benign service-owner names like ``svc-mcp`` are allowed ONLY for owner_label
        # when they are simple ``svc-<slug>`` tokens without secrets/IPs/paths/domains.
        if not (allow_service_prefix and re.match(r"^svc-[a-z0-9][a-z0-9\-]{0,31}$", s.lower())):
            return ("block", "identifier_shaped_actor_id")
    if scan_secret_shapes(s):
        return ("block", "secret_shape_in_actor_id")
    if _check_identity_obfuscation(s):
        return ("unknown", "obfuscated_actor_id")
    if _is_degenerate_identity(s):
        return ("block", "degenerate_actor_id")
    if not _ACTOR_ID_RE.match(s):
        return ("block", "malformed_or_unbound_actor_id")
    seg_txt = re.sub(r"[._\-]+", " ", s)
    if _PLAIN_NEG_RE.search(normalize_surface(seg_txt)):
        return ("block", "negated_actor_id")
    mod = has_hedge_or_privative_modifier(seg_txt, allow_question_mark=False)
    if mod is not None:
        return ("unknown", f"actor_id_modifier:{mod}")
    for tok in re.findall(r"[A-Za-z]+", s):
        tl = tok.lower()
        if tl in STRICT_DISALLOWED_WORDS or tl in ("fake", "bogus", "dummy", "spoof", "invalid", "untrusted", "unknown", "nobody", "anon", "anonymous"):
            return ("block", f"disallowed_actor_id_token:{tl}")
    return None


def _is_actor_id_field(field_name: str) -> bool:
    fl = field_name.lower()
    return fl in (
        "approver_id", "actor_id", "approver_label", "actor_label",
        "reviewer_id", "reviewer_label", "requester_id", "requester_label",
        "holder_id", "holder_label",
    ) or fl.endswith(("_approver_id", "_actor_id", "_approver_label", "_actor_label"))


def _is_strict_claim_label_field(field_name: str) -> bool:
    fl = field_name.lower()
    return fl in (
        "declared_label", "claimed_label", "inventory_label",
        "surface_label", "context_label", "case_label",
        "record_label", "document_label", "verdict_label",
        "scope_label", "status_label",
    )


def verify_record_bindings(
    contract: SurfaceBindingContract,
    records: Mapping[str, Any],
    *,
    inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
) -> RecordBindingResult:
    """Reconcile all five binding axes across ``contract``'s declared collections."""
    findings: list[RecordBindingFinding] = []
    checked_counts: dict[str, int] = {}
    declared_counts: dict[str, int] = {}

    if not isinstance(records, Mapping):
        findings.append(
            RecordBindingFinding("contract", "block", "_root", "_root", "_root", "records_not_mapping")
        )
        return RecordBindingResult(
            surface=contract.surface,
            input_digest=canonical_input_digest({"invalid": True}),
            guard_version=GUARD_VERSION,
            ok=False,
            has_block=True,
            has_unknown=False,
            findings=tuple(findings),
        )

    inv_map = inventory if isinstance(inventory, Mapping) else (
        records.get(contract.inventory_key) if isinstance(records.get(contract.inventory_key), Mapping) else None
    )
    digest_payload: dict[str, Any] = {
        "surface": contract.surface,
        "inventory": inv_map,
        "as_of_utc": as_of_utc,
        "collections": {spec.collection: records.get(spec.collection) for spec in contract.collections},
    }
    input_digest = canonical_input_digest(digest_payload)

    as_of_dt = _parse_iso_utc(as_of_utc) if as_of_utc is not None else None
    if as_of_utc is not None and as_of_dt is None:
        findings.append(
            RecordBindingFinding("state", "block", "_root", "_root", "as_of_utc", "invalid_as_of_timestamp")
        )

    if contract.require_inventory and inv_map is None:
        findings.append(
            RecordBindingFinding("inventory", "unknown", "_inventory", "_inventory", contract.inventory_key, "missing_inventory")
        )

    if isinstance(inv_map, Mapping):
        inv_lbl = inv_map.get("inventory_label")
        if inv_lbl is not None:
            if type(inv_lbl) is not str or not inv_lbl.strip():
                findings.append(
                    RecordBindingFinding("identity", "block", "_inventory", "_inventory", "inventory_label", "invalid_inventory_label")
                )
            else:
                ilbl_err = _check_declared_label_strict(inv_lbl.strip())
                if ilbl_err is not None:
                    sev, rsn = ilbl_err
                    axis = "identity" if rsn in ("identifier_shaped_label", "secret_shape_in_label", "degenerate_label") else "polarity"
                    findings.append(RecordBindingFinding(axis, sev, "_inventory", "_inventory", "inventory_label", rsn))

    _declared_approvers: set[str] | None = None
    _declared_actors: set[str] | None = None
    if isinstance(inv_map, Mapping):
        if isinstance(inv_map.get("expected_approver_ids"), (list, tuple)):
            _declared_approvers = {x.strip() for x in inv_map["expected_approver_ids"] if type(x) is str and x.strip()}
        if isinstance(inv_map.get("expected_actor_ids"), (list, tuple)):
            _declared_actors = {x.strip() for x in inv_map["expected_actor_ids"] if type(x) is str and x.strip()}

    spec_by_col: dict[str, RecordShapeSpec] = {s.collection: s for s in contract.collections}
    id_maps: dict[str, dict[str, Mapping[str, Any]]] = {}
    raw_collections: dict[str, list[Mapping[str, Any]]] = {}

    # Pass 1: extract collections, build ID maps, check duplicates & inventory denominators.
    for spec in contract.collections:
        items, present = _extract_collection(records, spec)
        raw_collections[spec.collection] = items
        if not present and spec.collection in contract.require_non_empty_collections:
            findings.append(
                RecordBindingFinding("inventory", "unknown", spec.collection, "_collection", spec.collection, "missing_collection")
            )
        col_map: dict[str, Mapping[str, Any]] = {}
        for idx, rec in enumerate(items):
            rid = _norm_id(rec.get(spec.id_field))
            if not rid or is_degenerate_text(rid):
                findings.append(
                    RecordBindingFinding("identity", "block", spec.collection, f"idx:{idx}", spec.id_field, "missing_or_degenerate_id")
                )
                continue
            if scan_secret_shapes(rid):
                findings.append(
                    RecordBindingFinding("identity", "block", spec.collection, rid, spec.id_field, "secret_shape_in_id")
                )
            if rid in col_map:
                findings.append(
                    RecordBindingFinding("inventory", "block", spec.collection, rid, spec.id_field, "duplicate_record_id")
                )
                continue
            col_map[rid] = rec
        id_maps[spec.collection] = col_map
        checked_counts[spec.collection] = len(col_map)
        if spec.collection in contract.require_non_empty_collections and len(col_map) == 0:
            findings.append(
                RecordBindingFinding("inventory", "unknown", spec.collection, "_collection", spec.collection, "empty_required_collection")
            )
        if spec.expected_inventory_field and inv_map is not None:
            exp_raw = inv_map.get(spec.expected_inventory_field)
            if spec.is_singleton:
                if type(exp_raw) is str and exp_raw.strip():
                    exp_set = {exp_raw.strip()}
                    declared_counts[spec.collection] = 1
                    actual_set = set(col_map.keys())
                    if actual_set != exp_set:
                        findings.append(
                            RecordBindingFinding("inventory", "unknown", spec.collection, "_inventory", spec.expected_inventory_field, "singleton_inventory_mismatch")
                        )
                elif spec.expected_inventory_field in inv_map:
                    findings.append(
                        RecordBindingFinding("inventory", "unknown", spec.collection, "_inventory", spec.expected_inventory_field, "invalid_expected_inventory_field")
                    )
            else:
                if isinstance(exp_raw, (list, tuple)):
                    clean_exp = [x.strip() for x in exp_raw if type(x) is str and x.strip()]
                    if len(clean_exp) != len(exp_raw):
                        findings.append(
                            RecordBindingFinding("inventory", "unknown", spec.collection, "_inventory", spec.expected_inventory_field, "malformed_expected_inventory_entry")
                        )
                    if len(set(clean_exp)) != len(clean_exp):
                        findings.append(
                            RecordBindingFinding("inventory", "block", spec.collection, "_inventory", spec.expected_inventory_field, "duplicate_expected_inventory_id")
                        )
                    exp_set = set(clean_exp)
                    declared_counts[spec.collection] = len(exp_set)
                    actual_set = set(col_map.keys())
                    if actual_set != exp_set:
                        reason = "inventory_subset_mismatch" if actual_set < exp_set else "inventory_denominator_mismatch"
                        findings.append(
                            RecordBindingFinding("inventory", "unknown", spec.collection, "_inventory", spec.expected_inventory_field, reason)
                        )
                elif spec.expected_inventory_field in inv_map and exp_raw is not None:
                    findings.append(
                        RecordBindingFinding("inventory", "unknown", spec.collection, "_inventory", spec.expected_inventory_field, "invalid_expected_inventory_type")
                    )

    # Pass 2: validate all 5 axes per record.
    for spec in contract.collections:
        col_map = id_maps[spec.collection]
        for rid, rec in col_map.items():
            if not _matches_active_when(rec, spec.active_when):
                continue

            # Axis 1: Identity fields
            for idf in spec.identity_fields:
                if idf not in rec or rec[idf] is None:
                    findings.append(
                        RecordBindingFinding("identity", "unknown", spec.collection, rid, idf, "missing_identity_field")
                    )
                    continue
                val = rec[idf]
                if type(val) is not str or not val.strip():
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "invalid_identity_field_type_or_empty")
                    )
                    continue
                if scan_secret_shapes(val):
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "secret_shape_in_identity")
                    )
                    continue
                if _check_identity_obfuscation(val):
                    findings.append(
                        RecordBindingFinding("identity", "unknown", spec.collection, rid, idf, "obfuscated_identity_field")
                    )
                    continue
                if _is_degenerate_identity(val):
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "degenerate_identity_field")
                    )
                elif idf in ("declared_label", "claimed_label") and contains_identifier_label(val):
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "identifier_shaped_label")
                    )
                elif _is_actor_id_field(idf):
                    a_err = _check_actor_id_strict(val)
                    if a_err is not None:
                        findings.append(RecordBindingFinding("identity", a_err[0], spec.collection, rid, idf, a_err[1]))
                    elif "approver" in idf.lower() and _declared_approvers is not None and val.strip() not in _declared_approvers:
                        findings.append(RecordBindingFinding("identity", "block", spec.collection, rid, idf, "approver_not_in_declared_inventory"))
                    elif "actor" in idf.lower() and _declared_actors is not None and val.strip() not in _declared_actors:
                        findings.append(RecordBindingFinding("identity", "block", spec.collection, rid, idf, "actor_not_in_declared_inventory"))
                elif _is_strict_claim_label_field(idf):
                    l_err = _check_declared_label_strict(val.strip())
                    if l_err is not None:
                        sev, rsn = l_err
                        axis = "identity" if rsn in ("identifier_shaped_label", "secret_shape_in_label", "degenerate_label") else "polarity"
                        findings.append(RecordBindingFinding(axis, sev, spec.collection, rid, idf, rsn))
                elif " " in val.strip() and idf not in (spec.label_field, spec.definition_field, "label", "span_text", "term", "title"):
                    other_toks: set[str] = set()
                    for ok_k, ok_v in rec.items():
                        if ok_k == idf or type(ok_k) is not str or type(ok_v) is not str or not ok_v.strip():
                            continue
                        other_toks.update(_raw_identity_tokens(ok_v))
                    val_toks = _raw_identity_tokens(val)
                    if val_toks and not (val_toks & other_toks):
                        pol = analyze_closed_polarity(val, role="generic", strict_affirmed=True, allow_question_mark=False)
                        if pol.polarity != "affirmed":
                            findings.append(
                                RecordBindingFinding("identity", "block", spec.collection, rid, idf, "identity_field_unbound")
                            )

            for idf in spec.optional_identity_fields:
                val = rec.get(idf)
                if val is None:
                    continue
                if type(val) is not str or not val.strip():
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "invalid_identity_field_type_or_empty")
                    )
                    continue
                if scan_secret_shapes(val):
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "secret_shape_in_identity")
                    )
                    continue
                if _check_identity_obfuscation(val):
                    findings.append(
                        RecordBindingFinding("identity", "unknown", spec.collection, rid, idf, "obfuscated_identity_field")
                    )
                    continue
                if _is_degenerate_identity(val):
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "degenerate_identity_field")
                    )
                elif idf in ("declared_label", "claimed_label") and contains_identifier_label(val):
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, idf, "identifier_shaped_label")
                    )
                elif _is_actor_id_field(idf):
                    a_err = _check_actor_id_strict(val)
                    if a_err is not None:
                        findings.append(RecordBindingFinding("identity", a_err[0], spec.collection, rid, idf, a_err[1]))
                    elif "approver" in idf.lower() and _declared_approvers is not None and val.strip() not in _declared_approvers:
                        findings.append(RecordBindingFinding("identity", "block", spec.collection, rid, idf, "approver_not_in_declared_inventory"))
                    elif "actor" in idf.lower() and _declared_actors is not None and val.strip() not in _declared_actors:
                        findings.append(RecordBindingFinding("identity", "block", spec.collection, rid, idf, "actor_not_in_declared_inventory"))
                elif _is_strict_claim_label_field(idf):
                    l_err = _check_declared_label_strict(val.strip())
                    if l_err is not None:
                        sev, rsn = l_err
                        axis = "identity" if rsn in ("identifier_shaped_label", "secret_shape_in_label", "degenerate_label") else "polarity"
                        findings.append(RecordBindingFinding(axis, sev, spec.collection, rid, idf, rsn))
                elif " " in val.strip() and idf not in (spec.label_field, spec.definition_field, "label", "span_text", "term", "title"):
                    other_toks: set[str] = set()
                    for ok_k, ok_v in rec.items():
                        if ok_k == idf or type(ok_k) is not str or type(ok_v) is not str or not ok_v.strip():
                            continue
                        other_toks.update(_raw_identity_tokens(ok_v))
                    val_toks = _raw_identity_tokens(val)
                    if val_toks and not (val_toks & other_toks):
                        pol = analyze_closed_polarity(val, role="generic", strict_affirmed=True, allow_question_mark=False)
                        if pol.polarity != "affirmed":
                            findings.append(
                                RecordBindingFinding("identity", "block", spec.collection, rid, idf, "identity_field_unbound")
                            )

            # Axis 1b: Label <-> IRI/ID/definition structural binding (catches substituted
            # unrelated entities such as "Quantum Banana" without any word list).
            if spec.check_label_iri_binding and spec.label_field and rec.get(spec.label_field):
                lbl = rec.get(spec.label_field)
                if type(lbl) is str and lbl.strip():
                    lbl_toks = _raw_identity_tokens(lbl)
                    id_toks = _raw_identity_tokens(rid)
                    extra_anchor: set[str] = set()
                    for af in spec.label_anchor_fields:
                        av = rec.get(af)
                        if type(av) is str and av.strip():
                            extra_anchor.update(_raw_identity_tokens(av))
                    iri_val = rec.get(spec.iri_field) if spec.iri_field else None
                    iri_toks = _raw_identity_tokens(_iri_local_name(iri_val)) if type(iri_val) is str else set()
                    anchor = id_toks | iri_toks | extra_anchor
                    if anchor and lbl_toks and not (lbl_toks & anchor):
                        def_toks = (
                            _raw_identity_tokens(rec[spec.definition_field])
                            if spec.definition_field and type(rec.get(spec.definition_field)) is str
                            else set()
                        )
                        if not (lbl_toks & def_toks):
                            findings.append(
                                RecordBindingFinding("identity", "block", spec.collection, rid, spec.label_field, "label_iri_identity_mismatch")
                            )

            # Axis 2: References
            for rspec in spec.ref_fields:
                raw_ref = rec.get(rspec.field)
                if raw_ref is None:
                    if rspec.required or not rspec.allow_null:
                        findings.append(
                            RecordBindingFinding("reference", "unknown", spec.collection, rid, rspec.field, "missing_required_reference")
                        )
                    continue
                if rspec.is_list:
                    if not isinstance(raw_ref, (list, tuple)):
                        findings.append(
                            RecordBindingFinding("reference", "block", spec.collection, rid, rspec.field, "invalid_reference_list_type")
                        )
                        continue
                    if rspec.required and not raw_ref:
                        findings.append(
                            RecordBindingFinding("reference", "unknown", spec.collection, rid, rspec.field, "empty_required_reference_list")
                        )
                        continue
                    for entry in raw_ref:
                        ref_id = _norm_id(entry)
                        if not ref_id or not _target_has_id(id_maps, rspec, ref_id):
                            findings.append(
                                RecordBindingFinding("reference", "unknown", spec.collection, rid, rspec.field, "ghost_reference")
                            )
                else:
                    ref_id = _norm_id(raw_ref)
                    if not ref_id:
                        findings.append(
                            RecordBindingFinding("reference", "unknown", spec.collection, rid, rspec.field, "empty_reference")
                        )
                    elif not _target_has_id(id_maps, rspec, ref_id):
                        findings.append(
                            RecordBindingFinding("reference", "unknown", spec.collection, rid, rspec.field, "ghost_reference")
                        )

            # Axis 1c: Copied identity fields must match referenced record verbatim.
            for mspec in spec.identity_matches:
                ref_id = _norm_id(rec.get(mspec.ref_field))
                if not ref_id:
                    if mspec.required:
                        findings.append(
                            RecordBindingFinding("identity", "unknown", spec.collection, rid, mspec.self_field, "missing_ref_for_identity_match")
                        )
                    continue
                target_rec = id_maps.get(mspec.target_collection, {}).get(ref_id)
                if target_rec is None:
                    continue  # Already reported as ghost_reference
                self_val = rec.get(mspec.self_field)
                tgt_val = target_rec.get(mspec.target_field)
                if self_val is None and not mspec.required:
                    continue
                if mspec.normalize_case_ws and type(self_val) is str and type(tgt_val) is str:
                    match = self_val.strip().lower() == tgt_val.strip().lower()
                else:
                    match = self_val == tgt_val
                if not match:
                    findings.append(
                        RecordBindingFinding("identity", "block", spec.collection, rid, mspec.self_field, "substituted_identity_mismatch")
                    )

            # Axis 3: Text binding + closed-set polarity
            for tspec in spec.text_fields:
                if not _matches_active_when(rec, tspec.active_when):
                    continue
                raw_txt = rec.get(tspec.field)
                if raw_txt is None:
                    if not tspec.allow_empty:
                        findings.append(
                            RecordBindingFinding("text_binding", "unknown", spec.collection, rid, tspec.field, "missing_text_field")
                        )
                    continue
                if type(raw_txt) is not str:
                    findings.append(
                        RecordBindingFinding("text_binding", "block", spec.collection, rid, tspec.field, "non_string_text_field")
                    )
                    continue
                if not raw_txt.strip():
                    if not tspec.allow_empty:
                        findings.append(
                            RecordBindingFinding("text_binding", "block", spec.collection, rid, tspec.field, "empty_text_field")
                        )
                    continue
                if scan_secret_shapes(raw_txt):
                    findings.append(
                        RecordBindingFinding("text_binding", "block", spec.collection, rid, tspec.field, "secret_shape_in_text")
                    )
                    continue
                decoded_parts, _, unk_enc = decode_obfuscated_variants(raw_txt)
                if unk_enc:
                    findings.append(
                        RecordBindingFinding("polarity", "unknown", spec.collection, rid, tspec.field, "obfuscated_text_unknown")
                    )
                    continue
                if is_degenerate_text(raw_txt):
                    findings.append(
                        RecordBindingFinding("text_binding", "block", spec.collection, rid, tspec.field, "degenerate_text_field")
                    )
                    continue

                # Gather bound entity tokens + raw words from referenced records and self fields.
                bound_toks: set[str] = set()
                def_bound_toks: set[str] = set()
                extra_terms: list[str] = [t for t in tspec.extra_allowed_terms if t.lower() not in STRICT_DISALLOWED_WORDS]
                for bf in tspec.bind_self_fields:
                    bound_toks.update(_record_identity_tokens(rec, fields=(bf,)))
                    val = rec.get(bf)
                    if type(val) is str and val.strip():
                        extra_terms.append(val)
                for rf in tspec.bind_ref_fields:
                    raw_r = rec.get(rf)
                    ref_ids: list[str] = []
                    if type(raw_r) is str and raw_r.strip():
                        ref_ids.append(raw_r.strip())
                    elif isinstance(raw_r, (list, tuple)):
                        ref_ids.extend(x.strip() for x in raw_r if type(x) is str and x.strip())
                    # Find matching target spec from ref_fields
                    target_col = next((rs.target_collection for rs in spec.ref_fields if rs.field == rf), None)
                    t_spec = spec_by_col.get(target_col) if target_col else None
                    t_map = id_maps.get(target_col, {}) if target_col else {}
                    for r_id in ref_ids:
                        t_rec = t_map.get(r_id)
                        if t_rec is not None:
                            bound_toks.update(_record_all_label_tokens(t_rec, t_spec))
                            if t_spec and t_spec.definition_field and type(t_rec.get(t_spec.definition_field)) is str:
                                def_bound_toks.update(
                                    _norm_token(w)
                                    for w in re.findall(r"[a-z0-9]+", normalize_surface(t_rec[t_spec.definition_field]))
                                    if len(w) > 3 and w not in {"that", "this", "with", "from", "into", "each", "both", "their", "them"}
                                )
                            extra_terms.extend(_record_label_raw_words(t_rec, t_spec))

                # Allow record-scoped structural negative-question tokens ONLY when explicitly
                # declared (never permits privative verbs like orphaned/stranded/isolated/separated/vetoed/cancelled).
                is_neg_class = tspec.skip_when_class_neg is not None and _matches_active_when(rec, tspec.skip_when_class_neg)
                if tspec.mode == "strict_affirmed":
                    pol = analyze_closed_polarity(
                        raw_txt,
                        role="generic",
                        extra_allowed_terms=tuple(extra_terms),
                        strict_affirmed=True,
                        allow_question_mark=tspec.allow_question_mark,
                    )
                    if pol.polarity == "negated":
                        findings.append(
                            RecordBindingFinding("polarity", "block", spec.collection, rid, tspec.field, f"negated_text:{pol.shape}")
                        )
                    elif pol.polarity == "degenerate":
                        findings.append(
                            RecordBindingFinding("polarity", "block", spec.collection, rid, tspec.field, "degenerate_text_polarity")
                        )
                    elif pol.polarity != "affirmed":
                        findings.append(
                            RecordBindingFinding("polarity", "unknown", spec.collection, rid, tspec.field, f"unknown_polarity:{pol.shape}")
                        )
                elif tspec.mode == "question_strict":
                    q_extra = tuple(extra_terms)
                    # For a declared negative competency question (e.g. checking duplicate rejection),
                    # allow ONLY the canonical rule-check words "rejected"/"reject" (never privatives!).
                    if is_neg_class:
                        q_extra = q_extra + ("rejected", "reject")
                        # Check directly against closed set minus privatives except canonical reject/rejected
                        norm_q = normalize_surface(raw_txt)
                        if _PLAIN_NEG_RE.search(norm_q):
                            findings.append(
                                RecordBindingFinding("polarity", "block", spec.collection, rid, tspec.field, "negated_question_text")
                            )
                        else:
                            q_words = [w.strip("'-") for w in _WORD_RE.findall(norm_q) if w.strip("'-")]
                            # Temporarily evaluate with canonical reject/rejected allowed only for this neg class
                            filtered = " ".join(w for w in q_words if w not in ("reject", "rejected"))
                            if filtered.strip():
                                pol = analyze_closed_polarity(
                                    filtered + ("?" if raw_txt.rstrip().endswith("?") else ""),
                                    role="question",
                                    extra_allowed_terms=tuple(extra_terms),
                                    strict_affirmed=True,
                                    allow_question_mark=True,
                                )
                                if pol.polarity != "affirmed":
                                    sev = "block" if pol.polarity in ("negated", "degenerate") else "unknown"
                                    findings.append(
                                        RecordBindingFinding("polarity", sev, spec.collection, rid, tspec.field, f"question_polarity:{pol.shape}")
                                    )
                    else:
                        pol = analyze_closed_polarity(
                            raw_txt,
                            role="question",
                            extra_allowed_terms=q_extra,
                            strict_affirmed=True,
                            allow_question_mark=True,
                        )
                        if pol.polarity == "negated":
                            findings.append(
                                RecordBindingFinding("polarity", "block", spec.collection, rid, tspec.field, f"negated_question_text:{pol.shape}")
                            )
                        elif pol.polarity == "degenerate":
                            findings.append(
                                RecordBindingFinding("polarity", "block", spec.collection, rid, tspec.field, "degenerate_question_polarity")
                            )
                        elif pol.polarity != "affirmed":
                            findings.append(
                                RecordBindingFinding("polarity", "unknown", spec.collection, rid, tspec.field, f"question_unknown_polarity:{pol.shape}")
                            )
                elif tspec.mode == "declared_label_strict":
                    lbl_err = _check_declared_label_strict(
                        raw_txt,
                        allow_slug_id=(tspec.field == "transform_id"),
                    )
                    if lbl_err is not None:
                        sev, rsn = lbl_err
                        axis = "identity" if rsn in ("identifier_shaped_label", "secret_shape_in_label", "degenerate_label") else "polarity"
                        findings.append(RecordBindingFinding(axis, sev, spec.collection, rid, tspec.field, rsn))
                elif tspec.mode == "descriptive_bound":
                    cands = [raw_txt] + decoded_parts
                    for c in cands:
                        if _PLAIN_NEG_RE.search(normalize_surface(c)):
                            findings.append(
                                RecordBindingFinding("polarity", "block", spec.collection, rid, tspec.field, "negated_descriptive_text")
                            )
                            break
                        mod = has_hedge_or_privative_modifier(c, allow_question_mark=tspec.allow_question_mark)
                        if mod is not None:
                            findings.append(
                                RecordBindingFinding("polarity", "unknown", spec.collection, rid, tspec.field, f"descriptive_modifier:{mod}")
                            )
                            break

                # Text-to-record entity binding check (when caller declared bind_ref_fields or bind_self_fields).
                if bound_toks:
                    txt_toks = _split_camel_and_words(raw_txt)
                    txt_raw_stems = {
                        _norm_token(w)
                        for w in re.findall(r"[a-z0-9]+", normalize_surface(raw_txt))
                        if len(w) > 3 and w not in {"that", "this", "with", "from", "into", "each", "both", "their", "them"}
                    }
                    if not (txt_toks & bound_toks) and len(txt_raw_stems & def_bound_toks) < 2:
                        findings.append(
                            RecordBindingFinding("text_binding", "block", spec.collection, rid, tspec.field, "text_unbound_to_declared_entities")
                        )

            # Axis 4: State consistency & timestamp ordering
            for sspec in spec.state_enums:
                val = rec.get(sspec.field)
                if val is None:
                    if sspec.required:
                        findings.append(
                            RecordBindingFinding("state", "unknown", spec.collection, rid, sspec.field, "missing_required_state")
                        )
                    continue
                if type(val) is not str or val.strip().lower() not in sspec.allowed:
                    findings.append(
                        RecordBindingFinding("state", "block", spec.collection, rid, sspec.field, "invalid_state_value")
                    )

            parsed_ts: dict[str, datetime] = {}
            for tf in spec.timestamp_fields:
                if tf not in rec or rec[tf] is None:
                    continue
                dt = _parse_iso_utc(rec[tf])
                if dt is None:
                    findings.append(
                        RecordBindingFinding("state", "block", spec.collection, rid, tf, "invalid_timestamp")
                    )
                    continue
                parsed_ts[tf] = dt
                # Future valid-time endpoints (valid_to_utc) are legitimate bitemporal facts;
                # only recording/observation timestamps must satisfy <= as_of_utc.
                if as_of_dt is not None and tf not in ("valid_to_utc", "valid_from_utc") and dt > as_of_dt:
                    findings.append(
                        RecordBindingFinding("state", "unknown", spec.collection, rid, tf, "timestamp_after_as_of")
                    )

            for to in spec.time_orders:
                e_dt = parsed_ts.get(to.earlier_field)
                l_dt = parsed_ts.get(to.later_field)
                if e_dt is None or l_dt is None:
                    continue
                if (to.strict and e_dt >= l_dt) or (not to.strict and e_dt > l_dt):
                    findings.append(
                        RecordBindingFinding("state", "block", spec.collection, rid, f"{to.earlier_field}->{to.later_field}", "timestamp_order_violation")
                    )

            for rto in spec.ref_time_orders:
                self_dt = _parse_iso_utc(rec.get(rto.self_ts))
                if self_dt is None:
                    continue
                ref_id = _norm_id(rec.get(rto.ref_field))
                target_rec = id_maps.get(rto.target_collection, {}).get(ref_id)
                if target_rec is None:
                    continue
                tgt_dt = _parse_iso_utc(target_rec.get(rto.target_ts))
                if tgt_dt is None:
                    continue
                if rto.op == "ge" and self_dt < tgt_dt:
                    findings.append(
                        RecordBindingFinding("state", "block", spec.collection, rid, rto.self_ts, "record_before_referenced_timestamp")
                    )
                elif rto.op == "le" and self_dt > tgt_dt:
                    findings.append(
                        RecordBindingFinding("state", "block", spec.collection, rid, rto.self_ts, "record_after_referenced_timestamp")
                    )

            # Axis 6: Closed-set field enforcement for declared record shapes.
            if spec.closed_fields:
                declared_keys: set[str] = {spec.id_field}
                declared_keys.update(spec.identity_fields)
                declared_keys.update(spec.optional_identity_fields)
                for fk in (spec.label_field, spec.iri_field, spec.definition_field):
                    if fk:
                        declared_keys.add(fk)
                declared_keys.update(r.field for r in spec.ref_fields)
                declared_keys.update(m.self_field for m in spec.identity_matches)
                declared_keys.update(t.field for t in spec.text_fields)
                declared_keys.update(s.field for s in spec.state_enums)
                declared_keys.update(spec.timestamp_fields)
                declared_keys.update(spec.label_anchor_fields)
                declared_keys.update(spec.allowed_extra_fields)
                declared_keys.update(spec.descriptive_fields)
                for rk in rec:
                    if type(rk) is not str:
                        continue
                    if rk not in declared_keys:
                        findings.append(
                            RecordBindingFinding("contract", "unknown", spec.collection, rid, rk, "undeclared_field")
                        )

    has_block = any(f.severity == "block" for f in findings)
    has_unknown = any(f.severity == "unknown" for f in findings)
    ok = not findings
    return RecordBindingResult(
        surface=contract.surface,
        input_digest=input_digest,
        guard_version=GUARD_VERSION,
        ok=ok,
        has_block=has_block,
        has_unknown=has_unknown,
        findings=tuple(findings),
        checked_counts=checked_counts,
        declared_counts=declared_counts,
    )


def guard_complete_verdict(
    *,
    surface: str,
    candidate_verdict: str,
    complete_verdicts: frozenset[str],
    binding_result: RecordBindingResult | None,
    expected_input_digest: str | None = None,
    unknown_verdict: str = "unknown_incomplete",
    polarity_unknown_verdict: str = "unknown_polarity",
    blocked_verdict: str | None = None,
) -> tuple[str, list[RecordBindingFinding]]:
    """Fail-closed gate: no ``*_complete_verified`` verdict may emit unguarded.

    If ``candidate_verdict`` is in ``complete_verdicts``, this requires a valid
    ``RecordBindingResult`` matching ``surface`` (and ``expected_input_digest``
    when provided) with ``ok=True``. Otherwise it demotes the verdict and
    returns the structural findings explaining why.
    """
    if candidate_verdict not in complete_verdicts:
        return candidate_verdict, list(binding_result.findings) if binding_result is not None else []

    if binding_result is None or type(binding_result) is not RecordBindingResult:
        return unknown_verdict, [
            RecordBindingFinding(
                axis="contract",
                severity="unknown",
                collection="_contract",
                record_id=surface,
                field="binding_result",
                reason="missing_record_binding_guard_result",
            )
        ]

    if binding_result.surface != surface:
        return unknown_verdict, [
            RecordBindingFinding(
                axis="contract",
                severity="block",
                collection="_contract",
                record_id=surface,
                field="surface",
                reason="record_binding_surface_mismatch",
            )
        ]

    if expected_input_digest is not None and binding_result.input_digest != expected_input_digest:
        return unknown_verdict, [
            RecordBindingFinding(
                axis="contract",
                severity="block",
                collection="_contract",
                record_id=surface,
                field="input_digest",
                reason="record_binding_digest_mismatch",
            )
        ]

    if not binding_result.ok:
        if binding_result.has_block and blocked_verdict is not None:
            return blocked_verdict, list(binding_result.findings)
        if binding_result.findings and all(f.axis == "polarity" for f in binding_result.findings):
            return polarity_unknown_verdict, list(binding_result.findings)
        return unknown_verdict, list(binding_result.findings)

    return candidate_verdict, []


# ---------------------------------------------------------------------------
# Registered contracts for Onto #1-#8 (retrofitted in Item 0)
# ---------------------------------------------------------------------------

ONTOLOGY_SURFACE_CONTRACTS: dict[str, SurfaceBindingContract] = {
    "vocabulary_elicitation": SurfaceBindingContract(
        surface="vocabulary_elicitation",
        complete_verdicts=frozenset({"elicitation_complete_verified", "complete_verified"}),
        require_non_empty_collections=("spans", "concepts", "vocabularies", "candidate_terms", "pick_records"),
        collections=(
            RecordShapeSpec(
                collection="description",
                id_field="description_id",
                is_singleton=True,
                identity_fields=("description_digest",),
                optional_identity_fields=("declared_label", "declared_scope"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_description_id",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="spans",
                id_field="span_id",
                identity_fields=("description_digest", "span_text"),
                ref_fields=(RefFieldSpec("description_id", "description", required=True),),
                identity_matches=(IdentityMatchSpec("description_digest", "description_id", "description", "description_digest", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_span_ids",
            ),
            RecordShapeSpec(
                collection="concepts",
                id_field="concept_id",
                identity_fields=("description_digest", "label"),
                ref_fields=(RefFieldSpec("span_id", "spans", required=True),),
                identity_matches=(IdentityMatchSpec("description_digest", "span_id", "spans", "description_digest", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_concept_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="vocabularies",
                id_field="vocabulary_id",
                identity_fields=("vocabulary_name",),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_vocabulary_ids",
            ),
            RecordShapeSpec(
                collection="candidate_terms",
                id_field="candidate_id",
                identity_fields=("description_digest", "surface_text", "term_id"),
                ref_fields=(
                    RefFieldSpec("span_id", "spans", required=True),
                    RefFieldSpec("concept_id", "concepts", required=True),
                    RefFieldSpec("vocabulary_id", "vocabularies", required=True),
                ),
                identity_matches=(IdentityMatchSpec("description_digest", "span_id", "spans", "description_digest", required=True),),
                text_fields=(TextFieldSpec("rationale_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_candidate_ids",
            ),
            RecordShapeSpec(
                collection="pick_records",
                id_field="pick_id",
                identity_fields=("description_digest", "term_id"),
                ref_fields=(
                    RefFieldSpec("candidate_id", "candidate_terms", required=True),
                    RefFieldSpec("concept_id", "concepts", required=True),
                    RefFieldSpec("vocabulary_id", "vocabularies", required=True),
                ),
                identity_matches=(
                    IdentityMatchSpec("description_digest", "candidate_id", "candidate_terms", "description_digest", required=True),
                    IdentityMatchSpec("term_id", "candidate_id", "candidate_terms", "term_id", required=True),
                ),
                text_fields=(TextFieldSpec("rationale_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                ref_time_orders=(RefTimeOrderSpec("recorded_at_utc", "candidate_id", "candidate_terms", "recorded_at_utc", op="ge"),),
                expected_inventory_field="expected_pick_ids",
            ),
        ),
    ),
    "reuse_audit": SurfaceBindingContract(
        surface="reuse_audit",
        complete_verdicts=frozenset({"reuse_audit_complete_verified", "complete_verified"}),
        require_non_empty_collections=("source_vocabularies", "model_terms"),
        collections=(
            RecordShapeSpec(
                collection="source_vocabularies",
                id_field="vocabulary_id",
                identity_fields=("vocabulary_name", "version"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_vocabulary_ids",
            ),
            RecordShapeSpec(
                collection="model_terms",
                id_field="model_term_id",
                identity_fields=("iri", "label"),
                label_field="label",
                iri_field="iri",
                definition_field="definition",
                text_fields=(TextFieldSpec("definition", mode="descriptive_bound"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_model_term_ids",
            ),
            RecordShapeSpec(
                collection="borrowed_terms",
                id_field="borrow_id",
                identity_fields=("source_term_id", "source_iri", "vocabulary_version"),
                ref_fields=(
                    RefFieldSpec("model_term_id", "model_terms", required=True),
                    RefFieldSpec("vocabulary_id", "source_vocabularies", required=True),
                ),
                identity_matches=(IdentityMatchSpec("vocabulary_version", "vocabulary_id", "source_vocabularies", "version", required=True),),
                text_fields=(TextFieldSpec("rationale_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_borrowed_term_ids",
            ),
        ),
    ),
    "ladder_rung_honesty": SurfaceBindingContract(
        surface="ladder_rung_honesty",
        complete_verdicts=frozenset({"ladder_rung_complete_verified", "complete_verified"}),
        require_non_empty_collections=("terms",),
        collections=(
            RecordShapeSpec(
                collection="terms",
                id_field="term_id",
                identity_fields=("iri", "label"),
                label_field="label",
                iri_field="iri",
                definition_field="definition",
                text_fields=(TextFieldSpec("definition", mode="descriptive_bound"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_term_ids",
            ),
            RecordShapeSpec(
                collection="synonyms",
                id_field="synonym_id",
                identity_fields=("synonym_label",),
                ref_fields=(RefFieldSpec("term_id", "terms", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_synonym_ids",
            ),
            RecordShapeSpec(
                collection="taxonomy_relations",
                id_field="relation_id",
                ref_fields=(
                    RefFieldSpec("subject_term_id", "terms", required=True),
                    RefFieldSpec("object_term_id", "terms", required=True),
                ),
                text_fields=(TextFieldSpec("rationale_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_relation_ids",
            ),
            RecordShapeSpec(
                collection="typed_properties",
                id_field="property_id",
                identity_fields=("name",),
                ref_fields=(RefFieldSpec("domain_term_id", "terms", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_property_ids",
            ),
            RecordShapeSpec(
                collection="constraints",
                id_field="constraint_id",
                ref_fields=(
                    RefFieldSpec(
                        "target_id",
                        "terms",
                        required=True,
                        alt_target_collections=("typed_properties", "taxonomy_relations", "instances"),
                    ),
                ),
                text_fields=(TextFieldSpec("polarity_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_constraint_ids",
            ),
            RecordShapeSpec(
                collection="instances",
                id_field="instance_id",
                identity_fields=("label",),
                ref_fields=(
                    RefFieldSpec("class_term_id", "terms", required=True),
                    RefFieldSpec("provenance_ids", "provenance_records", required=True, is_list=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_instance_ids",
            ),
            RecordShapeSpec(
                collection="provenance_records",
                id_field="provenance_id",
                identity_fields=("source_ref", "source_digest"),
                ref_fields=(RefFieldSpec("instance_id", "instances", required=True),),
                text_fields=(TextFieldSpec("note_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_provenance_ids",
            ),
            RecordShapeSpec(
                collection="guardrail_checks",
                id_field="check_id",
                ref_fields=(RefFieldSpec("constraint_id", "constraints", required=True),),
                text_fields=(TextFieldSpec("evidence_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_check_ids",
            ),
        ),
    ),
    "competency_question_session": SurfaceBindingContract(
        surface="competency_question_session",
        complete_verdicts=frozenset({"cqs_complete_verified", "session_complete_verified", "complete_verified"}),
        require_non_empty_collections=("sessions", "model_elements", "questions", "answers"),
        collections=(
            RecordShapeSpec(
                collection="sessions",
                id_field="session_id",
                ref_fields=(RefFieldSpec("question_ids", "questions", required=True, is_list=True),),
                timestamp_fields=("started_at_utc", "updated_at_utc", "recorded_at_utc"),
                time_orders=(TimeOrderSpec("started_at_utc", "updated_at_utc"),),
                expected_inventory_field="expected_session_ids",
            ),
            RecordShapeSpec(
                collection="model_elements",
                id_field="element_id",
                identity_fields=("iri", "label"),
                label_field="label",
                iri_field="iri",
                definition_field="definition",
                ref_fields=(
                    RefFieldSpec("session_id", "sessions", required=True),
                    RefFieldSpec("domain_ref", "model_elements", required=False, allow_null=True),
                    RefFieldSpec("range_ref", "model_elements", required=False, allow_null=True),
                ),
                text_fields=(TextFieldSpec("definition", mode="descriptive_bound"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_element_ids",
            ),
            RecordShapeSpec(
                collection="questions",
                id_field="question_id",
                ref_fields=(
                    RefFieldSpec("session_id", "sessions", required=True),
                    RefFieldSpec("subject_ref", "model_elements", required=False, allow_null=True),
                    RefFieldSpec("object_ref", "model_elements", required=False, allow_null=True),
                    RefFieldSpec("expected_element_ids", "model_elements", required=True, is_list=True),
                ),
                text_fields=(
                    TextFieldSpec(
                        "question_text",
                        mode="question_strict",
                        bind_ref_fields=("subject_ref", "object_ref", "expected_element_ids"),
                        allow_question_mark=True,
                        skip_when_class_neg=("question_class", frozenset({"negative"})),
                    ),
                    TextFieldSpec("polarity_text", mode="strict_affirmed"),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_question_ids",
            ),
            RecordShapeSpec(
                collection="answers",
                id_field="answer_id",
                active_when=("answer_status", frozenset({"answered"})),
                ref_fields=(
                    RefFieldSpec("session_id", "sessions", required=True),
                    RefFieldSpec("question_id", "questions", required=True),
                    RefFieldSpec("subject_ref", "model_elements", required=False, allow_null=True),
                    RefFieldSpec("object_ref", "model_elements", required=False, allow_null=True),
                    RefFieldSpec("bound_element_ids", "model_elements", required=True, is_list=True),
                ),
                text_fields=(TextFieldSpec("answer_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                ref_time_orders=(RefTimeOrderSpec("recorded_at_utc", "question_id", "questions", "recorded_at_utc", op="ge"),),
                expected_inventory_field="expected_answer_ids",
            ),
        ),
    ),
    "term_basket_import": SurfaceBindingContract(
        surface="term_basket_import",
        complete_verdicts=frozenset({"tbi_complete_verified", "import_complete_verified", "complete_verified"}),
        require_non_empty_collections=("basket_terms", "source_vocabularies"),
        collections=(
            RecordShapeSpec(
                collection="source_vocabularies",
                id_field="vocabulary_id",
                identity_fields=("vocabulary", "namespace_iri"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_vocabulary_ids",
            ),
            RecordShapeSpec(
                collection="basket_terms",
                id_field="term_id",
                identity_fields=("iri", "term", "vocabulary", "version", "definition_digest"),
                label_field="term",
                iri_field="iri",
                definition_field="definition",
                text_fields=(
                    TextFieldSpec("definition", mode="descriptive_bound"),
                    TextFieldSpec("polarity_text", mode="strict_affirmed"),
                ),
                timestamp_fields=("picked_at_utc", "recorded_at_utc"),
                expected_inventory_field="expected_term_ids",
            ),
            RecordShapeSpec(
                collection="provenance_records",
                id_field="provenance_id",
                ref_fields=(RefFieldSpec("term_id", "basket_terms", required=True),),
                text_fields=(TextFieldSpec("polarity_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_provenance_ids",
            ),
        ),
    ),
    "vocab_overlap_mapping": SurfaceBindingContract(
        surface="vocab_overlap_mapping",
        complete_verdicts=frozenset({"vom_complete_verified", "mapping_complete_verified", "complete_verified"}),
        require_non_empty_collections=("source_terms", "target_terms", "mappings"),
        collections=(
            RecordShapeSpec(
                collection="source_vocabularies",
                id_field="vocab_id",
                identity_fields=("vocabulary", "version", "namespace_iri"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_source_vocab_ids",
            ),
            RecordShapeSpec(
                collection="target_vocabularies",
                id_field="vocab_id",
                identity_fields=("vocabulary", "version", "namespace_iri"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_target_vocab_ids",
            ),
            RecordShapeSpec(
                collection="source_terms",
                id_field="term_id",
                identity_fields=("iri", "term", "vocabulary", "version"),
                label_field="term",
                iri_field="iri",
                definition_field="definition",
                ref_fields=(RefFieldSpec("vocab_id", "source_vocabularies", required=True),),
                identity_matches=(IdentityMatchSpec("version", "vocab_id", "source_vocabularies", "version", required=True),),
                text_fields=(TextFieldSpec("definition", mode="descriptive_bound"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_source_term_ids",
            ),
            RecordShapeSpec(
                collection="target_terms",
                id_field="term_id",
                identity_fields=("iri", "term", "vocabulary", "version"),
                label_field="term",
                iri_field="iri",
                definition_field="definition",
                ref_fields=(RefFieldSpec("vocab_id", "target_vocabularies", required=True),),
                identity_matches=(IdentityMatchSpec("version", "vocab_id", "target_vocabularies", "version", required=True),),
                text_fields=(TextFieldSpec("definition", mode="descriptive_bound"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_target_term_ids",
            ),
            RecordShapeSpec(
                collection="evidence_records",
                id_field="evidence_id",
                identity_fields=("evidence_digest",),
                ref_fields=(
                    RefFieldSpec("mapping_id", "mappings", required=True),
                    RefFieldSpec("source_term_id", "source_terms", required=True),
                    RefFieldSpec("target_term_id", "target_terms", required=True),
                ),
                text_fields=(TextFieldSpec("comparison_summary", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_evidence_ids",
            ),
            RecordShapeSpec(
                collection="provenance_records",
                id_field="provenance_id",
                ref_fields=(RefFieldSpec("mapping_id", "mappings", required=True),),
                text_fields=(TextFieldSpec("polarity_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_provenance_ids",
            ),
            RecordShapeSpec(
                collection="mappings",
                id_field="mapping_id",
                ref_fields=(
                    RefFieldSpec("source_term_id", "source_terms", required=True),
                    RefFieldSpec("target_term_id", "target_terms", required=True),
                    RefFieldSpec("evidence_id", "evidence_records", required=True),
                    RefFieldSpec("provenance_id", "provenance_records", required=True),
                ),
                text_fields=(TextFieldSpec("polarity_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_mapping_ids",
            ),
        ),
    ),
    "guardrail_checker_placement": SurfaceBindingContract(
        surface="guardrail_checker_placement",
        complete_verdicts=frozenset({"gcp_complete_verified", "complete_verified"}),
        require_non_empty_collections=("constraints", "placements", "closed_checks", "checked_facts", "boundaries"),
        collections=(
            RecordShapeSpec(
                collection="constraints",
                id_field="constraint_id",
                identity_fields=("label",),
                text_fields=(
                    TextFieldSpec("label", mode="strict_affirmed"),
                    TextFieldSpec("description", mode="strict_affirmed"),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_constraint_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="boundaries",
                id_field="boundary_id",
                ref_fields=(RefFieldSpec("constraint_ids", "constraints", required=False, is_list=True),),
                text_fields=(
                    TextFieldSpec(
                        "polarity_text",
                        mode="strict_affirmed",
                        active_when=("checker_status", frozenset({"declared_active"})),
                    ),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_boundary_ids",
            ),
            RecordShapeSpec(
                collection="placements",
                id_field="placement_id",
                ref_fields=(
                    RefFieldSpec("constraint_id", "constraints", required=True),
                    RefFieldSpec("boundary_id", "boundaries", required=False, allow_null=True),
                ),
                text_fields=(TextFieldSpec("polarity_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_placement_ids",
            ),
            RecordShapeSpec(
                collection="closed_checks",
                id_field="closed_check_id",
                ref_fields=(
                    RefFieldSpec("constraint_id", "constraints", required=True),
                    RefFieldSpec("checked_fact_ids", "checked_facts", required=False, is_list=True),
                ),
                text_fields=(TextFieldSpec("polarity_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_closed_check_ids",
            ),
            RecordShapeSpec(
                collection="checked_facts",
                id_field="fact_id",
                ref_fields=(
                    RefFieldSpec("constraint_id", "constraints", required=True),
                    RefFieldSpec("closed_check_id", "closed_checks", required=True),
                ),
                text_fields=(TextFieldSpec("polarity_text", mode="strict_affirmed"),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_checked_fact_ids",
            ),
        ),
    ),
    "relation_provenance_entity": SurfaceBindingContract(
        surface="relation_provenance_entity",
        complete_verdicts=frozenset({"rpe_complete_provenanced", "complete_verified"}),
        require_non_empty_collections=("terms", "sources", "agents", "activities", "provenance_records", "edges"),
        collections=(
            RecordShapeSpec(
                collection="terms",
                id_field="term_id",
                identity_fields=("iri", "label"),
                label_field="label",
                iri_field="iri",
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_term_ids",
                label_anchor_fields=("role",),
            ),
            RecordShapeSpec(
                collection="sources",
                id_field="source_id",
                identity_fields=("label", "locator"),
                label_field="label",
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_source_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="agents",
                id_field="agent_id",
                identity_fields=("label",),
                label_field="label",
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_agent_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="activities",
                id_field="activity_id",
                identity_fields=("label",),
                label_field="label",
                ref_fields=(RefFieldSpec("agent_id", "agents", required=True),),
                timestamp_fields=("performed_at_utc", "recorded_at_utc"),
                expected_inventory_field="expected_activity_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="provenance_records",
                id_field="provenance_id",
                ref_fields=(
                    RefFieldSpec("edge_id", "edges", required=True),
                    RefFieldSpec("source_id", "sources", required=True),
                    RefFieldSpec("agent_id", "agents", required=True),
                    RefFieldSpec("activity_id", "activities", required=True),
                ),
                text_fields=(
                    TextFieldSpec(
                        "polarity_text",
                        mode="strict_affirmed",
                        extra_allowed_terms=("activity", "agent", "edge"),
                    ),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_provenance_ids",
            ),
            RecordShapeSpec(
                collection="edges",
                id_field="edge_id",
                ref_fields=(
                    RefFieldSpec("subject_ref", "terms", required=True, iri_alias_field="iri"),
                    RefFieldSpec("predicate_ref", "terms", required=True, iri_alias_field="iri"),
                    RefFieldSpec("object_ref", "terms", required=True, iri_alias_field="iri"),
                    RefFieldSpec("source_id", "sources", required=True),
                    RefFieldSpec("agent_id", "agents", required=True),
                    RefFieldSpec("activity_id", "activities", required=True),
                    RefFieldSpec("provenance_id", "provenance_records", required=True),
                ),
                text_fields=(
                    TextFieldSpec(
                        "polarity_text",
                        mode="strict_affirmed",
                        extra_allowed_terms=("activity", "agent", "edge"),
                    ),
                ),
                timestamp_fields=("learned_at_utc", "valid_from_utc", "valid_to_utc", "recorded_at_utc"),
                time_orders=(TimeOrderSpec("valid_from_utc", "valid_to_utc"),),
                expected_inventory_field="expected_edge_ids",
            ),
        ),
    ),
    "conversion_loss_ledger": SurfaceBindingContract(
        surface="conversion_loss_ledger",
        complete_verdicts=frozenset({"conversion_complete_verified", "complete_verified"}),
        require_non_empty_collections=("documents", "source_formats", "target_formats", "converter_versions"),
        collections=(
            RecordShapeSpec(
                collection="source_formats",
                id_field="format_id",
                identity_fields=("format_name",),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_source_format_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="target_formats",
                id_field="format_id",
                identity_fields=("format_name",),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_target_format_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="converter_versions",
                id_field="version_id",
                identity_fields=("converter_name", "version"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_converter_version_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="documents",
                id_field="document_id",
                identity_fields=("label", "source_digest", "source_format", "target_format", "converter_version"),
                label_field="label",
                ref_fields=(
                    RefFieldSpec("source_format_id", "source_formats", required=True),
                    RefFieldSpec("target_format_id", "target_formats", required=True),
                    RefFieldSpec("converter_version_id", "converter_versions", required=True),
                ),
                identity_matches=(
                    IdentityMatchSpec("source_format", "source_format_id", "source_formats", "format_name", required=True, normalize_case_ws=True),
                    IdentityMatchSpec("target_format", "target_format_id", "target_formats", "format_name", required=True, normalize_case_ws=True),
                    IdentityMatchSpec("converter_version", "converter_version_id", "converter_versions", "version", required=True),
                ),
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        bind_self_fields=("document_id", "label"),
                        extra_allowed_terms=(
                            "conversion", "converted", "format", "formats", "node", "nodes",
                            "faithful", "lossless", "equal", "equality", "zero", "expected",
                            "unmodified", "semantically", "structurally", "converter",
                        ),
                    ),
                ),
                state_enums=(
                    StateEnumSpec("doc_status", frozenset({"converted", "failed", "partial", "blocked"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_document_ids",
            ),
            RecordShapeSpec(
                collection="nodes",
                id_field="node_id",
                identity_fields=("path", "source_digest"),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                identity_matches=(
                    IdentityMatchSpec("source_digest", "document_id", "documents", "source_digest", required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_node_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="loss_records",
                id_field="loss_id",
                ref_fields=(
                    RefFieldSpec("document_id", "documents", required=True),
                    RefFieldSpec("node_id", "nodes", required=False, allow_null=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_loss_class_ids",
                check_label_iri_binding=False,
            ),
        ),
    ),
    # -----------------------------------------------------------------------
    # Non-onto *_complete_verified surfaces (universal Item 0 retrofit)
    # -----------------------------------------------------------------------
    "anti_rationalization_ledger": SurfaceBindingContract(
        surface="anti_rationalization_ledger",
        complete_verdicts=frozenset({"complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("required_steps",),
        collections=(
            RecordShapeSpec(
                collection="excuse_registry",
                id_field="entry_id",
                identity_fields=("skill_id", "step_id", "excuse_class"),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                    TextFieldSpec("rebuttal_requirement", mode="descriptive_bound", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="required_steps",
                id_field="step_record_id",
                identity_fields=("run_id", "skill_id", "step_id"),
                optional_identity_fields=("evidence_digest", "declared_label"),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                state_enums=(
                    StateEnumSpec("status", frozenset({"completed", "skipped", "failed", "pending", "unknown"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="skip_claims",
                id_field="claim_id",
                identity_fields=("run_id", "skill_id", "step_id"),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "contradiction_resolver": SurfaceBindingContract(
        surface="contradiction_resolver",
        complete_verdicts=frozenset({"resolution_complete_verified", "complete_verified"}),
        require_inventory=False,
        collections=(
            RecordShapeSpec(
                collection="conflicts",
                id_field="conflict_id",
                identity_fields=("run_id", "page_id", "page_digest"),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="edit_proposals",
                id_field="proposal_id",
                identity_fields=("run_id", "page_id", "bound_page_digest"),
                ref_fields=(RefFieldSpec("conflict_id", "conflicts", required=True),),
                identity_matches=(
                    IdentityMatchSpec("page_id", "conflict_id", "conflicts", "page_id", required=True),
                    IdentityMatchSpec("bound_page_digest", "conflict_id", "conflicts", "page_digest", required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="approvals",
                id_field="approval_id",
                identity_fields=("run_id", "page_id", "approver_id", "approved_page_digest"),
                ref_fields=(
                    RefFieldSpec("proposal_id", "edit_proposals", required=True),
                    RefFieldSpec("conflict_id", "conflicts", required=True),
                ),
                identity_matches=(
                    IdentityMatchSpec("page_id", "conflict_id", "conflicts", "page_id", required=True),
                    IdentityMatchSpec("approved_page_digest", "conflict_id", "conflicts", "page_digest", required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                ref_time_orders=(
                    RefTimeOrderSpec("recorded_at_utc", "proposal_id", "edit_proposals", "recorded_at_utc", op="ge"),
                ),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="executions",
                id_field="execution_id",
                identity_fields=("run_id", "page_id", "pre_write_snapshot_digest", "post_edit_digest"),
                ref_fields=(
                    RefFieldSpec("conflict_id", "conflicts", required=True),
                    RefFieldSpec("proposal_id", "edit_proposals", required=True),
                    RefFieldSpec("approval_id", "approvals", required=True),
                ),
                identity_matches=(
                    IdentityMatchSpec("page_id", "conflict_id", "conflicts", "page_id", required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                ref_time_orders=(
                    RefTimeOrderSpec("recorded_at_utc", "approval_id", "approvals", "recorded_at_utc", op="ge"),
                ),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "export_eligibility_guard": SurfaceBindingContract(
        surface="export_eligibility_guard",
        complete_verdicts=frozenset({"export_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("pages",),
        collections=(
            RecordShapeSpec(
                collection="pages",
                id_field="page_id",
                identity_fields=("run_id", "content_digest"),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="format_specs",
                id_field="format_name",
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="destinations",
                id_field="destination_id",
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="bundle_entries",
                id_field="entry_id",
                ref_fields=(RefFieldSpec("page_id", "pages", required=True),),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "federated_hub_query": SurfaceBindingContract(
        surface="federated_hub_query",
        complete_verdicts=frozenset({"federated_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("catalog", "results"),
        collections=(
            RecordShapeSpec(
                collection="catalog",
                id_field="source_id",
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc", "observed_at_utc"),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="results",
                id_field="result_id",
                ref_fields=(RefFieldSpec("source_id", "catalog", required=True),),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc", "observed_at_utc"),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "ingest_scope_gate": SurfaceBindingContract(
        surface="ingest_scope_gate",
        complete_verdicts=frozenset({"ingest_scope_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("sources",),
        collections=(
            RecordShapeSpec(
                collection="sources",
                id_field="source_id",
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="derived_pages",
                id_field="page_id",
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="derived_claims",
                id_field="claim_id",
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "knowledge_lifecycle": SurfaceBindingContract(
        surface="knowledge_lifecycle",
        complete_verdicts=frozenset({"lifecycle_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("records",),
        collections=(
            RecordShapeSpec(
                collection="records",
                id_field="record_id",
                optional_identity_fields=("declared_label", "content_digest"),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc", "created_at_utc", "updated_at_utc"),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="transitions",
                id_field="transition_id",
                ref_fields=(RefFieldSpec("record_id", "records", required=True),),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "query_gap_honesty": SurfaceBindingContract(
        surface="query_gap_honesty",
        complete_verdicts=frozenset({"query_gap_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("sub_questions", "source_peers"),
        collections=(
            RecordShapeSpec(
                collection="sub_questions",
                id_field="sub_question_id",
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="source_peers",
                id_field="source_id",
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="evidence_items",
                id_field="evidence_id",
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "retraction_derived_copies": SurfaceBindingContract(
        surface="retraction_derived_copies",
        complete_verdicts=frozenset({"retraction_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("pages",),
        collections=(
            RecordShapeSpec(
                collection="pages",
                id_field="page_id",
                identity_fields=("run_id", "content_digest"),
                timestamp_fields=("modified_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="derived_copies",
                id_field="copy_id",
                identity_fields=("copy_kind", "content_digest"),
                ref_fields=(RefFieldSpec("page_id", "pages", required=True),),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="scan",
                id_field="scan_id",
                is_singleton=True,
                identity_fields=("run_id",),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="confirmation",
                id_field="confirmation_id",
                is_singleton=True,
                identity_fields=("run_id", "approver_id", "scan_digest"),
                ref_fields=(RefFieldSpec("scan_id", "scan", required=True),),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="apply",
                id_field="apply_id",
                is_singleton=True,
                identity_fields=("run_id",),
                optional_identity_fields=("declared_label",),
                ref_fields=(
                    RefFieldSpec("scan_id", "scan", required=True),
                    RefFieldSpec("confirmation_id", "confirmation", required=True),
                ),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="post_scan",
                id_field="post_scan_id",
                is_singleton=True,
                identity_fields=("run_id",),
                optional_identity_fields=("declared_label",),
                ref_fields=(RefFieldSpec("apply_id", "apply", required=True),),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "streamhouse_union": SurfaceBindingContract(
        surface="streamhouse_union",
        complete_verdicts=frozenset({"streamhouse_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("snapshots", "rows"),
        collections=(
            RecordShapeSpec(
                collection="snapshots",
                id_field="snapshot_id",
                identity_fields=("source_id", "key_range_id", "lane"),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("observed_at_utc",),
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="rows",
                id_field="row_id",
                identity_fields=("source_id", "key_range_id", "lane", "business_key", "event_id", "payload_digest"),
                optional_identity_fields=("declared_label",),
                text_fields=(
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                timestamp_fields=("event_time_utc",),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "trust_tier_promotion": SurfaceBindingContract(
        surface="trust_tier_promotion",
        complete_verdicts=frozenset({"tier_promotion_complete_verified", "complete_verified"}),
        require_inventory=False,
        require_non_empty_collections=("records",),
        collections=(
            RecordShapeSpec(
                collection="records",
                id_field="record_id",
                identity_fields=("dataset_id", "batch_id", "transform_id", "transform_version", "source_digest"),
                optional_identity_fields=("source_file", "dedupe_rule", "declared_label", "claimed_tier"),
                text_fields=(
                    TextFieldSpec("transform_id", mode="declared_label_strict", allow_empty=False),
                    TextFieldSpec("declared_label", mode="declared_label_strict", allow_empty=True),
                ),
                state_enums=(
                    StateEnumSpec("declared_tier", frozenset({"raw", "validated", "consumption"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc", "ingested_at_utc"),
                check_label_iri_binding=False,
            ),
        ),
    ),
    "unified_selector": SurfaceBindingContract(
        surface="unified_selector",
        complete_verdicts=frozenset({"selector_complete_verified", "complete_verified"}),
        require_non_empty_collections=("documents", "formats", "ast_nodes"),
        collections=(
            RecordShapeSpec(
                collection="formats",
                id_field="format_id",
                identity_fields=("format_name",),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_format_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="ast_nodes",
                id_field="node_id",
                identity_fields=("kind",),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_ast_node_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="documents",
                id_field="document_id",
                identity_fields=("label", "format_name", "source_digest", "expected_digest"),
                label_field="label",
                ref_fields=(RefFieldSpec("format_id", "formats", required=True),),
                identity_matches=(
                    IdentityMatchSpec("format_name", "format_id", "formats", "format_name", required=True, normalize_case_ws=True),
                ),
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        bind_self_fields=("document_id", "label"),
                        extra_allowed_terms=(
                            "selector", "queried", "matched", "reconciled", "document",
                            "documents", "format", "formats", "digest", "bound", "ast",
                            "bucket", "buckets", "denominator", "path", "paths", "zero",
                            "expected", "complete", "json", "toml", "csv", "xml", "ini",
                        ),
                    ),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_document_ids",
            ),
            RecordShapeSpec(
                collection="matched_paths",
                id_field="match_id",
                identity_fields=("path", "value_type"),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                state_enums=(
                    StateEnumSpec("value_type", frozenset({"str", "int", "float", "bool", "null", "object", "array"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_matched_path_ids",
                check_label_iri_binding=False,
            ),
        ),
    ),
    "selector_edit_plan": SurfaceBindingContract(
        surface="selector_edit_plan",
        complete_verdicts=frozenset({"edit_plan_complete_verified", "complete_verified"}),
        require_non_empty_collections=("documents", "formats", "ast_nodes", "edit_ops"),
        collections=(
            RecordShapeSpec(
                collection="formats",
                id_field="format_id",
                identity_fields=("format_name",),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_format_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="ast_nodes",
                id_field="node_id",
                identity_fields=("kind",),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_ast_node_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="documents",
                id_field="document_id",
                identity_fields=("label", "format_name", "source_digest", "expected_digest"),
                label_field="label",
                ref_fields=(RefFieldSpec("format_id", "formats", required=True),),
                identity_matches=(
                    IdentityMatchSpec("format_name", "format_id", "formats", "format_name", required=True, normalize_case_ws=True),
                ),
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        bind_self_fields=("document_id", "label"),
                        extra_allowed_terms=(
                            "edit", "edits", "plan", "planned", "preview", "diff",
                            "document", "documents", "format", "formats", "digest",
                            "selector", "ast", "bound", "path", "paths", "changed",
                            "unchanged", "remainder", "consent", "approved", "applied",
                            "type", "types", "reconciled", "zero", "complete", "json",
                            "toml", "csv", "xml", "ini", "atomic", "value", "values",
                        ),
                    ),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_document_ids",
            ),
            RecordShapeSpec(
                collection="edit_ops",
                id_field="edit_id",
                identity_fields=("operation",),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                state_enums=(
                    StateEnumSpec("operation", frozenset({"set", "insert", "delete", "append"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_edit_op_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="consent_records",
                id_field="consent_id",
                identity_fields=("plan_digest", "approver_id"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_consent_bound_ids",
                check_label_iri_binding=False,
            ),
        ),
    ),
    "explicit_format_binding": SurfaceBindingContract(
        surface="explicit_format_binding",
        complete_verdicts=frozenset({"format_binding_complete_verified", "complete_verified"}),
        require_non_empty_collections=("documents", "declared_formats", "determinations", "downstream_provenance"),
        collections=(
            RecordShapeSpec(
                collection="documents",
                id_field="document_id",
                identity_fields=("label", "declared_format", "determination", "source_digest", "expected_digest"),
                label_field="label",
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        bind_self_fields=("document_id", "label"),
                        extra_allowed_terms=(
                            "format", "formats", "binding", "bindings", "bound", "explicit",
                            "explicitly", "extension", "sniffed", "sniff", "shape", "check",
                            "checked", "parsed", "document", "documents", "digest", "provenance",
                            "downstream", "node", "nodes", "reconciled", "zero", "complete",
                            "faithful", "clean", "consistent", "json", "toml", "csv", "xml",
                            "ini", "contradiction", "unknown", "ambient", "default", "stale",
                        ),
                    ),
                ),
                state_enums=(
                    StateEnumSpec("declared_format", frozenset({"json", "xml", "csv", "ini", "toml"}), required=True),
                    StateEnumSpec("determination", frozenset({"explicit"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_document_ids",
            ),
            RecordShapeSpec(
                collection="declared_formats",
                id_field="format_record_id",
                identity_fields=("format_name",),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                state_enums=(
                    StateEnumSpec("format_name", frozenset({"json", "xml", "csv", "ini", "toml"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_declared_format_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="determinations",
                id_field="determination_id",
                identity_fields=("determination", "declared_format"),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                state_enums=(
                    StateEnumSpec("determination", frozenset({"explicit"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_determination_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="downstream_provenance",
                id_field="provenance_id",
                identity_fields=("downstream_surface", "source_digest", "declared_format", "determination", "format_binding_seal"),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                state_enums=(
                    StateEnumSpec("downstream_surface", frozenset({"portal_hub", "model_gateway", "policy_compile"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_downstream_provenance_ids",
                check_label_iri_binding=False,
            ),
            RecordShapeSpec(
                collection="sniff_evidence",
                id_field="sniff_id",
                identity_fields=("sniffed_format", "evidence_summary"),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_sniff_evidence_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset({"schema", "binding_run_id", "sniff_seal", "expected_present"}),
            ),
            RecordShapeSpec(
                collection="shape_checks",
                id_field="shape_check_id",
                identity_fields=("declared_format", "status"),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                text_fields=(
                    TextFieldSpec(
                        "detail",
                        mode="strict_affirmed",
                        extra_allowed_terms=(
                            "shape", "checked", "check", "declared", "format", "formats",
                            "under", "clean", "verified", "parsed", "consistent", "document",
                            "json", "toml", "csv", "xml", "ini", "explicit", "explicitly",
                        ),
                    ),
                ),
                state_enums=(
                    StateEnumSpec("status", frozenset({"clean", "contradictory", "unknown"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_shape_check_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset({"schema", "binding_run_id", "shape_check_seal", "expected_present"}),
            ),
        ),
    ),
    "scalar_type_fidelity": SurfaceBindingContract(
        surface="scalar_type_fidelity",
        complete_verdicts=frozenset({"scalar_fidelity_complete_verified", "complete_verified"}),
        require_non_empty_collections=("scalars", "raw_lexemes", "declared_formats", "derived_types", "derivation_rules"),
        collections=(
            RecordShapeSpec(
                collection="scalars",
                id_field="scalar_id",
                identity_fields=("path", "label", "declared_format", "derived_type", "derivation_rule", "classification", "origin"),
                label_field="label",
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        bind_self_fields=("scalar_id", "label"),
                        extra_allowed_terms=(
                            "scalar", "scalars", "type", "types", "typed", "fidelity", "exact",
                            "lexeme", "format", "schema", "inferred", "declared", "rule",
                            "derivation", "derived", "ambiguous", "preserved", "precision",
                            "lossy", "datetime", "timezone", "bound", "bounds", "policy",
                            "reconciled", "zero", "complete", "faithful", "clean", "consistent",
                            "json", "toml", "csv", "xml", "ini", "string", "int", "float",
                            "decimal", "bool", "null", "missing", "date", "timestamp",
                            "unambiguous", "unambiguously", "verified", "explicit", "explicitly",
                            "checked", "audit", "value", "record", "field",
                        ),
                    ),
                ),
                state_enums=(
                    StateEnumSpec("declared_format", frozenset({"json", "xml", "csv", "ini", "toml"}), required=True),
                    StateEnumSpec("classification", frozenset({"unambiguously_typed"}), required=True),
                    StateEnumSpec("origin", frozenset({"declared"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_scalar_ids",
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "audit_run_id", "raw_lexeme", "is_bound_field",
                        "schema_id", "is_missing", "float_roundtrip", "claimed_label",
                        "scalar_seal", "expected_present",
                    }
                ),
            ),
            RecordShapeSpec(
                collection="raw_lexemes",
                id_field="lexeme_id",
                identity_fields=("null_spelling_kind",),
                ref_fields=(RefFieldSpec("scalar_id", "scalars", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_raw_lexeme_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset({"schema", "audit_run_id", "raw_lexeme", "lexeme_seal", "expected_present"}),
            ),
            RecordShapeSpec(
                collection="declared_formats",
                id_field="format_record_id",
                identity_fields=("format_name",),
                ref_fields=(RefFieldSpec("scalar_id", "scalars", required=True),),
                state_enums=(StateEnumSpec("format_name", frozenset({"json", "xml", "csv", "ini", "toml"}), required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_declared_format_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset({"schema", "audit_run_id", "is_stdlib", "format_seal", "expected_present"}),
            ),
            RecordShapeSpec(
                collection="derived_types",
                id_field="type_record_id",
                identity_fields=("derived_type", "classification"),
                ref_fields=(RefFieldSpec("scalar_id", "scalars", required=True),),
                state_enums=(StateEnumSpec("classification", frozenset({"unambiguously_typed"}), required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_derived_type_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset({"schema", "audit_run_id", "type_seal", "expected_present"}),
            ),
            RecordShapeSpec(
                collection="derivation_rules",
                id_field="rule_record_id",
                identity_fields=("derivation_rule",),
                ref_fields=(RefFieldSpec("scalar_id", "scalars", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_derivation_rule_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset({"schema", "audit_run_id", "rule_seal", "expected_present"}),
            ),
        ),
    ),
    "recursive_search_coverage": SurfaceBindingContract(
        surface="recursive_search_coverage",
        complete_verdicts=frozenset({"search_complete_verified", "search_complete_with_cycles_counted", "no_match_in_searched_scope"}),
        inventory_key="inventory",
        require_inventory=True,
        require_non_empty_collections=("documents", "nodes", "visited_nodes", "conditions"),
        collections=(
            RecordShapeSpec(
                collection="documents",
                id_field="document_id",
                identity_fields=("label",),
                label_field="label",
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        bind_self_fields=("document_id", "label"),
                        extra_allowed_terms=(
                            "recursive", "search", "searched", "coverage", "denominator",
                            "document", "nodes", "visited", "reconciled", "verified",
                            "bounded", "cycles", "counted", "exact", "complete", "clean",
                            "scope", "declared", "checked", "condition", "depth", "breadth",
                        ),
                    ),
                ),
                state_enums=(
                    StateEnumSpec("declared_format", frozenset({"json", "xml", "csv", "ini", "toml"}), required=True),
                    StateEnumSpec("status", frozenset({"searched"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_document_ids",
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "search_run_id", "content_digest", "node_count",
                        "is_hidden_root", "is_subset_scope", "claimed_label", "document_seal",
                    }
                ),
            ),
            RecordShapeSpec(
                collection="nodes",
                id_field="node_id",
                identity_fields=("path",),
                ref_fields=(RefFieldSpec("document_id", "documents", required=True),),
                state_enums=(
                    StateEnumSpec("node_kind", frozenset({"object", "array", "scalar", "alias", "hidden", "unknown_subtree"}), required=True),
                    StateEnumSpec("disposition", frozenset({"visited", "pruned_named", "cycle_skipped"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_node_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "search_run_id", "parent_node_id", "depth", "subtree_digest",
                        "is_hidden", "is_alias", "field_name", "value_type", "value", "is_missing",
                        "prune_reason", "claimed_label", "node_seal",
                    }
                ),
            ),
            RecordShapeSpec(
                collection="visited_nodes",
                id_field="visit_id",
                ref_fields=(RefFieldSpec("node_id", "nodes", required=True),),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_visited_node_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {"schema", "search_run_id", "condition_checked", "matched", "canonical_path", "depth", "visit_seal"}
                ),
            ),
            RecordShapeSpec(
                collection="conditions",
                id_field="condition_id",
                identity_fields=("field_name", "op"),
                state_enums=(
                    StateEnumSpec("op", frozenset({"eq", "neq", "exists", "is_null", "type_is"}), required=True),
                    StateEnumSpec("expected_type", frozenset({"string", "int", "float", "bool", "null", "missing", "object", "array", "unknown"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_condition_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {"schema", "search_run_id", "selector_expr", "expected_value", "strict_typed", "condition_seal"}
                ),
            ),
        ),
    ),
    "merge_spread_conflict": SurfaceBindingContract(
        surface="merge_spread_conflict",
        complete_verdicts=frozenset({"merge_complete_verified", "merge_complete_with_conflicts_resolved"}),
        inventory_key="inventory",
        require_inventory=True,
        require_non_empty_collections=("sources", "output_keys", "provenance_entries", "precedence_levels"),
        collections=(
            RecordShapeSpec(
                collection="sources",
                id_field="source_id",
                identity_fields=("label",),
                label_field="label",
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        bind_self_fields=("source_id", "label"),
                        extra_allowed_terms=(
                            "merge", "merged", "source", "sources", "verified", "clean", "checked",
                            "spread", "complete", "resolved", "conflict", "conflicts", "provenance",
                            "precedence", "policy", "defaults", "regime", "override", "declared",
                        ),
                    ),
                ),
                state_enums=(
                    StateEnumSpec(
                        "source_kind",
                        frozenset({"defaults", "policy", "regime", "recipe_fragment", "hub_source", "var_file", "inline_override"}),
                        required=True,
                    ),
                    StateEnumSpec("declared_format", frozenset({"json", "toml", "csv", "xml", "ini"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_source_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "merge_run_id", "content_digest", "precedence", "spread_order",
                        "is_subset_scope", "duplicate_keys_detected", "bound_key_specs",
                        "raw_json_text", "entries", "claimed_label", "source_seal",
                    }
                ),
            ),
            RecordShapeSpec(
                collection="output_keys",
                id_field="output_key_id",
                identity_fields=("canonical_path", "winning_source_id", "winning_path"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_output_key_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {"schema", "merge_run_id", "value", "value_digest", "bound_kind", "claimed_label", "output_key_seal"}
                ),
            ),
            RecordShapeSpec(
                collection="provenance_entries",
                id_field="provenance_id",
                identity_fields=("canonical_path", "winning_source_id", "winning_path"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_provenance_entry_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {"schema", "merge_run_id", "losing_source_ids", "is_ghost", "provenance_seal"}
                ),
            ),
            RecordShapeSpec(
                collection="precedence_levels",
                id_field="precedence_level_id",
                identity_fields=("source_id", "resolution_rule"),
                state_enums=(
                    StateEnumSpec(
                        "resolution_rule",
                        frozenset({"highest_precedence_wins", "block_on_conflict", "declared_policy_floor"}),
                        required=True,
                    ),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_precedence_level_ids",
                check_label_iri_binding=False,
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {"schema", "merge_run_id", "precedence", "spread_order", "precedence_level_seal"}
                ),
            ),
        ),
    ),
    "selector_dialect_migration": SurfaceBindingContract(
        surface="selector_dialect_migration",
        complete_verdicts=frozenset({"complete_migration_verified"}),
        inventory_key="inventory",
        require_inventory=True,
        require_non_empty_collections=("dialects", "versions", "selectors", "fixture_documents"),
        collections=(
            RecordShapeSpec(
                collection="dialects",
                id_field="dialect_id",
                identity_fields=("dialect_id", "dialect_name"),
                state_enums=(
                    StateEnumSpec(
                        "dialect_kind",
                        frozenset({"dasel_selector", "jsonpath_selector", "dot_path_selector"}),
                        required=True,
                    ),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_dialect_ids",
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "dialect_id", "dialect_name", "dialect_kind", "is_stdlib",
                        "supported_grammar_constructs", "recorded_at_utc", "dialect_seal",
                    }
                ),
            ),
            RecordShapeSpec(
                collection="versions",
                id_field="version_id",
                identity_fields=("version_id", "dialect_id"),
                ref_fields=(RefFieldSpec("dialect_id", "dialects", required=True),),
                state_enums=(
                    StateEnumSpec(
                        "quoting_mode",
                        frozenset({"single_or_double_literal", "double_only_literal", "strict_key_vs_index", "unquoted_only"}),
                        required=True,
                    ),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_version_ids",
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "version_id", "dialect_id", "structured_version", "label_aliases",
                        "slice_inclusive", "negative_index_allowed", "leading_dot_allowed",
                        "missing_vs_null_strict", "quoting_mode", "is_ghost", "recorded_at_utc",
                        "version_seal",
                    }
                ),
            ),
            RecordShapeSpec(
                collection="selectors",
                id_field="selector_id",
                identity_fields=("selector_id", "migration_run_id"),
                ref_fields=(
                    RefFieldSpec("source_dialect_id", "dialects", required=False, allow_null=True),
                    RefFieldSpec("source_version_id", "versions", required=False, allow_null=True),
                    RefFieldSpec("target_dialect_id", "dialects", required=False, allow_null=True),
                    RefFieldSpec("target_version_id", "versions", required=False, allow_null=True),
                    RefFieldSpec("construct_ids", "constructs", required=False, is_list=True),
                ),
                text_fields=(
                    TextFieldSpec(
                        "rationale_text",
                        mode="strict_affirmed",
                        extra_allowed_terms=(
                            "selector", "selectors", "dialect", "dialects", "version", "versions",
                            "migration", "migrated", "translate", "translated", "translation",
                            "untranslatable", "construct", "constructs", "trap", "traps",
                            "fixture", "fixtures", "document", "documents", "semantic", "semantics",
                            "difference", "differences", "equivalent", "equivalence", "complete",
                            "verified", "clean", "checked", "exact", "scope", "declared", "recorded",
                            "source", "target", "boundary", "slice", "inclusive", "exclusive",
                            "negative", "index", "leading", "dot", "quoting", "missing", "null",
                            "strict", "reconciled", "zero", "unknown", "partial", "blocked", "audit",
                            "audited", "digest", "inferred", "confidence", "case", "run", "mapping",
                            "mapped", "preserved", "no", "none", "free", "without", "compatible",
                            "proven", "field", "access", "array", "key", "keys", "path", "paths",
                            "meaning", "meanings", "same", "text", "both", "enumerated",
                            "dasel", "jsonpath", "value", "values", "compared", "comparison",
                            "sel", "adjusted", "rewritten", "normalized", "doc",
                        ),
                    ),
                ),
                state_enums=(
                    StateEnumSpec("version_origin", frozenset({"declared", "inferred", "missing"}), required=True),
                    StateEnumSpec("migration_verdict", frozenset({"translated", "partial", "blocked", "unknown_dialect"}), required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_selector_ids",
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "selector_id", "migration_run_id", "raw_text", "canonical_text",
                        "source_dialect_id", "source_version_id", "target_dialect_id", "target_version_id",
                        "target_text", "version_origin", "inferred_confidence", "inferred_certain",
                        "migration_verdict", "construct_ids", "rationale_text", "declared_scope",
                        "recorded_at_utc", "selector_seal",
                    }
                ),
                descriptive_fields=frozenset({"raw_text", "canonical_text", "target_text", "rationale_text"}),
            ),
            RecordShapeSpec(
                collection="constructs",
                id_field="construct_id",
                identity_fields=("construct_id", "migration_run_id"),
                ref_fields=(
                    RefFieldSpec("selector_id", "selectors", required=True),
                    RefFieldSpec("dialect_id", "dialects", required=True),
                ),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_construct_ids",
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "construct_id", "migration_run_id", "selector_id", "dialect_id",
                        "construct_kind", "translatable", "target_equivalent_kind", "rationale_text",
                        "recorded_at_utc", "construct_seal",
                    }
                ),
                descriptive_fields=frozenset({"rationale_text"}),
            ),
            RecordShapeSpec(
                collection="fixture_documents",
                id_field="fixture_doc_id",
                identity_fields=("fixture_doc_id", "migration_run_id", "document_label"),
                timestamp_fields=("recorded_at_utc",),
                expected_inventory_field="expected_fixture_doc_ids",
                closed_fields=True,
                allowed_extra_fields=frozenset(
                    {
                        "schema", "fixture_doc_id", "migration_run_id", "document_label",
                        "declared_format", "document", "content_digest", "exercises_constructs",
                        "recorded_at_utc", "fixture_doc_seal",
                    }
                ),
                descriptive_fields=frozenset({"document_label", "document"}),
            ),
        ),
    ),
}

# Universal alias so callers are not restricted to ontology surfaces.
SURFACE_BINDING_CONTRACTS: dict[str, SurfaceBindingContract] = ONTOLOGY_SURFACE_CONTRACTS


def sanitize_declared_label(label: str | None) -> tuple[str | None, bool]:
    """Redact identifier-shaped labels (IPv4/IPv6/localhost:port/hostname/email/user-ID)."""
    return redact_identifier_label(label)


def guard_surface_complete(
    *,
    surface: str,
    candidate_verdict: str,
    records: Mapping[str, Any],
    inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    declared_label: str | None = None,
    unknown_verdict: str = "unknown_incomplete",
    polarity_unknown_verdict: str = "unknown_polarity",
    blocked_verdict: str | None = None,
) -> tuple[str, list[RecordBindingFinding], str | None, bool]:
    """Universal fail-closed helper for every ``*_complete_verified`` surface.

    Returns ``(verdict, findings, safe_declared_label, label_redacted)``.
    """
    safe_lbl, lbl_redacted = redact_identifier_label(declared_label)
    contract = SURFACE_BINDING_CONTRACTS.get(surface)
    if contract is None:
        v, fs = guard_complete_verdict(
            surface=surface,
            candidate_verdict=candidate_verdict,
            complete_verdicts=frozenset({candidate_verdict}),
            binding_result=None,
            unknown_verdict=unknown_verdict,
            polarity_unknown_verdict=polarity_unknown_verdict,
            blocked_verdict=blocked_verdict,
        )
        return v, fs, safe_lbl, lbl_redacted



    extra_findings: list[RecordBindingFinding] = []
    if lbl_redacted:
        extra_findings.append(
            RecordBindingFinding("identity", "block", "_root", "_root", "declared_label", "identifier_shaped_label")
        )
    elif type(declared_label) is str and declared_label.strip():
        lbl_err = _check_declared_label_strict(declared_label.strip())
        if lbl_err is not None:
            sev, rsn = lbl_err
            axis = "identity" if rsn in ("identifier_shaped_label", "secret_shape_in_label", "degenerate_label") else "polarity"
            extra_findings.append(
                RecordBindingFinding(axis, sev, "_root", "_root", "declared_label", rsn)
            )
            if rsn == "secret_shape_in_label":
                safe_lbl = REDACTED_IDENTIFIER_LABEL
                lbl_redacted = True

    res = verify_record_bindings(contract, records, inventory=inventory, as_of_utc=as_of_utc)
    if extra_findings:
        all_f = res.findings + tuple(extra_findings)
        res = RecordBindingResult(
            surface=res.surface,
            input_digest=res.input_digest,
            guard_version=res.guard_version,
            ok=False,
            has_block=any(f.severity == "block" for f in all_f),
            has_unknown=any(f.severity == "unknown" for f in all_f),
            findings=all_f,
            checked_counts=res.checked_counts,
            declared_counts=res.declared_counts,
        )
    v, fs = guard_complete_verdict(
        surface=surface,
        candidate_verdict=candidate_verdict,
        complete_verdicts=contract.complete_verdicts,
        binding_result=res,
        expected_input_digest=res.input_digest,
        unknown_verdict=unknown_verdict,
        polarity_unknown_verdict=polarity_unknown_verdict,
        blocked_verdict=blocked_verdict,
    )
    return v, fs, safe_lbl, lbl_redacted


# ---------------------------------------------------------------------------
# Universal class-based favourable-verdict guard (covers ALL spellings, not
# just *_complete_verified). Surfaces that skip the guard fail closed.
# ---------------------------------------------------------------------------

_FAVOURABLE_CLASS_RE = re.compile(
    r"(?:^|_)(?:complete|completed|clean|cleaned|faithful|approved|verified|reconciled|"
    r"certified|healthy|eligible|lossless|provenanced|compliant|isolated|minimal|exact_match|"
    r"aggregated|metered|valid|incremental)(?:_|$)",
    re.IGNORECASE,
)
_NON_FAVOURABLE_CLASS_RE = re.compile(
    r"(?:^|_)(?:unknown|incomplete|partial|blocked|refused|unverified|invalid|failed|error|"
    r"denied|stale|infeasible|unapproved|unclean|unredacted|non|warn|warning|degraded|"
    r"flagged|halted|stopped|violation|mismatch|breach|disabled|inconclusive|not|cannot|"
    r"missing|dropped|excluded|disallowed|forbidden|pending|skipped|deferred|unscanned|"
    r"unprovenanced|revoked|expired|truncated|overrun|dangling|quarantined|contradict|"
    r"unparseable|lossy|drifted|drift|broken|corrupted|rejected|ambiguous|untrusted|"
    r"unbounded|unsealed|absent|available_only|lan_trust|nulled_honest|no_consent_needed|"
    r"gate_disabled)(?:_|$)",
    re.IGNORECASE,
)

# Registry of ALL _compose favourable-verdict surfaces beyond the strict
# declarative ONTOLOGY_SURFACE_CONTRACTS/SURFACE_BINDING_CONTRACTS above.
FAVOURABLE_SURFACE_REGISTRY: frozenset[str] = frozenset(
    {
        "adaptive_selector",
        "agents_registry",
        "edit_protocol",
        "executor_loop",
        "permission_evaluator",
        "turn_snapshot",
        "adversarial_demotion_gate",
        "background_job_lifecycle",
        "capability_contracts",
        "capability_meter",
        "checkpointed_stream_ingest",
        "claim_citation_audit",
        "compression_fidelity",
        "context_compaction",
        "degradation_mode",
        "derived_recompute",
        "describe_before_query",
        "design_slop_detector",
        "doc_roundtrip_fidelity",
        "edge_provenance_tiers",
        "guided_tour_coverage",
        "idempotent_merge",
        "injection_shield",
        "known_catch_doctor",
        "lod_aggregation",
        "metric_caveat_semantics",
        "oracle_task",
        "plan_bound_consent",
        "port_exposure_audit",
        "preflight_plan",
        "probe_certify",
        "queue_scheduler",
        "reuse_ladder_audit",
        "role_coverage_audit",
        "session_protocol",
        "session_surface_isolation",
        "skill_trigger_eval",
        "snapshot_asof",
        "subagent_worktree",
        "spatial_provenance",
        "speculative_draft",
        "tabular_quarantine",
        "three_way_update",
        "unattended_recovery",
    }
)

_GENERIC_IDENTITY_KEYS: frozenset[str] = frozenset(
    {
        "declared_label", "claimed_label", "label", "title", "name",
        "surface_label", "context_label", "case_label", "item_label",
        "record_label", "document_label", "inventory_label", "actor_label",
        "source_label", "verdict_label", "scope_label", "status_label",
        "node_label", "purpose_label", "approver_id", "actor_id",
        "approver_label", "reviewer_id", "reviewer_label",
        "requester_label", "holder_label",
    }
)
_GENERIC_DESCRIPTIVE_LABELS: frozenset[str] = frozenset(
    {
        "item_label", "purpose_label", "node_label", "target_label",
        "value_label", "synonym_label",
    }
)
_GENERIC_DESCRIPTOR_SKIP_LABELS: frozenset[str] = frozenset(
    {
        "path_label", "source_url_label", "denominator_label", "numerator_label",
        "mode_label", "generator_label",
    }
)
_GENERIC_PROSE_KEYS: frozenset[str] = frozenset(
    {
        "rationale_text", "rationale", "reason_text", "evidence_text",
        "note_text", "description", "summary", "justification", "explanation",
        "claim_text", "review_note", "audit_note", "decision_note",
    }
)
# Data-content fields whose raw text comes from audited external/fixture payloads
# (still secret-scanned, never treated as record-identity claims).
_GENERIC_DATA_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "compressed_text", "request_text", "skill_text", "instruction",
        "step_summary", "upgrade_trigger", "text", "detail", "action",
    }
)
_GENERIC_SKIP_TEXT_KEYS: frozenset[str] = frozenset(
    {
        "source_text", "raw_text", "content", "payload", "body", "excerpt",
        "quote", "command", "path", "locator", "url", "uri", "iri", "href",
        "digest", "hash", "seal", "signature", "schema", "version", "id",
        "recorded_at_utc", "observed_at_utc", "updated_at_utc", "created_at_utc",
        "started_at_utc", "ended_at_utc", "completed_at_utc", "timestamp_utc",
    }
)
_GENERIC_MAX_WALK = 2000


def is_favourable_verdict(verdict: Any) -> bool:
    """Return True iff ``verdict`` belongs to the favourable-verdict class under any spelling."""
    if type(verdict) is not str:
        return False
    v = verdict.strip().lower()
    if not v or not re.match(r"^[a-z][a-z0-9_]*$", v):
        return False
    if _NON_FAVOURABLE_CLASS_RE.search(v):
        return False
    return bool(_FAVOURABLE_CLASS_RE.search(v))


_HEX_DIGEST_RE = re.compile(r"^(?:sha256:)?[0-9a-f]{64}$", re.IGNORECASE)
_STRICT_PLACEHOLDER_RE = re.compile(
    r"^(?:todo|tbd|wip|fixme|placeholder|n/?a|xxx+|asdf+|lorem\s+ipsum\b.*|quantum\s+banana\b.*)$",
    re.IGNORECASE,
)


def _is_strict_placeholder(val: str) -> bool:
    s = val.strip()
    if not s:
        return True
    if _STRICT_PLACEHOLDER_RE.match(s):
        return True
    sl = s.lower()
    if "lorem ipsum" in sl or "asdfasdf" in sl:
        return True
    return False


_HEDGE_WORDS_STRICT: frozenset[str] = frozenset(
    {
        "maybe", "perhaps", "possibly", "probably", "likely", "unlikely", "roughly",
        "approximately", "supposedly", "allegedly", "ostensibly", "arguably",
        "tentatively", "provisionally", "conditionally", "partially", "barely",
        "marginally", "mostly", "nearly", "almost", "apparently", "seemingly",
        "reportedly", "rumored", "unverified", "unconfirmed", "unapproved",
        "unauthorized", "untrusted", "untested", "unreviewed", "unchecked",
        "ungrounded", "unbounded", "unqualified", "unsubstantiated", "unfounded",
        "orphaned", "stranded", "severed", "vetoed", "cancelled", "rescinded",
        "abrogated", "annulled", "decoupled", "unmoored", "fabricated", "bogus",
        "spoofed", "fake", "dummy",
    }
)


def _is_safe_hex_or_digest(val: str) -> bool:
    return bool(_HEX_DIGEST_RE.match(val.strip()))


def _sibling_identity_tokens(node: Mapping[str, Any], *, exclude_key: str | None = None) -> set[str]:
    other_toks: set[str] = set()
    for ok_k, ok_v in node.items():
        if ok_k == exclude_key or type(ok_k) is not str or type(ok_v) is not str or not ok_v.strip():
            continue
        okl = ok_k.lower()
        if okl in _GENERIC_SKIP_TEXT_KEYS or okl in _GENERIC_PROSE_KEYS:
            continue
        other_toks.update(_raw_identity_tokens(ok_v))
    return other_toks


def _reconcile_decoded_text_variant(
    dv: str,
    *,
    k: str,
    node: Mapping[str, Any],
    collection: str,
    rec_id: str,
    allow_domain_words: frozenset[str],
    findings: list[RecordBindingFinding],
    reason_prefix: str = "encoded",
    require_bound_even_single_token: bool = False,
) -> bool:
    """Reconcile a decoded/canonicalized text variant. Returns True if a finding was emitted."""
    s = dv.strip()
    if not s:
        return False
    if scan_secret_shapes(s):
        findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, f"secret_shape_in_{reason_prefix}_field"))
        return True
    if _is_strict_placeholder(s):
        findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, f"degenerate_{reason_prefix}_field"))
        return True
    if _PLAIN_NEG_RE.search(normalize_surface(s)):
        findings.append(RecordBindingFinding("polarity", "block", collection, rec_id, k, f"negated_{reason_prefix}_field"))
        return True
    mod = has_hedge_or_privative_modifier(s, allow_words=allow_domain_words, allow_question_mark=False)
    if mod is not None:
        findings.append(RecordBindingFinding("polarity", "unknown", collection, rec_id, k, f"{reason_prefix}_field_modifier:{mod}"))
        return True
    if " " in s or require_bound_even_single_token:
        self_toks = _raw_identity_tokens(s)
        other_toks = _sibling_identity_tokens(node, exclude_key=k)
        pol = analyze_closed_polarity(
            s,
            role="generic",
            extra_allowed_terms=tuple(allow_domain_words),
            strict_affirmed=True,
            allow_question_mark=False,
        )
        if pol.polarity == "negated":
            findings.append(RecordBindingFinding("polarity", "block", collection, rec_id, k, f"negated_{reason_prefix}_field"))
            return True
        if (not self_toks or not (self_toks & other_toks)) and pol.polarity != "affirmed":
            findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, f"{reason_prefix}_field_unbound_to_record_identity"))
            return True
    return False


def _scan_arbitrary_string_value(
    val: str,
    *,
    k: str,
    kl: str,
    node: Mapping[str, Any],
    collection: str,
    rec_id: str,
    allow_domain_words: frozenset[str],
    findings: list[RecordBindingFinding],
    declared_transfer_encodings: Mapping[str, str] | None = None,
) -> None:
    """Field-name-independent guard for any non-skip string field on a record."""
    s = val.strip()
    if not s:
        return
    base_k = k.split("[", 1)[0]
    t_enc: str | None = None
    if declared_transfer_encodings:
        t_enc = (
            declared_transfer_encodings.get(k)
            or declared_transfer_encodings.get(kl)
            or declared_transfer_encodings.get(base_k)
            or declared_transfer_encodings.get(base_k.lower())
        )
    if t_enc is not None:
        dec, err = decode_declared_transfer_encoding(s, t_enc)
        if err is not None or dec is None:
            findings.append(RecordBindingFinding("contract", "unknown", collection, rec_id, k, err or "invalid_transfer_encoded_payload"))
            return
        _reconcile_decoded_text_variant(
            dec,
            k=k,
            node=node,
            collection=collection,
            rec_id=rec_id,
            allow_domain_words=allow_domain_words,
            findings=findings,
            reason_prefix="declared_encoded",
            require_bound_even_single_token=True,
        )
        return

    if _is_safe_hex_or_digest(s):
        return
    if kl.endswith(("_digest", "_hash", "_sha256", "_seal", "_signature", "_id", "_uri", "_url", "_iri", "_path", "_file", "_schema", "_version", "_address")):
        if scan_secret_shapes(s):
            findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, "secret_shape_in_field"))
        elif _is_strict_placeholder(s):
            findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, "degenerate_field_value"))
        elif " " in s:
            if _PLAIN_NEG_RE.search(normalize_surface(s)):
                findings.append(RecordBindingFinding("polarity", "block", collection, rec_id, k, "negated_field_value"))
            else:
                findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, "malformed_or_unbound_id_field"))
        elif any(tok in _HEDGE_WORDS_STRICT for tok in re.findall(r"[a-z]+", s.lower()) if tok not in allow_domain_words):
            findings.append(RecordBindingFinding("polarity", "unknown", collection, rec_id, k, "field_modifier:hedge_or_privative_token"))
        elif not _URL_SCHEME_RE.match(s):
            # Truncated lowercase hex digests on *_sha256/*_hash/*_digest/*_seal fields
            # (non-printable raw digest bytes, never hex-encoded ASCII prose) are valid.
            if kl.endswith(("_digest", "_hash", "_sha256", "_seal")) and re.match(r"^(?:[a-z][a-z0-9_]*:)?[0-9a-f]{12,64}$", s):
                hex_part = s.split(":", 1)[-1]
                is_ascii_prose = False
                if len(hex_part) % 2 == 0:
                    try:
                        dec_h = bytes.fromhex(hex_part).decode("utf-8", errors="strict")
                        is_ascii_prose = all(32 <= ord(ch) < 127 for ch in dec_h)
                    except (ValueError, UnicodeDecodeError):
                        is_ascii_prose = False
                if not is_ascii_prose:
                    return
            d_parts, enc_det, unk_det = decode_obfuscated_variants(s)
            if unk_det:
                findings.append(RecordBindingFinding("identity", "unknown", collection, rec_id, k, "obfuscated_id_field_value"))
            elif enc_det:
                for dv in d_parts:
                    if _reconcile_decoded_text_variant(
                        dv, k=k, node=node, collection=collection, rec_id=rec_id,
                        allow_domain_words=allow_domain_words, findings=findings,
                        reason_prefix="encoded", require_bound_even_single_token=True,
                    ):
                        return
        return

    if scan_secret_shapes(s):
        findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, "secret_shape_in_field"))
        return
    if _is_strict_placeholder(s):
        findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, "degenerate_field_value"))
        return

    if not _URL_SCHEME_RE.match(s):
        d_parts, enc_det, unk_det = decode_obfuscated_variants(s)
        if unk_det:
            findings.append(RecordBindingFinding("identity", "unknown", collection, rec_id, k, "obfuscated_field_value"))
            return
        if enc_det and d_parts:
            for dv in d_parts:
                if _reconcile_decoded_text_variant(
                    dv,
                    k=k,
                    node=node,
                    collection=collection,
                    rec_id=rec_id,
                    allow_domain_words=allow_domain_words,
                    findings=findings,
                    reason_prefix="encoded",
                    require_bound_even_single_token=True,
                ):
                    return
            findings.append(RecordBindingFinding("contract", "unknown", collection, rec_id, k, "undeclared_encoded_field_value"))
            return

    if " " in s:
        if _PLAIN_NEG_RE.search(normalize_surface(s)):
            findings.append(RecordBindingFinding("polarity", "block", collection, rec_id, k, "negated_field_value"))
            return
        mod = has_hedge_or_privative_modifier(s, allow_words=allow_domain_words, allow_question_mark=False)
        if mod is not None:
            findings.append(RecordBindingFinding("polarity", "unknown", collection, rec_id, k, f"field_modifier:{mod}"))
            return
        self_toks = _raw_identity_tokens(s)
        other_toks = _sibling_identity_tokens(node, exclude_key=k)
        pol = analyze_closed_polarity(
            s,
            role="generic",
            extra_allowed_terms=tuple(allow_domain_words),
            strict_affirmed=True,
            allow_question_mark=False,
        )
        if pol.polarity == "negated":
            findings.append(RecordBindingFinding("polarity", "block", collection, rec_id, k, "negated_field_value"))
        elif (not self_toks or not (self_toks & other_toks)) and pol.polarity != "affirmed":
            findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, "field_unbound_to_record_identity"))
        return

    sl_toks = [t for t in re.findall(r"[a-z]+", s.lower()) if t not in allow_domain_words]
    if any(t in _HEDGE_WORDS_STRICT for t in sl_toks if len(t) > 3) or bool(re.search(r"(?:^|[_\-])[a-z]{3,}-ish(?:$|[_\-])", s.lower())):
        findings.append(RecordBindingFinding("polarity", "unknown", collection, rec_id, k, "field_modifier:hedge_or_privative_token"))
    elif re.match(r"^(?:not|never|no)[_\-][a-z]+", s.lower()) and s.lower() not in ("not_found", "not_applicable", "no_match", "no_op", "no_change", "no_data", "no_error", "no_consent_needed"):
        findings.append(RecordBindingFinding("polarity", "block", collection, rec_id, k, "negated_field_value"))


def _is_iterable_container(val: Any) -> bool:
    """Shape-driven check: True for ANY non-text, non-binary Collection container
    (list, tuple, set, frozenset, deque, dict_keys/values/items, range, custom Collection).
    Excludes ``str``, ``UserString``, and bytes-like/buffer objects (canonicalized separately).
    """
    return (
        isinstance(val, Collection)
        and not isinstance(val, (str, UserString, bytes, bytearray, memoryview, array.array))
        and not isinstance(val, Mapping)
    )


def _is_unmaterialized_iterable(val: Any) -> bool:
    """True for one-shot iterators/generators (Iterable but not Collection/Mapping/str/bytes-like)."""
    return (
        isinstance(val, Iterable)
        and not isinstance(val, (Mapping, Collection, str, UserString, bytes, bytearray, memoryview, array.array))
    )


def _is_sequence_container(val: Any) -> bool:
    """Backwards-compatible alias for shape-driven non-mapping collection container check."""
    return _is_iterable_container(val)


def _is_known_primitive(val: Any) -> bool:
    return val is None or type(val) in (bool, int, float)


def _reconcile_bytes_like(
    val: Any,
    *,
    k: str,
    node: Mapping[str, Any],
    collection: str,
    rec_id: str,
    declared_encoding: str | None,
    declared_bytes_fields: Mapping[str, str] | None,
    allow_domain_words: frozenset[str],
    findings: list[RecordBindingFinding],
) -> None:
    """Canonicalize and reconcile ANY bytes-like/buffer value under a declared encoding or fail closed."""
    kl = k.lower()
    raw, err = _extract_bytes_raw(val)
    if err is not None or raw is None:
        findings.append(RecordBindingFinding("contract", "unknown", collection, rec_id, k, err or "unreadable_bytes_like"))
        return

    field_enc: str | None = None
    explicitly_declared = False
    if declared_bytes_fields:
        if k in declared_bytes_fields:
            field_enc = declared_bytes_fields[k]
            explicitly_declared = True
        elif kl in declared_bytes_fields:
            field_enc = declared_bytes_fields[kl]
            explicitly_declared = True
    if field_enc is None and declared_encoding is not None:
        field_enc = declared_encoding

    if field_enc is None or type(field_enc) is not str or not field_enc.strip():
        findings.append(
            RecordBindingFinding("contract", "unknown", collection, rec_id, k, "undeclared_bytes_encoding")
        )
        # Still inspect valid UTF-8 text so secrets/forbidden values block rather than hide under unknown.
        try:
            probe = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return
        if probe and "\x00" not in probe:
            if scan_secret_shapes(probe):
                findings.append(RecordBindingFinding("identity", "block", collection, rec_id, k, "secret_shape_in_bytes_field"))
            elif probe.strip():
                _scan_arbitrary_string_value(
                    probe,
                    k=k,
                    kl=kl,
                    node=node,
                    collection=collection,
                    rec_id=rec_id,
                    allow_domain_words=allow_domain_words,
                    findings=findings,
                )
        return

    enc_name = field_enc.strip()
    try:
        codec_info = codecs.lookup(enc_name)
    except LookupError:
        findings.append(
            RecordBindingFinding("contract", "unknown", collection, rec_id, k, "invalid_declared_encoding")
        )
        return
    if not getattr(codec_info, "_is_text_encoding", True):
        findings.append(
            RecordBindingFinding("contract", "unknown", collection, rec_id, k, "non_text_declared_encoding")
        )
        return

    try:
        decoded = raw.decode(enc_name, errors="strict")
    except (UnicodeDecodeError, LookupError):
        findings.append(
            RecordBindingFinding("contract", "unknown", collection, rec_id, k, "undecodable_bytes_like")
        )
        return

    if not raw:
        if not explicitly_declared:
            findings.append(
                RecordBindingFinding("contract", "unknown", collection, rec_id, k, "empty_bytes_like")
            )
        return

    if "\x00" in decoded:
        findings.append(
            RecordBindingFinding("contract", "unknown", collection, rec_id, k, "nul_bytes_in_decoded_text")
        )
        return

    if scan_secret_shapes(decoded):
        findings.append(
            RecordBindingFinding("identity", "block", collection, rec_id, k, "secret_shape_in_bytes_field")
        )
        return

    if decoded.strip():
        _scan_arbitrary_string_value(
            decoded,
            k=k,
            kl=kl,
            node=node,
            collection=collection,
            rec_id=rec_id,
            allow_domain_words=allow_domain_words,
            findings=findings,
        )


def _reconcile_mapping_key(
    raw_key: Any,
    *,
    cur_node: Mapping[str, Any],
    cur_col: str,
    rec_id: str,
    declared_fields: Mapping[str, frozenset[str]] | None,
    declared_encoding: str | None,
    declared_bytes_fields: Mapping[str, str] | None,
    allow_domain_words: frozenset[str],
    findings: list[RecordBindingFinding],
    is_multiset: bool = False,
) -> tuple[str | None, bool]:
    """Reconcile a mapping key in ANY mapping/multiset container.

    Returns ``(canonical_str_key_or_none, should_recurse_as_container)``.
    """
    if _is_bytes_like(raw_key):
        findings.append(
            RecordBindingFinding("contract", "unknown", cur_col, rec_id, "_bytes_key", "non_string_bytes_key")
        )
        _reconcile_bytes_like(
            raw_key,
            k="_bytes_key",
            node=cur_node,
            collection=cur_col,
            rec_id=rec_id,
            declared_encoding=declared_encoding,
            declared_bytes_fields=declared_bytes_fields,
            allow_domain_words=allow_domain_words,
            findings=findings,
        )
        return None, False
    if isinstance(raw_key, Mapping) or _is_iterable_container(raw_key) or _is_unmaterialized_iterable(raw_key):
        findings.append(
            RecordBindingFinding("contract", "unknown", cur_col, rec_id, "_non_str_key", "non_string_container_key")
        )
        return None, True
    if not isinstance(raw_key, (str, UserString)):
        if _is_known_primitive(raw_key):
            return None, False
        findings.append(
            RecordBindingFinding("contract", "unknown", cur_col, rec_id, "_unknown_key", "unknown_key_value_kind")
        )
        return None, False

    ks = str(raw_key)
    if not ks.strip():
        findings.append(
            RecordBindingFinding("identity", "block", cur_col, rec_id, "_empty_key", "empty_or_degenerate_key")
        )
        return ks, False
    if scan_secret_shapes(ks):
        findings.append(
            RecordBindingFinding("identity", "block", cur_col, rec_id, "_secret_key", "secret_shape_in_key")
        )
        return ks, False
    if any(ord(ch) > 127 for ch in ks) or _EXPLICIT_ESC_RE.search(ks):
        findings.append(
            RecordBindingFinding("identity", "unknown", cur_col, rec_id, "_obfuscated_key", "obfuscated_mapping_key")
        )
        return ks, False
    if _is_strict_placeholder(ks):
        findings.append(
            RecordBindingFinding("identity", "block", cur_col, rec_id, ks, "degenerate_mapping_key")
        )
        return ks, False

    is_declared_key = (
        declared_fields is not None
        and cur_col in declared_fields
        and ks in declared_fields[cur_col]
    )
    if is_declared_key:
        return ks, False

    # Any whitespace in an undeclared mapping key is prose/identity data, not a schema field name.
    if any(ch.isspace() for ch in ks):
        norm_ks = normalize_surface(ks)
        if _PLAIN_NEG_RE.search(norm_ks):
            findings.append(
                RecordBindingFinding("polarity", "block", cur_col, rec_id, f"_key:{ks}", "negated_mapping_key")
            )
            return ks, False
        mod = has_hedge_or_privative_modifier(ks, allow_words=allow_domain_words, allow_question_mark=False)
        if mod is not None:
            findings.append(
                RecordBindingFinding("polarity", "unknown", cur_col, rec_id, f"_key:{ks}", f"mapping_key_modifier:{mod}")
            )
            return ks, False
        pol = analyze_closed_polarity(
            ks,
            role="generic",
            extra_allowed_terms=tuple(allow_domain_words),
            strict_affirmed=True,
            allow_question_mark=False,
        )
        if pol.polarity == "negated":
            findings.append(
                RecordBindingFinding("polarity", "block", cur_col, rec_id, f"_key:{ks}", "negated_mapping_key")
            )
        elif pol.polarity != "affirmed":
            findings.append(
                RecordBindingFinding("identity", "block", cur_col, rec_id, f"_key:{ks}", "mapping_key_unbound_to_record_identity")
            )
        return ks, False

    if not is_declared_key and not _is_safe_hex_or_digest(ks):
        k_dparts, k_enc, k_unk = decode_obfuscated_variants(ks)
        if k_unk:
            findings.append(
                RecordBindingFinding("identity", "unknown", cur_col, rec_id, "_obfuscated_key", "obfuscated_mapping_key")
            )
            return ks, False
        if k_enc and k_dparts:
            for dv in k_dparts:
                if _reconcile_decoded_text_variant(
                    dv,
                    k=f"_key:{ks}",
                    node=cur_node,
                    collection=cur_col,
                    rec_id=rec_id,
                    allow_domain_words=allow_domain_words,
                    findings=findings,
                    reason_prefix="encoded_key",
                    require_bound_even_single_token=True,
                ):
                    return ks, False
            findings.append(
                RecordBindingFinding("contract", "unknown", cur_col, rec_id, "_obfuscated_key", "undeclared_encoded_mapping_key")
            )
            return ks, False

    if is_multiset:
        _scan_arbitrary_string_value(
            ks,
            k=f"_multiset_key:{ks}",
            kl=ks.lower(),
            node=cur_node,
            collection=cur_col,
            rec_id=rec_id,
            allow_domain_words=allow_domain_words,
            findings=findings,
        )
    return ks, False


def _scan_generic_record_node(
    node: Any,
    *,
    collection: str,
    record_id: str,
    as_of_dt: datetime | None,
    findings: list[RecordBindingFinding],
    counter: list[int],
    depth: int = 0,
    check_text_polarity: bool = True,
    allowed_declared_labels: frozenset[str] = frozenset(),
    allowed_enum_values: Mapping[str, frozenset[str]] | None = None,
    allow_domain_words: frozenset[str] = frozenset(),
    declared_fields: Mapping[str, frozenset[str]] | None = None,
    descriptive_fields: frozenset[str] = frozenset(),
    declared_encoding: str | None = None,
    declared_bytes_fields: Mapping[str, str] | None = None,
    declared_transfer_encodings: Mapping[str, str] | None = None,
) -> None:
    """Iteratively reconcile ANY nested position, container shape, or bytes-like value.

    Guarantees:
    - Shape-driven (ABC-based + buffer protocol), never a hardcoded type list.
    - Reconciles mapping keys identically to values at every depth (covers Counter/multisets,
      OrderedDict, defaultdict, ChainMap, UserDict, MappingProxyType, custom Mappings).
    - Canonicalizes UserString and str subclasses so they never split into single chars or skip.
    - Bytes-like/buffer values (bytes, bytearray, memoryview, array.array, custom buffers)
      decode strictly under a declared encoding or fail closed as unknown/block.
    - Unknown non-primitive objects fail closed as ``unknown`` (never pass-through).
    - Walks arbitrarily deep containers iteratively, detects cycles, rejects generators.
    """
    # Stack frame: (cur_node, cur_col, cur_rec_id, parent_key, parent_map, active_ids, cur_depth)
    stack: list[tuple[Any, str, str, str | None, Mapping[str, Any] | None, frozenset[int], int]] = [
        (node, collection, record_id, None, None, frozenset(), depth)
    ]
    while stack:
        cur_node, cur_col, cur_rec_id, parent_key, parent_map, active_ids, cur_depth = stack.pop()
        if counter[0] >= _GENERIC_MAX_WALK:
            findings.append(
                RecordBindingFinding(
                    "contract", "unknown", cur_col, cur_rec_id, "_walk_budget", "generic_walk_budget_exceeded"
                )
            )
            return
        if _is_bytes_like(cur_node):
            _reconcile_bytes_like(
                cur_node,
                k=parent_key or "_bytes",
                node=parent_map or {},
                collection=cur_col,
                rec_id=cur_rec_id,
                declared_encoding=declared_encoding,
                declared_bytes_fields=declared_bytes_fields,
                allow_domain_words=allow_domain_words,
                findings=findings,
            )
            continue
        if isinstance(cur_node, (str, UserString)):
            sval = str(cur_node)
            pk = parent_key or "item"
            if sval.strip():
                _scan_arbitrary_string_value(
                    sval,
                    k=pk,
                    kl=pk.lower(),
                    node=parent_map or {},
                    collection=cur_col,
                    rec_id=cur_rec_id,
                    allow_domain_words=allow_domain_words,
                    findings=findings,
                )
            continue
        if _is_unmaterialized_iterable(cur_node):
            findings.append(
                RecordBindingFinding(
                    "contract", "unknown", cur_col, cur_rec_id, parent_key or "_iterable", "unmaterialized_iterable_container"
                )
            )
            continue
        nid = id(cur_node)
        if isinstance(cur_node, Mapping) or _is_iterable_container(cur_node):
            if nid in active_ids:
                findings.append(
                    RecordBindingFinding(
                        "contract", "unknown", cur_col, cur_rec_id, parent_key or "_cycle", "cyclic_container_unverified"
                    )
                )
                continue
            next_active = active_ids | {nid}
        else:
            if not _is_known_primitive(cur_node):
                findings.append(
                    RecordBindingFinding(
                        "contract", "unknown", cur_col, cur_rec_id, parent_key or "_value", "unknown_value_kind"
                    )
                )
            continue
        counter[0] += 1

        if isinstance(cur_node, Mapping):
            is_multiset = isinstance(cur_node, Counter)
            rec_id = cur_rec_id
            for idk in ("record_id", "item_id", "id", "case_id", "document_id", "page_id", "node_id", "step_id", "job_id", "run_id", "claim_id", "edge_id", "surface_id", "event_id", "context_id", "finding_id", "move_id", "consent_id"):
                iv = cur_node.get(idk)
                if isinstance(iv, (str, UserString)) and str(iv).strip():
                    rec_id = str(iv).strip()
                    break
            if declared_fields is not None and cur_col in declared_fields:
                allowed_ks = declared_fields[cur_col]
                for rk in cur_node:
                    if not isinstance(rk, (str, UserString)) or str(rk) not in allowed_ks:
                        findings.append(
                            RecordBindingFinding("contract", "unknown", cur_col, rec_id, str(rk), "undeclared_field")
                        )
            # Build sibling domain tokens for descriptive label binding (excluding label keys themselves).
            sibling_tokens: set[str] = set()
            for sk, sv in cur_node.items():
                if not isinstance(sk, (str, UserString)) or not isinstance(sv, (str, UserString)) or not str(sv).strip():
                    continue
                sks = str(sk)
                svs = str(sv)
                skl = sks.lower()
                if skl in _GENERIC_IDENTITY_KEYS or skl.endswith("_label") or skl in _GENERIC_SKIP_TEXT_KEYS:
                    if skl in ("page_path", "source_file"):
                        sibling_tokens.update(_raw_identity_tokens(svs))
                    continue
                sibling_tokens.update(_raw_identity_tokens(svs))
            # Push children in reverse so findings remain deterministic.
            pending_children: list[tuple[Any, str, str, str | None, Mapping[str, Any] | None, frozenset[int], int]] = []
            for raw_k, raw_v in cur_node.items():
                canon_k, k_is_container = _reconcile_mapping_key(
                    raw_k,
                    cur_node=cur_node,
                    cur_col=cur_col,
                    rec_id=rec_id,
                    declared_fields=declared_fields,
                    declared_encoding=declared_encoding,
                    declared_bytes_fields=declared_bytes_fields,
                    allow_domain_words=allow_domain_words,
                    findings=findings,
                    is_multiset=is_multiset,
                )
                if k_is_container:
                    pending_children.append((raw_k, cur_col, rec_id, "_key", cur_node, next_active, cur_depth + 1))

                v = str(raw_v) if isinstance(raw_v, UserString) or (isinstance(raw_v, str) and type(raw_v) is not str) else raw_v
                v_is_bytes = _is_bytes_like(v)
                is_container = isinstance(v, Mapping) or _is_iterable_container(v) or _is_unmaterialized_iterable(v)

                if canon_k is None:
                    fk = str(raw_k)
                    if v_is_bytes:
                        _reconcile_bytes_like(
                            v,
                            k=fk,
                            node=cur_node,
                            collection=cur_col,
                            rec_id=rec_id,
                            declared_encoding=declared_encoding,
                            declared_bytes_fields=declared_bytes_fields,
                            allow_domain_words=allow_domain_words,
                            findings=findings,
                        )
                    elif is_container:
                        pending_children.append((v, cur_col, rec_id, fk, cur_node, next_active, cur_depth + 1))
                    elif type(v) is str and v.strip():
                        _scan_arbitrary_string_value(
                            v,
                            k=fk,
                            kl=fk.lower(),
                            node=cur_node,
                            collection=cur_col,
                            rec_id=rec_id,
                            allow_domain_words=allow_domain_words,
                            findings=findings,
                            declared_transfer_encodings=declared_transfer_encodings,
                        )
                    elif not _is_known_primitive(v):
                        findings.append(
                            RecordBindingFinding("contract", "unknown", cur_col, rec_id, fk, "unknown_value_kind")
                        )
                    continue

                k = canon_k
                kl = k.lower()
                if v_is_bytes:
                    _reconcile_bytes_like(
                        v,
                        k=k,
                        node=cur_node,
                        collection=cur_col,
                        rec_id=rec_id,
                        declared_encoding=declared_encoding,
                        declared_bytes_fields=declared_bytes_fields,
                        allow_domain_words=allow_domain_words,
                        findings=findings,
                    )
                    continue
                if kl in _GENERIC_SKIP_TEXT_KEYS and not is_container:
                    if kl.endswith("_at_utc") and type(v) is str and v.strip():
                        dt = _parse_iso_utc(v)
                        if dt is None:
                            findings.append(
                                RecordBindingFinding("state", "block", cur_col, rec_id, k, "invalid_timestamp")
                            )
                        elif as_of_dt is not None and dt > as_of_dt and kl not in ("valid_to_utc", "valid_from_utc"):
                            findings.append(
                                RecordBindingFinding("state", "unknown", cur_col, rec_id, k, "timestamp_after_as_of")
                            )
                    elif type(v) is not str and not _is_known_primitive(v):
                        findings.append(
                            RecordBindingFinding("contract", "unknown", cur_col, rec_id, k, "unknown_value_kind")
                        )
                    continue
                if (kl in _GENERIC_DESCRIPTOR_SKIP_LABELS or kl in descriptive_fields) and not is_container:
                    if type(v) is not str and not _is_known_primitive(v):
                        findings.append(
                            RecordBindingFinding("contract", "unknown", cur_col, rec_id, k, "unknown_value_kind")
                        )
                    continue
                if (
                    allowed_enum_values
                    and kl in allowed_enum_values
                    and type(v) is str
                    and v.strip() in allowed_enum_values[kl]
                ):
                    if scan_secret_shapes(v):
                        findings.append(
                            RecordBindingFinding("identity", "block", cur_col, rec_id, k, "secret_shape_in_identity")
                        )
                    continue
                if kl == "owner_label" or _is_actor_id_field(kl):
                    if type(v) is str and v.strip():
                        a_err = _check_actor_id_strict(v, allow_service_prefix=(kl == "owner_label"))
                        if a_err is not None:
                            findings.append(RecordBindingFinding("identity", a_err[0], cur_col, rec_id, k, a_err[1]))
                        continue
                    if is_container:
                        findings.append(
                            RecordBindingFinding("identity", "block", cur_col, rec_id, k, "non_string_identity_or_label_value")
                        )
                        pending_children.append(
                            (v, f"{cur_col}.{k}" if cur_col != "_root" else k, rec_id, k, cur_node, next_active, cur_depth + 1)
                        )
                        continue
                if _is_strict_claim_label_field(kl):
                    if type(v) is str and v.strip():
                        if v.strip().lower() not in allowed_declared_labels:
                            l_err = _check_declared_label_strict(v.strip())
                            if l_err is not None:
                                sev, rsn = l_err
                                axis = "identity" if rsn in ("identifier_shaped_label", "secret_shape_in_label", "degenerate_label") else "polarity"
                                findings.append(RecordBindingFinding(axis, sev, cur_col, rec_id, k, rsn))
                        continue
                    if is_container:
                        findings.append(
                            RecordBindingFinding("identity", "block", cur_col, rec_id, k, "non_string_identity_or_label_value")
                        )
                        pending_children.append(
                            (v, f"{cur_col}.{k}" if cur_col != "_root" else k, rec_id, k, cur_node, next_active, cur_depth + 1)
                        )
                        continue
                is_label_field = kl in _GENERIC_IDENTITY_KEYS or kl.endswith("_label")
                if is_label_field and type(v) is str and v.strip():
                    if contains_identifier_label(v):
                        findings.append(
                            RecordBindingFinding("identity", "block", cur_col, rec_id, k, "identifier_shaped_label")
                        )
                    elif scan_secret_shapes(v):
                        findings.append(
                            RecordBindingFinding("identity", "block", cur_col, rec_id, k, "secret_shape_in_identity")
                        )
                    elif _is_degenerate_identity(v):
                        findings.append(
                            RecordBindingFinding("identity", "block", cur_col, rec_id, k, "degenerate_identity_field")
                        )
                    elif _check_identity_obfuscation(v):
                        findings.append(
                            RecordBindingFinding("identity", "unknown", cur_col, rec_id, k, "obfuscated_identity_field")
                        )
                    elif _PLAIN_NEG_RE.search(normalize_surface(v)):
                        findings.append(
                            RecordBindingFinding("polarity", "block", cur_col, rec_id, k, "negated_label")
                        )
                    else:
                        mod = has_hedge_or_privative_modifier(
                            v.replace("_", " ").replace("-", " "),
                            allow_words=allow_domain_words,
                            allow_question_mark=False,
                        )
                        if mod is not None:
                            findings.append(
                                RecordBindingFinding("polarity", "unknown", cur_col, rec_id, k, f"label_modifier:{mod}")
                            )
                        elif kl not in _GENERIC_DESCRIPTIVE_LABELS and (" " in v.strip()):
                            lbl_toks = _raw_identity_tokens(v)
                            if sibling_tokens:
                                if (not lbl_toks) or not (lbl_toks & sibling_tokens):
                                    findings.append(
                                        RecordBindingFinding("identity", "block", cur_col, rec_id, k, "label_unbound_to_record_identity")
                                    )
                            else:
                                pol = analyze_closed_polarity(
                                    v,
                                    role="generic",
                                    extra_allowed_terms=tuple(allow_domain_words),
                                    strict_affirmed=True,
                                    allow_question_mark=False,
                                )
                                if pol.polarity == "negated":
                                    findings.append(
                                        RecordBindingFinding("polarity", "block", cur_col, rec_id, k, "negated_label")
                                    )
                                elif pol.polarity != "affirmed":
                                    findings.append(
                                        RecordBindingFinding("identity", "block", cur_col, rec_id, k, "label_unbound_to_record_identity")
                                    )
                    continue
                if is_label_field and is_container:
                    findings.append(
                        RecordBindingFinding("identity", "block", cur_col, rec_id, k, "non_string_identity_or_label_value")
                    )
                    pending_children.append(
                        (v, f"{cur_col}.{k}" if cur_col != "_root" else k, rec_id, k, cur_node, next_active, cur_depth + 1)
                    )
                    continue
                if kl in _GENERIC_PROSE_KEYS and type(v) is str and v.strip():
                    if scan_secret_shapes(v):
                        findings.append(
                            RecordBindingFinding("text_binding", "block", cur_col, rec_id, k, "secret_shape_in_text")
                        )
                        continue
                    if not check_text_polarity:
                        continue
                    if is_degenerate_text(v):
                        findings.append(
                            RecordBindingFinding("text_binding", "block", cur_col, rec_id, k, "degenerate_text_field")
                        )
                        continue
                    decoded_parts, _, unk_enc = decode_obfuscated_variants(v)
                    if unk_enc:
                        findings.append(
                            RecordBindingFinding("polarity", "unknown", cur_col, rec_id, k, "obfuscated_text_unknown")
                        )
                        continue
                    for cand in [v] + decoded_parts:
                        if _PLAIN_NEG_RE.search(normalize_surface(cand)):
                            findings.append(
                                RecordBindingFinding("polarity", "block", cur_col, rec_id, k, "negated_text_field")
                            )
                            break
                        mod = has_hedge_or_privative_modifier(
                            cand, allow_words=allow_domain_words, allow_question_mark=False
                        )
                        if mod is not None:
                            findings.append(
                                RecordBindingFinding("polarity", "unknown", cur_col, rec_id, k, f"text_modifier:{mod}")
                            )
                            break
                    continue
                if type(v) is str and v.strip():
                    if kl in _GENERIC_DATA_PAYLOAD_KEYS:
                        if scan_secret_shapes(v):
                            findings.append(RecordBindingFinding("identity", "block", cur_col, rec_id, k, "secret_shape_in_field"))
                        continue
                    _scan_arbitrary_string_value(
                        v,
                        k=k,
                        kl=kl,
                        node=cur_node,
                        collection=cur_col,
                        rec_id=rec_id,
                        allow_domain_words=allow_domain_words,
                        findings=findings,
                        declared_transfer_encodings=declared_transfer_encodings,
                    )
                    continue
                if is_container:
                    pending_children.append(
                        (v, f"{cur_col}.{k}" if cur_col != "_root" else k, rec_id, k, cur_node, next_active, cur_depth + 1)
                    )
                elif not _is_known_primitive(v) and type(v) is not str:
                    findings.append(
                        RecordBindingFinding("contract", "unknown", cur_col, rec_id, k, "unknown_value_kind")
                    )
            for child in reversed(pending_children):
                stack.append(child)
        elif _is_iterable_container(cur_node):
            pk = parent_key or "item"
            pkl = pk.lower()
            ctx_map = parent_map if isinstance(parent_map, Mapping) else {}
            pending_seq: list[tuple[Any, str, str, str | None, Mapping[str, Any] | None, frozenset[int], int]] = []
            for idx, raw_elem in enumerate(cur_node):
                elem_id = f"{cur_rec_id}[{idx}]"
                if _is_bytes_like(raw_elem):
                    _reconcile_bytes_like(
                        raw_elem,
                        k=f"{pk}[{idx}]",
                        node=ctx_map,
                        collection=cur_col,
                        rec_id=elem_id,
                        declared_encoding=declared_encoding,
                        declared_bytes_fields=declared_bytes_fields,
                        allow_domain_words=allow_domain_words,
                        findings=findings,
                    )
                    continue
                elem = str(raw_elem) if isinstance(raw_elem, UserString) or (isinstance(raw_elem, str) and type(raw_elem) is not str) else raw_elem
                if isinstance(elem, Mapping) or _is_iterable_container(elem) or _is_unmaterialized_iterable(elem):
                    pending_seq.append((elem, cur_col, elem_id, parent_key, ctx_map, next_active, cur_depth + 1))
                elif type(elem) is str and elem.strip():
                    if pkl in descriptive_fields:
                        if scan_secret_shapes(elem):
                            findings.append(RecordBindingFinding("identity", "block", cur_col, elem_id, pk, "secret_shape_in_field"))
                        continue
                    if (
                        allowed_enum_values
                        and pkl in allowed_enum_values
                        and elem.strip() in allowed_enum_values[pkl]
                    ):
                        if scan_secret_shapes(elem):
                            findings.append(RecordBindingFinding("identity", "block", cur_col, elem_id, pk, "secret_shape_in_identity"))
                        continue
                    _scan_arbitrary_string_value(
                        elem,
                        k=f"{pk}[{idx}]",
                        kl=pkl,
                        node=ctx_map,
                        collection=cur_col,
                        rec_id=elem_id,
                        allow_domain_words=allow_domain_words,
                        findings=findings,
                        declared_transfer_encodings=declared_transfer_encodings,
                    )
                elif not _is_known_primitive(elem) and type(elem) is not str:
                    findings.append(
                        RecordBindingFinding("contract", "unknown", cur_col, elem_id, f"{pk}[{idx}]", "unknown_value_kind")
                    )
            for child in reversed(pending_seq):
                stack.append(child)


def verify_generic_favourable_records(
    surface: str,
    records: Mapping[str, Any] | Sequence[Any] | None,
    *,
    declared_label: str | None = None,
    as_of_utc: str | None = None,
    require_non_empty: bool = True,
    check_text_polarity: bool = True,
    allowed_declared_labels: frozenset[str] = frozenset(),
    allowed_enum_values: Mapping[str, frozenset[str]] | None = None,
    allow_domain_words: frozenset[str] = frozenset(),
    declared_fields: Mapping[str, frozenset[str]] | None = None,
    descriptive_fields: frozenset[str] = frozenset(),
    declared_encoding: str | None = None,
    declared_bytes_fields: Mapping[str, str] | None = None,
    declared_transfer_encodings: Mapping[str, str] | None = None,
) -> RecordBindingResult:
    """Universal whole-record binding check for registered non-onto favourable-verdict surfaces."""
    findings: list[RecordBindingFinding] = []
    if surface not in FAVOURABLE_SURFACE_REGISTRY and surface not in SURFACE_BINDING_CONTRACTS:
        findings.append(
            RecordBindingFinding("contract", "unknown", "_contract", surface, "surface", "unregistered_surface_contract")
        )
        return RecordBindingResult(
            surface=surface,
            input_digest=canonical_input_digest({"surface": surface, "unregistered": True}),
            guard_version=GUARD_VERSION,
            ok=False,
            has_block=False,
            has_unknown=True,
            findings=tuple(findings),
        )

    if records is None or not (isinstance(records, Mapping) or _is_iterable_container(records)):
        findings.append(
            RecordBindingFinding("contract", "unknown", "_root", surface, "records", "missing_or_invalid_records")
        )
        return RecordBindingResult(
            surface=surface,
            input_digest=canonical_input_digest({"surface": surface, "missing": True}),
            guard_version=GUARD_VERSION,
            ok=False,
            has_block=False,
            has_unknown=True,
            findings=tuple(findings),
        )

    try:
        input_digest = canonical_input_digest({"surface": surface, "records": records, "as_of_utc": as_of_utc})
    except ValueError:
        findings.append(
            RecordBindingFinding("contract", "unknown", "_root", surface, "records", "cyclic_container_unverified")
        )
        return RecordBindingResult(
            surface=surface,
            input_digest=canonical_input_digest({"surface": surface, "cyclic": True}),
            guard_version=GUARD_VERSION,
            ok=False,
            has_block=False,
            has_unknown=True,
            findings=tuple(findings),
        )
    as_of_dt = _parse_iso_utc(as_of_utc) if as_of_utc is not None else None
    if as_of_utc is not None and as_of_dt is None:
        findings.append(
            RecordBindingFinding("state", "block", "_root", surface, "as_of_utc", "invalid_as_of_timestamp")
        )

    if require_non_empty and len(records) == 0:
        findings.append(
            RecordBindingFinding("inventory", "unknown", "_root", surface, "records", "empty_required_records")
        )

    if declared_label is not None and type(declared_label) is str and declared_label.strip():
        _dl_norm = declared_label.strip().lower()
        if _dl_norm not in allowed_declared_labels:
            lbl_err = _check_declared_label_strict(declared_label.strip())
            if lbl_err is not None:
                sev, rsn = lbl_err
                axis = "identity" if rsn in ("identifier_shaped_label", "secret_shape_in_label", "degenerate_label") else "polarity"
                findings.append(
                    RecordBindingFinding(axis, sev, "_root", surface, "declared_label", rsn)
                )
            elif _check_identity_obfuscation(declared_label):
                findings.append(
                    RecordBindingFinding("identity", "unknown", "_root", surface, "declared_label", "obfuscated_label")
                )

    counter = [0]
    _scan_generic_record_node(
        records,
        collection="_root",
        record_id=surface,
        as_of_dt=as_of_dt,
        findings=findings,
        counter=counter,
        check_text_polarity=check_text_polarity,
        allowed_declared_labels=allowed_declared_labels,
        allowed_enum_values=allowed_enum_values,
        allow_domain_words=allow_domain_words,
        declared_fields=declared_fields,
        descriptive_fields=descriptive_fields,
        declared_encoding=declared_encoding,
        declared_bytes_fields=declared_bytes_fields,
        declared_transfer_encodings=declared_transfer_encodings,
    )

    has_block = any(f.severity == "block" for f in findings)
    has_unknown = any(f.severity == "unknown" for f in findings)
    return RecordBindingResult(
        surface=surface,
        input_digest=input_digest,
        guard_version=GUARD_VERSION,
        ok=not findings,
        has_block=has_block,
        has_unknown=has_unknown,
        findings=tuple(findings),
        checked_counts={"nodes_visited": counter[0]},
        declared_counts={},
    )


def guard_favourable_verdict(
    *,
    surface: str,
    candidate_verdict: str,
    records: Mapping[str, Any] | Sequence[Any] | None,
    inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    declared_label: str | None = None,
    unknown_verdict: str = "unknown_incomplete",
    polarity_unknown_verdict: str = "unknown_polarity",
    blocked_verdict: str | None = None,
    require_non_empty: bool = True,
    check_text_polarity: bool = True,
    allowed_declared_labels: frozenset[str] = frozenset(),
    allowed_enum_values: Mapping[str, frozenset[str]] | None = None,
    allow_domain_words: frozenset[str] = frozenset(),
    declared_fields: Mapping[str, frozenset[str]] | None = None,
    descriptive_fields: frozenset[str] = frozenset(),
    declared_encoding: str | None = None,
    declared_bytes_fields: Mapping[str, str] | None = None,
    declared_transfer_encodings: Mapping[str, str] | None = None,
) -> tuple[str, list[RecordBindingFinding], str | None, bool]:
    """Universal fail-closed gate for EVERY favourable-verdict spelling.

    - Always redacts identifier-shaped labels (including home paths, IPv4/IPv6,
      localhost:port, hostnames, emails, user-IDs) regardless of verdict.
    - When ``candidate_verdict`` is in the favourable class (complete, clean,
      faithful, approved, verified, reconciled, certified, healthy, etc.),
      routes through ``SURFACE_BINDING_CONTRACTS`` (strict declarative shape)
      or ``FAVOURABLE_SURFACE_REGISTRY`` (generic whole-record binding).
    - Any unregistered surface or skipped/failing check fails closed to
      ``unknown_verdict`` / ``polarity_unknown_verdict`` / ``blocked_verdict``.
    """
    safe_lbl, lbl_redacted = redact_identifier_label(declared_label)
    if not is_favourable_verdict(candidate_verdict):
        return candidate_verdict, [], safe_lbl, lbl_redacted

    if surface in SURFACE_BINDING_CONTRACTS and isinstance(records, Mapping):
        return guard_surface_complete(
            surface=surface,
            candidate_verdict=candidate_verdict,
            records=records,
            inventory=inventory,
            as_of_utc=as_of_utc,
            declared_label=declared_label,
            unknown_verdict=unknown_verdict,
            polarity_unknown_verdict=polarity_unknown_verdict,
            blocked_verdict=blocked_verdict,
        )

    res = verify_generic_favourable_records(
        surface=surface,
        records=records,
        declared_label=declared_label,
        as_of_utc=as_of_utc,
        require_non_empty=require_non_empty,
        check_text_polarity=check_text_polarity,
        allowed_declared_labels=allowed_declared_labels,
        allowed_enum_values=allowed_enum_values,
        allow_domain_words=allow_domain_words,
        declared_fields=declared_fields,
        descriptive_fields=descriptive_fields,
        declared_encoding=declared_encoding,
        declared_bytes_fields=declared_bytes_fields,
        declared_transfer_encodings=declared_transfer_encodings,
    )
    if lbl_redacted and not any(f.field == "declared_label" for f in res.findings):
        all_f = res.findings + (
            RecordBindingFinding("identity", "block", "_root", surface, "declared_label", "identifier_shaped_label"),
        )
        res = RecordBindingResult(
            surface=res.surface,
            input_digest=res.input_digest,
            guard_version=res.guard_version,
            ok=False,
            has_block=True,
            has_unknown=res.has_unknown,
            findings=all_f,
            checked_counts=res.checked_counts,
            declared_counts=res.declared_counts,
        )
    v, fs = guard_complete_verdict(
        surface=surface,
        candidate_verdict=candidate_verdict,
        complete_verdicts=frozenset({candidate_verdict}),
        binding_result=res,
        expected_input_digest=res.input_digest,
        unknown_verdict=unknown_verdict,
        polarity_unknown_verdict=polarity_unknown_verdict,
        blocked_verdict=blocked_verdict,
    )
    return v, fs, safe_lbl, lbl_redacted
