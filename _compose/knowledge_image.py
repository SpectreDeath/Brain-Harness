"""Portable knowledge image core (offline, stdlib only).

Concept mined from the public ``HiveForensics-AI/knolo-core`` design idea
(integrity != truth; SATISFIED means declared requirements met, never claim
proven). Independent implementation: no code copied, no MCP/container stack.

Invariants (asserted by tests, not prose):

* **Integrity != Truth**: a valid digest/root/seal proves *what* artifact and
  entries were mounted and returned — never that a claim is true.
  ``claim_proven`` is ALWAYS ``False``; ``absence_claimable`` is ALWAYS
  ``False`` (an image lacking an entry never proves it does not exist
  elsewhere).
* **Read-only verified mount**: mounting checks every entry digest against the
  manifest and the computed state root against the declared/expected root.
  Mismatch, missing entry, or unparseable manifest yields ``refused`` or
  ``unknown`` — never partial-silent.
* **Canonicalization**: duplicate JSON keys, non-finite numbers, homoglyph or
  zero-width characters in identifiers, booleans where ints are expected, and
  case variants of vocabulary labels are rejected. Entry order and key order
  do not change the state root.
* **Composition preserves conflicts**: composing two images produces a merged
  view whose composition root binds both source roots. Neither image mutates.
  Same ``claim_id`` with differing digest/stance/content or same entry with
  differing provenance produces an explicit conflict record — never silently
  resolved.
* **Shape over label**: image names or authority labels like ``"verified"`` or
  ``"authoritative"`` are treated strictly as declared labels and never upgrade
  mount status or verdicts.
* **Policy floors**: unknown keys at manifest/entry/provenance/temporal/query/
  policy level block. ``trust_image``, ``skip_digest``, ``ignore_opposition``,
  ``resolve_conflicts`` are rejected as unknown keys. ``policy=None`` uses
  bounded defaults, never weaker than floors.
* **Tamper-evident seals (unkeyed SHA-256)**: ``kimg:``/``kcmp:``/``kir:`` are
  unkeyed SHA-256 checksums, not keyed cryptographic signatures.
  ``verify_query_receipt`` re-derives roots, returned set, and verdict from raw
  manifest(s) + query and rejects supplied/re-sealed receipts that disagree.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any
import unicodedata

MANIFEST_SCHEMA = "knowledge_image.manifest/1"
ENTRY_SCHEMA = "knowledge_image.entry/1"
POLICY_SCHEMA = "knowledge_image.policy/1"
QUERY_SCHEMA = "knowledge_image.query/1"
MOUNT_SCHEMA = "knowledge_image.mount/1"
COMPOSITION_SCHEMA = "knowledge_image.composition/1"
RECEIPT_SCHEMA = "knowledge_image.receipt/1"

ROOT_PREFIX = "kimg:"
COMP_ROOT_PREFIX = "kcmp:"
ENTRY_DIGEST_PREFIX = "sha256:"
RECEIPT_SEAL_PREFIX = "kir:"
MOUNT_SEAL_PREFIX = "kmt:"

VALID_ENTRY_KINDS = ("source", "chunk", "claim")
VALID_STANCES = ("support", "opposition", "qualification")
KNOWLEDGE_STATUSES = ("mounted", "refused", "unknown")
QUERY_VERDICTS = ("satisfied", "insufficient", "conflict", "refused", "unknown")

# Strict ASCII-safe identifier discipline prevents homoglyphs & zero-width chars.
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_ENTRY_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_ROOT_RX = re.compile(r"^kimg:[0-9a-f]{64}$")
_COMP_ROOT_RX = re.compile(r"^kcmp:[0-9a-f]{64}$")
_SEAL_RX = re.compile(r"^kir:[0-9a-f]{64}$")
_MOUNT_SEAL_RX = re.compile(r"^kmt:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_FUTURE_SECONDS = 60
MAX_TEXT_LEN = 65_536

# Policy floors/ceilings/defaults (caller may tighten, never weaken).
MAX_ENTRIES_FLOOR = 1
MAX_ENTRIES_CEILING = 5_000
MAX_ENTRY_BYTES_FLOOR = 256
MAX_ENTRY_BYTES_CEILING = 1_048_576
MAX_MANIFEST_BYTES_FLOOR = 1_024
MAX_MANIFEST_BYTES_CEILING = 8_388_608
MAX_TTL_FLOOR_SECONDS = 60
MAX_TTL_CEILING_SECONDS = 30 * 86_400

DEFAULT_POLICY: dict[str, Any] = {
    "max_entries": 500,
    "max_entry_bytes": 65_536,
    "max_manifest_bytes": 4 * 1024 * 1024,
    "max_ttl_seconds": 86_400,
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}
ALLOWED_MANIFEST_KEYS = frozenset(
    {
        "schema",
        "image_id",
        "image_name",
        "created_at",
        "ttl_seconds",
        "authority_label",
        "provenance",
        "entries",
        "state_root",
    }
)
ALLOWED_ENTRY_KEYS = frozenset(
    {
        "entry_id",
        "kind",
        "claim_id",
        "stance",
        "content",
        "provenance",
        "temporal",
        "authority_label",
        "entry_digest",
    }
)
ALLOWED_PROVENANCE_KEYS = frozenset({"origin_label", "captured_at", "derivation", "source_id"})
ALLOWED_TEMPORAL_KEYS = frozenset({"valid_from", "valid_until"})
PLAN_SCHEMA = "knowledge_image.plan/1"
EVIDENCE_RECEIPT_SCHEMA = "knowledge_image.evidence_receipt/1"
KG_TRIPLES_SCHEMA = "portal_core.kg_triples/1"

MIN_SUPPORT_FLOOR = 1
MIN_SUPPORT_CEILING = 100

ALLOWED_PLAN_KEYS = frozenset(
    {
        "schema",
        "claim_id",
        "min_independent_support",
        "require_opposition_surfaced",
        "as_of",
        "authority_labels",
        "scope",
    }
)

ALLOWED_QUERY_KEYS = frozenset({"schema", "claim_id", "kinds", "stances", "scope", "as_of", "authority_labels"})

KNOWLEDGE_IMAGE_LIMITATIONS: tuple[str, ...] = (
    "Integrity != truth: matching digests, state roots, and receipts prove what artifact and entries were used, never that any claim is true (claim_proven is always false).",
    "absence_claimable is always false: an image lacking an entry never proves the entry does not exist elsewhere.",
    "Unkeyed SHA-256 seals (kimg:/kcmp:/kir:) are tamper-evident checksums, not keyed cryptographic signatures; anyone can construct a self-consistent image.",
    "Provenance, authority labels, and temporal applicability are declared data, not externally attested; image names like 'verified' or 'authoritative' never upgrade verdicts.",
    "as_of is caller-supplied; staleness hiding is bounded only when mount/verify receives an independent as_of timestamp.",
    "No live MCP mount or container runtime is implemented; knowledge images are offline portable JSON artifacts only.",
)


class KnowledgeImageFailure(ValueError):
    """Fail-closed validation, canonicalization, policy, or integrity error."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(f"{reason}: {message}")
        self.reason = reason
        self.message = message


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise KnowledgeImageFailure("duplicate_json_key", f"Duplicate JSON key {k!r} rejected")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise KnowledgeImageFailure("non_finite_json_constant", f"Non-finite JSON constant rejected: {token}")


def canonical_json(obj: Any) -> str:
    """Serialize canonically (sorted keys, compact separators, ASCII, no NaN/Inf)."""
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise KnowledgeImageFailure("canonicalization_error", f"Cannot canonicalize value: {exc}") from exc


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strict_loads(raw_text: str, *, max_bytes: int = DEFAULT_POLICY["max_manifest_bytes"]) -> Any:
    """Parse JSON strictly, rejecting duplicate keys, NaN/Infinity, and oversize input."""
    if not isinstance(raw_text, str):
        raise KnowledgeImageFailure("invalid_manifest_type", "Manifest JSON text must be a string")
    raw_bytes = raw_text.encode("utf-8")
    if len(raw_bytes) > max_bytes:
        raise KnowledgeImageFailure("manifest_oversize", f"Manifest exceeds {max_bytes} bytes")
    if not raw_text.strip():
        raise KnowledgeImageFailure("empty_manifest", "Manifest JSON text is empty")
    try:
        return json.loads(raw_text, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise KnowledgeImageFailure("malformed_json", f"Invalid JSON: {exc}") from exc


def _check_unknown_keys(obj: dict[str, Any], allowed: frozenset[str], ctx: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise KnowledgeImageFailure("unknown_key", f"Unknown key(s) in {ctx}: {unknown}")


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val:
        raise KnowledgeImageFailure("invalid_id", f"{field} must be a non-empty ASCII identifier string")
    for ch in val:
        if unicodedata.category(ch) == "Cf" or ord(ch) < 0x20 or ord(ch) > 0x7E:
            raise KnowledgeImageFailure("invalid_id_char", f"{field} contains disallowed control/format/non-ASCII char")
    if not _SAFE_ID_RX.match(val):
        raise KnowledgeImageFailure("invalid_id", f"{field} value {val!r} does not match safe identifier pattern")
    return val


def _check_clean_label(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise KnowledgeImageFailure("invalid_label", f"{field} must be a non-empty string")
    if any(unicodedata.category(ch) == "Cf" for ch in val):
        raise KnowledgeImageFailure("invalid_label_char", f"{field} contains disallowed zero-width/format char")
    return val.strip()


def _check_strict_int_range(val: Any, field: str, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise KnowledgeImageFailure("invalid_int", f"{field} must be a strict integer")
    # Guard against huge integer DoS (e.g., 10**400) before range formatting.
    if val < lo or val > hi:
        raise KnowledgeImageFailure("int_out_of_range", f"{field} must be in [{lo}, {hi}]")
    return val


def parse_iso_utc(raw: Any, field: str) -> datetime:
    if not isinstance(raw, str) or not _ISO_DT_Z_RX.match(raw):
        raise KnowledgeImageFailure("invalid_timestamp", f"{field} must be strict UTC ISO-8601 (YYYY-MM-DDTHH:MM:SSZ)")
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise KnowledgeImageFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {raw!r}") from exc


def _validate_policy(raw: Any) -> dict[str, Any]:
    if raw is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, dict):
        raise KnowledgeImageFailure("invalid_policy", "policy must be an object or null")
    _check_unknown_keys(raw, ALLOWED_POLICY_KEYS, "policy")
    if "schema" in raw and raw["schema"] != POLICY_SCHEMA:
        raise KnowledgeImageFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    out = dict(DEFAULT_POLICY)
    bounds = {
        "max_entries": (MAX_ENTRIES_FLOOR, MAX_ENTRIES_CEILING),
        "max_entry_bytes": (MAX_ENTRY_BYTES_FLOOR, MAX_ENTRY_BYTES_CEILING),
        "max_manifest_bytes": (MAX_MANIFEST_BYTES_FLOOR, MAX_MANIFEST_BYTES_CEILING),
        "max_ttl_seconds": (MAX_TTL_FLOOR_SECONDS, MAX_TTL_CEILING_SECONDS),
    }
    for key, (lo, hi) in bounds.items():
        if key in raw and raw[key] is not None:
            out[key] = _check_strict_int_range(raw[key], f"policy.{key}", lo, hi)
    return out


def _validate_provenance(raw: Any, ctx: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise KnowledgeImageFailure("invalid_provenance", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_PROVENANCE_KEYS, ctx)
    origin = _check_clean_label(raw.get("origin_label"), f"{ctx}.origin_label")
    captured_at = raw.get("captured_at")
    parse_iso_utc(captured_at, f"{ctx}.captured_at")
    derivation = _check_clean_id(raw.get("derivation"), f"{ctx}.derivation")
    out: dict[str, Any] = {
        "origin_label": origin,
        "captured_at": captured_at,
        "derivation": derivation,
    }
    if "source_id" in raw and raw["source_id"] is not None:
        out["source_id"] = _check_clean_id(raw["source_id"], f"{ctx}.source_id")
    return out


def _validate_temporal(raw: Any, ctx: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise KnowledgeImageFailure("invalid_temporal", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_TEMPORAL_KEYS, ctx)
    vf = raw.get("valid_from")
    vu = raw.get("valid_until")
    vf_dt = parse_iso_utc(vf, f"{ctx}.valid_from")
    vu_dt = parse_iso_utc(vu, f"{ctx}.valid_until")
    if vu_dt < vf_dt:
        raise KnowledgeImageFailure("invalid_temporal_window", f"{ctx}.valid_until precedes valid_from")
    return {"valid_from": vf, "valid_until": vu}


def compute_entry_digest(entry: dict[str, Any]) -> str:
    """Compute canonical ``sha256:<hex>`` digest over an entry excluding ``entry_digest``."""
    payload = {k: v for k, v in entry.items() if k != "entry_digest"}
    return f"{ENTRY_DIGEST_PREFIX}{sha256_hex(canonical_json(payload))}"


def compute_state_root(manifest: dict[str, Any]) -> str:
    """Compute canonical ``kimg:<hex>`` state root over manifest excluding ``state_root``."""
    entries = manifest.get("entries")
    if not isinstance(entries, list):
        raise KnowledgeImageFailure("invalid_entries", "manifest.entries must be a list")
    # Sort entries canonically so entry order does not change the state root.
    sorted_entries = sorted(
        entries,
        key=lambda e: (
            str(e.get("entry_id", "")),
            str(e.get("kind", "")),
            str(e.get("claim_id") or ""),
            str(e.get("entry_digest") or ""),
        ),
    )
    body = {k: v for k, v in manifest.items() if k not in ("state_root", "entries")}
    body["entries"] = sorted_entries
    return f"{ROOT_PREFIX}{sha256_hex(canonical_json(body))}"


def build_manifest(
    *,
    image_id: str,
    created_at: str,
    entries: list[dict[str, Any]],
    image_name: str | None = None,
    authority_label: str = "declared",
    ttl_seconds: int = 86_400,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a canonical, digest-pinned knowledge image manifest from raw entries."""
    out_entries: list[dict[str, Any]] = []
    for raw in entries:
        e = copy.deepcopy(raw)
        e.pop("entry_digest", None)
        e["entry_digest"] = compute_entry_digest(e)
        out_entries.append(e)
    out_entries.sort(
        key=lambda e: (
            str(e.get("entry_id", "")),
            str(e.get("kind", "")),
            str(e.get("claim_id") or ""),
            str(e.get("entry_digest") or ""),
        )
    )
    manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "image_id": image_id,
        "image_name": image_name or image_id,
        "created_at": created_at,
        "ttl_seconds": ttl_seconds,
        "authority_label": authority_label,
        "provenance": copy.deepcopy(provenance)
        if provenance is not None
        else {"origin_label": "declared-origin", "captured_at": created_at, "derivation": "direct-manifest"},
        "entries": out_entries,
    }
    manifest["state_root"] = compute_state_root(manifest)
    return manifest


def _validate_entry_structure(raw: Any, idx: int, pol: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate entry schema strictly. Returns (normalized_entry, integrity_reasons)."""
    if not isinstance(raw, dict):
        raise KnowledgeImageFailure("invalid_entry", f"entries[{idx}] must be an object")
    ctx = f"entries[{idx}]"
    _check_unknown_keys(raw, ALLOWED_ENTRY_KEYS, ctx)

    entry_id = _check_clean_id(raw.get("entry_id"), f"{ctx}.entry_id")
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in VALID_ENTRY_KINDS:
        raise KnowledgeImageFailure("invalid_kind", f"{ctx}.kind must be exact lowercase one of {VALID_ENTRY_KINDS}")

    claim_id = raw.get("claim_id")
    if claim_id is not None:
        claim_id = _check_clean_id(claim_id, f"{ctx}.claim_id")
    elif kind == "claim":
        raise KnowledgeImageFailure("missing_claim_id", f"{ctx}.claim_id is required for kind='claim'")

    stance = raw.get("stance")
    if stance is not None:
        if not isinstance(stance, str) or stance not in VALID_STANCES:
            raise KnowledgeImageFailure("invalid_stance", f"{ctx}.stance must be exact lowercase one of {VALID_STANCES}")
    elif kind == "claim":
        raise KnowledgeImageFailure("missing_stance", f"{ctx}.stance is required for kind='claim'")

    content = raw.get("content")
    if not isinstance(content, str) or not content.strip():
        raise KnowledgeImageFailure("invalid_content", f"{ctx}.content must be a non-empty string")
    if len(content.encode("utf-8")) > pol["max_entry_bytes"]:
        raise KnowledgeImageFailure("entry_oversize", f"{ctx}.content exceeds max_entry_bytes={pol['max_entry_bytes']}")

    provenance = _validate_provenance(raw.get("provenance"), f"{ctx}.provenance")
    temporal = _validate_temporal(raw.get("temporal"), f"{ctx}.temporal")
    authority_label = _check_clean_label(raw.get("authority_label"), f"{ctx}.authority_label")

    norm: dict[str, Any] = {
        "entry_id": entry_id,
        "kind": kind,
        "claim_id": claim_id,
        "stance": stance,
        "content": content,
        "provenance": provenance,
        "temporal": temporal,
        "authority_label": authority_label,
    }
    encoded_bytes = len(canonical_json(norm).encode("utf-8"))
    if encoded_bytes > pol["max_entry_bytes"]:
        raise KnowledgeImageFailure("entry_oversize", f"{ctx} exceeds max_entry_bytes={pol['max_entry_bytes']}")

    integrity_reasons: list[str] = []
    declared_digest = raw.get("entry_digest")
    if declared_digest is None:
        integrity_reasons.append(f"missing_entry_digest:{entry_id}")
    elif not isinstance(declared_digest, str) or not _ENTRY_DIGEST_RX.match(declared_digest):
        raise KnowledgeImageFailure("invalid_digest", f"{ctx}.entry_digest must be lowercase sha256:<64 hex>")
    else:
        expected_digest = compute_entry_digest(norm)
        if declared_digest != expected_digest:
            integrity_reasons.append(f"entry_digest_mismatch:{entry_id}")
    norm["entry_digest"] = declared_digest
    return norm, integrity_reasons


def _validate_manifest_and_compute(manifest: Any, pol: dict[str, Any]) -> tuple[dict[str, Any], str, list[str]]:
    if not isinstance(manifest, dict):
        raise KnowledgeImageFailure("invalid_manifest", "manifest must be a JSON object")
    _check_unknown_keys(manifest, ALLOWED_MANIFEST_KEYS, "manifest")

    raw_bytes = len(canonical_json(manifest).encode("utf-8"))
    if raw_bytes > pol["max_manifest_bytes"]:
        raise KnowledgeImageFailure("manifest_oversize", f"manifest exceeds max_manifest_bytes={pol['max_manifest_bytes']}")

    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise KnowledgeImageFailure("invalid_manifest_schema", f"manifest.schema must be {MANIFEST_SCHEMA!r}")
    image_id = _check_clean_id(manifest.get("image_id"), "manifest.image_id")
    image_name = _check_clean_label(manifest.get("image_name", image_id), "manifest.image_name")
    created_at = manifest.get("created_at")
    parse_iso_utc(created_at, "manifest.created_at")
    ttl_seconds = _check_strict_int_range(
        manifest.get("ttl_seconds", pol["max_ttl_seconds"]),
        "manifest.ttl_seconds",
        MAX_TTL_FLOOR_SECONDS,
        MAX_TTL_CEILING_SECONDS,
    )
    authority_label = _check_clean_label(manifest.get("authority_label", "declared"), "manifest.authority_label")
    provenance = _validate_provenance(manifest.get("provenance"), "manifest.provenance")

    raw_entries = manifest.get("entries")
    if not isinstance(raw_entries, list):
        raise KnowledgeImageFailure("invalid_entries", "manifest.entries must be a list")
    if len(raw_entries) > pol["max_entries"]:
        raise KnowledgeImageFailure("entry_count_exceeded", f"entries count {len(raw_entries)} exceeds max_entries={pol['max_entries']}")

    seen_ids: set[str] = set()
    norm_entries: list[dict[str, Any]] = []
    reasons: list[str] = []
    for i, raw_e in enumerate(raw_entries):
        ne, e_reasons = _validate_entry_structure(raw_e, i, pol)
        eid = ne["entry_id"]
        if eid in seen_ids:
            raise KnowledgeImageFailure("duplicate_entry_id", f"Duplicate entry_id {eid!r} rejected")
        seen_ids.add(eid)
        norm_entries.append(ne)
        reasons.extend(e_reasons)

    norm_entries.sort(
        key=lambda e: (
            str(e.get("entry_id", "")),
            str(e.get("kind", "")),
            str(e.get("claim_id") or ""),
            str(e.get("entry_digest") or ""),
        )
    )
    norm_manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "image_id": image_id,
        "image_name": image_name,
        "created_at": created_at,
        "ttl_seconds": ttl_seconds,
        "authority_label": authority_label,
        "provenance": provenance,
        "entries": norm_entries,
    }
    computed_root = compute_state_root(norm_manifest)
    declared_root = manifest.get("state_root")
    if declared_root is None:
        reasons.append("missing_state_root")
    elif not isinstance(declared_root, str) or not _ROOT_RX.match(declared_root):
        raise KnowledgeImageFailure("invalid_state_root", "manifest.state_root must be lowercase kimg:<64 hex>")
    elif declared_root != computed_root:
        reasons.append("state_root_mismatch")
    norm_manifest["state_root"] = computed_root
    return norm_manifest, computed_root, reasons


def compute_mount_seal(view: dict[str, Any]) -> str:
    """Compute unkeyed tamper-evident ``kmt:<hex>`` seal over a mount/composition view."""
    body = {k: v for k, v in view.items() if k != "mount_seal"}
    return f"{MOUNT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def _seal_view(view: dict[str, Any]) -> dict[str, Any]:
    out = dict(view)
    out.pop("mount_seal", None)
    out["mount_seal"] = compute_mount_seal(out)
    return out


def verify_mounted_view(view: Any) -> tuple[bool, list[str]]:
    """Verify seal, entry digests, and roots on a mounted or composed view."""
    if not isinstance(view, dict):
        return False, ["invalid_mounted_view_type"]
    schema = view.get("schema")
    if schema not in (MOUNT_SCHEMA, COMPOSITION_SCHEMA):
        return False, ["invalid_mounted_view_schema"]
    if view.get("claim_proven") is not False:
        return False, ["mounted_view_claim_proven_must_be_false"]
    if view.get("absence_claimable") is not False:
        return False, ["mounted_view_absence_must_be_false"]
    if view.get("integrity_not_truth") is not True:
        return False, ["mounted_view_integrity_flag_must_be_true"]

    seal = view.get("mount_seal")
    if not isinstance(seal, str) or not _MOUNT_SEAL_RX.match(seal):
        return False, ["missing_or_invalid_mount_seal"]
    if compute_mount_seal(view) != seal:
        return False, ["mount_seal_mismatch"]

    if view.get("knowledge_status") == "mounted":
        if view.get("mounted") is not True:
            return False, ["mounted_flag_mismatch"]
        entries = view.get("entries")
        if not isinstance(entries, list) or len(entries) == 0:
            return False, ["mounted_view_empty_entries"]
        if view.get("entry_count") != len(entries):
            return False, ["mounted_view_entry_count_mismatch"]
        source_roots = view.get("source_roots")
        if not isinstance(source_roots, list) or not source_roots:
            return False, ["mounted_view_missing_source_roots"]
        source_root_set = set(source_roots)
        for idx, e in enumerate(entries):
            if not isinstance(e, dict):
                return False, [f"mounted_view_bad_entry:{idx}"]
            ed = e.get("entry_digest")
            if not isinstance(ed, str) or not _ENTRY_DIGEST_RX.match(ed):
                return False, [f"mounted_view_invalid_entry_digest:{e.get('entry_id', idx)}"]
            src_root = e.get("source_image_root")
            if not isinstance(src_root, str) or src_root not in source_root_set:
                return False, [f"mounted_view_source_root_mismatch:{e.get('entry_id', idx)}"]
            payload = {k: v for k, v in e.items() if k not in ("entry_digest", "source_image_root")}
            if compute_entry_digest(payload) != ed:
                return False, [f"mounted_view_entry_digest_mismatch:{e.get('entry_id', idx)}"]
        if schema == COMPOSITION_SCHEMA:
            conflicts = view.get("conflicts")
            if not isinstance(conflicts, list):
                return False, ["composition_invalid_conflicts"]
            expected_comp = _compute_composition_root(source_roots, entries, conflicts)
            if view.get("composition_root") != expected_comp or view.get("state_root") != expected_comp:
                return False, ["composition_root_mismatch"]
        else:
            sr = view.get("state_root")
            if not isinstance(sr, str) or not _ROOT_RX.match(sr):
                return False, ["mounted_view_invalid_state_root"]
            if source_roots != [sr]:
                return False, ["mounted_view_source_roots_mismatch"]
            hdr = view.get("manifest_header")
            required_hdr_keys = (
                "schema",
                "image_id",
                "image_name",
                "created_at",
                "ttl_seconds",
                "authority_label",
                "provenance",
            )
            if not isinstance(hdr, dict) or any(k not in hdr for k in required_hdr_keys):
                return False, ["mounted_view_missing_manifest_header"]
            stripped_entries = [{k: v for k, v in e.items() if k != "source_image_root"} for e in entries]
            rebuilt = {k: hdr[k] for k in required_hdr_keys}
            rebuilt["entries"] = stripped_entries
            try:
                expected_root = compute_state_root(rebuilt)
            except KnowledgeImageFailure:
                return False, ["mounted_view_state_root_uncomputable"]
            if expected_root != sr:
                return False, ["mounted_view_state_root_mismatch"]
    return True, []


def mount_image(
    manifest: dict[str, Any] | str | None,
    *,
    expected_root: str | None = None,
    policy: dict[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Mount a portable knowledge image read-only with full digest/root verification."""
    pol = _validate_policy(policy)

    if manifest is None:
        return _seal_view({
            "schema": MOUNT_SCHEMA,
            "knowledge_status": "unknown",
            "mounted": False,
            "read_only": True,
            "image_id": None,
            "image_name": None,
            "authority_label": None,
            "state_root": None,
            "expected_root": expected_root,
            "entry_count": 0,
            "entries": [],
            "conflicts": [],
            "is_composition": False,
            "source_roots": [],
            "reasons": ["no_image_mounted"],
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
            "policy_applied": pol,
        })

    if isinstance(manifest, str):
        parsed = strict_loads(manifest, max_bytes=pol["max_manifest_bytes"])
    else:
        parsed = manifest

    if expected_root is not None:
        if not isinstance(expected_root, str) or not _ROOT_RX.match(expected_root):
            raise KnowledgeImageFailure("invalid_expected_root", "expected_root must be lowercase kimg:<64 hex>")

    norm, computed_root, reasons = _validate_manifest_and_compute(parsed, pol)

    if expected_root is not None and computed_root != expected_root:
        reasons.append("expected_root_mismatch")

    if as_of is not None:
        as_of_dt = parse_iso_utc(as_of, "as_of")
        created_dt = parse_iso_utc(norm["created_at"], "manifest.created_at")
        delta = (as_of_dt - created_dt).total_seconds()
        effective_ttl = min(norm["ttl_seconds"], pol["max_ttl_seconds"])
        if delta < -MAX_FUTURE_SECONDS:
            reasons.append("image_future_dated")
        elif delta > effective_ttl:
            reasons.append("image_stale")
        for entry in norm["entries"]:
            cap_dt = parse_iso_utc(entry["provenance"]["captured_at"], f"entry[{entry['entry_id']}].captured_at")
            if (as_of_dt - cap_dt).total_seconds() < -MAX_FUTURE_SECONDS:
                reasons.append(f"entry_future_dated:{entry['entry_id']}")

    if reasons:
        return _seal_view({
            "schema": MOUNT_SCHEMA,
            "knowledge_status": "refused",
            "mounted": False,
            "read_only": True,
            "image_id": norm["image_id"],
            "image_name": norm["image_name"],
            "authority_label": norm["authority_label"],
            "state_root": computed_root,
            "expected_root": expected_root,
            "entry_count": 0,
            "entries": [],
            "conflicts": [],
            "is_composition": False,
            "source_roots": [computed_root],
            "reasons": sorted(set(reasons)),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
            "policy_applied": pol,
        })

    # Empty image has a valid canonical root, but status stays unknown (never satisfied).
    if len(norm["entries"]) == 0:
        return _seal_view({
            "schema": MOUNT_SCHEMA,
            "knowledge_status": "unknown",
            "mounted": False,
            "read_only": True,
            "image_id": norm["image_id"],
            "image_name": norm["image_name"],
            "authority_label": norm["authority_label"],
            "state_root": computed_root,
            "expected_root": expected_root,
            "entry_count": 0,
            "entries": [],
            "conflicts": [],
            "is_composition": False,
            "source_roots": [computed_root],
            "reasons": ["empty_image"],
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
            "policy_applied": pol,
        })

    mounted_entries = []
    for entry in norm["entries"]:
        item = copy.deepcopy(entry)
        item["source_image_root"] = computed_root
        mounted_entries.append(item)

    return _seal_view({
        "schema": MOUNT_SCHEMA,
        "knowledge_status": "mounted",
        "mounted": True,
        "read_only": True,
        "image_id": norm["image_id"],
        "image_name": norm["image_name"],
        "authority_label": norm["authority_label"],
        "state_root": computed_root,
        "expected_root": expected_root,
        "manifest_header": {
            "schema": norm["schema"],
            "image_id": norm["image_id"],
            "image_name": norm["image_name"],
            "created_at": norm["created_at"],
            "ttl_seconds": norm["ttl_seconds"],
            "authority_label": norm["authority_label"],
            "provenance": copy.deepcopy(norm["provenance"]),
        },
        "entry_count": len(mounted_entries),
        "entries": mounted_entries,
        "conflicts": [],
        "is_composition": False,
        "source_roots": [computed_root],
        "reasons": [],
        "claim_proven": False,
        "absence_claimable": False,
        "integrity_not_truth": True,
        "policy_applied": pol,
    })


def _compute_composition_root(source_roots: list[str], merged_entries: list[dict[str, Any]], conflicts: list[dict[str, Any]]) -> str:
    payload = {
        "source_roots": sorted(source_roots),
        "entries": sorted(
            merged_entries,
            key=lambda e: (str(e.get("source_image_root", "")), str(e.get("entry_id", "")), str(e.get("entry_digest", ""))),
        ),
        "conflicts": sorted(conflicts, key=lambda c: canonical_json(c)),
    }
    return f"{COMP_ROOT_PREFIX}{sha256_hex(canonical_json(payload))}"


def _as_mounted_view(
    obj: dict[str, Any] | str | None,
    *,
    policy: dict[str, Any],
    as_of: str | None,
) -> dict[str, Any]:
    if isinstance(obj, dict) and obj.get("schema") in (MOUNT_SCHEMA, COMPOSITION_SCHEMA):
        ok, bad_reasons = verify_mounted_view(obj)
        if not ok:
            return _seal_view({
                "schema": obj["schema"],
                "knowledge_status": "refused",
                "mounted": False,
                "read_only": True,
                "image_id": obj.get("image_id"),
                "image_name": obj.get("image_name"),
                "authority_label": obj.get("authority_label"),
                "state_root": obj.get("state_root"),
                "expected_root": obj.get("expected_root"),
                "entry_count": 0,
                "entries": [],
                "conflicts": [],
                "is_composition": obj.get("schema") == COMPOSITION_SCHEMA,
                "source_roots": list(obj.get("source_roots") or []),
                "reasons": sorted(set(["forged_mounted_view", *bad_reasons])),
                "claim_proven": False,
                "absence_claimable": False,
                "integrity_not_truth": True,
                "policy_applied": policy,
            })
        return copy.deepcopy(obj)
    return mount_image(obj, policy=policy, as_of=as_of)


def compose_images(
    image_a: dict[str, Any] | str | None,
    image_b: dict[str, Any] | str | None,
    *,
    policy: dict[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Compose two images (or compositions) read-only, surfacing conflicts verbatim."""
    pol = _validate_policy(policy)
    ma = _as_mounted_view(image_a, policy=pol, as_of=as_of)
    mb = _as_mounted_view(image_b, policy=pol, as_of=as_of)

    roots_a = list(ma.get("source_roots") or ([ma["state_root"]] if ma.get("state_root") else []))
    roots_b = list(mb.get("source_roots") or ([mb["state_root"]] if mb.get("state_root") else []))
    all_roots = sorted(roots_a + roots_b)

    # Refuse if either side is refused or missing (no image).
    bad_reasons: list[str] = []
    for side, m in (("a", ma), ("b", mb)):
        if m.get("knowledge_status") == "refused":
            bad_reasons.append(f"image_{side}_refused")
            bad_reasons.extend(f"image_{side}:{r}" for r in m.get("reasons", []))
        elif m.get("state_root") is None:
            bad_reasons.append(f"image_{side}_missing")
    if bad_reasons:
        return _seal_view({
            "schema": COMPOSITION_SCHEMA,
            "knowledge_status": "refused",
            "mounted": False,
            "read_only": True,
            "is_composition": True,
            "composition_root": None,
            "source_roots": all_roots,
            "self_composition": False,
            "entry_count": 0,
            "entries": [],
            "conflicts": [],
            "conflict_count": 0,
            "reasons": sorted(set(bad_reasons)),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
            "policy_applied": pol,
        })

    entries_a = [copy.deepcopy(e) for e in ma.get("entries", [])]
    entries_b = [copy.deepcopy(e) for e in mb.get("entries", [])]
    conflicts: list[dict[str, Any]] = [copy.deepcopy(c) for c in ma.get("conflicts", [])] + [
        copy.deepcopy(c) for c in mb.get("conflicts", [])
    ]

    self_comp = (
        len(roots_a) == 1
        and len(roots_b) == 1
        and roots_a[0] == roots_b[0]
        and not ma.get("conflicts")
        and not mb.get("conflicts")
    )

    merged: list[dict[str, Any]] = []
    seen_exact: set[tuple[str, str, str]] = set()
    for e in entries_a + entries_b:
        key = (e["entry_id"], e["entry_digest"], canonical_json(e["provenance"]))
        if self_comp and key in seen_exact:
            continue
        if key not in seen_exact:
            seen_exact.add(key)
            merged.append(e)

    # Detect conflicts:
    # 1) Same claim_id across distinct source images with different digest, stance, or content.
    # 2) Same entry_id with same digest across distinct entries but different provenance.
    by_claim: dict[str, list[dict[str, Any]]] = {}
    by_entry: dict[str, list[dict[str, Any]]] = {}
    for e in merged:
        if e.get("claim_id"):
            by_claim.setdefault(e["claim_id"], []).append(e)
        by_entry.setdefault(e["entry_id"], []).append(e)

    seen_conflict_keys: set[str] = {canonical_json(c) for c in conflicts}

    def _add_conflict(record: dict[str, Any]) -> None:
        ck = canonical_json(record)
        if ck not in seen_conflict_keys:
            seen_conflict_keys.add(ck)
            conflicts.append(record)

    for claim_id, group in sorted(by_claim.items()):
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                ei, ej = group[i], group[j]
                if ei["source_image_root"] == ej["source_image_root"]:
                    continue
                if ei["entry_id"] == ej["entry_id"] and ei["entry_digest"] == ej["entry_digest"] and ei["provenance"] == ej["provenance"]:
                    continue
                if ei["entry_digest"] != ej["entry_digest"] or ei.get("stance") != ej.get("stance") or ei.get("content") != ej.get("content"):
                    left, right = sorted([ei, ej], key=lambda x: (x["source_image_root"], x["entry_id"], x["entry_digest"]))
                    _add_conflict(
                        {
                            "conflict_kind": "claim_divergence",
                            "claim_id": claim_id,
                            "entries": [
                                {
                                    "entry_id": left["entry_id"],
                                    "entry_digest": left["entry_digest"],
                                    "stance": left.get("stance"),
                                    "source_image_root": left["source_image_root"],
                                },
                                {
                                    "entry_id": right["entry_id"],
                                    "entry_digest": right["entry_digest"],
                                    "stance": right.get("stance"),
                                    "source_image_root": right["source_image_root"],
                                },
                            ],
                        }
                    )

    for _entry_id, group in sorted(by_entry.items()):
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                ei, ej = group[i], group[j]
                if ei["source_image_root"] == ej["source_image_root"]:
                    continue
                if ei["entry_digest"] == ej["entry_digest"] and ei["provenance"] != ej["provenance"]:
                    left, right = sorted([ei, ej], key=lambda x: (x["source_image_root"], canonical_json(x["provenance"])))
                    _add_conflict(
                        {
                            "conflict_kind": "provenance_divergence",
                            "claim_id": left.get("claim_id"),
                            "entries": [
                                {
                                    "entry_id": left["entry_id"],
                                    "entry_digest": left["entry_digest"],
                                    "provenance": left["provenance"],
                                    "source_image_root": left["source_image_root"],
                                },
                                {
                                    "entry_id": right["entry_id"],
                                    "entry_digest": right["entry_digest"],
                                    "provenance": right["provenance"],
                                    "source_image_root": right["source_image_root"],
                                },
                            ],
                        }
                    )

    merged.sort(key=lambda e: (str(e.get("entry_id", "")), str(e.get("source_image_root", "")), str(e.get("entry_digest", ""))))
    conflicts.sort(key=lambda c: canonical_json(c))
    comp_root = _compute_composition_root(all_roots, merged, conflicts)

    status = "unknown" if len(merged) == 0 else "mounted"
    reasons = ["empty_composition"] if len(merged) == 0 else (["conflicts_detected"] if conflicts else [])

    return _seal_view({
        "schema": COMPOSITION_SCHEMA,
        "knowledge_status": status,
        "mounted": status == "mounted",
        "read_only": True,
        "is_composition": True,
        "composition_root": comp_root,
        "state_root": comp_root,
        "source_roots": all_roots,
        "self_composition": self_comp,
        "entry_count": len(merged),
        "entries": merged,
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
        "reasons": reasons,
        "claim_proven": False,
        "absence_claimable": False,
        "integrity_not_truth": True,
        "policy_applied": pol,
    })


def _validate_query(query: Any) -> dict[str, Any]:
    if not isinstance(query, dict) or len(query) == 0:
        raise KnowledgeImageFailure("empty_query", "query must be a non-empty object")
    _check_unknown_keys(query, ALLOWED_QUERY_KEYS, "query")
    if "schema" in query and query["schema"] != QUERY_SCHEMA:
        raise KnowledgeImageFailure("invalid_query_schema", f"query.schema must be {QUERY_SCHEMA!r}")
    out: dict[str, Any] = {}
    if "claim_id" in query and query["claim_id"] is not None:
        out["claim_id"] = _check_clean_id(query["claim_id"], "query.claim_id")
    if "kinds" in query and query["kinds"] is not None:
        ks = query["kinds"]
        if not isinstance(ks, list) or not all(isinstance(x, str) and x in VALID_ENTRY_KINDS for x in ks):
            raise KnowledgeImageFailure("invalid_query_kinds", f"query.kinds must be a list of {VALID_ENTRY_KINDS}")
        out["kinds"] = sorted(set(ks))
    if "stances" in query and query["stances"] is not None:
        ss = query["stances"]
        if not isinstance(ss, list) or not all(isinstance(x, str) and x in VALID_STANCES for x in ss):
            raise KnowledgeImageFailure("invalid_query_stances", f"query.stances must be a list of {VALID_STANCES}")
        out["stances"] = sorted(set(ss))
    if "authority_labels" in query and query["authority_labels"] is not None:
        al = query["authority_labels"]
        if not isinstance(al, list) or not all(isinstance(x, str) and x.strip() for x in al):
            raise KnowledgeImageFailure("invalid_query_authority", "query.authority_labels must be a list of non-empty strings")
        out["authority_labels"] = sorted(set(x.strip() for x in al))
    if "scope" in query and query["scope"] is not None:
        out["scope"] = _check_clean_label(query["scope"], "query.scope")
    if "as_of" in query and query["as_of"] is not None:
        parse_iso_utc(query["as_of"], "query.as_of")
        out["as_of"] = query["as_of"]
    if not any(k in out for k in ("claim_id", "kinds", "stances", "authority_labels", "scope")):
        raise KnowledgeImageFailure("empty_query", "query must specify at least one selector")
    return out


def compute_receipt_seal(receipt: dict[str, Any]) -> str:
    body = {k: v for k, v in receipt.items() if k != "receipt_seal"}
    return f"{RECEIPT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def query_image(
    mounted_or_composed: dict[str, Any] | None,
    query: dict[str, Any] | None,
    *,
    policy: dict[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Query a mounted or composed image and return a sealed, tamper-evident receipt."""
    _validate_policy(policy)
    if query is None or (isinstance(query, dict) and len(query) == 0):
        receipt_body: dict[str, Any] = {
            "schema": RECEIPT_SCHEMA,
            "verdict": "unknown",
            "knowledge_status": (mounted_or_composed or {}).get("knowledge_status", "unknown") if isinstance(mounted_or_composed, dict) else "unknown",
            "query_spec": None,
            "scope_declared": "none",
            "image_roots": list((mounted_or_composed or {}).get("source_roots", [])) if isinstance(mounted_or_composed, dict) else [],
            "composition_root": (mounted_or_composed or {}).get("composition_root") if isinstance(mounted_or_composed, dict) else None,
            "entries_returned": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "reasons": ["empty_query"],
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        receipt_body["receipt_seal"] = compute_receipt_seal(receipt_body)
        return receipt_body

    q = _validate_query(query)
    eff_as_of = as_of or q.get("as_of")
    eff_as_of_dt = parse_iso_utc(eff_as_of, "as_of") if eff_as_of is not None else None

    if mounted_or_composed is None or not isinstance(mounted_or_composed, dict):
        receipt_body = {
            "schema": RECEIPT_SCHEMA,
            "verdict": "unknown",
            "knowledge_status": "unknown",
            "query_spec": q,
            "scope_declared": q.get("scope", "full_image"),
            "image_roots": [],
            "composition_root": None,
            "entries_returned": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "reasons": ["no_image_mounted"],
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        receipt_body["receipt_seal"] = compute_receipt_seal(receipt_body)
        return receipt_body

    kstatus = mounted_or_composed.get("knowledge_status", "unknown")
    roots = sorted(mounted_or_composed.get("source_roots") or ([mounted_or_composed["state_root"]] if mounted_or_composed.get("state_root") else []))
    comp_root = mounted_or_composed.get("composition_root")
    view_ok, view_bad_reasons = verify_mounted_view(mounted_or_composed)
    if not view_ok:
        receipt_body = {
            "schema": RECEIPT_SCHEMA,
            "verdict": "refused",
            "knowledge_status": "refused",
            "query_spec": q,
            "scope_declared": q.get("scope", "full_image"),
            "image_roots": roots,
            "composition_root": comp_root,
            "entries_returned": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "reasons": sorted(set(["forged_mounted_view", *view_bad_reasons])),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        receipt_body["receipt_seal"] = compute_receipt_seal(receipt_body)
        return receipt_body
    if kstatus == "refused":
        receipt_body = {
            "schema": RECEIPT_SCHEMA,
            "verdict": "refused",
            "knowledge_status": "refused",
            "query_spec": q,
            "scope_declared": q.get("scope", "full_image"),
            "image_roots": roots,
            "composition_root": comp_root,
            "entries_returned": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "reasons": list(mounted_or_composed.get("reasons", ["mount_refused"])),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        receipt_body["receipt_seal"] = compute_receipt_seal(receipt_body)
        return receipt_body
    if kstatus != "mounted":
        receipt_body = {
            "schema": RECEIPT_SCHEMA,
            "verdict": "unknown",
            "knowledge_status": "unknown",
            "query_spec": q,
            "scope_declared": q.get("scope", "full_image"),
            "image_roots": roots,
            "composition_root": comp_root,
            "entries_returned": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "reasons": list(mounted_or_composed.get("reasons", ["image_not_mounted"])),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        receipt_body["receipt_seal"] = compute_receipt_seal(receipt_body)
        return receipt_body

    matched: list[dict[str, Any]] = []
    for e in mounted_or_composed.get("entries", []):
        if "claim_id" in q and e.get("claim_id") != q["claim_id"]:
            continue
        if "kinds" in q and e.get("kind") not in q["kinds"]:
            continue
        if "stances" in q and e.get("stance") not in q["stances"]:
            continue
        if "authority_labels" in q and e.get("authority_label") not in q["authority_labels"]:
            continue
        if eff_as_of_dt is not None:
            vf_dt = parse_iso_utc(e["temporal"]["valid_from"], "entry.valid_from")
            vu_dt = parse_iso_utc(e["temporal"]["valid_until"], "entry.valid_until")
            if not (vf_dt <= eff_as_of_dt <= vu_dt):
                continue
        matched.append(
            {
                "entry_id": e["entry_id"],
                "entry_digest": e["entry_digest"],
                "kind": e["kind"],
                "claim_id": e.get("claim_id"),
                "stance": e.get("stance"),
                "authority_label": e["authority_label"],
                "provenance": copy.deepcopy(e["provenance"]),
                "temporal": copy.deepcopy(e["temporal"]),
                "source_image_root": e.get("source_image_root"),
            }
        )
    matched.sort(key=lambda x: (x["entry_id"], str(x.get("source_image_root") or ""), x["entry_digest"]))

    all_conflicts = mounted_or_composed.get("conflicts", [])
    in_scope_conflicts = [
        copy.deepcopy(c) for c in all_conflicts if "claim_id" not in q or c.get("claim_id") == q["claim_id"]
    ]
    excluded_conflicts = len(all_conflicts) - len(in_scope_conflicts)

    reasons: list[str] = []
    if in_scope_conflicts:
        verdict = "conflict"
        reasons.append("conflict_in_scope")
    elif not matched:
        verdict = "insufficient"
        reasons.append("no_matching_entries")
    else:
        verdict = "satisfied"
        reasons.append("entries_matched_not_proven")
    if excluded_conflicts > 0:
        reasons.append("out_of_scope_conflicts_exist")

    receipt_body = {
        "schema": RECEIPT_SCHEMA,
        "verdict": verdict,
        "knowledge_status": "mounted",
        "query_spec": q,
        "scope_declared": q.get("scope", f"claim_id:{q['claim_id']}" if "claim_id" in q else "full_image"),
        "image_roots": roots,
        "composition_root": comp_root,
        "entries_returned": matched,
        "conflicts": in_scope_conflicts,
        "scoped_conflicts_excluded_count": excluded_conflicts,
        "reasons": sorted(set(reasons)),
        "claim_proven": False,
        "absence_claimable": False,
        "integrity_not_truth": True,
    }
    receipt_body["receipt_seal"] = compute_receipt_seal(receipt_body)
    return receipt_body


def verify_query_receipt(
    receipt: dict[str, Any],
    manifests: dict[str, Any] | list[dict[str, Any]] | None,
    query: dict[str, Any] | None,
    *,
    expected_roots: list[str] | None = None,
    policy: dict[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Re-derive root, returned set, conflicts, and verdict from raw manifest(s) + query.

    Rejects any supplied receipt that disagrees, including re-sealed ones.
    """
    if not isinstance(receipt, dict):
        raise KnowledgeImageFailure("invalid_receipt", "receipt must be a dict")
    if receipt.get("claim_proven") is not False:
        raise KnowledgeImageFailure("invalid_receipt_claim_proven", "receipt.claim_proven must be strict false")
    if receipt.get("absence_claimable") is not False:
        raise KnowledgeImageFailure("invalid_receipt_absence", "receipt.absence_claimable must be strict false")
    if receipt.get("integrity_not_truth") is not True:
        raise KnowledgeImageFailure("invalid_receipt_integrity_flag", "receipt.integrity_not_truth must be strict true")
    if receipt.get("verdict") not in QUERY_VERDICTS:
        raise KnowledgeImageFailure("invalid_receipt_verdict", f"Invalid receipt verdict: {receipt.get('verdict')!r}")
    seal = receipt.get("receipt_seal")
    if not isinstance(seal, str) or not _SEAL_RX.match(seal):
        raise KnowledgeImageFailure("invalid_receipt_seal", "receipt_seal must be lowercase kir:<64 hex>")
    if compute_receipt_seal(receipt) != seal:
        raise KnowledgeImageFailure("receipt_seal_mismatch", "receipt_seal does not match receipt body")

    # Re-mount / re-compose from raw manifests.
    if manifests is None:
        view = None
    elif isinstance(manifests, list):
        if len(manifests) == 0:
            view = None
        elif len(manifests) == 1:
            view = mount_image(manifests[0], policy=policy, as_of=as_of)
        else:
            view = compose_images(manifests[0], manifests[1], policy=policy, as_of=as_of)
            for extra in manifests[2:]:
                view = compose_images(view, extra, policy=policy, as_of=as_of)
    else:
        view = mount_image(manifests, policy=policy, as_of=as_of)

    expected = query_image(view, query, policy=policy, as_of=as_of)
    if expected_roots is not None:
        if sorted(expected_roots) != sorted(expected["image_roots"]):
            raise KnowledgeImageFailure("expected_roots_mismatch", "Re-derived image_roots do not match expected_roots")

    if canonical_json(receipt) != canonical_json(expected):
        raise KnowledgeImageFailure(
            "receipt_rederivation_mismatch",
            f"Supplied receipt disagrees with re-derived receipt (supplied verdict={receipt.get('verdict')!r}, expected={expected.get('verdict')!r})",
        )
    return expected


def _validate_plan(plan: Any) -> dict[str, Any]:
    """Validate declared evidence requirement plan; floors cannot be weakened."""
    if not isinstance(plan, dict) or len(plan) == 0:
        raise KnowledgeImageFailure("invalid_plan", "plan must be a non-empty object")
    _check_unknown_keys(plan, ALLOWED_PLAN_KEYS, "plan")
    if "schema" in plan and plan["schema"] != PLAN_SCHEMA:
        raise KnowledgeImageFailure("invalid_plan_schema", f"plan.schema must be {PLAN_SCHEMA!r}")
    claim_id = _check_clean_id(plan.get("claim_id"), "plan.claim_id")
    min_support = _check_strict_int_range(
        plan.get("min_independent_support"),
        "plan.min_independent_support",
        MIN_SUPPORT_FLOOR,
        MIN_SUPPORT_CEILING,
    )
    req_opp = plan.get("require_opposition_surfaced", True)
    if not isinstance(req_opp, bool):
        raise KnowledgeImageFailure("invalid_plan_opposition", "plan.require_opposition_surfaced must be a strict boolean")
    if req_opp is not True:
        raise KnowledgeImageFailure(
            "opposition_floor_violation",
            "plan.require_opposition_surfaced cannot be weakened to false (opposition preservation is invariant)",
        )
    out: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "claim_id": claim_id,
        "min_independent_support": min_support,
        "require_opposition_surfaced": True,
    }
    if "as_of" in plan and plan["as_of"] is not None:
        parse_iso_utc(plan["as_of"], "plan.as_of")
        out["as_of"] = plan["as_of"]
    if "authority_labels" in plan and plan["authority_labels"] is not None:
        al = plan["authority_labels"]
        if not isinstance(al, list) or len(al) == 0 or not all(isinstance(x, str) and x.strip() for x in al):
            raise KnowledgeImageFailure("invalid_plan_authority", "plan.authority_labels must be a non-empty list of strings")
        out["authority_labels"] = sorted(set(x.strip() for x in al))
    if "scope" in plan and plan["scope"] is not None:
        out["scope"] = _check_clean_label(plan["scope"], "plan.scope")
    return out


def _independence_group_key(entry: dict[str, Any]) -> str:
    """Collapse syndicated duplicates sharing derivation OR origin_label into one group.

    Because each entry belongs to exactly one independence group, picking the
    first ``k = min_independent_support`` entries from distinct groups is an
    exact minimum unit-cost cover (declared honestly as ``exact_unit_group_cover``).
    """
    prov = entry.get("provenance") or {}
    return f"{prov.get('derivation', '')}|{prov.get('origin_label', '')}"


def _project_entry_for_receipt(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "entry_id": entry["entry_id"],
        "entry_digest": entry["entry_digest"],
        "kind": entry["kind"],
        "claim_id": entry.get("claim_id"),
        "stance": entry.get("stance"),
        "authority_label": entry["authority_label"],
        "provenance": copy.deepcopy(entry["provenance"]),
        "temporal": copy.deepcopy(entry["temporal"]),
        "source_image_root": entry.get("source_image_root"),
    }


def select_minimum_evidence_set(
    mounted_or_composed: dict[str, Any] | None,
    plan: dict[str, Any] | None,
    *,
    policy: dict[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Select the smallest sufficient evidence set meeting ``plan`` with opposition preserved.

    Guarantees:
    - ``satisfied`` means declared requirements met — NEVER ``claim_proven``.
    - Opposition/qualification in scope is ALWAYS preserved in the returned set
      and named in ``opposition_entries_surfaced`` / ``qualification_entries_surfaced``.
    - Syndicated duplicates sharing ``derivation`` OR ``origin_label`` collapse
      for independence counting (never double-counted).
    - Minimality guarantee: ``exact_unit_group_cover`` (each support entry covers
      exactly one ``(derivation, origin_label)`` group, so choosing ``k`` distinct
      groups gives the exact minimum support set; all in-scope opposition is
      additionally preserved by invariant).
    - Unmet requirements abstain with ``insufficient``; never pad with
      irrelevant entries.
    """
    _validate_policy(policy)

    if plan is None or (isinstance(plan, dict) and len(plan) == 0):
        body: dict[str, Any] = {
            "schema": EVIDENCE_RECEIPT_SCHEMA,
            "verdict": "unknown",
            "knowledge_status": (mounted_or_composed or {}).get("knowledge_status", "unknown")
            if isinstance(mounted_or_composed, dict)
            else "unknown",
            "plan_spec": None,
            "scope_declared": "none",
            "image_roots": list((mounted_or_composed or {}).get("source_roots", []))
            if isinstance(mounted_or_composed, dict)
            else [],
            "composition_root": (mounted_or_composed or {}).get("composition_root")
            if isinstance(mounted_or_composed, dict)
            else None,
            "selected_entries": [],
            "independent_support_groups": [],
            "independent_support_count": 0,
            "required_support_count": None,
            "opposition_present_in_scope": False,
            "opposition_entries_surfaced": [],
            "qualification_entries_surfaced": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "minimality_guarantee": "exact_unit_group_cover",
            "reasons": ["null_or_empty_plan"],
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        body["receipt_seal"] = compute_receipt_seal(body)
        return body

    p = _validate_plan(plan)
    eff_as_of = as_of or p.get("as_of")
    eff_as_of_dt = parse_iso_utc(eff_as_of, "as_of") if eff_as_of is not None else None
    claim_id = p["claim_id"]
    scope_declared = p.get("scope", f"claim_id:{claim_id}")

    if mounted_or_composed is None or not isinstance(mounted_or_composed, dict):
        body = {
            "schema": EVIDENCE_RECEIPT_SCHEMA,
            "verdict": "unknown",
            "knowledge_status": "unknown",
            "plan_spec": p,
            "scope_declared": scope_declared,
            "image_roots": [],
            "composition_root": None,
            "selected_entries": [],
            "independent_support_groups": [],
            "independent_support_count": 0,
            "required_support_count": p["min_independent_support"],
            "opposition_present_in_scope": False,
            "opposition_entries_surfaced": [],
            "qualification_entries_surfaced": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "minimality_guarantee": "exact_unit_group_cover",
            "reasons": ["no_image_mounted"],
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        body["receipt_seal"] = compute_receipt_seal(body)
        return body

    kstatus = mounted_or_composed.get("knowledge_status", "unknown")
    roots = sorted(
        mounted_or_composed.get("source_roots")
        or ([mounted_or_composed["state_root"]] if mounted_or_composed.get("state_root") else [])
    )
    comp_root = mounted_or_composed.get("composition_root")
    view_ok, view_bad_reasons = verify_mounted_view(mounted_or_composed)
    if not view_ok:
        body = {
            "schema": EVIDENCE_RECEIPT_SCHEMA,
            "verdict": "refused",
            "knowledge_status": "refused",
            "plan_spec": p,
            "scope_declared": scope_declared,
            "image_roots": roots,
            "composition_root": comp_root,
            "selected_entries": [],
            "independent_support_groups": [],
            "independent_support_count": 0,
            "required_support_count": p["min_independent_support"],
            "opposition_present_in_scope": False,
            "opposition_entries_surfaced": [],
            "qualification_entries_surfaced": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "minimality_guarantee": "exact_unit_group_cover",
            "reasons": sorted(set(["forged_mounted_view", *view_bad_reasons])),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        body["receipt_seal"] = compute_receipt_seal(body)
        return body

    if kstatus == "refused":
        body = {
            "schema": EVIDENCE_RECEIPT_SCHEMA,
            "verdict": "refused",
            "knowledge_status": "refused",
            "plan_spec": p,
            "scope_declared": scope_declared,
            "image_roots": roots,
            "composition_root": comp_root,
            "selected_entries": [],
            "independent_support_groups": [],
            "independent_support_count": 0,
            "required_support_count": p["min_independent_support"],
            "opposition_present_in_scope": False,
            "opposition_entries_surfaced": [],
            "qualification_entries_surfaced": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "minimality_guarantee": "exact_unit_group_cover",
            "reasons": list(mounted_or_composed.get("reasons", ["mount_refused"])),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        body["receipt_seal"] = compute_receipt_seal(body)
        return body

    if kstatus != "mounted":
        body = {
            "schema": EVIDENCE_RECEIPT_SCHEMA,
            "verdict": "unknown",
            "knowledge_status": "unknown",
            "plan_spec": p,
            "scope_declared": scope_declared,
            "image_roots": roots,
            "composition_root": comp_root,
            "selected_entries": [],
            "independent_support_groups": [],
            "independent_support_count": 0,
            "required_support_count": p["min_independent_support"],
            "opposition_present_in_scope": False,
            "opposition_entries_surfaced": [],
            "qualification_entries_surfaced": [],
            "conflicts": [],
            "scoped_conflicts_excluded_count": 0,
            "minimality_guarantee": "exact_unit_group_cover",
            "reasons": list(mounted_or_composed.get("reasons", ["image_not_mounted"])),
            "claim_proven": False,
            "absence_claimable": False,
            "integrity_not_truth": True,
        }
        body["receipt_seal"] = compute_receipt_seal(body)
        return body

    # Partition in-scope entries for claim_id (temporal applicability checked when as_of given).
    support_candidates: list[dict[str, Any]] = []
    opposition_in_scope: list[dict[str, Any]] = []
    qualification_in_scope: list[dict[str, Any]] = []
    expired_excluded = 0
    authority_excluded = 0
    auth_filter = set(p["authority_labels"]) if "authority_labels" in p else None

    for e in mounted_or_composed.get("entries", []):
        if e.get("claim_id") != claim_id:
            continue
        if eff_as_of_dt is not None:
            vf_dt = parse_iso_utc(e["temporal"]["valid_from"], "entry.valid_from")
            vu_dt = parse_iso_utc(e["temporal"]["valid_until"], "entry.valid_until")
            if not (vf_dt <= eff_as_of_dt <= vu_dt):
                expired_excluded += 1
                continue
        stance = e.get("stance")
        if stance == "opposition":
            # Opposition is ALWAYS surfaced regardless of authority label filter.
            opposition_in_scope.append(e)
        elif stance == "qualification":
            qualification_in_scope.append(e)
        elif stance == "support":
            if auth_filter is not None and e.get("authority_label") not in auth_filter:
                authority_excluded += 1
                continue
            support_candidates.append(e)

    support_candidates.sort(key=lambda x: (x["entry_id"], str(x.get("source_image_root") or ""), x["entry_digest"]))
    opposition_in_scope.sort(key=lambda x: (x["entry_id"], str(x.get("source_image_root") or ""), x["entry_digest"]))
    qualification_in_scope.sort(key=lambda x: (x["entry_id"], str(x.get("source_image_root") or ""), x["entry_digest"]))

    # Collapse syndicated duplicates: share EITHER derivation OR origin_label => same independence group.
    seen_derivations: set[str] = set()
    seen_origins: set[str] = set()
    independent_support: list[dict[str, Any]] = []
    independent_groups: list[str] = []
    syndicated_collapsed = 0
    for e in support_candidates:
        prov = e.get("provenance") or {}
        drv = prov.get("derivation", "")
        org = prov.get("origin_label", "")
        if drv in seen_derivations or org in seen_origins:
            syndicated_collapsed += 1
            continue
        seen_derivations.add(drv)
        seen_origins.add(org)
        independent_support.append(e)
        independent_groups.append(_independence_group_key(e))

    required_k = p["min_independent_support"]
    indep_count = len(independent_support)
    chosen_support = independent_support[:required_k]
    chosen_groups = independent_groups[:required_k]

    all_conflicts = mounted_or_composed.get("conflicts", [])
    in_scope_conflicts = [copy.deepcopy(c) for c in all_conflicts if c.get("claim_id") == claim_id]
    excluded_conflicts = len(all_conflicts) - len(in_scope_conflicts)

    reasons: list[str] = []
    if in_scope_conflicts:
        verdict = "conflict"
        reasons.append("conflict_in_scope")
        selected = [_project_entry_for_receipt(e) for e in chosen_support + opposition_in_scope + qualification_in_scope]
    elif indep_count < required_k:
        verdict = "insufficient"
        reasons.append("insufficient_independent_support")
        selected = [_project_entry_for_receipt(e) for e in independent_support + opposition_in_scope + qualification_in_scope]
    else:
        verdict = "satisfied"
        reasons.append("requirements_met_not_proven")
        selected = [_project_entry_for_receipt(e) for e in chosen_support + opposition_in_scope + qualification_in_scope]

    selected.sort(key=lambda x: (x["entry_id"], str(x.get("source_image_root") or ""), x["entry_digest"]))

    if syndicated_collapsed > 0:
        reasons.append("syndicated_duplicates_collapsed")
    if expired_excluded > 0:
        reasons.append("expired_entries_excluded")
    if authority_excluded > 0:
        reasons.append("below_authority_floor_excluded")
    if opposition_in_scope:
        reasons.append("opposition_preserved_in_scope")
    if excluded_conflicts > 0:
        reasons.append("out_of_scope_conflicts_exist")

    body = {
        "schema": EVIDENCE_RECEIPT_SCHEMA,
        "verdict": verdict,
        "knowledge_status": "mounted",
        "plan_spec": p,
        "scope_declared": scope_declared,
        "image_roots": roots,
        "composition_root": comp_root,
        "selected_entries": selected,
        "independent_support_groups": chosen_groups if verdict == "satisfied" else independent_groups,
        "independent_support_count": indep_count,
        "required_support_count": required_k,
        "opposition_present_in_scope": len(opposition_in_scope) > 0,
        "opposition_entries_surfaced": [e["entry_id"] for e in opposition_in_scope],
        "qualification_entries_surfaced": [e["entry_id"] for e in qualification_in_scope],
        "conflicts": in_scope_conflicts,
        "scoped_conflicts_excluded_count": excluded_conflicts,
        "minimality_guarantee": "exact_unit_group_cover",
        "reasons": sorted(set(reasons)),
        "claim_proven": False,
        "absence_claimable": False,
        "integrity_not_truth": True,
    }
    body["receipt_seal"] = compute_receipt_seal(body)
    return body


def verify_evidence_receipt(
    receipt: dict[str, Any],
    manifests: dict[str, Any] | list[dict[str, Any]] | None,
    plan: dict[str, Any] | None,
    *,
    expected_roots: list[str] | None = None,
    policy: dict[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Re-derive minimum evidence set and verdict from raw manifest(s) + plan."""
    if not isinstance(receipt, dict):
        raise KnowledgeImageFailure("invalid_receipt", "receipt must be a dict")
    if receipt.get("claim_proven") is not False:
        raise KnowledgeImageFailure("invalid_receipt_claim_proven", "receipt.claim_proven must be strict false")
    if receipt.get("absence_claimable") is not False:
        raise KnowledgeImageFailure("invalid_receipt_absence", "receipt.absence_claimable must be strict false")
    if receipt.get("integrity_not_truth") is not True:
        raise KnowledgeImageFailure("invalid_receipt_integrity_flag", "receipt.integrity_not_truth must be strict true")
    if receipt.get("verdict") not in QUERY_VERDICTS:
        raise KnowledgeImageFailure("invalid_receipt_verdict", f"Invalid receipt verdict: {receipt.get('verdict')!r}")
    seal = receipt.get("receipt_seal")
    if not isinstance(seal, str) or not _SEAL_RX.match(seal):
        raise KnowledgeImageFailure("invalid_receipt_seal", "receipt_seal must be lowercase kir:<64 hex>")
    if compute_receipt_seal(receipt) != seal:
        raise KnowledgeImageFailure("receipt_seal_mismatch", "receipt_seal does not match receipt body")

    if manifests is None:
        view = None
    elif isinstance(manifests, list):
        if len(manifests) == 0:
            view = None
        elif len(manifests) == 1:
            view = mount_image(manifests[0], policy=policy, as_of=as_of)
        else:
            view = compose_images(manifests[0], manifests[1], policy=policy, as_of=as_of)
            for extra in manifests[2:]:
                view = compose_images(view, extra, policy=policy, as_of=as_of)
    else:
        view = mount_image(manifests, policy=policy, as_of=as_of)

    expected = select_minimum_evidence_set(view, plan, policy=policy, as_of=as_of)
    if expected_roots is not None and sorted(expected_roots) != sorted(expected["image_roots"]):
        raise KnowledgeImageFailure("expected_roots_mismatch", "Re-derived image_roots do not match expected_roots")
    if canonical_json(receipt) != canonical_json(expected):
        raise KnowledgeImageFailure(
            "receipt_rederivation_mismatch",
            f"Supplied evidence receipt disagrees with re-derived receipt (supplied={receipt.get('verdict')!r}, expected={expected.get('verdict')!r})",
        )
    return expected


def export_knowledge_kg_triples(
    receipts: dict[str, Any] | list[dict[str, Any]],
    *,
    harness: str = "knowledge-image",
) -> dict[str, Any]:
    """Export knowledge image receipt(s) into verbatim ``portal_core.kg_triples/1`` triples."""
    items = receipts if isinstance(receipts, list) else [receipts]
    triples: list[dict[str, Any]] = []
    for idx, rec in enumerate(items):
        if not isinstance(rec, dict):
            continue
        seal = str(rec.get("receipt_seal") or f"unknown-{idx}")
        subj = f"knowledge_receipt:{seal}"
        prov = seal
        triples.append({"subject": subj, "predicate": "has_knowledge_verdict", "object": str(rec.get("verdict", "unknown")), "provenance": prov, "inferred": False})
        triples.append({"subject": subj, "predicate": "has_claim_proven", "object": "false", "provenance": prov, "inferred": False})
        triples.append({"subject": subj, "predicate": "has_absence_claimable", "object": "false", "provenance": prov, "inferred": False})
        triples.append({"subject": subj, "predicate": "has_scope_declared", "object": str(rec.get("scope_declared", "unknown")), "provenance": prov, "inferred": False})
        triples.append({"subject": subj, "predicate": "has_receipt_seal", "object": seal, "provenance": prov, "inferred": False})
        for root in rec.get("image_roots") or []:
            triples.append({"subject": subj, "predicate": "has_image_root", "object": str(root), "provenance": prov, "inferred": False})
        if rec.get("composition_root"):
            triples.append({"subject": subj, "predicate": "has_composition_root", "object": str(rec["composition_root"]), "provenance": prov, "inferred": False})
        if "opposition_present_in_scope" in rec:
            triples.append({"subject": subj, "predicate": "has_opposition_in_scope", "object": str(bool(rec["opposition_present_in_scope"])).lower(), "provenance": prov, "inferred": False})
        entries = rec.get("selected_entries") or rec.get("entries_returned") or []
        for e in entries:
            esubj = f"knowledge_entry:{e.get('entry_id')}"
            triples.append({"subject": subj, "predicate": "has_selected_entry", "object": esubj, "provenance": prov, "inferred": False})
            triples.append({"subject": esubj, "predicate": "has_entry_digest", "object": str(e.get("entry_digest")), "provenance": prov, "inferred": False})
            if e.get("stance") is not None:
                triples.append({"subject": esubj, "predicate": "has_entry_stance", "object": str(e["stance"]), "provenance": prov, "inferred": False})
        conflicts = rec.get("conflicts") or []
        triples.append({"subject": subj, "predicate": "has_conflict_count", "object": str(len(conflicts)), "provenance": prov, "inferred": False})
        for c_idx, c in enumerate(conflicts):
            csubj = f"knowledge_conflict:{seal}:{c_idx}"
            triples.append({"subject": subj, "predicate": "has_conflict", "object": csubj, "provenance": prov, "inferred": False})
            triples.append({"subject": csubj, "predicate": "has_conflict_kind", "object": str(c.get("conflict_kind")), "provenance": prov, "inferred": False})
            if c.get("claim_id") is not None:
                triples.append({"subject": csubj, "predicate": "has_conflict_claim", "object": str(c["claim_id"]), "provenance": prov, "inferred": False})
    return {
        "schema": KG_TRIPLES_SCHEMA,
        "harness": harness,
        "triples": triples,
        "triple_count": len(triples),
    }
