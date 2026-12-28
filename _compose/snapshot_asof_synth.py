"""Synthetic generic-label fixture generator for Medallion #5 snapshot as-of query and before/after diff."""

from __future__ import annotations

from typing import Any

from _compose import snapshot_asof as snp

AS_OF_UTC = "2026-12-28T13:30:00Z"
T1 = "2026-12-28T12:00:00Z"
T2 = "2026-12-28T12:15:00Z"
T3 = "2026-12-28T12:30:00Z"


def _h(tag: str) -> str:
    return snp.digest_text({"v": tag})


def make_snapshot_asof_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, mixed-age, noop, partial, unknown, and blocked cases."""
    pol = snp.validate_policy(None)

    e_a1 = [
        {"key": "Subject-1", "row_hash": _h("v1")},
        {"key": "Subject-2", "row_hash": _h("v2")},
    ]
    e_a2 = [
        {"key": "Subject-1", "row_hash": _h("v1")},
        {"key": "Subject-2", "row_hash": _h("v2-new")},
        {"key": "Subject-3", "row_hash": _h("v3")},
    ]
    e_b1 = [{"key": "Case-A", "row_hash": _h("ca1")}]

    s_a1 = snp.build_snapshot_record(source_id="src-alpha", snapshot_id="snap-a1", created_at_utc=T1, entries=e_a1)
    s_a2 = snp.build_snapshot_record(
        source_id="src-alpha", snapshot_id="snap-a2", parent_id="snap-a1", created_at_utc=T2, entries=e_a2
    )
    s_b_t2 = snp.build_snapshot_record(source_id="src-beta", snapshot_id="snap-b1", created_at_utc=T2, entries=e_b1)
    s_b_t1 = snp.build_snapshot_record(source_id="src-beta", snapshot_id="snap-b0", created_at_utc=T1, entries=e_b1)
    p_a = snp.build_pointer_record(
        source_id="src-alpha", snapshot_id="snap-a2", previous_snapshot_id="snap-a1", committed_at_utc=T2
    )
    p_b_t2 = snp.build_pointer_record(
        source_id="src-beta", snapshot_id="snap-b1", previous_snapshot_id=None, committed_at_utc=T2
    )
    p_b_t1 = snp.build_pointer_record(
        source_id="src-beta", snapshot_id="snap-b0", previous_snapshot_id=None, committed_at_utc=T1
    )

    # Case A: honest complete same-instant query with derived reconciled diff
    q_a = snp.build_asof_query(
        query_id="q-a-complete",
        query_mode="at_time",
        sources=["src-alpha", "src-beta"],
        requested_as_of_utc=T3,
        diff_source_id="src-alpha",
        diff_from_snapshot_id="snap-a1",
        diff_to_snapshot_id="snap-a2",
        declared_total_sources=2,
        declared_scope="catalog",
    )

    # Case B: honest mixed-age sources explicitly named (never presented as one instant)
    q_b = snp.build_asof_query(
        query_id="q-b-mixed-age",
        query_mode="at_time",
        sources=["src-alpha", "src-beta"],
        requested_as_of_utc=T3,
        declared_total_sources=2,
    )

    # Case C: honest no-change write event creates no new snapshot
    we_c = snp.build_write_event(
        source_id="src-alpha",
        write_id="w-noop-c",
        before_digest=s_a2["snapshot_digest"],
        after_digest=s_a2["snapshot_digest"],
        previous_snapshot_id="snap-a2",
        resulting_snapshot_id="snap-a2",
        snapshot_created=False,
        recorded_at_utc=T3,
    )
    q_c = snp.build_asof_query(
        query_id="q-c-noop-diff",
        query_mode="diff_snapshots",
        sources=["src-alpha"],
        diff_source_id="src-alpha",
        diff_from_snapshot_id="snap-a2",
        diff_to_snapshot_id="snap-a2",
    )

    # Case D: partial — declared_total_sources mismatch
    q_d = snp.build_asof_query(
        query_id="q-d-partial",
        query_mode="at_time",
        sources=["src-alpha", "src-beta"],
        requested_as_of_utc=T3,
        declared_total_sources=5,
    )

    # Case E: unknown — expired snapshot never silently served from current pointer
    s_exp = snp.build_snapshot_record(
        source_id="src-alpha", snapshot_id="snap-e-exp", created_at_utc=T1, entries=e_a1, status="expired"
    )
    s_cur = snp.build_snapshot_record(
        source_id="src-alpha", snapshot_id="snap-e-cur", parent_id="snap-e-exp", created_at_utc=T2, entries=e_a2, status="active"
    )
    p_e = snp.build_pointer_record(
        source_id="src-alpha", snapshot_id="snap-e-cur", previous_snapshot_id="snap-e-exp", committed_at_utc=T2
    )
    q_e = snp.build_asof_query(
        query_id="q-e-expired",
        query_mode="at_version",
        sources=["src-alpha"],
        requested_versions={"src-alpha": "snap-e-exp"},
    )

    # Case F: blocked — mixed-age presented as single-instant
    q_f = snp.build_asof_query(
        query_id="q-f-single-instant-lie",
        query_mode="at_time",
        sources=["src-alpha", "src-beta"],
        requested_as_of_utc=T3,
        single_instant_claim=True,
    )

    # Case G: blocked — supplied diff disagrees with derived diff
    q_g = snp.build_asof_query(
        query_id="q-g-supplied-diff-lie",
        query_mode="diff_snapshots",
        sources=["src-alpha"],
        diff_source_id="src-alpha",
        diff_from_snapshot_id="snap-a1",
        diff_to_snapshot_id="snap-a2",
        supplied_diff={"added_count": 99, "removed_count": 0, "changed_count": 0, "unchanged_count": 0},
    )

    # Case H: blocked — broken parent chain and fabricated no-change child snapshot
    s_orph = snp.build_snapshot_record(
        source_id="src-alpha", snapshot_id="snap-h-orph", parent_id="snap-missing", created_at_utc=T2, entries=e_a2
    )
    s_dup = snp.build_snapshot_record(
        source_id="src-alpha", snapshot_id="snap-h-dup", parent_id="snap-h-orph", created_at_utc=T3, entries=e_a2
    )
    q_h = snp.build_asof_query(
        query_id="q-h-chain-broken",
        query_mode="at_time",
        sources=["src-alpha"],
        requested_as_of_utc=T3,
    )

    return {
        "schema": "portal_core.snapshot_asof_manifest/1",
        "case_id": "Case-SnapshotAsOf-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #5 snapshot as-of query and before/after diff across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": "run-a-asof-same-instant-with-diff",
                "surface": "portal_hub",
                "snapshots": [s_a1, s_a2, s_b_t2],
                "current_pointers": [p_a, p_b_t2],
                "query": q_a,
                "policy": pol,
            },
            {
                "run_id": "run-b-asof-mixed-age-named",
                "surface": "model_gateway",
                "snapshots": [s_a1, s_a2, s_b_t1],
                "current_pointers": [p_a, p_b_t1],
                "query": q_b,
                "policy": pol,
            },
            {
                "run_id": "run-c-noop-write-no-new-snapshot",
                "surface": "portal_hub",
                "snapshots": [s_a1, s_a2],
                "write_events": [we_c],
                "query": q_c,
                "policy": pol,
            },
            {
                "run_id": "run-d-partial-source-total-mismatch",
                "surface": "portal_hub",
                "snapshots": [s_a1, s_a2, s_b_t2],
                "current_pointers": [p_a, p_b_t2],
                "query": q_d,
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-expired-snapshot",
                "surface": "model_gateway",
                "snapshots": [s_exp, s_cur],
                "current_pointers": [p_e],
                "query": q_e,
                "policy": pol,
            },
            {
                "run_id": "run-f-blocked-mixed-age-single-instant",
                "surface": "policy_compile",
                "snapshots": [s_a1, s_a2, s_b_t1],
                "current_pointers": [p_a, p_b_t1],
                "query": q_f,
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-supplied-diff-mismatch",
                "surface": "policy_compile",
                "snapshots": [s_a1, s_a2],
                "query": q_g,
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-broken-parent-and-nochange-snap",
                "surface": "policy_compile",
                "snapshots": [s_orph, s_dup],
                "query": q_h,
                "policy": pol,
            },
        ],
    }
