"""Synthetic generic-label fixture generator for Medallion #2 streamhouse union."""

from __future__ import annotations

from typing import Any

from _compose import streamhouse_union as shu

AS_OF_UTC = "2026-12-28T12:00:00Z"
T_LIVE = "2026-12-28T11:58:00Z"
T_LAND = "2026-12-28T11:57:00Z"
T_STALE = "2026-12-27T00:00:00Z"

DIG_1 = shu.digest_payload({"subject": "Subject-1", "state": "open"})
DIG_2 = shu.digest_payload({"subject": "Subject-2", "state": "active"})
DIG_3 = shu.digest_payload({"subject": "Subject-3", "state": "closed"})
DIG_CONFLICT = shu.digest_payload({"subject": "Subject-1", "state": "corrupted"})


def _snap(
    snapshot_id: str,
    lane: str,
    *,
    source_id: str = "src-stream-a",
    key_range_id: str = "kr-01",
    observed_at_utc: str | None = T_LIVE,
    head_offset: int | None = 10,
    retention_floor_offset: int | None = 0,
    retention_expired: bool = False,
    historical_record: bool = False,
    declared_row_count: int | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    return shu.build_snapshot_record(
        snapshot_id=snapshot_id,
        source_id=source_id,
        key_range_id=key_range_id,
        lane=lane,
        observed_at_utc=observed_at_utc,
        head_offset=head_offset,
        retention_floor_offset=retention_floor_offset,
        retention_expired=retention_expired,
        historical_record=historical_record,
        declared_row_count=declared_row_count,
        declared_label=declared_label,
    )


def _row(
    row_id: str,
    snap_seal: str,
    lane: str,
    business_key: str,
    event_id: str,
    *,
    source_id: str = "src-stream-a",
    key_range_id: str = "kr-01",
    offset: int | None = 1,
    payload_digest: str | None = DIG_1,
    event_time_utc: str | None = T_LIVE,
) -> dict[str, Any]:
    return shu.build_row_record(
        row_id=row_id,
        snapshot_seal=snap_seal,
        source_id=source_id,
        key_range_id=key_range_id,
        lane=lane,
        business_key=business_key,
        event_id=event_id,
        offset=offset,
        payload_digest=payload_digest,
        event_time_utc=event_time_utc,
    )


def make_streamhouse_union_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked streamhouse union cases."""
    pol = shu.validate_policy(None)

    # Case A: honest complete in_lakehouse with overlap deduplicated once
    a_lv = _snap("snap-a-lv", "live", source_id="src-stream-a", observed_at_utc=T_LIVE, head_offset=10)
    a_ln = _snap("snap-a-ln", "landed", source_id="src-stream-a", observed_at_utc=T_LAND, head_offset=10)
    a_rows = [
        _row("r-a-lv-1", a_lv["snapshot_seal"], "live", "Subject-1", "ev-1", source_id="src-stream-a", offset=1, payload_digest=DIG_1),
        _row("r-a-lv-2", a_lv["snapshot_seal"], "live", "Subject-2", "ev-2", source_id="src-stream-a", offset=2, payload_digest=DIG_2),
        _row("r-a-ln-1", a_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", source_id="src-stream-a", offset=1, payload_digest=DIG_1, event_time_utc=T_LAND),
        _row("r-a-ln-2", a_ln["snapshot_seal"], "landed", "Subject-2", "ev-2", source_id="src-stream-a", offset=2, payload_digest=DIG_2, event_time_utc=T_LAND),
    ]

    # Case B: partial — only_live gap named per key, overlap counted once
    b_lv = _snap("snap-b-lv", "live", source_id="src-stream-b", observed_at_utc=T_LIVE, head_offset=12)
    b_ln = _snap("snap-b-ln", "landed", source_id="src-stream-b", observed_at_utc=T_LAND, head_offset=10)
    b_rows = [
        _row("r-b-lv-1", b_lv["snapshot_seal"], "live", "Subject-1", "ev-1", source_id="src-stream-b", offset=10, payload_digest=DIG_1),
        _row("r-b-lv-2", b_lv["snapshot_seal"], "live", "Subject-3", "ev-3", source_id="src-stream-b", offset=11, payload_digest=DIG_3),
        _row("r-b-ln-1", b_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", source_id="src-stream-b", offset=10, payload_digest=DIG_1, event_time_utc=T_LAND),
    ]

    # Case C: partial — lag bound exceeded despite matching row counts, labelled "fresh"
    c_lv = _snap("snap-c-lv", "live", source_id="src-stream-c", observed_at_utc=T_LIVE, head_offset=250, declared_label="fresh")
    c_ln = _snap("snap-c-ln", "landed", source_id="src-stream-c", observed_at_utc=T_LAND, head_offset=10, declared_label="fresh")
    c_rows = [
        _row("r-c-lv-1", c_lv["snapshot_seal"], "live", "Subject-1", "ev-1", source_id="src-stream-c", offset=1, payload_digest=DIG_1),
        _row("r-c-ln-1", c_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", source_id="src-stream-c", offset=1, payload_digest=DIG_1, event_time_utc=T_LAND),
    ]

    # Case D: unknown — unknown head offset never reads caught-up
    d_lv = _snap("snap-d-lv", "live", source_id="src-stream-d", observed_at_utc=T_LIVE, head_offset=None)
    d_ln = _snap("snap-d-ln", "landed", source_id="src-stream-d", observed_at_utc=T_LAND, head_offset=None)
    d_rows: list[dict[str, Any]] = []

    # Case E: unknown — live retention expired => gap unknown, landed copy labelled historical record
    e_lv = _snap("snap-e-lv", "live", source_id="src-stream-e", observed_at_utc=T_LIVE, head_offset=120, retention_floor_offset=60)
    e_ln = _snap("snap-e-ln", "landed", source_id="src-stream-e", observed_at_utc=T_STALE, head_offset=40)
    e_rows = [
        _row("r-e-ln-1", e_ln["snapshot_seal"], "landed", "Subject-2", "ev-2", source_id="src-stream-e", offset=39, payload_digest=DIG_2, event_time_utc=T_STALE),
    ]

    # Case F: blocked — same-key conflicting payload surfaced (never silent last-wins)
    f_lv = _snap("snap-f-lv", "live", source_id="src-stream-f", observed_at_utc=T_LIVE, head_offset=5)
    f_ln = _snap("snap-f-ln", "landed", source_id="src-stream-f", observed_at_utc=T_LAND, head_offset=5)
    f_rows = [
        _row("r-f-lv-1", f_lv["snapshot_seal"], "live", "Subject-1", "ev-1", source_id="src-stream-f", offset=1, payload_digest=DIG_1),
        _row("r-f-ln-1", f_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", source_id="src-stream-f", offset=1, payload_digest=DIG_CONFLICT, event_time_utc=T_LAND),
    ]

    # Case G: blocked — future offset beyond snapshot head_offset
    g_lv = _snap("snap-g-lv", "live", source_id="src-stream-g", observed_at_utc=T_LIVE, head_offset=5)
    g_ln = _snap("snap-g-ln", "landed", source_id="src-stream-g", observed_at_utc=T_LAND, head_offset=5)
    g_rows = [
        _row("r-g-lv-1", g_lv["snapshot_seal"], "live", "Subject-1", "ev-1", source_id="src-stream-g", offset=99, payload_digest=DIG_1),
    ]

    # Case H: blocked — subset claimed as catalogwide
    h_lv = _snap("snap-h-lv", "live", source_id="src-stream-h", observed_at_utc=T_LIVE, head_offset=5)
    h_ln = _snap("snap-h-ln", "landed", source_id="src-stream-h", observed_at_utc=T_LAND, head_offset=5)
    h_rows = [
        _row("r-h-lv-1", h_lv["snapshot_seal"], "live", "Subject-1", "ev-1", source_id="src-stream-h", offset=1, payload_digest=DIG_1),
        _row("r-h-ln-1", h_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", source_id="src-stream-h", offset=1, payload_digest=DIG_1, event_time_utc=T_LAND),
    ]

    return {
        "schema": "portal_core.streamhouse_union_manifest/1",
        "case_id": "Case-StreamhouseUnion-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #2 live-vs-landed freshness and overlap de-duplication across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {"run_id": "run-a-complete-in-lakehouse", "surface": "portal_hub", "snapshots": [a_lv, a_ln], "rows": a_rows, "policy": pol},
            {"run_id": "run-b-partial-only-live-gap", "surface": "portal_hub", "snapshots": [b_lv, b_ln], "rows": b_rows, "policy": pol},
            {"run_id": "run-c-partial-lag-exceeded-fresh-label", "surface": "model_gateway", "snapshots": [c_lv, c_ln], "rows": c_rows, "policy": pol, "declared_label": "fresh"},
            {"run_id": "run-d-unknown-offset", "surface": "model_gateway", "snapshots": [d_lv, d_ln], "rows": d_rows, "policy": pol},
            {"run_id": "run-e-unknown-retention-expired", "surface": "portal_hub", "snapshots": [e_lv, e_ln], "rows": e_rows, "policy": pol},
            {"run_id": "run-f-blocked-payload-conflict", "surface": "policy_compile", "snapshots": [f_lv, f_ln], "rows": f_rows, "policy": pol},
            {"run_id": "run-g-blocked-future-offset", "surface": "policy_compile", "snapshots": [g_lv, g_ln], "rows": g_rows, "policy": pol},
            {"run_id": "run-h-blocked-subset-catalogwide", "surface": "policy_compile", "snapshots": [h_lv, h_ln], "rows": h_rows, "policy": pol, "declared_total_sources": 3, "declared_scope": "catalogwide"},
        ],
    }
