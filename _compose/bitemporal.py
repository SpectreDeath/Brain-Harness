"""Bi-temporal edge core (offline, stdlib only).

Concept mined from ``getzep/graphiti`` (schema only: ``valid_at``/``invalid_at``
for world-truth time plus ``created_at``/``expired_at`` for system belief time;
gated invalidation, never deletion; raw episode provenance kept linked).
Independent implementation: no Neo4j/LLM-extraction stack, no code copied.

Explicitly REJECTED default from Graphiti:
- "New information wins" automatic invalidation is NOT implemented. A bare newer
  edge with the same ``(subject, predicate)`` never auto-invalidates the older;
  both coexist as a surfaced conflict until gated invalidation with a declared
  ``reason_class`` and ``evidence_ref``.

Invariants (asserted by tests, not prose):

* **Two distinct axes**: ``as_of_valid(t)`` asks what was true in the world at
  ``t`` per current knowledge (``valid_at <= t < invalid_at``);
  ``as_of_known(t)`` asks what the system believed at ``t``
  (``created_at <= t < expired_at``). Half-open ``[start, end)`` on both axes;
  zero-length ``[t, t)`` is valid as an empty interval (active at no instant).
* **Open-ended vs unknown**: ``invalid_at_state`` / ``expired_at_state`` are
  explicitly ``bounded | open | unknown``. Missing ``valid_at`` stays
  ``unknown`` — NEVER substituted with ``created_at``. Unknown-timestamp edges
  are listed explicitly in ``unknown_edges``, never silently dropped or
  included.
* **Invalidation, never deletion**: no delete operation exists. Superseding /
  invalidating requires ``reason_class`` + ``evidence_ref``, rejects
  already-expired edges, and detects/rejects supersede cycles (``A -> B -> A``).
* **Backdating protection**: ``created_at`` is system time at ingest. A caller-
  supplied ``created_at`` differing from ``system_now_utc`` is stored only as
  ``claimed_created_at`` with ``created_at_backdate_flagged: true``;
  ``as_of_known`` always uses the system timestamp.
* **Shape over label**: stored ``claimed_status`` labels (``current`` /
  ``active`` / ``superseded``) never override interval-derived status.
* **Policy floors**: unknown keys at edge/query/invalidation/policy level block
  (incl. ``auto_invalidate``, ``new_wins``, ``delete_expired``,
  ``assume_valid_from_created``). ``policy=None`` uses bounded defaults.
* **Tamper-evident seals (unkeyed SHA-256)**: ``btde:`` / ``btss:`` / ``btqr:``
  are unkeyed checksums, not keyed cryptographic signatures.
  ``verify_as_of_result`` re-derives every answer from snapshot edges and
  rejects disagreements, including re-sealed ones.
* **``absence_claimable: False`` always**: no edge at ``t`` never proves no
  relation existed in the world.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any
import unicodedata

EDGE_SCHEMA = "bitemporal.edge/1"
SNAPSHOT_SCHEMA = "bitemporal.snapshot/1"
QUERY_SCHEMA = "bitemporal.query_result/1"
POLICY_SCHEMA = "bitemporal.policy/1"
KG_TRIPLES_SCHEMA = "kg_core.kg_triples/1"

EDGE_DIGEST_PREFIX = "btde:"
SNAPSHOT_SEAL_PREFIX = "btss:"
QUERY_SEAL_PREFIX = "btqr:"

BOUND_STATES = ("bounded", "open", "unknown")
VALID_INVALIDATION_REASONS = (
    "contradiction_resolved",
    "retraction",
    "world_state_ended",
    "correction",
    "superseded_with_evidence",
)
VALID_AXES = ("valid", "known")

DEFAULT_MAX_FUTURE_SKEW_SECONDS = 60
MAX_FUTURE_SKEW_CEILING_SECONDS = 300
DEFAULT_MAX_EDGES = 10_000
MAX_EDGES_CEILING = 50_000

DEFAULT_POLICY: dict[str, Any] = {
    "max_future_skew_seconds": DEFAULT_MAX_FUTURE_SKEW_SECONDS,
    "max_edges": DEFAULT_MAX_EDGES,
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}
ALLOWED_EDGE_INPUT_KEYS = frozenset(
    {
        "schema",
        "edge_id",
        "subject",
        "predicate",
        "object",
        "valid_at",
        "invalid_at",
        "invalid_at_state",
        "created_at",
        "expired_at",
        "expired_at_state",
        "source_ref",
        "episode_id",
        "claimed_status",
        "notes",
    }
)
ALLOWED_QUERY_KEYS = frozenset({"schema", "axis", "as_of", "subject", "predicate"})
ALLOWED_INVALIDATION_KEYS = frozenset(
    {"edge_id", "reason_class", "evidence_ref", "superseding_edge_id", "invalid_at", "system_now_utc"}
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_EDGE_DIGEST_RX = re.compile(r"^btde:[0-9a-f]{64}$")
_SNAPSHOT_SEAL_RX = re.compile(r"^btss:[0-9a-f]{64}$")
_QUERY_SEAL_RX = re.compile(r"^btqr:[0-9a-f]{64}$")
_ISO_TZ_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$")

BITEMPORAL_LIMITATIONS: tuple[str, ...] = (
    "absence_claimable is always false: no edge active at t never proves no relation existed in the world.",
    "Unkeyed SHA-256 seals (btde:/btss:/btqr:) are tamper-evident checksums, not keyed cryptographic signatures.",
    "Timestamps are declared claims unless system-stamped at ingest; backdating created_at is flagged and overridden only when system_now_utc is supplied (if system clock is unavailable, created_at stays unknown).",
    "No automatic contradiction detection beyond exact (subject, predicate) with differing object; semantic contradictions require explicit gated invalidation with reason_class and evidence_ref.",
    "Migration of existing undated edges maps missing valid_at to unknown (never backfilled from created_at).",
    "Corroboration interplay: graph_fusion single-axis valid_from/valid_to clamping remains separate from bi-temporal edge snapshots; independent_active_support_edges excludes expired/superseded edges and groups by (source_ref, episode_id) so superseded edges are never double-counted.",
)


class BiTemporalFailure(ValueError):
    """Fail-closed validation, interval, policy, cycle, or integrity error."""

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
            raise BiTemporalFailure("duplicate_json_key", f"Duplicate JSON key {k!r} rejected")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise BiTemporalFailure("non_finite_json_constant", f"Non-finite JSON constant rejected: {token}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise BiTemporalFailure("invalid_json", "JSON text must be a non-empty string")
    try:
        return json.loads(raw_text, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise BiTemporalFailure("invalid_json", f"Malformed JSON: {exc}") from exc


def canonical_json(obj: Any) -> str:
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BiTemporalFailure("canonicalization_error", f"Cannot canonicalize: {exc}") from exc


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_unknown_keys(obj: dict[str, Any], allowed: frozenset[str], ctx: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise BiTemporalFailure("unknown_key", f"Unknown key(s) in {ctx}: {unknown}")


def _check_strict_term(val: Any, field: str, *, allow_none: bool = False) -> str | None:
    """Validate exact case-preserving, whitespace-free, ASCII-safe identifier/term."""
    if val is None:
        if allow_none:
            return None
        raise BiTemporalFailure("missing_term", f"{field} must be a non-empty string")
    if not isinstance(val, str) or not val:
        raise BiTemporalFailure("invalid_term", f"{field} must be a non-empty string")
    if val != val.strip():
        raise BiTemporalFailure("whitespace_variant", f"{field} must not have leading/trailing whitespace: {val!r}")
    for ch in val:
        if unicodedata.category(ch) == "Cf" or ord(ch) < 0x20 or ord(ch) > 0x7E:
            raise BiTemporalFailure("invalid_term_char", f"{field} contains disallowed char")
    if not _SAFE_ID_RX.match(val):
        raise BiTemporalFailure("invalid_term", f"{field}={val!r} does not match safe pattern")
    return val


def parse_utc_timestamp(raw: Any, field: str) -> tuple[datetime, str]:
    """Parse timezone-aware ISO-8601 timestamp and normalize canonically to UTC ``...Z``.

    Rejects naive timestamps, date-only strings, bools, numbers, NaN/Inf, huge
    ints, and invalid calendar dates (e.g. ``2026-02-30T00:00:00Z``).
    """
    if not isinstance(raw, str) or not raw:
        raise BiTemporalFailure("invalid_timestamp", f"{field} must be a timezone-aware ISO-8601 string")
    if not _ISO_TZ_RX.match(raw):
        raise BiTemporalFailure("invalid_timestamp", f"{field}={raw!r} must be YYYY-MM-DDTHH:MM:SS(Z|±HH:MM)")
    norm = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(norm).astimezone(timezone.utc)
    except ValueError as exc:
        raise BiTemporalFailure("invalid_calendar_date", f"{field}={raw!r} is not a valid calendar timestamp") from exc
    return dt, dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_policy(raw: Any) -> dict[str, Any]:
    if raw is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, dict):
        raise BiTemporalFailure("invalid_policy", "policy must be an object or null")
    _check_unknown_keys(raw, ALLOWED_POLICY_KEYS, "policy")
    if "schema" in raw and raw["schema"] != POLICY_SCHEMA:
        raise BiTemporalFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    out = dict(DEFAULT_POLICY)
    if "max_future_skew_seconds" in raw and raw["max_future_skew_seconds"] is not None:
        v = raw["max_future_skew_seconds"]
        if not _is_strict_int(v) or v < 0 or v > MAX_FUTURE_SKEW_CEILING_SECONDS:
            raise BiTemporalFailure("invalid_policy_skew", f"max_future_skew_seconds must be strict int in [0, {MAX_FUTURE_SKEW_CEILING_SECONDS}]")
        out["max_future_skew_seconds"] = v
    if "max_edges" in raw and raw["max_edges"] is not None:
        v = raw["max_edges"]
        if not _is_strict_int(v) or v < 1 or v > MAX_EDGES_CEILING:
            raise BiTemporalFailure("invalid_policy_max_edges", f"max_edges must be strict int in [1, {MAX_EDGES_CEILING}]")
        out["max_edges"] = v
    return out


def compute_edge_digest(edge: dict[str, Any]) -> str:
    payload = {k: v for k, v in edge.items() if k != "edge_digest"}
    return f"{EDGE_DIGEST_PREFIX}{sha256_hex(canonical_json(payload))}"


def compute_snapshot_seal(snapshot: dict[str, Any]) -> str:
    body = {k: v for k, v in snapshot.items() if k != "snapshot_seal"}
    return f"{SNAPSHOT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_query_seal(result: dict[str, Any]) -> str:
    body = {k: v for k, v in result.items() if k != "query_seal"}
    return f"{QUERY_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def _derive_bound_state(raw_ts: Any, explicit_state: Any, field_name: str, *, default_when_none: str) -> tuple[str | None, datetime | None, str]:
    if raw_ts is not None:
        dt, canonical = parse_utc_timestamp(raw_ts, field_name)
        if explicit_state is not None and explicit_state != "bounded":
            raise BiTemporalFailure("bound_state_mismatch", f"{field_name}_state must be 'bounded' when {field_name} is set")
        return canonical, dt, "bounded"
    if explicit_state is None:
        return None, None, default_when_none
    if not isinstance(explicit_state, str) or explicit_state not in ("open", "unknown"):
        raise BiTemporalFailure("invalid_bound_state", f"{field_name}_state must be 'open' or 'unknown' when {field_name} is null")
    return None, None, explicit_state


def _derive_axis_status(
    start_iso: str | None,
    end_iso: str | None,
    end_state: str,
    as_of_dt: datetime,
) -> str:
    """Return ``active | before | ended | empty | unknown`` using half-open ``[start, end)``."""
    if start_iso is None:
        return "unknown"
    start_dt, _ = parse_utc_timestamp(start_iso, "start")
    if end_state == "bounded":
        if end_iso is None:
            return "unknown"
        end_dt, _ = parse_utc_timestamp(end_iso, "end")
        if end_dt == start_dt:
            return "empty"
        if as_of_dt < start_dt:
            return "before"
        if as_of_dt >= end_dt:
            return "ended"
        return "active"
    if end_state == "open":
        return "before" if as_of_dt < start_dt else "active"
    # end_state == "unknown"
    if as_of_dt < start_dt:
        return "before"
    return "unknown"


def _derive_overall_status(edge: dict[str, Any], as_of_dt: datetime | None = None) -> tuple[str, str]:
    """Derive ``(status_valid, status_known)`` strictly from timestamps (never stored label)."""
    ref_dt = as_of_dt
    if ref_dt is None:
        if edge.get("expired_at_state") == "bounded":
            return (_derive_axis_status(edge["valid_at"], edge["invalid_at"], edge["invalid_at_state"], datetime.now(timezone.utc)), "ended")
        return ("unknown" if edge["valid_at"] is None else "bounded_or_open", "unknown" if edge["created_at"] is None else "active")
    return (
        _derive_axis_status(edge["valid_at"], edge["invalid_at"], edge["invalid_at_state"], ref_dt),
        _derive_axis_status(edge["created_at"], edge["expired_at"], edge["expired_at_state"], ref_dt),
    )


def ingest_edge(
    raw: dict[str, Any],
    *,
    system_now_utc: str | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and seal a bi-temporal edge record. System clock governs ``created_at``."""
    pol = _validate_policy(policy)
    if not isinstance(raw, dict):
        raise BiTemporalFailure("invalid_edge", "edge must be a dict")
    _check_unknown_keys(raw, ALLOWED_EDGE_INPUT_KEYS, "edge")
    if "schema" in raw and raw["schema"] != EDGE_SCHEMA:
        raise BiTemporalFailure("invalid_edge_schema", f"edge.schema must be {EDGE_SCHEMA!r}")

    edge_id = _check_strict_term(raw.get("edge_id"), "edge.edge_id")
    subject = _check_strict_term(raw.get("subject"), "edge.subject")
    predicate = _check_strict_term(raw.get("predicate"), "edge.predicate")
    obj = _check_strict_term(raw.get("object"), "edge.object")

    source_ref = _check_strict_term(raw.get("source_ref"), "edge.source_ref", allow_none=True)
    episode_id = _check_strict_term(raw.get("episode_id"), "edge.episode_id", allow_none=True)
    missing_episode = episode_id is None
    missing_source = source_ref is None
    provenance_status = "complete" if (not missing_episode and not missing_source) else "partial"

    sys_dt: datetime | None = None
    sys_iso: str | None = None
    if system_now_utc is not None:
        sys_dt, sys_iso = parse_utc_timestamp(system_now_utc, "system_now_utc")

    # Valid-time axis (never substituted from created_at!)
    valid_at_iso: str | None = None
    valid_dt: datetime | None = None
    if raw.get("valid_at") is not None:
        valid_dt, valid_at_iso = parse_utc_timestamp(raw["valid_at"], "edge.valid_at")
        if sys_dt is not None and (valid_dt - sys_dt).total_seconds() > pol["max_future_skew_seconds"]:
            raise BiTemporalFailure("future_timestamp", f"edge.valid_at={valid_at_iso} exceeds future skew bound")
    invalid_at_iso, invalid_dt, invalid_state = _derive_bound_state(
        raw.get("invalid_at"),
        raw.get("invalid_at_state"),
        "invalid_at",
        default_when_none="unknown",
    )
    if valid_dt is not None and invalid_dt is not None and invalid_dt < valid_dt:
        raise BiTemporalFailure("inverted_interval", f"invalid_at ({invalid_at_iso}) precedes valid_at ({valid_at_iso})")
    if valid_dt is None and invalid_dt is not None:
        # Cannot determine valid interval start; keep valid_at unknown.
        pass

    # System belief-time axis (created_at governed strictly by system_now_utc)
    claimed_created_iso: str | None = None
    backdate_flagged = False
    if raw.get("created_at") is not None:
        claimed_dt, claimed_created_iso = parse_utc_timestamp(raw["created_at"], "edge.created_at")
        if sys_dt is not None:
            if (claimed_dt - sys_dt).total_seconds() > pol["max_future_skew_seconds"]:
                raise BiTemporalFailure("future_timestamp", f"edge.created_at={claimed_created_iso} exceeds future skew bound")
            if claimed_created_iso != sys_iso:
                backdate_flagged = True
        # If system_now_utc is None, we do NOT trust caller's created_at as system time!
    created_at_iso = sys_iso
    created_dt = sys_dt

    default_exp_state = "open" if created_at_iso is not None else "unknown"
    expired_at_iso, expired_dt, expired_state = _derive_bound_state(
        raw.get("expired_at"),
        raw.get("expired_at_state"),
        "expired_at",
        default_when_none=default_exp_state,
    )
    if created_dt is not None and expired_dt is not None and expired_dt < created_dt:
        raise BiTemporalFailure("inverted_interval", f"expired_at ({expired_at_iso}) precedes created_at ({created_at_iso})")

    claimed_status = raw.get("claimed_status")
    if claimed_status is not None and not isinstance(claimed_status, str):
        raise BiTemporalFailure("invalid_claimed_status", "claimed_status must be a string or null")

    edge: dict[str, Any] = {
        "schema": EDGE_SCHEMA,
        "edge_id": edge_id,
        "subject": subject,
        "predicate": predicate,
        "object": obj,
        "valid_at": valid_at_iso,
        "invalid_at": invalid_at_iso,
        "invalid_at_state": invalid_state,
        "valid_interval_empty": bool(valid_dt is not None and invalid_dt is not None and invalid_dt == valid_dt),
        "created_at": created_at_iso,
        "expired_at": expired_at_iso,
        "expired_at_state": expired_state,
        "known_interval_empty": bool(created_dt is not None and expired_dt is not None and expired_dt == created_dt),
        "claimed_created_at": claimed_created_iso,
        "created_at_backdate_flagged": backdate_flagged,
        "source_ref": source_ref,
        "episode_id": episode_id,
        "provenance_status": provenance_status,
        "missing_episode_link": missing_episode,
        "claimed_status": claimed_status,
        "superseded_by": None,
        "invalidation_reason": None,
        "invalidation_evidence_ref": None,
        "notes": raw.get("notes"),
    }
    edge["edge_digest"] = compute_edge_digest(edge)
    return edge


def _check_supersede_cycles(edges: list[dict[str, Any]]) -> None:
    succ: dict[str, str] = {}
    for e in edges:
        if e.get("superseded_by"):
            succ[e["edge_id"]] = e["superseded_by"]
    for start in succ:
        seen: set[str] = set()
        cur: str | None = start
        while cur is not None:
            if cur in seen:
                raise BiTemporalFailure("supersede_cycle", f"Supersede cycle detected involving edge {cur!r}")
            seen.add(cur)
            cur = succ.get(cur)


def _detect_conflicts(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Surface coexisting non-expired edges sharing exact (subject, predicate) with differing object."""
    by_sp: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in edges:
        if e.get("expired_at_state") == "bounded":
            continue
        by_sp.setdefault((e["subject"], e["predicate"]), []).append(e)
    conflicts: list[dict[str, Any]] = []
    for (subj, pred), group in sorted(by_sp.items()):
        objs = sorted({e["object"] for e in group})
        if len(objs) > 1:
            conflicts.append(
                {
                    "subject": subj,
                    "predicate": pred,
                    "objects": objs,
                    "edge_ids": sorted(e["edge_id"] for e in group),
                }
            )
    return conflicts


def build_snapshot(
    edges: list[dict[str, Any]],
    *,
    snapshot_id: str = "snap-1",
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a canonically ordered, tamper-evident bi-temporal edge-set snapshot."""
    pol = _validate_policy(policy)
    sid = _check_strict_term(snapshot_id, "snapshot_id")
    if not isinstance(edges, list):
        raise BiTemporalFailure("invalid_edges", "edges must be a list")
    if len(edges) > pol["max_edges"]:
        raise BiTemporalFailure("edge_count_exceeded", f"edge count {len(edges)} exceeds max_edges={pol['max_edges']}")
    seen_ids: set[str] = set()
    cloned: list[dict[str, Any]] = []
    for e in edges:
        if not isinstance(e, dict) or e.get("schema") != EDGE_SCHEMA:
            raise BiTemporalFailure("invalid_edge", "Each edge must be a valid bitemporal.edge/1 dict")
        eid = e["edge_id"]
        if eid in seen_ids:
            raise BiTemporalFailure("duplicate_edge_id", f"Duplicate edge_id {eid!r}")
        seen_ids.add(eid)
        if e.get("edge_digest") != compute_edge_digest(e):
            raise BiTemporalFailure("edge_digest_mismatch", f"edge_digest mismatch on {eid!r}")
        cloned.append(copy.deepcopy(e))
    _check_supersede_cycles(cloned)
    cloned.sort(key=lambda x: x["edge_id"])
    conflicts = _detect_conflicts(cloned)
    snap: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "snapshot_id": sid,
        "edge_count": len(cloned),
        "edges": cloned,
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
        "absence_claimable": False,
    }
    snap["snapshot_seal"] = compute_snapshot_seal(snap)
    return snap


def verify_snapshot(snapshot: dict[str, Any]) -> None:
    """Verify snapshot seal, edge_count, per-edge digests, and absence of supersede cycles."""
    if not isinstance(snapshot, dict) or snapshot.get("schema") != SNAPSHOT_SCHEMA:
        raise BiTemporalFailure("invalid_snapshot", f"snapshot.schema must be {SNAPSHOT_SCHEMA!r}")
    if snapshot.get("absence_claimable") is not False:
        raise BiTemporalFailure("invalid_absence_claimable", "absence_claimable must be strict false")
    seal = snapshot.get("snapshot_seal")
    if not isinstance(seal, str) or not _SNAPSHOT_SEAL_RX.match(seal):
        raise BiTemporalFailure("invalid_snapshot_seal", "snapshot_seal must be lowercase btss:<64 hex>")
    if compute_snapshot_seal(snapshot) != seal:
        raise BiTemporalFailure("snapshot_seal_mismatch", "snapshot_seal does not match snapshot body")
    edges = snapshot.get("edges")
    if not isinstance(edges, list) or snapshot.get("edge_count") != len(edges):
        raise BiTemporalFailure("edge_count_mismatch", "edge_count disagrees with len(edges)")
    for e in edges:
        ed = e.get("edge_digest")
        if not isinstance(ed, str) or not _EDGE_DIGEST_RX.match(ed) or compute_edge_digest(e) != ed:
            raise BiTemporalFailure("edge_digest_mismatch", f"edge_digest mismatch on {e.get('edge_id')!r}")
    _check_supersede_cycles(edges)


def add_edge(
    snapshot: dict[str, Any],
    raw_edge: dict[str, Any],
    *,
    system_now_utc: str | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a new edge without auto-invalidating any existing conflicting edge."""
    verify_snapshot(snapshot)
    new_edge = ingest_edge(raw_edge, system_now_utc=system_now_utc, policy=policy)
    return build_snapshot(
        [*snapshot["edges"], new_edge],
        snapshot_id=snapshot["snapshot_id"],
        policy=policy,
    )


def invalidate_edge(
    snapshot: dict[str, Any],
    request: dict[str, Any],
    *,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Gated invalidation (never deletes). Requires ``reason_class`` and ``evidence_ref``."""
    verify_snapshot(snapshot)
    pol = _validate_policy(policy)
    if not isinstance(request, dict):
        raise BiTemporalFailure("invalid_invalidation", "invalidation request must be a dict")
    _check_unknown_keys(request, ALLOWED_INVALIDATION_KEYS, "invalidation")

    target_id = _check_strict_term(request.get("edge_id"), "invalidation.edge_id")
    reason_class = request.get("reason_class")
    if not isinstance(reason_class, str) or reason_class not in VALID_INVALIDATION_REASONS:
        raise BiTemporalFailure(
            "invalid_invalidation_reason",
            f"reason_class must be one of {VALID_INVALIDATION_REASONS}",
        )
    evidence_ref = _check_strict_term(request.get("evidence_ref"), "invalidation.evidence_ref")
    sys_dt, sys_iso = parse_utc_timestamp(request.get("system_now_utc"), "invalidation.system_now_utc")
    sup_id = _check_strict_term(request.get("superseding_edge_id"), "invalidation.superseding_edge_id", allow_none=True)

    edges = [copy.deepcopy(e) for e in snapshot["edges"]]
    by_id = {e["edge_id"]: e for e in edges}
    if target_id not in by_id:
        raise BiTemporalFailure("edge_not_found", f"Edge {target_id!r} not found in snapshot")
    target = by_id[target_id]
    if target["expired_at_state"] == "bounded":
        raise BiTemporalFailure("edge_already_expired", f"Edge {target_id!r} is already expired")
    if target["created_at"] is not None:
        created_dt, _ = parse_utc_timestamp(target["created_at"], "target.created_at")
        if sys_dt < created_dt:
            raise BiTemporalFailure("inverted_interval", f"expired_at ({sys_iso}) precedes created_at ({target['created_at']})")
    if sup_id is not None:
        if sup_id == target_id:
            raise BiTemporalFailure("supersede_cycle", f"Edge {target_id!r} cannot supersede itself")
        if sup_id not in by_id:
            raise BiTemporalFailure("superseding_edge_not_found", f"Superseding edge {sup_id!r} not found")

    target["expired_at"] = sys_iso
    target["expired_at_state"] = "bounded"
    target["known_interval_empty"] = bool(target["created_at"] == sys_iso)
    if request.get("invalid_at") is not None:
        inv_dt, inv_iso = parse_utc_timestamp(request["invalid_at"], "invalidation.invalid_at")
        if target["valid_at"] is not None:
            v_dt, _ = parse_utc_timestamp(target["valid_at"], "target.valid_at")
            if inv_dt < v_dt:
                raise BiTemporalFailure("inverted_interval", f"invalid_at ({inv_iso}) precedes valid_at ({target['valid_at']})")
            target["valid_interval_empty"] = bool(inv_dt == v_dt)
        target["invalid_at"] = inv_iso
        target["invalid_at_state"] = "bounded"
    target["superseded_by"] = sup_id
    target["invalidation_reason"] = reason_class
    target["invalidation_evidence_ref"] = evidence_ref
    target["edge_digest"] = compute_edge_digest(target)

    _check_supersede_cycles(edges)
    return build_snapshot(edges, snapshot_id=snapshot["snapshot_id"], policy=pol)


def _label_contradicts(claimed_status: str | None, derived_status: str) -> bool:
    if not claimed_status:
        return False
    low = claimed_status.strip().lower()
    if low in ("current", "active") and derived_status in ("ended", "before", "empty"):
        return True
    if low in ("superseded", "expired") and derived_status == "active":
        return True
    return False


def _query_axis(
    snapshot: dict[str, Any],
    *,
    axis: str,
    as_of: str,
    subject: str | None = None,
    predicate: str | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    verify_snapshot(snapshot)
    _validate_policy(policy)
    if axis not in VALID_AXES:
        raise BiTemporalFailure("invalid_axis", f"axis must be one of {VALID_AXES}")
    as_of_dt, as_of_iso = parse_utc_timestamp(as_of, "as_of")
    subj_f = _check_strict_term(subject, "query.subject", allow_none=True)
    pred_f = _check_strict_term(predicate, "query.predicate", allow_none=True)

    active: list[dict[str, Any]] = []
    historical: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    excluded_before = 0
    excluded_empty = 0

    for e in snapshot["edges"]:
        if subj_f is not None and e["subject"] != subj_f:
            continue
        if pred_f is not None and e["predicate"] != pred_f:
            continue
        if axis == "valid":
            st = _derive_axis_status(e["valid_at"], e["invalid_at"], e["invalid_at_state"], as_of_dt)
        else:
            st = _derive_axis_status(e["created_at"], e["expired_at"], e["expired_at_state"], as_of_dt)
        proj = {
            "edge_id": e["edge_id"],
            "edge_digest": e["edge_digest"],
            "subject": e["subject"],
            "predicate": e["predicate"],
            "object": e["object"],
            "derived_status": st,
            "claimed_status": e.get("claimed_status"),
            "label_contradicts_interval": _label_contradicts(e.get("claimed_status"), st),
            "valid_at": e["valid_at"],
            "invalid_at": e["invalid_at"],
            "invalid_at_state": e["invalid_at_state"],
            "created_at": e["created_at"],
            "expired_at": e["expired_at"],
            "expired_at_state": e["expired_at_state"],
            "provenance_status": e["provenance_status"],
            "episode_id": e["episode_id"],
            "source_ref": e["source_ref"],
        }
        if st == "active":
            active.append(proj)
        elif st == "ended":
            historical.append(proj)
        elif st == "unknown":
            unknown.append(proj)
        elif st == "before":
            excluded_before += 1
        elif st == "empty":
            excluded_empty += 1

    # Surface conflicts among active/unknown edges sharing exact (subject, predicate) with differing object.
    by_sp: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for p in active + unknown:
        by_sp.setdefault((p["subject"], p["predicate"]), []).append(p)
    conflicts = [
        {"subject": sp[0], "predicate": sp[1], "objects": sorted({x["object"] for x in grp}), "edge_ids": sorted(x["edge_id"] for x in grp)}
        for sp, grp in sorted(by_sp.items())
        if len({x["object"] for x in grp}) > 1
    ]

    result: dict[str, Any] = {
        "schema": QUERY_SCHEMA,
        "axis": axis,
        "as_of": as_of_iso,
        "subject_filter": subj_f,
        "predicate_filter": pred_f,
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_seal": snapshot["snapshot_seal"],
        "active_edges": active,
        "historical_edges": historical,
        "unknown_edges": unknown,
        "excluded_before_count": excluded_before,
        "excluded_empty_count": excluded_empty,
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
        "absence_claimable": False,
    }
    result["query_seal"] = compute_query_seal(result)
    return result


def query_as_of_valid(
    snapshot: dict[str, Any],
    as_of: str,
    *,
    subject: str | None = None,
    predicate: str | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query world-truth axis: ``valid_at <= t < invalid_at``."""
    return _query_axis(snapshot, axis="valid", as_of=as_of, subject=subject, predicate=predicate, policy=policy)


def query_as_of_known(
    snapshot: dict[str, Any],
    as_of: str,
    *,
    subject: str | None = None,
    predicate: str | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query system-belief axis: ``created_at <= t < expired_at``."""
    return _query_axis(snapshot, axis="known", as_of=as_of, subject=subject, predicate=predicate, policy=policy)


def verify_as_of_result(
    result: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Re-derive an as-of query result from snapshot edges and reject any disagreement (incl. re-sealed)."""
    if not isinstance(result, dict) or result.get("schema") != QUERY_SCHEMA:
        raise BiTemporalFailure("invalid_query_result", f"schema must be {QUERY_SCHEMA!r}")
    if result.get("absence_claimable") is not False:
        raise BiTemporalFailure("invalid_absence_claimable", "absence_claimable must be strict false")
    qseal = result.get("query_seal")
    if not isinstance(qseal, str) or not _QUERY_SEAL_RX.match(qseal):
        raise BiTemporalFailure("invalid_query_seal", "query_seal must be lowercase btqr:<64 hex>")
    if compute_query_seal(result) != qseal:
        raise BiTemporalFailure("query_seal_mismatch", "query_seal does not match result body")
    expected = _query_axis(
        snapshot,
        axis=result["axis"],
        as_of=result["as_of"],
        subject=result.get("subject_filter"),
        predicate=result.get("predicate_filter"),
        policy=policy,
    )
    if canonical_json(result) != canonical_json(expected):
        raise BiTemporalFailure("query_rederivation_mismatch", "Supplied as-of result disagrees with snapshot re-derivation")
    return expected


def independent_active_support_edges(
    snapshot: dict[str, Any],
    *,
    subject: str,
    predicate: str,
    as_of_valid_t: str | None = None,
    as_of_known_t: str | None = None,
) -> dict[str, Any]:
    """Return active non-superseded support edges grouped by ``(source_ref, episode_id)``.

    Prevents superseded/expired edges from being silently double-counted as
    independent corroboration support.
    """
    verify_snapshot(snapshot)
    v_dt = parse_utc_timestamp(as_of_valid_t, "as_of_valid_t")[0] if as_of_valid_t is not None else None
    k_dt = parse_utc_timestamp(as_of_known_t, "as_of_known_t")[0] if as_of_known_t is not None else None

    eligible: list[dict[str, Any]] = []
    excluded_expired = 0
    excluded_invalid_time = 0
    groups: dict[str, list[str]] = {}

    for e in snapshot["edges"]:
        if e["subject"] != subject or e["predicate"] != predicate:
            continue
        if k_dt is not None:
            kst = _derive_axis_status(e["created_at"], e["expired_at"], e["expired_at_state"], k_dt)
            if kst != "active":
                excluded_expired += 1
                continue
        elif e["expired_at_state"] == "bounded":
            excluded_expired += 1
            continue
        if v_dt is not None:
            vst = _derive_axis_status(e["valid_at"], e["invalid_at"], e["invalid_at_state"], v_dt)
            if vst != "active":
                excluded_invalid_time += 1
                continue
        eligible.append(e)
        gkey = f"{e.get('source_ref') or 'unknown'}|{e.get('episode_id') or 'none'}"
        groups.setdefault(gkey, []).append(e["edge_id"])

    return {
        "eligible_edge_ids": [e["edge_id"] for e in eligible],
        "independent_group_count": len(groups),
        "independent_groups": {k: sorted(v) for k, v in sorted(groups.items())},
        "excluded_expired_count": excluded_expired,
        "excluded_invalid_time_count": excluded_invalid_time,
        "absence_claimable": False,
    }


def export_bitemporal_kg_triples(snapshot: dict[str, Any], *, as_of_utc: str | None = None) -> dict[str, Any]:
    """Export bi-temporal snapshot edges into backward-compatible ``kg_core.kg_triples/1`` triples."""
    verify_snapshot(snapshot)
    ref_dt = parse_utc_timestamp(as_of_utc, "as_of_utc")[0] if as_of_utc is not None else None
    triples: list[dict[str, Any]] = []
    for e in snapshot["edges"]:
        st_valid, st_known = _derive_overall_status(e, ref_dt)
        prov = e.get("episode_id") or e.get("source_ref") or e["edge_digest"]
        item: dict[str, Any] = {
            "subject": e["subject"],
            "predicate": e["predicate"],
            "object": e["object"],
            "provenance": str(prov),
            "provenances": [str(prov)],
            "inferred": False,
            # Bi-temporal fields (backward compatible: existing consumers ignore extra keys)
            "edge_id": e["edge_id"],
            "edge_digest": e["edge_digest"],
            "valid_at": e["valid_at"] if e["valid_at"] is not None else "unknown",
            "invalid_at": e["invalid_at"] if e["invalid_at"] is not None else e["invalid_at_state"],
            "created_at": e["created_at"] if e["created_at"] is not None else "unknown",
            "expired_at": e["expired_at"] if e["expired_at"] is not None else e["expired_at_state"],
            "derived_status_valid": st_valid,
            "derived_status_known": st_known,
            "provenance_status": e["provenance_status"],
            "absence_claimable": False,
        }
        if e.get("superseded_by"):
            item["superseded_by"] = e["superseded_by"]
        if e.get("invalidation_reason"):
            item["invalidation_reason"] = e["invalidation_reason"]
        triples.append(item)
    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": snapshot["snapshot_seal"],
        "triple_count": len(triples),
        "conflict_count": snapshot["conflict_count"],
        "corroborated_count": 0,
        "absence_claimable": False,
        "triples": triples,
    }
