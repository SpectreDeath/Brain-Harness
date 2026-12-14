"""Pure-stdlib compact snapshot deltas with TTL expiry, partial-read safety & secret stripping."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Sequence

from .envelope import (
    CoverageDeclaration,
    canonical_json,
    make_envelope,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import TargetFailure, utc_now_iso

DEFAULT_SNAPSHOT_MAX_BYTES = 1_048_576  # 1 MiB safety cap
DEFAULT_SNAPSHOT_TTL_SECONDS = 300.0
_SECURE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "credential",
    "private_key",
    "secure_value",
    "auth_header",
    "cookie",
    "session_key",
)


def _is_secure_key(key: str) -> bool:
    low = key.lower()
    return any(tok in low for tok in _SECURE_KEY_TOKENS)


def _strip_secure_value(obj: Any) -> tuple[Any, int]:
    """Recursively strip credential/secure fields without mutating caller inputs."""
    if isinstance(obj, dict):
        is_secure_entry = bool(obj.get("secure") or obj.get("is_secure") or obj.get("sensitive"))
        clean: dict[str, Any] = {}
        stripped = 0
        for k in sorted(obj.keys(), key=str):
            ks = str(k)
            if _is_secure_key(ks):
                stripped += 1
                continue
            if is_secure_entry and ks in {"value", "text", "raw_text", "content", "input_value"}:
                stripped += 1
                continue
            val, sub_stripped = _strip_secure_value(obj[k])
            stripped += sub_stripped
            clean[ks] = val
        if is_secure_entry:
            clean["secure_omitted"] = True
        return clean, stripped
    if isinstance(obj, list):
        items: list[Any] = []
        stripped = 0
        for el in obj:
            val, sub_stripped = _strip_secure_value(el)
            stripped += sub_stripped
            items.append(val)
        return items, stripped
    return obj, 0


def _normalize_entries(
    entries: Sequence[dict[str, Any]] | dict[str, Any],
    *,
    operation: str,
) -> tuple[dict[str, dict[str, Any]], int]:
    if not isinstance(entries, (dict, list, tuple)):
        raise TargetFailure("selection", "entries must be a mapping or sequence of dicts", operation=operation)
    raw_map: dict[str, dict[str, Any]] = {}
    if isinstance(entries, dict):
        for k, v in entries.items():
            if not isinstance(v, dict):
                raise TargetFailure("selection", f"Snapshot entry {k!r} must be a dict", operation=operation)
            raw_map[str(k)] = v
    else:
        for idx, item in enumerate(entries):
            if not isinstance(item, dict):
                raise TargetFailure("selection", f"Snapshot entry at index {idx} must be a dict", operation=operation)
            nid = str(item.get("id") or item.get("node_id") or item.get("key") or item.get("name") or f"item:{idx}")
            raw_map[nid] = item

    clean_nodes: dict[str, dict[str, Any]] = {}
    stripped_total = 0
    for nid in sorted(raw_map):
        sanitized, cnt = _strip_secure_value(raw_map[nid])
        clean_nodes[nid] = sanitized
        stripped_total += cnt
    return clean_nodes, stripped_total


def _enforce_byte_cap(payload: Any, max_bytes: int, *, operation: str) -> int:
    encoded = canonical_json(payload).encode("utf-8")
    if len(encoded) > max_bytes:
        raise TargetFailure(
            "selection",
            f"Snapshot payload size {len(encoded)} bytes exceeds cap of {max_bytes} bytes",
            operation=operation,
        )
    return len(encoded)


def _parse_iso_utc(ts: str) -> datetime:
    clean = ts.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    dt = datetime.fromisoformat(clean)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def build_snapshot_baseline(
    entries: Sequence[dict[str, Any]] | dict[str, Any],
    *,
    captured_at: str | None = None,
    partial: bool = False,
    omitted_count: int = 0,
    max_bytes: int = DEFAULT_SNAPSHOT_MAX_BYTES,
    source_label: str = "<snapshot_baseline>",
) -> dict[str, Any]:
    """Normalize a baseline snapshot with secure-field stripping and 1 MiB byte ceiling."""
    if max_bytes <= 0:
        raise TargetFailure("selection", f"max_bytes must be > 0, got {max_bytes}", operation="build_snapshot_baseline")
    nodes, stripped_count = _normalize_entries(entries, operation="build_snapshot_baseline")
    size_bytes = _enforce_byte_cap(nodes, max_bytes, operation="build_snapshot_baseline")
    ts = captured_at or utc_now_iso()
    snap_hash = sha256_hex(canonical_json(nodes))
    data = {
        "captured_at": ts,
        "partial": bool(partial),
        "node_count": len(nodes),
        "stripped_secure_fields": stripped_count,
        "serialized_bytes": size_bytes,
        "snapshot_hash": snap_hash,
        "nodes": nodes,
    }
    cov = CoverageDeclaration(
        scope="root",
        status="partial" if partial else "complete",
        truncated=bool(partial),
        omitted_count=max(0, int(omitted_count)),
    )
    facets = {"snapshot_baseline": make_facet("snapshot_baseline", data, coverage=cov, item_count=len(nodes))}
    return make_envelope(
        target_path=source_label,
        detected_kind="snapshot_baseline",
        facets=facets,
        signatures=[make_signature("snapshot_baseline", "partial" if partial else "complete", {"nodes": len(nodes), "hash": snap_hash[:12]})],
        source_mode="derived",
        sha256=snap_hash,
    )


def _extract_baseline_data(baseline: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(baseline, dict):
        raise TargetFailure("selection", "baseline must be a snapshot_baseline envelope or data dict", operation="diff_snapshot_since")
    if "facets" in baseline and isinstance(baseline["facets"], dict):
        facet = baseline["facets"].get("snapshot_baseline")
        if isinstance(facet, dict) and isinstance(facet.get("data"), dict):
            return facet["data"]
    if "nodes" in baseline and "captured_at" in baseline:
        return baseline
    raise TargetFailure("malformed", "baseline is missing snapshot_baseline nodes or captured_at", operation="diff_snapshot_since")


def diff_snapshot_since(
    baseline: dict[str, Any],
    current_entries: Sequence[dict[str, Any]] | dict[str, Any],
    *,
    current_captured_at: str | None = None,
    current_partial: bool = False,
    ttl_seconds: float = DEFAULT_SNAPSHOT_TTL_SECONDS,
    max_bytes: int = DEFAULT_SNAPSHOT_MAX_BYTES,
    source_label: str = "<snapshot_delta>",
) -> dict[str, Any]:
    """Compute a compact incremental diff, suppressing unchanged/removed on partial reads and expiring by TTL."""
    base_data = _extract_baseline_data(baseline)
    base_nodes = base_data.get("nodes")
    if not isinstance(base_nodes, dict):
        raise TargetFailure("malformed", "baseline snapshot 'nodes' must be a dict", operation="diff_snapshot_since")
    base_partial = bool(base_data.get("partial", False))
    base_ts = str(base_data.get("captured_at") or "")
    curr_ts = current_captured_at or utc_now_iso()

    curr_nodes, stripped_count = _normalize_entries(current_entries, operation="diff_snapshot_since")
    size_bytes = _enforce_byte_cap(curr_nodes, max_bytes, operation="diff_snapshot_since")

    try:
        age_seconds = (_parse_iso_utc(curr_ts) - _parse_iso_utc(base_ts)).total_seconds()
    except (ValueError, TypeError) as exc:
        raise TargetFailure("malformed", f"Invalid ISO timestamp in snapshot diff: {exc}", operation="diff_snapshot_since") from exc

    expired = ttl_seconds >= 0 and age_seconds > ttl_seconds
    any_partial = base_partial or bool(current_partial)

    if expired:
        added = [{"id": k, "node": curr_nodes[k]} for k in sorted(curr_nodes)]
        changed: list[dict[str, Any]] = []
        removed: list[dict[str, Any]] = []
        unchanged_omitted = 0
        mode = "full_fallback_expired"
        suppression_reasons = ["baseline_ttl_expired"]
    else:
        base_keys = set(base_nodes)
        curr_keys = set(curr_nodes)
        added = [{"id": k, "node": curr_nodes[k]} for k in sorted(curr_keys - base_keys)]
        changed = [
            {"id": k, "before": base_nodes[k], "after": curr_nodes[k]}
            for k in sorted(base_keys & curr_keys)
            if base_nodes[k] != curr_nodes[k]
        ]
        unchanged_omitted = len(
            [k for k in (base_keys & curr_keys) if base_nodes[k] == curr_nodes[k]]
        )
        suppression_reasons = []
        if unchanged_omitted > 0:
            suppression_reasons.append("unchanged_suppressed")
        if any_partial:
            removed = []
            if base_keys - curr_keys:
                suppression_reasons.append("removed_suppressed_partial_read")
        else:
            removed = [{"id": k, "before": base_nodes[k]} for k in sorted(base_keys - curr_keys)]
        mode = "delta"

    delta_payload = {
        "mode": mode,
        "expired": expired,
        "age_seconds": round(age_seconds, 3),
        "ttl_seconds": ttl_seconds,
        "baseline_partial": base_partial,
        "current_partial": bool(current_partial),
        "stripped_secure_fields": stripped_count,
        "serialized_bytes": size_bytes,
        "added": added,
        "changed": changed,
        "removed": removed,
        "unchanged": [],
        "unchanged_omitted_count": unchanged_omitted,
        "suppression_reasons": suppression_reasons,
    }
    cov = CoverageDeclaration(
        scope="root",
        status="partial" if any_partial else "complete",
        truncated=any_partial,
        omitted_count=0,
    )
    facets = {"snapshot_delta": make_facet("snapshot_delta", delta_payload, coverage=cov, item_count=len(added) + len(changed) + len(removed))}
    delta_hash = sha256_hex(json.dumps(delta_payload, sort_keys=True))
    return make_envelope(
        target_path=source_label,
        detected_kind="snapshot_delta",
        facets=facets,
        signatures=[make_signature("snapshot_delta", mode, {"added": len(added), "changed": len(changed), "removed": len(removed)})],
        source_mode="derived",
        sha256=delta_hash,
    )
