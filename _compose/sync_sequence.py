"""Monotonic anti-replay sequence guard for synced state (Strata #6).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #6):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. All synced artifact records, guard state snapshots,
  rollback requests, and policies are parsed strictly as inert JSON data and
  are NEVER executed.
- Every synced artifact record carries ``sequence`` (strict int >= 1),
  ``content_hash`` (``sha256:<64 hex>``), ``channel``, and ``issued_at_utc``
  (or null/unknown). Per-channel last-accepted sequence state is persisted with
  an unkeyed SHA-256 seal (``syns:``).
- Monotonic rule:
  - ``sequence > last_accepted_sequence`` -> ``accepted_forward`` (advances guard).
  - ``sequence == last_accepted_sequence`` and same hash -> ``refused_replay``.
  - ``sequence == last_accepted_sequence`` and different hash ->
    ``conflict_equal_seq_diff_hash`` (surfaced explicitly, guard unchanged).
  - ``sequence < last_accepted_sequence`` -> ``refused_downgrade`` (never silent rewind).
- Explicit rollback: requires ``explicit_version_selection=True``, non-empty
  ``reason``, valid ``request_seal`` (``synb:``), and a target
  ``(target_sequence, target_hash)`` present in the channel's
  ``recorded_versions`` history. Updates guard state declaredly while retaining
  full version history verbatim and emitting a verifiable rollback receipt.
- Missing/null guard state (including state loss/deletion) reads ``unknown``
  and never silently resets sequence to 0; explicit re-bootstrap requires
  ``rebootstrap_declared=True`` and non-empty ``rebootstrap_reason``.
- Shape over label: artifacts labelled ``latest``/``current``/``verified``/
  ``clean``/``safe``/``full`` with lower/replayed/conflicting/missing/unsealed
  sequence are decided strictly by shape with contradictions named.
- Policy floors: unknown keys at every level block (including
  ``allow_downgrade``, ``skip_sequence``, ``trust_latest``); ``policy=None``
  uses bounded defaults; null policy fields and strict-type violations block.
- Unkeyed SHA-256 seals (``syna:``, ``syns:``, ``synb:``, ``syne:``) provide
  tamper-evidence against accidental edits and inconsistent re-seals, not
  keyed cryptographic signatures. Seal presence is part of accepted shape
  (missing/null seals read ``unknown``/``unsealed``, never accepted). Every
  no-source surface (``verify``, KG export, and both projections) cross-checks
  summary counts, rollback count, and verdict against per-record
  ``record_audits`` and rejects disagreements.
- ``absence_claimable`` is strictly ``False`` on every verdict, record audit,
  rollback receipt, state snapshot, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

POLICY_SCHEMA = "sync_sequence.policy/1"
ARTIFACT_SCHEMA = "sync_sequence.artifact/1"
STATE_SCHEMA = "sync_sequence.state/1"
ROLLBACK_REQUEST_SCHEMA = "sync_sequence.rollback_request/1"
EVALUATION_SCHEMA = "sync_sequence.evaluation/1"
KG_TRIPLES_SCHEMA = "sync_sequence.kg_triples/1"

ARTIFACT_SEAL_PREFIX = "syna:"
STATE_SEAL_PREFIX = "syns:"
ROLLBACK_SEAL_PREFIX = "synb:"
EVALUATION_SEAL_PREFIX = "syne:"

RECORD_STATUSES: tuple[str, ...] = (
    "accepted_forward",
    "bootstrapped_explicit",
    "refused_replay",
    "refused_downgrade",
    "refused_stale_record",
    "conflict_equal_seq_diff_hash",
    "rollback_recorded",
    "refused_rollback_invalid",
    "refused_rollback_unrecorded",
    "unknown_missing_field",
    "unknown_missing_issued_at",
    "unknown_missing_state",
    "unknown_unsealed",
)

VERDICTS: tuple[str, ...] = (
    "accepted_forward",
    "bootstrapped_explicit",
    "rollback_recorded",
    "refused_downgrade",
    "refused_replay",
    "refused_stale_record",
    "conflict_equal_seq_diff_hash",
    "refused_rollback",
    "mixed",
    "incomplete",
    "unknown",
)

WIRED_SURFACES: tuple[str, ...] = (
    "knowledge_image_mount",
    "residency_profile",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_drive_notes_sync",
    "live_fleet_registry_sync",
    "live_signed_remote_feed",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "current",
        "fresh",
        "trusted",
        "accepted",
        "authoritative",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_channels",
        "all_surfaces",
        "full",
        "fleet_wide",
    }
)

SYNC_SEQUENCE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (syna:/syns:/synb:/syne:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal / identity relabel remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded sequence numbers, hashes, timestamps, and rollback reasons are provenance claims, not live signed-feed attestation (records_are_claims_not_attestation=true).",
    "max_record_age_seconds is enforced against explicit as_of_utc; missing/null issued_at_utc reads unknown (never age 0/fresh) and stale records beyond max_record_age_seconds are refused; boundary at exact max age is accepted.",
    "absence_claimable is strictly false on every verdict, record audit, state snapshot, rollback receipt, projection, and KG triple; unknown or missing sequence/state never implies safe/current/unrestricted.",
    "Offline/fixture scope only; live_drive_notes_sync, live_fleet_registry_sync, and live_signed_remote_feed are de-scoped pending a live-probing and key-management bounds decision.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_ARTIFACT_SEAL_RX = re.compile(r"^syna:[0-9a-f]{64}$")
_STATE_SEAL_RX = re.compile(r"^syns:[0-9a-f]{64}$")
_ROLLBACK_SEAL_RX = re.compile(r"^synb:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^syne:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_SAFE_INT = 1_000_000_000
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORDS = 1_000
MAX_VERSIONS_PER_CHANNEL = 5_000

MAX_SEQUENCE_JUMP_FLOOR = 1
MAX_SEQUENCE_JUMP_CEILING = 1_000_000
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 31_536_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_sequence_jump": 100_000,
    "max_record_age_seconds": 86_400 * 30,
    "require_monotonic_sequence": True,
    "allow_downgrade": False,
    "allow_replay": False,
    "allow_silent_rollback": False,
    "require_explicit_rollback_reason": True,
    "require_recorded_rollback_target": True,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

ALLOWED_ARTIFACT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "artifact_id",
        "channel",
        "sequence",
        "content_hash",
        "issued_at_utc",
        "declared_label",
        "source_surface",
        "fleet_id",
        "capability_id",
        "artifact_seal",
    }
)
ALLOWED_VERSION_KEYS: frozenset[str] = frozenset({"sequence", "content_hash", "artifact_id"})
ALLOWED_STATE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "channel",
        "surface",
        "fleet_id",
        "capability_id",
        "last_accepted_sequence",
        "last_accepted_hash",
        "last_accepted_artifact_id",
        "recorded_versions",
        "last_rollback_id",
        "last_rollback_from_sequence",
        "last_rollback_reason",
        "updated_at_utc",
        "state_seal",
    }
)
ALLOWED_ROLLBACK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "rollback_id",
        "channel",
        "target_sequence",
        "target_hash",
        "reason",
        "explicit_version_selection",
        "requested_at_utc",
        "declared_label",
        "source_surface",
        "fleet_id",
        "capability_id",
        "request_seal",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "case_id",
        "channel",
        "surface",
        "fleet_id",
        "capability_id",
        "as_of_utc",
        "policy",
        "verdict",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "rebootstrap_declared",
        "state_present",
        "record_count",
        "accepted_count",
        "bootstrapped_count",
        "rollback_count",
        "refused_replay_count",
        "refused_downgrade_count",
        "refused_stale_count",
        "conflict_count",
        "refused_rollback_count",
        "unknown_count",
        "record_audits",
        "resulting_state",
        "rollback_receipts",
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


class SyncSequenceFailure(ValueError):
    """Fail-closed error for invalid schema, policy floor, seal, type, or replay violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SyncSequenceFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise SyncSequenceFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise SyncSequenceFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise SyncSequenceFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except SyncSequenceFailure:
        raise
    except Exception as exc:
        raise SyncSequenceFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise SyncSequenceFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise SyncSequenceFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise SyncSequenceFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise SyncSequenceFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    return val


def _check_label_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > 128:
        raise SyncSequenceFailure("type_error", f"{field} must be a non-empty str (<=128 chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise SyncSequenceFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_digest(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _DIGEST_RX.match(val):
        raise SyncSequenceFailure("invalid_hash", f"{field} must match 'sha256:<64 lowercase hex>'")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise SyncSequenceFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SyncSequenceFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys and weakened floors block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise SyncSequenceFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise SyncSequenceFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise SyncSequenceFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise SyncSequenceFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    max_jump = _require_strict_int(
        policy.get("max_sequence_jump", DEFAULT_POLICY["max_sequence_jump"]),
        "policy.max_sequence_jump",
        lo=MAX_SEQUENCE_JUMP_FLOOR,
        hi=MAX_SEQUENCE_JUMP_CEILING,
    )
    max_age = _require_strict_int(
        policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
        "policy.max_record_age_seconds",
        lo=MAX_RECORD_AGE_FLOOR,
        hi=MAX_RECORD_AGE_CEILING,
    )
    for bkey, required in (
        ("require_monotonic_sequence", True),
        ("allow_downgrade", False),
        ("allow_replay", False),
        ("allow_silent_rollback", False),
        ("require_explicit_rollback_reason", True),
        ("require_recorded_rollback_target", True),
    ):
        bval = _require_strict_bool(policy.get(bkey, required), f"policy.{bkey}")
        if bval is not required:
            raise SyncSequenceFailure(
                "policy_floor_violation",
                f"policy.{bkey} cannot be weakened to {bval!r} (required {required!r})",
            )

    return {
        "schema": POLICY_SCHEMA,
        "max_sequence_jump": max_jump,
        "max_record_age_seconds": max_age,
        "require_monotonic_sequence": True,
        "allow_downgrade": False,
        "allow_replay": False,
        "allow_silent_rollback": False,
        "require_explicit_rollback_reason": True,
        "require_recorded_rollback_target": True,
    }


def compute_artifact_seal(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "artifact_seal"}
    return f"{ARTIFACT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_state_seal(state: Mapping[str, Any]) -> str:
    body = {k: v for k, v in state.items() if k != "state_seal"}
    return f"{STATE_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_rollback_seal(req: Mapping[str, Any]) -> str:
    body = {k: v for k, v in req.items() if k != "request_seal"}
    return f"{ROLLBACK_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVALUATION_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def build_artifact_record(
    *,
    artifact_id: str,
    channel: str | None,
    sequence: int | None,
    content_hash: str | None,
    issued_at_utc: str | None = None,
    declared_label: str | None = None,
    source_surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``sync_sequence.artifact/1`` record."""
    aid = _check_clean_id(artifact_id, "artifact_id")
    ch = _check_clean_id(channel, "channel") if channel is not None else None
    seq = _require_strict_int(sequence, "sequence", lo=1, hi=MAX_SAFE_INT) if sequence is not None else None
    chash = _check_digest(content_hash, "content_hash") if content_hash is not None else None
    if issued_at_utc is not None:
        parse_iso_utc(issued_at_utc, "issued_at_utc")
    lbl = _check_label_opt(declared_label, "declared_label")
    surf = _check_clean_id(source_surface, "source_surface") if source_surface is not None else None
    flt = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None

    rec: dict[str, Any] = {
        "schema": ARTIFACT_SCHEMA,
        "artifact_id": aid,
        "channel": ch,
        "sequence": seq,
        "content_hash": chash,
        "issued_at_utc": issued_at_utc,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
    }
    rec["artifact_seal"] = compute_artifact_seal(rec)
    return rec


def _validate_state_history_consistency(
    *,
    last_accepted_sequence: int,
    last_accepted_hash: str,
    last_accepted_artifact_id: str,
    versions: list[dict[str, Any]],
    last_rollback_id: str | None,
    last_rollback_from_sequence: int | None,
    last_rollback_reason: str | None,
) -> None:
    """Validate internal consistency of guard state history before trusting it."""
    if not versions:
        raise SyncSequenceFailure("inconsistent_state_history", "recorded_versions cannot be empty")
    seq_to_hash: dict[int, str] = {}
    for v in versions:
        seq = v["sequence"]
        chash = v["content_hash"]
        if seq in seq_to_hash and seq_to_hash[seq] != chash:
            raise SyncSequenceFailure(
                "inconsistent_state_history",
                f"Duplicate sequence {seq} with conflicting hashes in recorded_versions",
            )
        seq_to_hash[seq] = chash

    if not any(
        v["sequence"] == last_accepted_sequence
        and v["content_hash"] == last_accepted_hash
        and v["artifact_id"] == last_accepted_artifact_id
        for v in versions
    ):
        raise SyncSequenceFailure(
            "inconsistent_state_history",
            f"last_accepted ({last_accepted_sequence}, {last_accepted_artifact_id}) absent from recorded_versions",
        )

    rb_fields = (last_rollback_id, last_rollback_from_sequence, last_rollback_reason)
    if any(x is not None for x in rb_fields) and not all(x is not None for x in rb_fields):
        raise SyncSequenceFailure(
            "inconsistent_state_history",
            "Partial rollback metadata in state: id, from_sequence, and reason must all be set or all null",
        )

    max_seq = max(seq_to_hash.keys())
    if last_accepted_sequence > max_seq:
        raise SyncSequenceFailure(
            "inconsistent_state_history",
            f"last_accepted_sequence={last_accepted_sequence} exceeds recorded_versions max={max_seq}",
        )
    if max_seq > last_accepted_sequence:
        if (
            last_rollback_id is None
            or last_rollback_reason is None
            or last_rollback_from_sequence is None
            or last_rollback_from_sequence <= last_accepted_sequence
            or last_rollback_from_sequence not in seq_to_hash
        ):
            raise SyncSequenceFailure(
                "inconsistent_state_history",
                f"recorded_versions max={max_seq} disagrees with last_accepted_sequence={last_accepted_sequence} without consistent rollback record",
            )


def build_guard_state(
    *,
    channel: str,
    surface: str = "generic_fixture",
    fleet_id: str | None = "fleet-default",
    capability_id: str | None = None,
    last_accepted_sequence: int,
    last_accepted_hash: str,
    last_accepted_artifact_id: str,
    recorded_versions: Sequence[Mapping[str, Any]] | None = None,
    last_rollback_id: str | None = None,
    last_rollback_from_sequence: int | None = None,
    last_rollback_reason: str | None = None,
    updated_at_utc: str,
) -> dict[str, Any]:
    """Construct and seal a canonical ``sync_sequence.state/1`` per-channel guard state."""
    ch = _check_clean_id(channel, "channel")
    surf = _check_clean_id(surface, "surface")
    if surf not in VALID_SURFACES:
        raise SyncSequenceFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    flt = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    lseq = _require_strict_int(last_accepted_sequence, "last_accepted_sequence", lo=1, hi=MAX_SAFE_INT)
    lhash = _check_digest(last_accepted_hash, "last_accepted_hash")
    laid = _check_clean_id(last_accepted_artifact_id, "last_accepted_artifact_id")
    parse_iso_utc(updated_at_utc, "updated_at_utc")

    versions: list[dict[str, Any]] = []
    if recorded_versions is None:
        versions.append({"sequence": lseq, "content_hash": lhash, "artifact_id": laid})
    else:
        for idx, rv in enumerate(recorded_versions):
            if not isinstance(rv, Mapping):
                raise SyncSequenceFailure("type_error", f"recorded_versions[{idx}] must be an object")
            unknown = sorted(set(rv.keys()) - ALLOWED_VERSION_KEYS)
            if unknown:
                raise SyncSequenceFailure("unknown_key", f"Unknown key(s) in recorded_versions[{idx}]: {unknown}")
            versions.append(
                {
                    "sequence": _require_strict_int(rv.get("sequence"), f"recorded_versions[{idx}].sequence", lo=1, hi=MAX_SAFE_INT),
                    "content_hash": _check_digest(rv.get("content_hash"), f"recorded_versions[{idx}].content_hash"),
                    "artifact_id": _check_clean_id(rv.get("artifact_id"), f"recorded_versions[{idx}].artifact_id"),
                }
            )
        versions.sort(key=lambda v: (v["sequence"], v["artifact_id"], v["content_hash"]))

    rb_id = _check_clean_id(last_rollback_id, "last_rollback_id") if last_rollback_id is not None else None
    rb_from = (
        _require_strict_int(last_rollback_from_sequence, "last_rollback_from_sequence", lo=1, hi=MAX_SAFE_INT)
        if last_rollback_from_sequence is not None
        else None
    )
    rb_reason = _check_label_opt(last_rollback_reason, "last_rollback_reason")

    _validate_state_history_consistency(
        last_accepted_sequence=lseq,
        last_accepted_hash=lhash,
        last_accepted_artifact_id=laid,
        versions=versions,
        last_rollback_id=rb_id,
        last_rollback_from_sequence=rb_from,
        last_rollback_reason=rb_reason,
    )

    st: dict[str, Any] = {
        "schema": STATE_SCHEMA,
        "channel": ch,
        "surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "last_accepted_sequence": lseq,
        "last_accepted_hash": lhash,
        "last_accepted_artifact_id": laid,
        "recorded_versions": versions,
        "last_rollback_id": rb_id,
        "last_rollback_from_sequence": rb_from,
        "last_rollback_reason": rb_reason,
        "updated_at_utc": updated_at_utc,
    }
    st["state_seal"] = compute_state_seal(st)
    return st


def build_rollback_request(
    *,
    rollback_id: str,
    channel: str,
    target_sequence: int,
    target_hash: str,
    reason: str | None,
    explicit_version_selection: bool = True,
    requested_at_utc: str,
    declared_label: str | None = None,
    source_surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``sync_sequence.rollback_request/1`` record."""
    rid = _check_clean_id(rollback_id, "rollback_id")
    ch = _check_clean_id(channel, "channel")
    tseq = _require_strict_int(target_sequence, "target_sequence", lo=1, hi=MAX_SAFE_INT)
    thash = _check_digest(target_hash, "target_hash")
    rsn = _check_label_opt(reason, "reason")
    exp_sel = _require_strict_bool(explicit_version_selection, "explicit_version_selection")
    parse_iso_utc(requested_at_utc, "requested_at_utc")
    lbl = _check_label_opt(declared_label, "declared_label")
    surf = _check_clean_id(source_surface, "source_surface") if source_surface is not None else None
    flt = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None

    req: dict[str, Any] = {
        "schema": ROLLBACK_REQUEST_SCHEMA,
        "rollback_id": rid,
        "channel": ch,
        "target_sequence": tseq,
        "target_hash": thash,
        "reason": rsn,
        "explicit_version_selection": exp_sel,
        "requested_at_utc": requested_at_utc,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
    }
    req["request_seal"] = compute_rollback_seal(req)
    return req


def _validate_state_raw(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SyncSequenceFailure("type_error", "prior_state must be an object or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_STATE_KEYS)
    if unknown:
        raise SyncSequenceFailure("unknown_key", f"Unknown key(s) in prior_state: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != STATE_SCHEMA:
        raise SyncSequenceFailure("invalid_schema", f"prior_state.schema must be {STATE_SCHEMA!r}")
    for req_k in ("channel", "last_accepted_sequence", "last_accepted_hash", "last_accepted_artifact_id", "updated_at_utc"):
        if req_k not in raw or raw[req_k] is None:
            raise SyncSequenceFailure("missing_field", f"prior_state missing required non-null field {req_k!r}")

    state_seal_present = False
    if "state_seal" in raw and raw["state_seal"] is not None:
        seal = raw["state_seal"]
        if not isinstance(seal, str) or not _STATE_SEAL_RX.match(seal):
            raise SyncSequenceFailure("invalid_state_seal", "prior_state.state_seal malformed")
        if compute_state_seal(raw) != seal:
            raise SyncSequenceFailure("forged_state_seal", "prior_state.state_seal mismatch against canonical body")
        state_seal_present = True

    ch = _check_clean_id(raw["channel"], "prior_state.channel")
    surf = _check_clean_id(raw.get("surface", "generic_fixture"), "prior_state.surface")
    if surf not in VALID_SURFACES:
        raise SyncSequenceFailure("unsupported_surface", f"Unsupported prior_state.surface {surf!r}")
    flt = _check_clean_id(raw["fleet_id"], "prior_state.fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], "prior_state.capability_id") if raw.get("capability_id") is not None else None
    lseq = _require_strict_int(raw["last_accepted_sequence"], "prior_state.last_accepted_sequence", lo=1, hi=MAX_SAFE_INT)
    lhash = _check_digest(raw["last_accepted_hash"], "prior_state.last_accepted_hash")
    laid = _check_clean_id(raw["last_accepted_artifact_id"], "prior_state.last_accepted_artifact_id")
    upd_dt = parse_iso_utc(raw["updated_at_utc"], "prior_state.updated_at_utc")

    raw_vers = raw.get("recorded_versions")
    if not isinstance(raw_vers, Sequence) or isinstance(raw_vers, (str, bytes)) or not raw_vers:
        raise SyncSequenceFailure("invalid_recorded_versions", "prior_state.recorded_versions must be a non-empty list")
    if len(raw_vers) > MAX_VERSIONS_PER_CHANNEL:
        raise SyncSequenceFailure("out_of_bounds", "prior_state.recorded_versions exceeds limit")
    versions: list[dict[str, Any]] = []
    for idx, rv in enumerate(raw_vers):
        if not isinstance(rv, Mapping):
            raise SyncSequenceFailure("type_error", f"prior_state.recorded_versions[{idx}] must be an object")
        uk = sorted(set(rv.keys()) - ALLOWED_VERSION_KEYS)
        if uk:
            raise SyncSequenceFailure("unknown_key", f"Unknown key(s) in prior_state.recorded_versions[{idx}]: {uk}")
        versions.append(
            {
                "sequence": _require_strict_int(rv.get("sequence"), f"prior_state.recorded_versions[{idx}].sequence", lo=1, hi=MAX_SAFE_INT),
                "content_hash": _check_digest(rv.get("content_hash"), f"prior_state.recorded_versions[{idx}].content_hash"),
                "artifact_id": _check_clean_id(rv.get("artifact_id"), f"prior_state.recorded_versions[{idx}].artifact_id"),
            }
        )
    versions.sort(key=lambda v: (v["sequence"], v["artifact_id"], v["content_hash"]))
    rb_id = _check_clean_id(raw["last_rollback_id"], "prior_state.last_rollback_id") if raw.get("last_rollback_id") is not None else None
    rb_from = _require_strict_int(raw["last_rollback_from_sequence"], "prior_state.last_rollback_from_sequence", lo=1, hi=MAX_SAFE_INT) if raw.get("last_rollback_from_sequence") is not None else None
    rb_rsn = _check_label_opt(raw.get("last_rollback_reason"), "prior_state.last_rollback_reason")

    _validate_state_history_consistency(
        last_accepted_sequence=lseq,
        last_accepted_hash=lhash,
        last_accepted_artifact_id=laid,
        versions=versions,
        last_rollback_id=rb_id,
        last_rollback_from_sequence=rb_from,
        last_rollback_reason=rb_rsn,
    )

    return {
        "channel": ch,
        "surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "last_accepted_sequence": lseq,
        "last_accepted_hash": lhash,
        "last_accepted_artifact_id": laid,
        "recorded_versions": versions,
        "last_rollback_id": rb_id,
        "last_rollback_from_sequence": rb_from,
        "last_rollback_reason": rb_rsn,
        "updated_at_utc": raw["updated_at_utc"],
        "_updated_dt": upd_dt,
        "state_seal_present": state_seal_present,
    }


def _validate_artifact_raw(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SyncSequenceFailure("type_error", f"artifacts[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_ARTIFACT_KEYS)
    if unknown:
        raise SyncSequenceFailure("unknown_key", f"Unknown key(s) in artifacts[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != ARTIFACT_SCHEMA:
        raise SyncSequenceFailure("invalid_schema", f"artifacts[{idx}].schema must be {ARTIFACT_SCHEMA!r}")
    if "artifact_id" not in raw or raw["artifact_id"] is None:
        raise SyncSequenceFailure("missing_field", f"artifacts[{idx}] missing artifact_id")

    seal_present = False
    if "artifact_seal" in raw and raw["artifact_seal"] is not None:
        seal = raw["artifact_seal"]
        if not isinstance(seal, str) or not _ARTIFACT_SEAL_RX.match(seal):
            raise SyncSequenceFailure("invalid_artifact_seal", f"artifacts[{idx}].artifact_seal malformed")
        if compute_artifact_seal(raw) != seal:
            raise SyncSequenceFailure("forged_artifact_seal", f"artifacts[{idx}].artifact_seal mismatch against canonical body")
        seal_present = True

    aid = _check_clean_id(raw["artifact_id"], f"artifacts[{idx}].artifact_id")
    ch = _check_clean_id(raw["channel"], f"artifacts[{idx}].channel") if raw.get("channel") is not None else None
    seq = _require_strict_int(raw["sequence"], f"artifacts[{idx}].sequence", lo=1, hi=MAX_SAFE_INT) if raw.get("sequence") is not None else None
    chash = _check_digest(raw["content_hash"], f"artifacts[{idx}].content_hash") if raw.get("content_hash") is not None else None
    iss_dt = parse_iso_utc(raw["issued_at_utc"], f"artifacts[{idx}].issued_at_utc") if raw.get("issued_at_utc") is not None else None
    lbl = _check_label_opt(raw.get("declared_label"), f"artifacts[{idx}].declared_label")
    surf = _check_clean_id(raw["source_surface"], f"artifacts[{idx}].source_surface") if raw.get("source_surface") is not None else None
    flt = _check_clean_id(raw["fleet_id"], f"artifacts[{idx}].fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], f"artifacts[{idx}].capability_id") if raw.get("capability_id") is not None else None

    return {
        "artifact_id": aid,
        "channel": ch,
        "sequence": seq,
        "content_hash": chash,
        "issued_at_utc": raw.get("issued_at_utc"),
        "_issued_dt": iss_dt,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "artifact_seal_present": seal_present,
    }


def _validate_rollback_raw(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SyncSequenceFailure("type_error", f"rollback_requests[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_ROLLBACK_KEYS)
    if unknown:
        raise SyncSequenceFailure("unknown_key", f"Unknown key(s) in rollback_requests[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != ROLLBACK_REQUEST_SCHEMA:
        raise SyncSequenceFailure("invalid_schema", f"rollback_requests[{idx}].schema must be {ROLLBACK_REQUEST_SCHEMA!r}")
    for req_k in ("rollback_id", "channel", "target_sequence", "target_hash", "requested_at_utc"):
        if req_k not in raw or raw[req_k] is None:
            raise SyncSequenceFailure("missing_field", f"rollback_requests[{idx}] missing required non-null field {req_k!r}")

    seal_present = False
    if "request_seal" in raw and raw["request_seal"] is not None:
        seal = raw["request_seal"]
        if not isinstance(seal, str) or not _ROLLBACK_SEAL_RX.match(seal):
            raise SyncSequenceFailure("invalid_rollback_seal", f"rollback_requests[{idx}].request_seal malformed")
        if compute_rollback_seal(raw) != seal:
            raise SyncSequenceFailure("forged_rollback_seal", f"rollback_requests[{idx}].request_seal mismatch against canonical body")
        seal_present = True

    rid = _check_clean_id(raw["rollback_id"], f"rollback_requests[{idx}].rollback_id")
    ch = _check_clean_id(raw["channel"], f"rollback_requests[{idx}].channel")
    tseq = _require_strict_int(raw["target_sequence"], f"rollback_requests[{idx}].target_sequence", lo=1, hi=MAX_SAFE_INT)
    thash = _check_digest(raw["target_hash"], f"rollback_requests[{idx}].target_hash")
    rsn = _check_label_opt(raw.get("reason"), f"rollback_requests[{idx}].reason")
    exp_sel = _require_strict_bool(raw.get("explicit_version_selection", False), f"rollback_requests[{idx}].explicit_version_selection")
    req_dt = parse_iso_utc(raw["requested_at_utc"], f"rollback_requests[{idx}].requested_at_utc")
    lbl = _check_label_opt(raw.get("declared_label"), f"rollback_requests[{idx}].declared_label")
    surf = _check_clean_id(raw["source_surface"], f"rollback_requests[{idx}].source_surface") if raw.get("source_surface") is not None else None
    flt = _check_clean_id(raw["fleet_id"], f"rollback_requests[{idx}].fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], f"rollback_requests[{idx}].capability_id") if raw.get("capability_id") is not None else None

    return {
        "rollback_id": rid,
        "channel": ch,
        "target_sequence": tseq,
        "target_hash": thash,
        "reason": rsn,
        "explicit_version_selection": exp_sel,
        "requested_at_utc": raw["requested_at_utc"],
        "_requested_dt": req_dt,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "request_seal_present": seal_present,
    }


def evaluate_sync_sequence(
    *,
    case_id: str | None = None,
    channel: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-default",
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    prior_state: Mapping[str, Any] | None = None,
    artifacts: Sequence[Mapping[str, Any]] | None = None,
    rollback_requests: Sequence[Mapping[str, Any]] | None = None,
    rebootstrap_declared: bool = False,
    rebootstrap_reason: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate monotonic anti-replay sequence transitions and explicit rollbacks for a synced channel."""
    eff_policy = validate_policy(policy)
    rb_decl = _require_strict_bool(rebootstrap_declared, "rebootstrap_declared")
    rb_rsn = _check_label_opt(rebootstrap_reason, "rebootstrap_reason")
    reasons: list[str] = []
    contradictions: list[str] = []

    if case_id is None:
        eff_case = "unnamed-case"
        reasons.append("missing_case_id")
    else:
        eff_case = _check_clean_id(case_id, "case_id")

    eff_channel = _check_clean_id(channel, "channel") if channel is not None else "unknown"
    if channel is None:
        reasons.append("missing_channel")

    if surface is None:
        eff_surface = "unknown"
        reasons.append("missing_surface")
    else:
        eff_surface = _check_clean_id(surface, "surface")
        if eff_surface not in VALID_SURFACES:
            raise SyncSequenceFailure("unsupported_surface", f"Unsupported surface {eff_surface!r}")

    if fleet_id is None:
        eff_fleet = "unknown"
        reasons.append("missing_fleet_id")
    else:
        eff_fleet = _check_clean_id(fleet_id, "fleet_id")

    eff_cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    eff_label = _check_label_opt(declared_label, "declared_label")
    eff_scope = _check_label_opt(declared_scope, "declared_scope")

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")

    pstate: dict[str, Any] | None = None
    if prior_state is not None:
        pstate = _validate_state_raw(prior_state)
        if eff_channel != "unknown" and pstate["channel"] != eff_channel:
            raise SyncSequenceFailure(
                "cross_channel_replay",
                f"prior_state channel {pstate['channel']!r} != target channel {eff_channel!r}",
            )
        if eff_surface != "unknown" and pstate["surface"] != eff_surface:
            raise SyncSequenceFailure(
                "cross_surface_replay",
                f"prior_state surface {pstate['surface']!r} != target surface {eff_surface!r}",
            )
        if eff_fleet != "unknown" and pstate["fleet_id"] is not None and pstate["fleet_id"] != eff_fleet:
            raise SyncSequenceFailure(
                "cross_fleet_replay",
                f"prior_state fleet_id {pstate['fleet_id']!r} != target fleet_id {eff_fleet!r}",
            )
        if eff_cap is not None and pstate["capability_id"] is not None and pstate["capability_id"] != eff_cap:
            raise SyncSequenceFailure(
                "cross_capability_replay",
                f"prior_state capability_id {pstate['capability_id']!r} != target capability_id {eff_cap!r}",
            )

    if artifacts is None:
        art_list: list[dict[str, Any]] = []
    elif not isinstance(artifacts, Sequence) or isinstance(artifacts, (str, bytes)):
        raise SyncSequenceFailure("type_error", "artifacts must be a list or null")
    else:
        if len(artifacts) > MAX_RECORDS:
            raise SyncSequenceFailure("out_of_bounds", f"artifacts exceeds MAX_RECORDS={MAX_RECORDS}")
        art_list = [_validate_artifact_raw(a, idx) for idx, a in enumerate(artifacts)]

    if rollback_requests is None:
        rb_list: list[dict[str, Any]] = []
    elif not isinstance(rollback_requests, Sequence) or isinstance(rollback_requests, (str, bytes)):
        raise SyncSequenceFailure("type_error", "rollback_requests must be a list or null")
    else:
        if len(rollback_requests) > MAX_RECORDS:
            raise SyncSequenceFailure("out_of_bounds", f"rollback_requests exceeds MAX_RECORDS={MAX_RECORDS}")
        rb_list = [_validate_rollback_raw(r, idx) for idx, r in enumerate(rollback_requests)]

    # Reject duplicate IDs and cross-channel/surface/fleet/cap replays.
    seen_aids: set[str] = set()
    for a in art_list:
        if a["artifact_id"] in seen_aids:
            raise SyncSequenceFailure("duplicate_artifact_id", f"Duplicate artifact_id: {a['artifact_id']!r}")
        seen_aids.add(a["artifact_id"])
        if eff_channel != "unknown" and a["channel"] is not None and a["channel"] != eff_channel:
            raise SyncSequenceFailure(
                "cross_channel_replay",
                f"artifact {a['artifact_id']!r} channel {a['channel']!r} != target channel {eff_channel!r}",
            )
        if eff_surface != "unknown" and a["source_surface"] is not None and a["source_surface"] != eff_surface:
            raise SyncSequenceFailure(
                "cross_surface_replay",
                f"artifact {a['artifact_id']!r} surface {a['source_surface']!r} != {eff_surface!r}",
            )
        if eff_fleet != "unknown" and a["fleet_id"] is not None and a["fleet_id"] != eff_fleet:
            raise SyncSequenceFailure(
                "cross_fleet_replay",
                f"artifact {a['artifact_id']!r} fleet_id {a['fleet_id']!r} != {eff_fleet!r}",
            )
        if eff_cap is not None and a["capability_id"] is not None and a["capability_id"] != eff_cap:
            raise SyncSequenceFailure(
                "cross_capability_replay",
                f"artifact {a['artifact_id']!r} capability_id {a['capability_id']!r} != {eff_cap!r}",
            )

    seen_rids: set[str] = set()
    for r in rb_list:
        if r["rollback_id"] in seen_rids:
            raise SyncSequenceFailure("duplicate_rollback_id", f"Duplicate rollback_id: {r['rollback_id']!r}")
        seen_rids.add(r["rollback_id"])
        if eff_channel != "unknown" and r["channel"] != eff_channel:
            raise SyncSequenceFailure(
                "cross_channel_replay",
                f"rollback {r['rollback_id']!r} channel {r['channel']!r} != target channel {eff_channel!r}",
            )
        if eff_surface != "unknown" and r["source_surface"] is not None and r["source_surface"] != eff_surface:
            raise SyncSequenceFailure(
                "cross_surface_replay",
                f"rollback {r['rollback_id']!r} surface {r['source_surface']!r} != {eff_surface!r}",
            )
        if eff_fleet != "unknown" and r["fleet_id"] is not None and r["fleet_id"] != eff_fleet:
            raise SyncSequenceFailure(
                "cross_fleet_replay",
                f"rollback {r['rollback_id']!r} fleet_id {r['fleet_id']!r} != {eff_fleet!r}",
            )
        if eff_cap is not None and r["capability_id"] is not None and r["capability_id"] != eff_cap:
            raise SyncSequenceFailure(
                "cross_capability_replay",
                f"rollback {r['rollback_id']!r} capability_id {r['capability_id']!r} != {eff_cap!r}",
            )

    if as_of_dt is None or eff_surface == "unknown" or eff_fleet == "unknown" or eff_channel == "unknown":
        if eff_scope is not None and eff_scope.lower() in FLEET_WHOLE_SCOPES:
            contradictions.append("subset_presented_as_fleet_whole")
        if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
            contradictions.append(f"case:{eff_case}:favourable_label_{eff_label}_contradicts_incomplete")
        rep: dict[str, Any] = {
            "schema": EVALUATION_SCHEMA,
            "case_id": eff_case,
            "channel": eff_channel,
            "surface": eff_surface,
            "fleet_id": eff_fleet,
            "capability_id": eff_cap,
            "as_of_utc": as_of_utc,
            "policy": eff_policy,
            "verdict": "incomplete",
            "reasons": sorted(set(reasons)),
            "contradictions": sorted(set(contradictions)),
            "label_contradicts_shape": bool(contradictions),
            "declared_label": eff_label,
            "declared_scope": eff_scope,
            "fleet_wide_verified": False,
            "rebootstrap_declared": rb_decl,
            "state_present": pstate is not None,
            "record_count": 0,
            "accepted_count": 0,
            "bootstrapped_count": 0,
            "rollback_count": 0,
            "refused_replay_count": 0,
            "refused_downgrade_count": 0,
            "refused_stale_count": 0,
            "conflict_count": 0,
            "refused_rollback_count": 0,
            "unknown_count": 0,
            "record_audits": [],
            "resulting_state": None,
            "rollback_receipts": [],
            "wired_surfaces": list(WIRED_SURFACES),
            "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
            "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
            "limitations": list(SYNC_SEQUENCE_LIMITATIONS),
            "seals_are_unkeyed_tamper_evidence": True,
            "records_are_claims_not_attestation": True,
            "absence_claimable": False,
        }
        rep["evaluation_seal"] = compute_evaluation_seal(rep)
        return rep

    # Active guard state (None if missing/unsealed).
    cur_seq: int | None = None
    cur_hash: str | None = None
    cur_aid: str | None = None
    cur_versions: list[dict[str, Any]] = []
    last_rb_id: str | None = None
    last_rb_from: int | None = None
    last_rb_rsn: str | None = None
    state_usable = False

    if pstate is not None:
        if pstate["state_seal_present"]:
            cur_seq = pstate["last_accepted_sequence"]
            cur_hash = pstate["last_accepted_hash"]
            cur_aid = pstate["last_accepted_artifact_id"]
            cur_versions = [dict(v) for v in pstate["recorded_versions"]]
            last_rb_id = pstate["last_rollback_id"]
            last_rb_from = pstate["last_rollback_from_sequence"]
            last_rb_rsn = pstate["last_rollback_reason"]
            state_usable = True
        else:
            reasons.append("unsealed_guard_state_unknown")

    record_audits: list[dict[str, Any]] = []
    rollback_receipts: list[dict[str, Any]] = []

    # Process artifacts in deterministic caller order (sequence monotonicity is stateful per arrival order).
    for a in art_list:
        aid = a["artifact_id"]
        seq = a["sequence"]
        chash = a["content_hash"]
        ch = a["channel"]
        if a["_issued_dt"] is not None:
            age_s_float = (as_of_dt - a["_issued_dt"]).total_seconds()
            if age_s_float < -MAX_FUTURE_SKEW_SECONDS:
                raise SyncSequenceFailure(
                    "future_timestamp",
                    f"artifact {aid!r} issued_at_utc {a['issued_at_utc']!r} exceeds as_of_utc",
                )
            age_seconds: int | None = int(age_s_float)
            is_stale = age_s_float > eff_policy["max_record_age_seconds"]
            freshness_status = "stale" if is_stale else "fresh"
        else:
            age_seconds = None
            is_stale = False
            freshness_status = "unknown_missing_issued_at"

        if not a["artifact_seal_present"]:
            status = "unknown_unsealed"
            accepted = False
            rsn = "artifact_seal_missing_or_null"
            reasons.append("unsealed_artifact_unknown")
        elif ch is None or seq is None or chash is None:
            status = "unknown_missing_field"
            accepted = False
            rsn = "missing_channel_sequence_or_hash"
            reasons.append("missing_artifact_field_unknown")
        elif a["_issued_dt"] is None:
            status = "unknown_missing_issued_at"
            accepted = False
            rsn = "artifact_issued_at_missing_or_null"
            reasons.append("missing_issued_at_unknown")
        elif is_stale:
            status = "refused_stale_record"
            accepted = False
            rsn = f"artifact_age_{age_seconds}s_exceeds_max_{eff_policy['max_record_age_seconds']}s"
            reasons.append("stale_record_refused")
        elif not state_usable:
            if pstate is None and rb_decl and rb_rsn:
                status = "bootstrapped_explicit"
                accepted = True
                rsn = "explicit_rebootstrap_declared"
                cur_seq = seq
                cur_hash = chash
                cur_aid = aid
                cur_versions = [{"sequence": seq, "content_hash": chash, "artifact_id": aid}]
                state_usable = True
                reasons.append("explicit_rebootstrap_recorded")
            else:
                status = "unknown_missing_state"
                accepted = False
                rsn = "guard_state_missing_or_unsealed"
                reasons.append("missing_guard_state_unknown")
        else:
            assert cur_seq is not None and cur_hash is not None
            if seq > cur_seq:
                if seq - cur_seq > eff_policy["max_sequence_jump"]:
                    raise SyncSequenceFailure(
                        "sequence_jump_exceeded",
                        f"artifact {aid!r} jumps {seq - cur_seq} > max_sequence_jump={eff_policy['max_sequence_jump']}",
                    )
                status = "accepted_forward"
                accepted = True
                rsn = "monotonic_sequence_advanced"
                cur_seq = seq
                cur_hash = chash
                cur_aid = aid
                if not any(v["sequence"] == seq and v["content_hash"] == chash and v["artifact_id"] == aid for v in cur_versions):
                    cur_versions.append({"sequence": seq, "content_hash": chash, "artifact_id": aid})
                    cur_versions.sort(key=lambda v: (v["sequence"], v["artifact_id"], v["content_hash"]))
            elif seq == cur_seq:
                if chash == cur_hash:
                    status = "refused_replay"
                    accepted = False
                    rsn = "equal_sequence_same_hash_replay_refused"
                    reasons.append("replay_refused")
                else:
                    status = "conflict_equal_seq_diff_hash"
                    accepted = False
                    rsn = "equal_sequence_different_hash_conflict"
                    reasons.append("equal_seq_hash_conflict")
                    contradictions.append(f"artifact:{aid}:equal_seq_{seq}_different_hash_conflict")
            else:
                status = "refused_downgrade"
                accepted = False
                rsn = "lower_sequence_downgrade_refused"
                reasons.append("downgrade_refused")

        lbl = a["declared_label"]
        if lbl is not None and lbl.lower() in FAVOURABLE_LABELS and status not in ("accepted_forward", "bootstrapped_explicit"):
            contradictions.append(f"artifact:{aid}:favourable_label_{lbl}_contradicts_{status}")

        record_audits.append(
            {
                "kind": "artifact",
                "record_id": aid,
                "channel": ch,
                "sequence": seq,
                "content_hash": chash,
                "issued_at_utc": a["issued_at_utc"],
                "age_seconds": age_seconds,
                "freshness_status": freshness_status,
                "seal_present": a["artifact_seal_present"],
                "status": status,
                "accepted": accepted,
                "reason": rsn,
                "declared_label": lbl,
                "absence_claimable": False,
            }
        )

    # Process explicit rollback requests.
    for r in rb_list:
        rid = r["rollback_id"]
        tseq = r["target_sequence"]
        thash = r["target_hash"]
        req_age_float = (as_of_dt - r["_requested_dt"]).total_seconds()
        if req_age_float < -MAX_FUTURE_SKEW_SECONDS:
            raise SyncSequenceFailure(
                "future_timestamp",
                f"rollback {rid!r} requested_at_utc {r['requested_at_utc']!r} exceeds as_of_utc",
            )
        req_age_s = int(req_age_float)
        req_is_stale = req_age_float > eff_policy["max_record_age_seconds"]
        req_freshness = "stale" if req_is_stale else "fresh"

        if not r["request_seal_present"]:
            status = "unknown_unsealed"
            accepted = False
            rsn = "rollback_request_seal_missing_or_null"
            reasons.append("unsealed_rollback_unknown")
        elif req_is_stale:
            status = "refused_stale_record"
            accepted = False
            rsn = f"rollback_age_{req_age_s}s_exceeds_max_{eff_policy['max_record_age_seconds']}s"
            reasons.append("stale_rollback_refused")
        elif not state_usable:
            status = "unknown_missing_state"
            accepted = False
            rsn = "guard_state_missing_or_unsealed"
            reasons.append("missing_guard_state_unknown")
        elif not r["explicit_version_selection"] or not r["reason"]:
            status = "refused_rollback_invalid"
            accepted = False
            rsn = "rollback_requires_explicit_selection_and_reason"
            reasons.append("silent_rollback_refused")
        else:
            assert cur_seq is not None and cur_hash is not None
            matched_ver = next((v for v in cur_versions if v["sequence"] == tseq and v["content_hash"] == thash), None)
            if matched_ver is None:
                status = "refused_rollback_unrecorded"
                accepted = False
                rsn = "rollback_target_version_not_in_recorded_history"
                reasons.append("unrecorded_rollback_target_refused")
            elif tseq >= cur_seq:
                status = "refused_rollback_invalid"
                accepted = False
                rsn = "rollback_target_sequence_must_precede_current"
                reasons.append("invalid_rollback_sequence_refused")
            else:
                from_seq = cur_seq
                from_hash = cur_hash
                cur_seq = tseq
                cur_hash = thash
                cur_aid = matched_ver["artifact_id"]
                last_rb_id = rid
                last_rb_from = from_seq
                last_rb_rsn = r["reason"]
                status = "rollback_recorded"
                accepted = True
                rsn = "explicit_rollback_version_selected"
                reasons.append("explicit_rollback_recorded")
                rb_rec = {
                    "rollback_id": rid,
                    "channel": eff_channel,
                    "from_sequence": from_seq,
                    "from_hash": from_hash,
                    "to_sequence": tseq,
                    "to_hash": thash,
                    "reason": r["reason"],
                    "requested_at_utc": r["requested_at_utc"],
                    "absence_claimable": False,
                }
                rb_rec["receipt_seal"] = f"{ROLLBACK_SEAL_PREFIX}{sha256_hex(canonical_json(rb_rec))}"
                rollback_receipts.append(rb_rec)

        lbl = r["declared_label"]
        if lbl is not None and lbl.lower() in FAVOURABLE_LABELS and status != "rollback_recorded":
            contradictions.append(f"rollback:{rid}:favourable_label_{lbl}_contradicts_{status}")

        record_audits.append(
            {
                "kind": "rollback",
                "record_id": rid,
                "channel": r["channel"],
                "sequence": tseq,
                "content_hash": thash,
                "issued_at_utc": r["requested_at_utc"],
                "age_seconds": req_age_s,
                "freshness_status": req_freshness,
                "seal_present": r["request_seal_present"],
                "status": status,
                "accepted": accepted,
                "reason": rsn,
                "declared_label": lbl,
                "absence_claimable": False,
            }
        )

    # Derive summary counts strictly from record_audits.
    accepted_cnt = sum(1 for a in record_audits if a["status"] == "accepted_forward")
    boot_cnt = sum(1 for a in record_audits if a["status"] == "bootstrapped_explicit")
    rb_cnt = sum(1 for a in record_audits if a["status"] == "rollback_recorded")
    replay_cnt = sum(1 for a in record_audits if a["status"] == "refused_replay")
    down_cnt = sum(1 for a in record_audits if a["status"] == "refused_downgrade")
    stale_cnt = sum(1 for a in record_audits if a["status"] == "refused_stale_record")
    conf_cnt = sum(1 for a in record_audits if a["status"] == "conflict_equal_seq_diff_hash")
    ref_rb_cnt = sum(1 for a in record_audits if a["status"] in ("refused_rollback_invalid", "refused_rollback_unrecorded"))
    unk_cnt = sum(
        1
        for a in record_audits
        if a["status"] in ("unknown_missing_field", "unknown_missing_issued_at", "unknown_missing_state", "unknown_unsealed")
    )

    verdict = _derive_verdict(
        accepted_cnt=accepted_cnt,
        boot_cnt=boot_cnt,
        rb_cnt=rb_cnt,
        replay_cnt=replay_cnt,
        down_cnt=down_cnt,
        stale_cnt=stale_cnt,
        conf_cnt=conf_cnt,
        ref_rb_cnt=ref_rb_cnt,
        unk_cnt=unk_cnt,
    )

    resulting_state: dict[str, Any] | None = None
    if state_usable and cur_seq is not None and cur_hash is not None and cur_aid is not None:
        resulting_state = build_guard_state(
            channel=eff_channel,
            surface=eff_surface,
            fleet_id=eff_fleet,
            capability_id=eff_cap,
            last_accepted_sequence=cur_seq,
            last_accepted_hash=cur_hash,
            last_accepted_artifact_id=cur_aid,
            recorded_versions=cur_versions,
            last_rollback_id=last_rb_id,
            last_rollback_from_sequence=last_rb_from,
            last_rollback_reason=last_rb_rsn,
            updated_at_utc=as_of_utc,
        )

    if eff_scope is not None and eff_scope.lower() in FLEET_WHOLE_SCOPES:
        contradictions.append("subset_presented_as_fleet_whole")
    if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
        if verdict not in ("accepted_forward", "bootstrapped_explicit"):
            contradictions.append(f"case:{eff_case}:favourable_label_{eff_label}_contradicts_{verdict}")

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "case_id": eff_case,
        "channel": eff_channel,
        "surface": eff_surface,
        "fleet_id": eff_fleet,
        "capability_id": eff_cap,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "verdict": verdict,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "rebootstrap_declared": rb_decl,
        "state_present": pstate is not None,
        "record_count": len(record_audits),
        "accepted_count": accepted_cnt,
        "bootstrapped_count": boot_cnt,
        "rollback_count": rb_cnt,
        "refused_replay_count": replay_cnt,
        "refused_downgrade_count": down_cnt,
        "refused_stale_count": stale_cnt,
        "conflict_count": conf_cnt,
        "refused_rollback_count": ref_rb_cnt,
        "unknown_count": unk_cnt,
        "record_audits": record_audits,
        "resulting_state": resulting_state,
        "rollback_receipts": rollback_receipts,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SYNC_SEQUENCE_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _derive_verdict(
    *,
    accepted_cnt: int,
    boot_cnt: int,
    rb_cnt: int,
    replay_cnt: int,
    down_cnt: int,
    stale_cnt: int,
    conf_cnt: int,
    ref_rb_cnt: int,
    unk_cnt: int,
) -> str:
    total = accepted_cnt + boot_cnt + rb_cnt + replay_cnt + down_cnt + stale_cnt + conf_cnt + ref_rb_cnt + unk_cnt
    if total == 0:
        return "unknown"
    if accepted_cnt == total:
        return "accepted_forward"
    if boot_cnt == total:
        return "bootstrapped_explicit"
    if rb_cnt == total:
        return "rollback_recorded"
    if replay_cnt == total:
        return "refused_replay"
    if down_cnt == total:
        return "refused_downgrade"
    if stale_cnt == total:
        return "refused_stale_record"
    if conf_cnt == total:
        return "conflict_equal_seq_diff_hash"
    if ref_rb_cnt == total:
        return "refused_rollback"
    if unk_cnt == total:
        return "unknown"
    return "mixed"


def _derive_freshness_status(report: Mapping[str, Any]) -> str:
    if report.get("as_of_utc") is None:
        return "unknown_missing_as_of"
    audits = report.get("record_audits")
    if not isinstance(audits, list) or not audits:
        return "unknown"
    fvals = [a.get("freshness_status") for a in audits]
    if any(f == "stale" for f in fvals):
        return "stale"
    if any(f != "fresh" for f in fvals):
        return "unknown"
    return "fresh"


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Verify seal, strict types, seal presence, freshness, rollback receipts, and audit-vs-state cross-checks."""
    if not isinstance(report, Mapping):
        raise SyncSequenceFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise SyncSequenceFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise SyncSequenceFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise SyncSequenceFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise SyncSequenceFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise SyncSequenceFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise SyncSequenceFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise SyncSequenceFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise SyncSequenceFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    eff_policy = validate_policy(report["policy"])
    as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc") if report["as_of_utc"] is not None else None

    audits = report["record_audits"]
    if not isinstance(audits, list):
        raise SyncSequenceFailure("type_error", "record_audits must be a list")

    rstate = report["resulting_state"]
    v_state: dict[str, Any] | None = None
    if rstate is not None:
        v_state = _validate_state_raw(rstate)
        if not v_state["state_seal_present"]:
            raise SyncSequenceFailure("rederivation_mismatch", "resulting_state missing state_seal")

    acc = boot = rb = rep_c = down = stale = conf = ref_rb = unk = 0
    seen_audit_ids: set[tuple[str, str]] = set()
    for a in audits:
        if not isinstance(a, Mapping):
            raise SyncSequenceFailure("type_error", "record_audits entry must be an object")
        if a.get("absence_claimable") is not False:
            raise SyncSequenceFailure("absence_claim_violation", "record_audit.absence_claimable must be false")
        akind = a.get("kind")
        arid = a.get("record_id")
        if akind not in ("artifact", "rollback") or not isinstance(arid, str) or not arid:
            raise SyncSequenceFailure("rederivation_mismatch", f"Invalid record_audit kind/record_id: {akind!r}/{arid!r}")
        if (akind, arid) in seen_audit_ids:
            raise SyncSequenceFailure("rederivation_mismatch", f"Duplicate record_audit ({akind}, {arid})")
        seen_audit_ids.add((akind, arid))

        st = a.get("status")
        if st not in RECORD_STATUSES:
            raise SyncSequenceFailure("rederivation_mismatch", f"Invalid record_audit status: {st!r}")

        # Freshness cross-check against as_of_utc and max_record_age_seconds.
        iss_raw = a.get("issued_at_utc")
        age_raw = a.get("age_seconds")
        fresh_raw = a.get("freshness_status")
        if as_of_dt is None:
            if st in ("accepted_forward", "bootstrapped_explicit", "rollback_recorded"):
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} impossible without as_of_utc")
        elif iss_raw is None:
            if age_raw is not None or fresh_raw != "unknown_missing_issued_at":
                raise SyncSequenceFailure("rederivation_mismatch", "null issued_at_utc must have age_seconds=None and freshness_status='unknown_missing_issued_at'")
        else:
            iss_dt = parse_iso_utc(iss_raw, "record_audit.issued_at_utc")
            exp_age_f = (as_of_dt - iss_dt).total_seconds()
            if exp_age_f < -MAX_FUTURE_SKEW_SECONDS:
                raise SyncSequenceFailure("future_timestamp", f"record_audit {arid!r} issued_at_utc exceeds as_of_utc")
            exp_age_s = int(exp_age_f)
            exp_fresh = "stale" if exp_age_f > eff_policy["max_record_age_seconds"] else "fresh"
            if not _is_strict_int(age_raw) or age_raw != exp_age_s or fresh_raw != exp_fresh:
                raise SyncSequenceFailure("rederivation_mismatch", f"record_audit {arid!r} freshness/age mismatch against as_of_utc")

        if st in ("accepted_forward", "bootstrapped_explicit", "rollback_recorded"):
            if a.get("seal_present") is not True or a.get("accepted") is not True:
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} requires seal_present=True and accepted=True")
            if a.get("sequence") is None or a.get("content_hash") is None or a.get("channel") is None:
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} requires non-null channel, sequence, content_hash")
            if a.get("channel") != report["channel"]:
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} channel disagrees with report channel")
            if iss_raw is None or fresh_raw != "fresh":
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} cannot be accepted with missing or stale issued_at_utc")
            if v_state is None:
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} requires non-null resulting_state")
        else:
            if a.get("accepted") is not False:
                raise SyncSequenceFailure("rederivation_mismatch", f"Non-accepted status {st!r} cannot set accepted=True")

        if st == "refused_stale_record" and (iss_raw is None or fresh_raw != "stale"):
            raise SyncSequenceFailure("rederivation_mismatch", "refused_stale_record requires stale non-null issued_at_utc")
        if st == "unknown_missing_issued_at" and iss_raw is not None:
            raise SyncSequenceFailure("rederivation_mismatch", "unknown_missing_issued_at requires null issued_at_utc")

        if st in ("refused_replay", "refused_downgrade", "conflict_equal_seq_diff_hash"):
            if v_state is None:
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} requires non-null resulting_state")
            if not _is_strict_int(a.get("sequence")) or a.get("content_hash") is None:
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} requires non-null int sequence and content_hash")
            if a.get("channel") != report["channel"]:
                raise SyncSequenceFailure("rederivation_mismatch", f"{st} channel disagrees with report channel")

        if st == "accepted_forward":
            acc += 1
        elif st == "bootstrapped_explicit":
            boot += 1
        elif st == "rollback_recorded":
            rb += 1
        elif st == "refused_replay":
            rep_c += 1
        elif st == "refused_downgrade":
            down += 1
        elif st == "refused_stale_record":
            stale += 1
        elif st == "conflict_equal_seq_diff_hash":
            conf += 1
        elif st in ("refused_rollback_invalid", "refused_rollback_unrecorded"):
            ref_rb += 1
        else:
            unk += 1

    if (
        len(audits) != report["record_count"]
        or acc != report["accepted_count"]
        or boot != report["bootstrapped_count"]
        or rb != report["rollback_count"]
        or rep_c != report["refused_replay_count"]
        or down != report["refused_downgrade_count"]
        or stale != report["refused_stale_count"]
        or conf != report["conflict_count"]
        or ref_rb != report["refused_rollback_count"]
        or unk != report["unknown_count"]
    ):
        raise SyncSequenceFailure("rederivation_mismatch", "Summary counts disagree with record_audits")

    if verdict != "incomplete":
        exp_v = _derive_verdict(
            accepted_cnt=acc,
            boot_cnt=boot,
            rb_cnt=rb,
            replay_cnt=rep_c,
            down_cnt=down,
            stale_cnt=stale,
            conf_cnt=conf,
            ref_rb_cnt=ref_rb,
            unk_cnt=unk,
        )
        if verdict != exp_v:
            raise SyncSequenceFailure("rederivation_mismatch", f"verdict {verdict!r} != derived {exp_v!r}")

    rb_receipts = report["rollback_receipts"]
    if not isinstance(rb_receipts, list) or len(rb_receipts) != rb:
        raise SyncSequenceFailure("rederivation_mismatch", "rollback_receipts count disagrees with rollback_count")
    rb_receipt_by_id: dict[str, Mapping[str, Any]] = {}
    for rbr in rb_receipts:
        if not isinstance(rbr, Mapping) or rbr.get("absence_claimable") is not False:
            raise SyncSequenceFailure("absence_claim_violation", "rollback_receipt invalid or absence_claimable != false")
        rseal = rbr.get("receipt_seal")
        body = {k: v for k, v in rbr.items() if k != "receipt_seal"}
        if not isinstance(rseal, str) or not _ROLLBACK_SEAL_RX.match(rseal) or f"{ROLLBACK_SEAL_PREFIX}{sha256_hex(canonical_json(body))}" != rseal:
            raise SyncSequenceFailure("forged_rollback_receipt", "rollback_receipt seal invalid or forged")
        if rbr.get("channel") != report["channel"]:
            raise SyncSequenceFailure("rederivation_mismatch", "rollback_receipt channel disagrees with report channel")
        fseq = rbr.get("from_sequence")
        tseq = rbr.get("to_sequence")
        if not _is_strict_int(fseq) or not _is_strict_int(tseq) or tseq >= fseq:
            raise SyncSequenceFailure("rederivation_mismatch", "rollback_receipt requires integer to_sequence < from_sequence")
        rid_r = rbr.get("rollback_id")
        if not isinstance(rid_r, str) or rid_r in rb_receipt_by_id:
            raise SyncSequenceFailure("rederivation_mismatch", f"Duplicate or invalid rollback_receipt id: {rid_r!r}")
        rb_receipt_by_id[rid_r] = rbr

    # Cross-check per-record audits against resulting_state and rollback receipts.
    if v_state is not None:
        res_seq = v_state["last_accepted_sequence"]
        ver_list = v_state["recorded_versions"]
        ver_seqs = {v["sequence"]: v["content_hash"] for v in ver_list}
        max_hist_seq = max(ver_seqs.keys())
        ceiling_seq = max(max_hist_seq, res_seq) if rb > 0 else res_seq

        for a in audits:
            st = a["status"]
            seq = a.get("sequence")
            chash = a.get("content_hash")
            if st == "refused_downgrade":
                if not (seq < ceiling_seq):
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"refused_downgrade audit {a['record_id']!r} sequence={seq} inconsistent with guard sequence={ceiling_seq}",
                    )
            elif st == "refused_replay":
                if seq not in ver_seqs or ver_seqs[seq] != chash:
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"refused_replay audit {a['record_id']!r} ({seq}) inconsistent with resulting_state history",
                    )
                if rb == 0 and verdict == "refused_replay" and (seq != res_seq or chash != v_state["last_accepted_hash"]):
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"refused_replay audit {a['record_id']!r} sequence={seq} != resulting_state={res_seq}",
                    )
            elif st == "conflict_equal_seq_diff_hash":
                if seq not in ver_seqs or ver_seqs[seq] == chash:
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"conflict_equal_seq_diff_hash audit {a['record_id']!r} ({seq}) inconsistent with resulting_state history",
                    )
                if rb == 0 and verdict == "conflict_equal_seq_diff_hash" and seq != res_seq:
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"conflict_equal_seq_diff_hash audit {a['record_id']!r} sequence={seq} != resulting_state={res_seq}",
                    )
            elif st in ("accepted_forward", "bootstrapped_explicit"):
                if not any(
                    v["sequence"] == seq and v["content_hash"] == chash and v["artifact_id"] == a["record_id"]
                    for v in ver_list
                ):
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"{st} audit {a['record_id']!r} ({seq}) missing from resulting_state.recorded_versions",
                    )
                if rb == 0 and seq > res_seq:
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"{st} audit {a['record_id']!r} sequence={seq} exceeds resulting_state={res_seq}",
                    )
            elif st == "rollback_recorded":
                rec = rb_receipt_by_id.get(a["record_id"])
                if rec is None or rec.get("to_sequence") != seq or rec.get("to_hash") != chash:
                    raise SyncSequenceFailure(
                        "rederivation_mismatch",
                        f"rollback_recorded audit {a['record_id']!r} disagrees with rollback_receipts",
                    )

        if rb > 0:
            last_rbr = rb_receipts[-1]
            if (
                v_state["last_rollback_id"] != last_rbr["rollback_id"]
                or v_state["last_accepted_sequence"] != last_rbr["to_sequence"]
                or v_state["last_accepted_hash"] != last_rbr["to_hash"]
            ):
                raise SyncSequenceFailure("rederivation_mismatch", "resulting_state disagrees with last rollback_receipt")
        elif acc + boot > 0:
            last_acc_audit = [a for a in audits if a["status"] in ("accepted_forward", "bootstrapped_explicit")][-1]
            if (
                v_state["last_accepted_sequence"] != last_acc_audit["sequence"]
                or v_state["last_accepted_hash"] != last_acc_audit["content_hash"]
                or v_state["last_accepted_artifact_id"] != last_acc_audit["record_id"]
            ):
                raise SyncSequenceFailure("rederivation_mismatch", "resulting_state disagrees with last accepted artifact audit")


def verify_sync_sequence_receipt(
    report: Mapping[str, Any],
    *,
    case_id: str | None = None,
    channel: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    prior_state: Mapping[str, Any] | None = None,
    artifacts: Sequence[Mapping[str, Any]] | None = None,
    rollback_requests: Sequence[Mapping[str, Any]] | None = None,
    rebootstrap_declared: bool = False,
    rebootstrap_reason: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = any(x is not None for x in (artifacts, rollback_requests))

    if not source_supplied:
        for field, expected in (
            ("case_id", case_id),
            ("channel", channel),
            ("surface", surface),
            ("fleet_id", fleet_id),
            ("capability_id", capability_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise SyncSequenceFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    eff_surface = surface if surface is not None else "generic_fixture"
    eff_fleet = fleet_id if fleet_id is not None else "fleet-default"
    exp_case = case_id if case_id is not None else "unnamed-case"
    exp_channel = channel if channel is not None else "unknown"

    for field, expected in (
        ("case_id", exp_case),
        ("channel", exp_channel),
        ("surface", eff_surface),
        ("fleet_id", eff_fleet),
        ("capability_id", capability_id),
        ("as_of_utc", as_of_utc),
    ):
        if report[field] != expected:
            raise SyncSequenceFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")

    rederived = evaluate_sync_sequence(
        case_id=case_id,
        channel=channel,
        surface=eff_surface,
        fleet_id=eff_fleet,
        capability_id=capability_id,
        as_of_utc=as_of_utc,
        prior_state=prior_state,
        artifacts=artifacts,
        rollback_requests=rollback_requests,
        rebootstrap_declared=rebootstrap_declared,
        rebootstrap_reason=rebootstrap_reason,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise SyncSequenceFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed sync sequence report disagrees with re-derived verdicts/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_sync_sequence_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + audit cross-checks (and source re-derivation when supplied) before KG export.

    Never raises raw ``KeyError`` on missing seal or malformed report; raises
    ``SyncSequenceFailure``.
    """
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise SyncSequenceFailure("type_error", "verify_source must be a mapping or null")
        verify_sync_sequence_receipt(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"sync_sequence:{report['case_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append(
            {
                "subject": subject,
                "predicate": predicate,
                "object": obj,
                "provenance": prov,
                "inferred": False,
            }
        )

    _add(subj, "sync_seq_case_id", str(report["case_id"]))
    _add(subj, "sync_seq_channel", str(report["channel"]))
    _add(subj, "sync_seq_surface", str(report["surface"]))
    _add(subj, "sync_seq_verdict", str(report["verdict"]))
    _add(subj, "sync_seq_export_verification", export_verification)
    _add(subj, "sync_seq_record_count", str(report["record_count"]))
    _add(subj, "sync_seq_accepted_count", str(report["accepted_count"]))
    _add(subj, "sync_seq_bootstrapped_count", str(report["bootstrapped_count"]))
    _add(subj, "sync_seq_rollback_count", str(report["rollback_count"]))
    _add(subj, "sync_seq_refused_replay_count", str(report["refused_replay_count"]))
    _add(subj, "sync_seq_refused_downgrade_count", str(report["refused_downgrade_count"]))
    _add(subj, "sync_seq_refused_stale_count", str(report["refused_stale_count"]))
    _add(subj, "sync_seq_conflict_count", str(report["conflict_count"]))
    _add(subj, "sync_seq_freshness_status", _derive_freshness_status(report))
    _add(subj, "sync_seq_refused_rollback_count", str(report["refused_rollback_count"]))
    _add(subj, "sync_seq_unknown_count", str(report["unknown_count"]))
    _add(subj, "sync_seq_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "sync_seq_contradiction_count", str(len(report["contradictions"])))
    for contra in report["contradictions"]:
        _add(subj, "sync_seq_contradiction", str(contra))
    _add(subj, "sync_seq_absence_claimable", "false")

    if report["resulting_state"] is not None:
        rs = report["resulting_state"]
        _add(subj, "sync_seq_resulting_sequence", str(rs["last_accepted_sequence"]))
        _add(subj, "sync_seq_resulting_hash", str(rs["last_accepted_hash"]))
    else:
        _add(subj, "sync_seq_resulting_sequence", "unknown")

    for a in report["record_audits"]:
        rsubj = f"{subj}:record:{a['record_id']}"
        _add(rsubj, "record_kind", str(a["kind"]))
        _add(rsubj, "record_status", str(a["status"]))
        _add(rsubj, "record_accepted", str(bool(a["accepted"])).lower())
        _add(rsubj, "record_sequence", "unknown" if a["sequence"] is None else str(a["sequence"]))
        _add(rsubj, "record_freshness_status", str(a["freshness_status"]))
        _add(rsubj, "record_age_seconds", "unknown" if a["age_seconds"] is None else str(a["age_seconds"]))
        _add(rsubj, "record_seal_present", str(bool(a["seal_present"])).lower())
        _add(rsubj, "record_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_knowledge_image_mount_guard(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified sync-sequence report to ``knowledge_image_mount`` sequence guard."""
    _verify_report_internal_consistency(report)
    rs = report["resulting_state"]
    return {
        "schema": "sync_sequence.knowledge_image_mount_projection/1",
        "case_id": report["case_id"],
        "channel": report["channel"],
        "verdict": report["verdict"],
        "mount_sequence_allowed": report["verdict"] in ("accepted_forward", "bootstrapped_explicit", "rollback_recorded"),
        "resulting_sequence": rs["last_accepted_sequence"] if rs is not None else None,
        "resulting_hash": rs["last_accepted_hash"] if rs is not None else None,
        "accepted_count": report["accepted_count"],
        "refused_replay_count": report["refused_replay_count"],
        "refused_downgrade_count": report["refused_downgrade_count"],
        "refused_stale_count": report["refused_stale_count"],
        "freshness_status": _derive_freshness_status(report),
        "conflict_count": report["conflict_count"],
        "rollback_count": report["rollback_count"],
        "unknown_count": report["unknown_count"],
        "contradictions": list(report["contradictions"]),
        "absence_claimable": False,
    }


def project_to_residency_profile_guard(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified sync-sequence report to ``residency_profile`` sequence guard."""
    _verify_report_internal_consistency(report)
    rs = report["resulting_state"]
    return {
        "schema": "sync_sequence.residency_profile_projection/1",
        "case_id": report["case_id"],
        "channel": report["channel"],
        "verdict": report["verdict"],
        "profile_sequence_allowed": report["verdict"] in ("accepted_forward", "bootstrapped_explicit", "rollback_recorded"),
        "resulting_sequence": rs["last_accepted_sequence"] if rs is not None else None,
        "resulting_hash": rs["last_accepted_hash"] if rs is not None else None,
        "accepted_count": report["accepted_count"],
        "refused_replay_count": report["refused_replay_count"],
        "refused_downgrade_count": report["refused_downgrade_count"],
        "refused_stale_count": report["refused_stale_count"],
        "freshness_status": _derive_freshness_status(report),
        "conflict_count": report["conflict_count"],
        "rollback_count": report["rollback_count"],
        "unknown_count": report["unknown_count"],
        "contradictions": list(report["contradictions"]),
        "absence_claimable": False,
    }
