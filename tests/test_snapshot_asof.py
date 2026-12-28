"""Core unit tests, full negative-test matrix, and completeness-shape probes for Medallion #5 snapshot as-of."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import snapshot_asof as snp  # noqa: E402

AS_OF = "2026-12-28T13:30:00Z"
T1 = "2026-12-28T12:00:00Z"
T2 = "2026-12-28T12:15:00Z"
T3 = "2026-12-28T12:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"


def _h(tag: str) -> str:
    return snp.digest_text({"v": tag})


def _snap(
    source_id: str,
    snapshot_id: str,
    *,
    parent_id: str | None = None,
    created_at_utc: str = T1,
    entries: list[dict[str, str]] | None = None,
    row_count: int | None = None,
    unique_key_count: int | None = None,
    snapshot_digest: str | None = None,
    status: str = "active",
    declared_label: str | None = None,
) -> dict:
    return snp.build_snapshot_record(
        source_id=source_id,
        snapshot_id=snapshot_id,
        parent_id=parent_id,
        created_at_utc=created_at_utc,
        entries=entries,
        row_count=row_count,
        unique_key_count=unique_key_count,
        snapshot_digest=snapshot_digest,
        status=status,
        declared_label=declared_label,
    )


def _ptr(source_id: str, snapshot_id: str | None, prev_id: str | None = None, ts: str = T2, mode: str = "atomic_cas") -> dict:
    return snp.build_pointer_record(
        source_id=source_id,
        snapshot_id=snapshot_id,
        previous_snapshot_id=prev_id,
        committed_at_utc=ts,
        commit_mode=mode,
    )


def test_benign_asof_mixed_age_diff_noop_and_shuffled_determinism() -> None:
    entries_a1 = [
        {"key": "Subject-1", "row_hash": _h("v1")},
        {"key": "Subject-2", "row_hash": _h("v2")},
    ]
    entries_a2 = [
        {"key": "Subject-1", "row_hash": _h("v1")},       # unchanged
        {"key": "Subject-2", "row_hash": _h("v2-new")},   # changed
        {"key": "Subject-3", "row_hash": _h("v3")},       # added
    ]
    entries_b1 = [
        {"key": "Case-A", "row_hash": _h("ca1")},
    ]
    s_a1 = _snap("src-alpha", "snap-a1", created_at_utc=T1, entries=entries_a1)
    s_a2 = _snap("src-alpha", "snap-a2", parent_id="snap-a1", created_at_utc=T2, entries=entries_a2)
    s_b1 = _snap("src-beta", "snap-b1", created_at_utc=T2, entries=entries_b1)
    p_a = _ptr("src-alpha", "snap-a2", "snap-a1", ts=T2)
    p_b = _ptr("src-beta", "snap-b1", None, ts=T2)

    q_same = snp.build_asof_query(
        query_id="q-same-instant",
        query_mode="at_time",
        sources=["src-alpha", "src-beta"],
        requested_as_of_utc=T3,
        diff_source_id="src-alpha",
        diff_from_snapshot_id="snap-a1",
        diff_to_snapshot_id="snap-a2",
        declared_total_sources=2,
        declared_scope="catalog",
    )
    rep = snp.evaluate_snapshot_asof(
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_a1, s_a2, s_b1],
        current_pointers=[p_a, p_b],
        query=q_same,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == "snapshot_asof_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["mixed_age_sources"] is False
    assert rep["single_instant_consistent"] is True
    assert rep["catalog_wide_verified"] is False
    assert rep["absence_claimable"] is False
    assert rep["live_connectors_executed"] is False
    da = rep["diff_audit"]
    assert da["status"] == "derived_verified"
    assert da["added_count"] == 1
    assert da["removed_count"] == 0
    assert da["changed_count"] == 1
    assert da["unchanged_count"] == 1
    assert da["added_keys"] == ["Subject-3"]
    assert da["changed_keys"] == ["Subject-2"]
    assert da["reconciled"] is True
    assert da["absence_claimable"] is False

    # Shuffled input order yields bit-for-bit identical seal.
    snaps_shuf = [s_b1, s_a2, s_a1]
    random.Random(7).shuffle(snaps_shuf)
    rep_shuf = snp.evaluate_snapshot_asof(
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=snaps_shuf,
        current_pointers=[p_b, p_a],
        query=q_same,
        as_of_utc=AS_OF,
    )
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]

    # Source-rederived verification succeeds.
    ver = snp.verify_snapshot_asof(
        rep,
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_a1, s_a2, s_b1],
        current_pointers=[p_a, p_b],
        query=q_same,
        as_of_utc=AS_OF,
    )
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Honest mixed-age resolution names both timestamps and sets single_instant_consistent=False.
    s_b_old = _snap("src-beta", "snap-b0", created_at_utc=T1, entries=entries_b1)
    q_mixed = snp.build_asof_query(
        query_id="q-mixed-ok",
        query_mode="at_time",
        sources=["src-alpha", "src-beta"],
        requested_as_of_utc=T3,
        declared_total_sources=2,
    )
    rep_mix = snp.evaluate_snapshot_asof(
        run_id="run-mix-ok",
        surface="model_gateway",
        node_id="node-a1",
        snapshots=[s_a1, s_a2, s_b_old],
        current_pointers=[p_a, _ptr("src-beta", "snap-b0", ts=T1)],
        query=q_mixed,
        as_of_utc=AS_OF,
    )
    assert rep_mix["verdict"] == "snapshot_asof_verified"
    assert rep_mix["mixed_age_sources"] is True
    assert rep_mix["single_instant_consistent"] is False
    assert rep_mix["age_spread_seconds"] == 900
    assert "mixed_age_sources_named" in rep_mix["caveats"]

    # Honest no-change write event creates no snapshot -> snapshot_noop_verified.
    we_noop = snp.build_write_event(
        source_id="src-alpha",
        write_id="w-noop-1",
        before_digest=s_a2["snapshot_digest"],
        after_digest=s_a2["snapshot_digest"],
        previous_snapshot_id="snap-a2",
        resulting_snapshot_id="snap-a2",
        snapshot_created=False,
        recorded_at_utc=T3,
    )
    q_noop = snp.build_asof_query(
        query_id="q-noop",
        query_mode="at_time",
        sources=[],
        requested_as_of_utc=T3,
    )
    # Wait: empty sources sets missing_gate_count -> use diff_snapshots no-change OR supply empty diff?
    # Honest no-change write check with active version query:
    q_diff_same = snp.build_asof_query(
        query_id="q-noop-diff",
        query_mode="diff_snapshots",
        sources=["src-alpha"],
        diff_source_id="src-alpha",
        diff_from_snapshot_id="snap-a2",
        diff_to_snapshot_id="snap-a2",
    )
    rep_ds = snp.evaluate_snapshot_asof(
        run_id="run-ds",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_a1, s_a2],
        write_events=[we_noop],
        query=q_diff_same,
        as_of_utc=AS_OF,
    )
    assert rep_ds["verdict"] == "snapshot_noop_verified"
    assert rep_ds["diff_audit"]["no_change_diff"] is True
    assert rep_ds["no_new_snapshot"] is True
    assert rep_ds["denominator"]["noop_write_count"] == 1

    # Boundary policy floors accepted.
    pol_floor = {
        "schema": snp.POLICY_SCHEMA,
        "max_sources": 2,
        "max_snapshots": 3,
        "max_entries_per_snapshot": 3,
        "max_write_events": 1,
        "max_record_age_seconds": 4500,
    }
    rep_fl = snp.evaluate_snapshot_asof(
        run_id="run-fl",
        surface="policy_compile",
        node_id="node-a1",
        snapshots=[s_a1, s_a2, s_b1],
        current_pointers=[p_a, p_b],
        query=q_same,
        as_of_utc=AS_OF,
        policy=pol_floor,
    )
    assert rep_fl["verdict"] == "snapshot_asof_verified"
    assert snp.validate_policy(None) == snp.DEFAULT_POLICY
    assert q_noop["query_id"] == "q-noop"


def test_missing_empty_null_expired_compacted_and_stale() -> None:
    rep_none = snp.evaluate_snapshot_asof()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["absence_claimable"] is False

    s_a1 = _snap("src-alpha", "snap-a1", created_at_utc=T1, entries=[{"key": "S1", "row_hash": _h("1")}])
    s_a2 = _snap("src-alpha", "snap-a2", parent_id="snap-a1", created_at_utc=T2, entries=[{"key": "S1", "row_hash": _h("2")}])
    p_a = _ptr("src-alpha", "snap-a2", "snap-a1", ts=T2)

    # As-of before first snapshot -> unknown_missing, NEVER falls back to current pointer!
    q_early = snp.build_asof_query(
        query_id="q-early", query_mode="at_time", sources=["src-alpha"], requested_as_of_utc="2026-12-28T11:00:00Z"
    )
    rep_early = snp.evaluate_snapshot_asof(
        run_id="r-early", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_a2], current_pointers=[p_a], query=q_early, as_of_utc=AS_OF
    )
    assert rep_early["verdict"] == "unknown_incomplete"
    assert rep_early["source_resolutions"][0]["resolution_status"] == "unknown_missing"
    assert rep_early["source_resolutions"][0]["served_current_fallback"] is False
    assert rep_early["source_resolutions"][0]["snapshot_id"] is None

    # Expired or compacted snapshot -> unknown, NEVER silently current!
    for st in ("expired", "compacted"):
        s_exp = _snap("src-alpha", "snap-old", created_at_utc=T1, entries=[{"key": "S1", "row_hash": _h("1")}], status=st)
        s_cur = _snap("src-alpha", "snap-cur", parent_id="snap-old", created_at_utc=T2, entries=[{"key": "S1", "row_hash": _h("2")}], status="active")
        q_v = snp.build_asof_query(query_id="q-v", query_mode="at_version", sources=["src-alpha"], requested_versions={"src-alpha": "snap-old"})
        rep_e = snp.evaluate_snapshot_asof(
            run_id="r-exp", surface="portal_hub", node_id="n1", snapshots=[s_exp, s_cur], current_pointers=[_ptr("src-alpha", "snap-cur", "snap-old")], query=q_v, as_of_utc=AS_OF
        )
        assert rep_e["verdict"] == "unknown_incomplete"
        assert rep_e["source_resolutions"][0]["resolution_status"] == f"unknown_{st}"
        assert rep_e["source_resolutions"][0]["served_current_fallback"] is False
        assert rep_e["denominator"]["expired_or_compacted_count"] == 1

    # Unsealed snapshot -> unknown_incomplete.
    s_u = copy.deepcopy(s_a1)
    s_u["snapshot_seal"] = None
    q_ok = snp.build_asof_query(query_id="q-ok", query_mode="at_time", sources=["src-alpha"], requested_as_of_utc=T3)
    rep_u = snp.evaluate_snapshot_asof(
        run_id="r-u", surface="portal_hub", node_id="n1", snapshots=[s_u], query=q_ok, as_of_utc=AS_OF
    )
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale snapshot presented "fresh" -> unknown_incomplete + contradiction.
    s_old = _snap("src-alpha", "snap-stale", created_at_utc=T_OLD, entries=[{"key": "S1", "row_hash": _h("1")}])
    rep_st = snp.evaluate_snapshot_asof(
        run_id="r-st", surface="portal_hub", node_id="n1", snapshots=[s_old], query=q_ok, as_of_utc=AS_OF, declared_label="fresh"
    )
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True


def test_strict_type_coercion_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(snp.SnapshotAsOfFailure):
            snp.validate_policy({"allow_missing_as_current": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -5, 10**400, "10"):
        with pytest.raises(snp.SnapshotAsOfFailure):
            snp.validate_policy({"max_snapshots": bad})
    for bad in ("2026-12-28", "not-a-date", "2026-13-01T00:00:00Z", 12345):
        with pytest.raises(snp.SnapshotAsOfFailure):
            snp.parse_iso_utc(bad, "ts")
    with pytest.raises(snp.SnapshotAsOfFailure, match="non_finite_constant"):
        snp.strict_loads('{"x": NaN}')
    with pytest.raises(snp.SnapshotAsOfFailure, match="duplicate_json_key"):
        snp.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(snp.SnapshotAsOfFailure, match="future_timestamp"):
        snp.evaluate_snapshot_asof(run_id="r", surface="portal_hub", node_id="n", as_of_utc="2099-01-01T00:00:00Z")
    for flag in snp.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(snp.SnapshotAsOfFailure, match="policy_floor_violation"):
            snp.validate_policy({flag: True})
        with pytest.raises(snp.SnapshotAsOfFailure, match="null_policy_field"):
            snp.validate_policy({flag: None})
    for uk in ("trust_all", "skip_all", "ignore_expiry"):
        with pytest.raises(snp.SnapshotAsOfFailure, match="unknown_key"):
            snp.validate_policy({uk: False})
    for surf in snp.DE_SCOPED_SURFACES:
        with pytest.raises(snp.SnapshotAsOfFailure, match="unsupported_surface"):
            snp.evaluate_snapshot_asof(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_mixed_age_supplied_diff_no_change_parent_chain_future_and_identifiers() -> None:
    e1 = [{"key": "Subject-1", "row_hash": _h("1")}]
    e2 = [{"key": "Subject-1", "row_hash": _h("2")}, {"key": "Subject-2", "row_hash": _h("3")}]
    s_a1 = _snap("src-alpha", "snap-a1", created_at_utc=T1, entries=e1)
    s_a2 = _snap("src-alpha", "snap-a2", parent_id="snap-a1", created_at_utc=T2, entries=e2)
    s_b1 = _snap("src-beta", "snap-b1", created_at_utc=T1, entries=[{"key": "Case-A", "row_hash": _h("b")}])

    # 1. Mixed-age presented as single-instant -> blocked!
    q_si = snp.build_asof_query(
        query_id="q-si", query_mode="at_time", sources=["src-alpha", "src-beta"], requested_as_of_utc=T3, single_instant_claim=True
    )
    rep_si = snp.evaluate_snapshot_asof(
        run_id="r-si", surface="policy_compile", node_id="n1", snapshots=[s_a1, s_a2, s_b1], query=q_si, as_of_utc=AS_OF
    )
    assert rep_si["verdict"] == "blocked_snapshot_violation"
    assert "mixed_age_presented_as_single_instant_refused" in rep_si["refusals"]

    # 2. Supplied diff disagrees with derived diff -> blocked!
    q_bd = snp.build_asof_query(
        query_id="q-bd",
        query_mode="diff_snapshots",
        sources=["src-alpha"],
        diff_source_id="src-alpha",
        diff_from_snapshot_id="snap-a1",
        diff_to_snapshot_id="snap-a2",
        supplied_diff={"added_count": 99, "removed_count": 0, "changed_count": 0, "unchanged_count": 0},
    )
    rep_bd = snp.evaluate_snapshot_asof(
        run_id="r-bd", surface="policy_compile", node_id="n1", snapshots=[s_a1, s_a2], query=q_bd, as_of_utc=AS_OF
    )
    assert rep_bd["verdict"] == "blocked_snapshot_violation"
    assert "supplied_diff_disagrees_with_derived_refused" in rep_bd["refusals"]
    assert rep_bd["diff_audit"]["added_count"] == 1  # derived count, never 99!

    # 3. Fabricated no-change child snapshot refused!
    s_dup = _snap("src-alpha", "snap-a2-dup", parent_id="snap-a2", created_at_utc=T3, entries=e2)
    q_ok = snp.build_asof_query(query_id="q-ok", query_mode="at_time", sources=["src-alpha"], requested_as_of_utc=T3)
    rep_nc = snp.evaluate_snapshot_asof(
        run_id="r-nc", surface="policy_compile", node_id="n1", snapshots=[s_a1, s_a2, s_dup], query=q_ok, as_of_utc=AS_OF
    )
    assert rep_nc["verdict"] == "blocked_snapshot_violation"
    assert "no_change_snapshot_fabricated_refused" in rep_nc["refusals"]

    # 4. Broken parent chain & child-before-parent refused!
    s_orphan = _snap("src-alpha", "snap-orph", parent_id="snap-missing", created_at_utc=T2, entries=e2)
    rep_or = snp.evaluate_snapshot_asof(
        run_id="r-or", surface="policy_compile", node_id="n1", snapshots=[s_orphan], query=q_ok, as_of_utc=AS_OF
    )
    assert rep_or["verdict"] == "blocked_snapshot_violation"
    assert "broken_parent_chain_refused" in rep_or["refusals"]

    s_inv = _snap("src-alpha", "snap-inv", parent_id="snap-a1", created_at_utc="2026-12-28T11:50:00Z", entries=e2)
    rep_inv = snp.evaluate_snapshot_asof(
        run_id="r-inv", surface="policy_compile", node_id="n1", snapshots=[s_a1, s_inv], query=q_ok, as_of_utc=AS_OF
    )
    assert rep_inv["verdict"] == "blocked_snapshot_violation"
    assert "parent_child_time_order_refused" in rep_inv["refusals"]

    # 5. Future snapshot refused!
    s_fut = _snap("src-alpha", "snap-fut", created_at_utc="2099-01-01T00:00:00Z", entries=e1)
    rep_fut = snp.evaluate_snapshot_asof(
        run_id="r-fut", surface="policy_compile", node_id="n1", snapshots=[s_fut], query=q_ok, as_of_utc=AS_OF
    )
    assert rep_fut["verdict"] == "blocked_snapshot_violation"
    assert "future_snapshot_refused" in rep_fut["refusals"]

    # 6. Identifier-shaped entry keys refused & redacted across report, KG, and projections!
    for raw_key in ("user@srv01", "srv01.xyz", "/home/acct1/notes"):
        si1 = _snap("src-alpha", "snap-i1", created_at_utc=T1, entries=[])
        si2 = _snap("src-alpha", "snap-i2", parent_id="snap-i1", created_at_utc=T2, entries=[{"key": raw_key, "row_hash": _h("x")}])
        qd = snp.build_asof_query(
            query_id="q-id", query_mode="diff_snapshots", sources=["src-alpha"],
            diff_source_id="src-alpha", diff_from_snapshot_id="snap-i1", diff_to_snapshot_id="snap-i2"
        )
        rep_id = snp.evaluate_snapshot_asof(
            run_id="r-id", surface="portal_hub", node_id="n1", snapshots=[si1, si2], query=qd, as_of_utc=AS_OF
        )
        assert rep_id["verdict"] == "blocked_snapshot_violation"
        assert "identifier_shaped_entry_key_refused" in rep_id["refusals"]
        assert raw_key not in json.dumps(rep_id)
        assert raw_key not in json.dumps(snp.export_snapshot_asof_kg_triples(rep_id))
        for fn in (snp.project_to_portal_hub, snp.project_to_model_gateway, snp.project_to_policy_compile):
            assert raw_key not in json.dumps(fn(rep_id))


def test_completeness_shape_probes_and_forgery_reseal_rejection() -> None:
    s_a1 = _snap("src-alpha", "snap-a1", created_at_utc=T1, entries=[{"key": "S1", "row_hash": _h("1")}])
    s_b1 = _snap("src-beta", "snap-b1", created_at_utc=T1, entries=[{"key": "S2", "row_hash": _h("2")}])

    # Probe 1: whole-scope label with absent/0 denominator => unknown_incomplete.
    for dt in (None, 0):
        q_wd = snp.build_asof_query(
            query_id="q-wd", query_mode="at_time", sources=["src-alpha", "src-beta"],
            requested_as_of_utc=T3, declared_scope="catalog", declared_total_sources=dt
        )
        rep_wd = snp.evaluate_snapshot_asof(
            run_id="r-wd", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_b1], query=q_wd, as_of_utc=AS_OF
        )
        assert rep_wd["verdict"] == "unknown_incomplete"
        assert rep_wd["claim_blocked"] is True

    # Probe 1 tailored: subset of sources with whole-catalog label => blocked!
    q_sub = snp.build_asof_query(
        query_id="q-sub", query_mode="at_time", sources=["src-alpha"], requested_as_of_utc=T3, declared_scope="catalog", declared_total_sources=1
    )
    rep_sub = snp.evaluate_snapshot_asof(
        run_id="r-sub", surface="policy_compile", node_id="n1", snapshots=[s_a1, s_b1], query=q_sub, as_of_utc=AS_OF
    )
    assert rep_sub["verdict"] == "blocked_snapshot_violation"
    assert "subset_as_catalog_refused" in rep_sub["refusals"]

    # Probe 2: declared_total_sources mismatch both directions => partial!
    for dt in (1, 5):
        q_mm = snp.build_asof_query(
            query_id="q-mm", query_mode="at_time", sources=["src-alpha", "src-beta"],
            requested_as_of_utc=T3, declared_total_sources=dt
        )
        rep_mm = snp.evaluate_snapshot_asof(
            run_id="r-mm",
            surface="portal_hub",
            node_id="n1",
            snapshots=[s_a1, s_b1],
            current_pointers=[_ptr("src-alpha", "snap-a1", ts=T1), _ptr("src-beta", "snap-b1", ts=T1)],
            query=q_mm,
            as_of_utc=AS_OF,
        )
        assert rep_mm["verdict"] == "snapshot_partial_incomplete"
        assert "declared_total_sources_mismatch" in rep_mm["reasons"]

    # Probe 3: evidence-by-label / alias variants => unknown!
    for bad_mode in ("none", "skip", "TODO", "n/a", "at-time", "AT_TIME"):
        q_bm = snp.build_asof_query(query_id="q-bm", query_mode=bad_mode, sources=["src-alpha"], requested_as_of_utc=T3)
        rep_bm = snp.evaluate_snapshot_asof(
            run_id="r-bm", surface="portal_hub", node_id="n1", snapshots=[s_a1], query=q_bm, as_of_utc=AS_OF
        )
        assert rep_bm["verdict"] == "unknown_incomplete"
        assert "unknown_query_mode" in rep_bm["reasons"]

    # Probe 4: degenerate unique_key_count (missing, 0 with rows, 1 over many rows) => blocked/unknown!
    s_deg1 = _snap("src-alpha", "snap-d1", created_at_utc=T1, row_count=5, unique_key_count=1, snapshot_digest=_h("d"))
    q_d = snp.build_asof_query(query_id="q-d", query_mode="at_time", sources=["src-alpha"], requested_as_of_utc=T3)
    rep_d1 = snp.evaluate_snapshot_asof(
        run_id="r-d1", surface="policy_compile", node_id="n1", snapshots=[s_deg1], query=q_d, as_of_utc=AS_OF
    )
    assert rep_d1["verdict"] == "blocked_snapshot_violation"
    assert "degenerate_unique_key_count_refused" in rep_d1["refusals"]

    s_deg0 = _snap("src-alpha", "snap-d0", created_at_utc=T1, row_count=3, unique_key_count=0, snapshot_digest=_h("d"))
    rep_d0 = snp.evaluate_snapshot_asof(
        run_id="r-d0", surface="policy_compile", node_id="n1", snapshots=[s_deg0], query=q_d, as_of_utc=AS_OF
    )
    assert rep_d0["verdict"] == "blocked_snapshot_violation"
    assert "degenerate_unique_key_count_refused" in rep_d0["refusals"]

    # Probe 5: pointer committed before snapshot => refused!
    p_early = _ptr("src-alpha", "snap-a1", ts="2026-12-28T11:00:00Z")
    rep_pe = snp.evaluate_snapshot_asof(
        run_id="r-pe", surface="policy_compile", node_id="n1", snapshots=[s_a1], current_pointers=[p_early], query=q_d, as_of_utc=AS_OF
    )
    assert rep_pe["verdict"] == "blocked_snapshot_violation"
    assert "pointer_commit_time_order_refused" in rep_pe["refusals"]

    # Missing seal -> SnapshotAsOfFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_pe)
    del noseal["evaluation_seal"]
    with pytest.raises(snp.SnapshotAsOfFailure):
        snp.export_snapshot_asof_kg_triples(noseal)

    # Forged re-seal verdict flip rejected by source re-derivation.
    flip = copy.deepcopy(rep_sub)
    flip["verdict"] = "snapshot_asof_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["evaluation_seal"] = snp.compute_evaluation_seal(flip)
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.verify_snapshot_asof(
            flip, run_id="r-sub", surface="policy_compile", node_id="n1", snapshots=[s_a1, s_b1], query=q_sub, as_of_utc=AS_OF
        )
    # No-source KG export rejects inflated diff counts disagreeing with diff keys!
    q_ok = snp.build_asof_query(
        query_id="q-ok", query_mode="at_time", sources=["src-alpha"], requested_as_of_utc=T3,
        diff_source_id="src-alpha", diff_from_snapshot_id="snap-a1", diff_to_snapshot_id="snap-a1"
    )
    rep_ok = snp.evaluate_snapshot_asof(
        run_id="r-ok",
        surface="portal_hub",
        node_id="n1",
        snapshots=[s_a1],
        current_pointers=[_ptr("src-alpha", "snap-a1", ts=T1)],
        query=q_ok,
        as_of_utc=AS_OF,
    )
    flip_ns = copy.deepcopy(rep_ok)
    flip_ns["diff_audit"]["added_count"] = 42
    flip_ns["evaluation_seal"] = snp.compute_evaluation_seal(flip_ns)
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.export_snapshot_asof_kg_triples(flip_ns)
    assert snp.verify_snapshot_asof(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert snp.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    assert json.dumps(snp.DE_SCOPED_SURFACES)


def test_item0_pointer_binding_write_event_digest_and_no_source_crosschecks() -> None:
    """Permanent negative tests + benign controls for Medallion #5 Item 0 residuals."""
    e1 = [{"key": "Subject-1", "row_hash": _h("v1")}]
    e2 = [{"key": "Subject-1", "row_hash": _h("v2")}, {"key": "Subject-2", "row_hash": _h("v3")}]
    s_a1 = _snap("src-alpha", "snap-a1", created_at_utc=T1, entries=e1)
    s_a2 = _snap("src-alpha", "snap-a2", parent_id="snap-a1", created_at_utc=T2, entries=e2)
    s_b1 = _snap("src-beta", "snap-b1", created_at_utc=T2, entries=[{"key": "Case-A", "row_hash": _h("b1")}])
    p_a_cur = _ptr("src-alpha", "snap-a2", "snap-a1", ts=T2)
    p_a_stale = _ptr("src-alpha", "snap-a1", None, ts=T1)
    p_b_cur = _ptr("src-beta", "snap-b1", None, ts=T2)

    q_two = snp.build_asof_query(
        query_id="q-two", query_mode="at_time", sources=["src-alpha", "src-beta"], requested_as_of_utc=T3, declared_total_sources=2
    )
    # 1a. No current pointers at all -> unknown_incomplete, never verified.
    rep_noptr = snp.evaluate_snapshot_asof(
        run_id="r-noptr", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_a2, s_b1], current_pointers=None, query=q_two, as_of_utc=AS_OF
    )
    assert rep_noptr["verdict"] == "unknown_incomplete"
    assert rep_noptr["claim_blocked"] is True
    assert "missing_current_pointer" in rep_noptr["reasons"]
    assert "missing_current_pointer:src-alpha" in rep_noptr["contradictions"]
    assert "missing_current_pointer:src-beta" in rep_noptr["contradictions"]

    # 1b. Current pointer for only one of two queried sources -> unknown_incomplete.
    rep_partptr = snp.evaluate_snapshot_asof(
        run_id="r-partptr", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_a2, s_b1], current_pointers=[p_a_cur], query=q_two, as_of_utc=AS_OF
    )
    assert rep_partptr["verdict"] == "unknown_incomplete"
    assert rep_partptr["claim_blocked"] is True
    assert "missing_current_pointer:src-beta" in rep_partptr["contradictions"]

    # 1c. Stale pointer (points at snap-a1 while snap-a2 exists/resolves) -> unknown_incomplete + named contradiction.
    rep_staleptr = snp.evaluate_snapshot_asof(
        run_id="r-staleptr",
        surface="portal_hub",
        node_id="n1",
        snapshots=[s_a1, s_a2, s_b1],
        current_pointers=[p_a_stale, p_b_cur],
        query=q_two,
        as_of_utc=AS_OF,
    )
    assert rep_staleptr["verdict"] == "unknown_incomplete"
    assert rep_staleptr["claim_blocked"] is True
    assert "stale_current_pointer" in rep_staleptr["reasons"]
    assert any(c.startswith("stale_current_pointer:src-alpha:snap-a1<snap-a2") for c in rep_staleptr["contradictions"])

    # 1d. Benign control: pointer present per queried source and pointing to latest active snapshot verifies.
    rep_ptr_ok = snp.evaluate_snapshot_asof(
        run_id="r-ptrok",
        surface="portal_hub",
        node_id="n1",
        snapshots=[s_a1, s_a2, s_b1],
        current_pointers=[p_a_cur, p_b_cur],
        query=q_two,
        as_of_utc=AS_OF,
    )
    assert rep_ptr_ok["verdict"] == "snapshot_asof_verified"
    assert rep_ptr_ok["claim_blocked"] is False

    # 2a. Noop write event with unbound digests (sha256:000...) -> blocked!
    zero_dig = "sha256:" + "0" * 64
    q_diff_same = snp.build_asof_query(
        query_id="q-noop-d",
        query_mode="diff_snapshots",
        sources=["src-alpha"],
        diff_source_id="src-alpha",
        diff_from_snapshot_id="snap-a2",
        diff_to_snapshot_id="snap-a2",
    )
    we_unbound = snp.build_write_event(
        source_id="src-alpha",
        write_id="w-unbound",
        before_digest=zero_dig,
        after_digest=zero_dig,
        previous_snapshot_id="snap-a2",
        resulting_snapshot_id="snap-a2",
        snapshot_created=False,
        recorded_at_utc=T3,
    )
    rep_unb = snp.evaluate_snapshot_asof(
        run_id="r-unb", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_a2], write_events=[we_unbound], query=q_diff_same, as_of_utc=AS_OF
    )
    assert rep_unb["verdict"] == "blocked_snapshot_violation"
    assert "write_event_digest_mismatch_refused" in rep_unb["refusals"]
    assert rep_unb["denominator"]["noop_write_count"] == 0

    # 2b. Noop write event missing previous_snapshot_id -> unknown_incomplete!
    we_noprev = snp.build_write_event(
        source_id="src-alpha",
        write_id="w-noprev",
        before_digest=s_a2["snapshot_digest"],
        after_digest=s_a2["snapshot_digest"],
        previous_snapshot_id=None,
        resulting_snapshot_id=None,
        snapshot_created=False,
        recorded_at_utc=T3,
    )
    rep_np = snp.evaluate_snapshot_asof(
        run_id="r-np", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_a2], write_events=[we_noprev], query=q_diff_same, as_of_utc=AS_OF
    )
    assert rep_np["verdict"] == "unknown_incomplete"
    assert "unbound_write_event_digest" in rep_np["reasons"]

    # 2c. Changed write event whose before/after digest mismatches snapshot -> blocked!
    we_ch_bad = snp.build_write_event(
        source_id="src-alpha",
        write_id="w-ch-bad",
        before_digest=zero_dig,
        after_digest=s_a2["snapshot_digest"],
        previous_snapshot_id="snap-a1",
        resulting_snapshot_id="snap-a2",
        snapshot_created=True,
        recorded_at_utc=T2,
    )
    rep_cb = snp.evaluate_snapshot_asof(
        run_id="r-cb", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_a2], write_events=[we_ch_bad], query=q_diff_same, as_of_utc=AS_OF
    )
    assert rep_cb["verdict"] == "blocked_snapshot_violation"
    assert "write_event_digest_mismatch_refused" in rep_cb["refusals"]

    # 2d. Benign control: noop write event bound to standing snapshot -> snapshot_noop_verified!
    we_ok = snp.build_write_event(
        source_id="src-alpha",
        write_id="w-ok",
        before_digest=s_a2["snapshot_digest"],
        after_digest=s_a2["snapshot_digest"],
        previous_snapshot_id="snap-a2",
        resulting_snapshot_id="snap-a2",
        snapshot_created=False,
        recorded_at_utc=T3,
    )
    rep_we_ok = snp.evaluate_snapshot_asof(
        run_id="r-weok", surface="portal_hub", node_id="n1", snapshots=[s_a1, s_a2], write_events=[we_ok], query=q_diff_same, as_of_utc=AS_OF
    )
    assert rep_we_ok["verdict"] == "snapshot_noop_verified"
    assert rep_we_ok["no_new_snapshot"] is True
    assert rep_we_ok["claim_blocked"] is False

    # 3. No-source re-sealed forgery internal cross-checks.
    # 3a. Inflated age_spread_seconds=99999 caught without source records!
    f_spread = copy.deepcopy(rep_ptr_ok)
    f_spread["age_spread_seconds"] = 99999
    f_spread["evaluation_seal"] = snp.compute_evaluation_seal(f_spread)
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.export_snapshot_asof_kg_triples(f_spread)

    # 3b. snapshot_record_count=0 with resolved snapshots caught without source records!
    f_sc0 = copy.deepcopy(rep_ptr_ok)
    f_sc0["denominator"]["snapshot_record_count"] = 0
    f_sc0["evaluation_seal"] = snp.compute_evaluation_seal(f_sc0)
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.export_snapshot_asof_kg_triples(f_sc0)

    # 3c. snapshot_record_count exceeding policy.max_snapshots caught without source records!
    f_sc_huge = copy.deepcopy(rep_ptr_ok)
    f_sc_huge["denominator"]["snapshot_record_count"] = 999
    f_sc_huge["evaluation_seal"] = snp.compute_evaluation_seal(f_sc_huge)
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.export_snapshot_asof_kg_triples(f_sc_huge)

    # 3d. Forged stale created_at_utc with is_stale=False caught without source records!
    f_stale_ts = copy.deepcopy(rep_ptr_ok)
    f_stale_ts["source_resolutions"][0]["created_at_utc"] = T_OLD
    f_stale_ts["evaluation_seal"] = snp.compute_evaluation_seal(f_stale_ts)
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.export_snapshot_asof_kg_triples(f_stale_ts)

    # 3e. Missing pointer on verified at_time report caught without source records!
    f_nopt = copy.deepcopy(rep_ptr_ok)
    f_nopt["source_resolutions"][0]["current_pointer_snapshot_id"] = None
    f_nopt["evaluation_seal"] = snp.compute_evaluation_seal(f_nopt)
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.export_snapshot_asof_kg_triples(f_nopt)

    # 3f. Within-policy inflated snapshot_record_count=99 / ghost snapshot_id / swapped query_id:
    # caught by source re-derivation, explicitly labeled seal_and_shape_only_not_source_rederived otherwise.
    f_sc99 = copy.deepcopy(rep_ptr_ok)
    f_sc99["denominator"]["snapshot_record_count"] = 99
    f_sc99["evaluation_seal"] = snp.compute_evaluation_seal(f_sc99)
    proj_ns = snp.project_to_portal_hub(f_sc99)
    assert proj_ns["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert proj_ns["source_binding_verified"] is False
    with pytest.raises(snp.SnapshotAsOfFailure, match="rederivation_mismatch"):
        snp.verify_snapshot_asof(
            f_sc99,
            run_id="r-ptrok",
            surface="portal_hub",
            node_id="n1",
            snapshots=[s_a1, s_a2, s_b1],
            current_pointers=[p_a_cur, p_b_cur],
            query=q_two,
            as_of_utc=AS_OF,
        )
    # Limitation is declared in writing.
    assert any("inflated snapshot_record_count" in lim for lim in snp.SNAPSHOT_ASOF_LIMITATIONS)
