"""Core unit tests & full negative-test matrix for Medallion #2 streamhouse union."""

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

from _compose import streamhouse_union as shu  # noqa: E402

AS_OF = "2026-12-28T12:00:00Z"
T_LIVE = "2026-12-28T11:58:00Z"
T_LAND = "2026-12-28T11:57:00Z"
T_OLD = "2026-12-27T00:00:00Z"

DIG_A = shu.digest_payload({"case": "Case-A", "status": "open"})
DIG_B = shu.digest_payload({"case": "Case-B", "status": "closed"})
DIG_C = shu.digest_payload({"case": "Case-C", "status": "pending"})
DIG_BAD = shu.digest_payload({"case": "Case-A", "status": "tampered"})


def _snap(
    snapshot_id: str,
    lane: str,
    *,
    source_id: str = "src-stream-1",
    key_range_id: str = "kr-01",
    observed_at_utc: str | None = T_LIVE,
    head_offset: int | None = 10,
    retention_floor_offset: int | None = 0,
    retention_expired: bool = False,
    historical_record: bool = False,
    declared_row_count: int | None = None,
    declared_label: str | None = None,
    max_lag_seconds: int | None = None,
    max_offset_lag: int | None = None,
) -> dict:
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
        max_lag_seconds=max_lag_seconds,
        max_offset_lag=max_offset_lag,
    )


def _row(
    row_id: str,
    snap_seal: str,
    lane: str,
    business_key: str,
    event_id: str,
    *,
    source_id: str = "src-stream-1",
    key_range_id: str = "kr-01",
    offset: int | None = 1,
    payload_digest: str | None = DIG_A,
    event_time_utc: str | None = T_LIVE,
    declared_label: str | None = None,
) -> dict:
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
        declared_label=declared_label,
    )


def _healthy_inputs():
    s_lv = _snap("snap-lv-1", "live", observed_at_utc=T_LIVE, head_offset=10, retention_floor_offset=0)
    s_ln = _snap("snap-ln-1", "landed", observed_at_utc=T_LAND, head_offset=10, retention_floor_offset=0)
    rows = [
        _row("r-lv-1", s_lv["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
        _row("r-lv-2", s_lv["snapshot_seal"], "live", "Subject-2", "ev-2", offset=2, payload_digest=DIG_B),
        _row("r-ln-1", s_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A, event_time_utc=T_LAND),
        _row("r-ln-2", s_ln["snapshot_seal"], "landed", "Subject-2", "ev-2", offset=2, payload_digest=DIG_B, event_time_utc=T_LAND),
    ]
    return [s_lv, s_ln], rows


def test_benign_complete_overlap_dedup_shuffled_determinism_and_floors() -> None:
    snaps, rows = _healthy_inputs()
    r1 = shu.evaluate_streamhouse_union(
        run_id="run-ok-1", surface="portal_hub", node_id="node-a1", snapshots=snaps, rows=rows, as_of_utc=AS_OF
    )
    assert r1["verdict"] == "streamhouse_complete_verified"
    assert r1["claim_blocked"] is False
    assert r1["partial"] is False
    assert r1["absence_claimable"] is False
    assert r1["fleet_wide_verified"] is False
    assert r1["live_connectors_executed"] is False
    assert r1["freshness_audits"][0]["status"] == "in_lakehouse"
    # Overlap rows counted ONCE in union! |live|=2, |landed|=2, |overlap|=2 => |union|=2.
    d = r1["denominator"]
    assert d["live_row_count"] == 2
    assert d["landed_row_count"] == 2
    assert d["overlap_row_count"] == 2
    assert d["union_row_count"] == 2
    assert all(ur["provenance"] == "both" and ur["absence_claimable"] is False for ur in r1["union_rows"])

    # Shuffling snapshots and rows yields identical evaluation & seal.
    rng = random.Random(17)
    sn_shuf = list(snaps)
    rw_shuf = list(rows)
    rng.shuffle(sn_shuf)
    rng.shuffle(rw_shuf)
    r2 = shu.evaluate_streamhouse_union(
        run_id="run-ok-1", surface="portal_hub", node_id="node-a1", snapshots=sn_shuf, rows=rw_shuf, as_of_utc=AS_OF
    )
    assert r2["evaluation_seal"] == r1["evaluation_seal"]

    # Source-rederived verification succeeds.
    v = shu.verify_streamhouse_union(
        r1, run_id="run-ok-1", surface="portal_hub", node_id="node-a1", snapshots=snaps, rows=rows, as_of_utc=AS_OF
    )
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    assert v["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    pol_floor = {
        "schema": shu.POLICY_SCHEMA,
        "max_sources": 1,
        "max_rows_per_lane": 2,
        "max_total_rows": 2,
        "max_gap_keys_enumerated": 1,
        "max_lag_seconds": 60,
        "max_offset_lag": 1,
        "max_snapshot_age_seconds": 180,
    }
    r_floor = shu.evaluate_streamhouse_union(
        run_id="run-fl", surface="policy_compile", node_id="node-a1", snapshots=snaps, rows=rows, as_of_utc=AS_OF, policy=pol_floor
    )
    assert r_floor["verdict"] == "streamhouse_complete_verified"
    assert shu.validate_policy(None) == shu.DEFAULT_POLICY


def test_missing_empty_null_at_every_level_never_fabricates_pass() -> None:
    r_empty = shu.evaluate_streamhouse_union()
    assert r_empty["verdict"] == "unknown_incomplete"
    assert r_empty["claim_blocked"] is True
    assert r_empty["partial"] is True
    assert r_empty["absence_claimable"] is False

    r_cols = shu.evaluate_streamhouse_union(
        run_id="r-cols", surface="portal_hub", node_id="node-a1", snapshots=[], rows=[], as_of_utc=AS_OF
    )
    assert r_cols["verdict"] == "unknown_incomplete"
    assert r_cols["claim_blocked"] is True

    # Unknown head_offset NEVER reads caught-up / in_lakehouse.
    s_lv = _snap("s-lv-u", "live", head_offset=None)
    s_ln = _snap("s-ln-u", "landed", head_offset=None)
    r_u = shu.evaluate_streamhouse_union(
        run_id="r-unk-off", surface="portal_hub", node_id="node-a1", snapshots=[s_lv, s_ln], rows=[], as_of_utc=AS_OF
    )
    assert r_u["verdict"] == "unknown_incomplete"
    assert r_u["freshness_audits"][0]["status"] == "unknown"
    assert r_u["freshness_audits"][0]["gap_status"] == "unknown"
    assert r_u["denominator"]["unknown_offset_count"] == 2
    assert r_u["absence_claimable"] is False


@pytest.mark.parametrize("bad_bool", ["false", "true", 0, 1, None, []])
def test_type_coercion_strict_bools_rejected(bad_bool) -> None:
    with pytest.raises(shu.StreamhouseUnionFailure):
        shu.validate_policy({"trust_label": bad_bool})
    with pytest.raises(shu.StreamhouseUnionFailure):
        _snap("s-b", "live", retention_expired=bad_bool)


@pytest.mark.parametrize("bad_int", [True, False, 1.5, float("nan"), float("inf"), float("-inf"), 0, -5, 10**400, "10"])
def test_type_coercion_strict_bounds_rejected(bad_int) -> None:
    with pytest.raises(shu.StreamhouseUnionFailure):
        shu.validate_policy({"max_lag_seconds": bad_int})
    with pytest.raises(shu.StreamhouseUnionFailure):
        shu.validate_policy({"max_offset_lag": bad_int})
    with pytest.raises(shu.StreamhouseUnionFailure):
        shu.validate_policy({"max_rows_per_lane": bad_int})


def test_strict_loads_and_timestamp_id_validation() -> None:
    with pytest.raises(shu.StreamhouseUnionFailure, match="duplicate_json_key"):
        shu.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(shu.StreamhouseUnionFailure, match="non_finite_json"):
        shu.strict_loads('{"x": NaN}')
    with pytest.raises(shu.StreamhouseUnionFailure, match="non_finite_json"):
        shu.strict_loads('{"x": Infinity}')
    assert math.isfinite(1.0)
    for bad_ts in (12345, "2026-12-28", "not-a-date", "2026-12-28T12:00:00+00:00", "2026-02-30T12:00:00Z"):
        with pytest.raises(shu.StreamhouseUnionFailure):
            _snap("s-ts", "live", observed_at_utc=bad_ts)
    with pytest.raises(shu.StreamhouseUnionFailure):
        _snap("bad id spaces", "live")


@pytest.mark.parametrize("label", ["live", "gold", "exactly_once", "complete", "fresh"])
def test_label_trust_contradictions_named_shape_governs(label: str) -> None:
    s_lv = _snap("s-lv-lbl", "live", head_offset=10, declared_label=label, retention_expired=True)
    s_ln = _snap("s-ln-lbl", "landed", head_offset=5, declared_label=label)
    rep = shu.evaluate_streamhouse_union(
        run_id="r-lbl",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_lv, s_ln],
        rows=[],
        as_of_utc=AS_OF,
        declared_label=label,
    )
    assert rep["verdict"] == "unknown_incomplete"
    assert rep["label_contradicts_shape"] is True
    assert rep["contradictions"]
    assert rep["absence_claimable"] is False


def test_tailored_abuse_only_live_expired_conflict_count_match_future_offset_and_lag() -> None:
    # 1. Only-live gap is NEVER hidden in total; overlap counted once.
    s_lv = _snap("lv-1", "live", head_offset=12)
    s_ln = _snap("ln-1", "landed", head_offset=10)
    rows = [
        _row("r1", s_lv["snapshot_seal"], "live", "Subject-1", "ev-1", offset=10, payload_digest=DIG_A),
        _row("r2", s_lv["snapshot_seal"], "live", "Subject-2", "ev-2", offset=11, payload_digest=DIG_B),
        _row("r3", s_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=10, payload_digest=DIG_A),
    ]
    rep_ol = shu.evaluate_streamhouse_union(
        run_id="r-ol", surface="portal_hub", node_id="node-a1", snapshots=[s_lv, s_ln], rows=rows, as_of_utc=AS_OF
    )
    assert rep_ol["verdict"] == "streamhouse_partial_incomplete"
    assert rep_ol["freshness_audits"][0]["status"] == "only_live"
    assert rep_ol["freshness_audits"][0]["gap_keys"] == ["Subject-2:ev-2"]
    assert rep_ol["denominator"]["overlap_row_count"] == 1
    assert rep_ol["denominator"]["union_row_count"] == 2
    assert rep_ol["denominator"]["only_live_key_count"] == 1

    # 2. Retention expired => gap unknown, landed copy labelled historical record, absence never claimable.
    s_lv_exp = _snap("lv-exp", "live", head_offset=100, retention_floor_offset=50)
    s_ln_exp = _snap("ln-exp", "landed", head_offset=40)
    r_exp = shu.evaluate_streamhouse_union(
        run_id="r-exp", surface="portal_hub", node_id="node-a1", snapshots=[s_lv_exp, s_ln_exp], rows=[], as_of_utc=AS_OF
    )
    assert r_exp["verdict"] == "unknown_incomplete"
    fa_exp = r_exp["freshness_audits"][0]
    assert fa_exp["retention_expired"] is True
    assert fa_exp["gap_status"] == "unknown"
    assert fa_exp["status"] == "unknown"
    assert fa_exp["landed_is_historical_record"] is True
    assert fa_exp["absence_claimable"] is False

    # 3. Same-key conflict surfaced, NEVER silently last-wins.
    s_lv_c = _snap("lv-c", "live", head_offset=5)
    s_ln_c = _snap("ln-c", "landed", head_offset=5)
    rows_c = [
        _row("rc-lv", s_lv_c["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
        _row("rc-ln", s_ln_c["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=1, payload_digest=DIG_BAD),
    ]
    r_cf = shu.evaluate_streamhouse_union(
        run_id="r-cf", surface="portal_hub", node_id="node-a1", snapshots=[s_lv_c, s_ln_c], rows=rows_c, as_of_utc=AS_OF
    )
    assert r_cf["verdict"] == "blocked_streamhouse_violation"
    assert "conflicting_payload_refused" in r_cf["refusals"]
    assert r_cf["denominator"]["conflict_count"] == 1
    assert r_cf["conflicts"][0]["resolution"] == "surfaced_not_last_wins"
    assert r_cf["union_rows"][0]["conflict"] is True

    # 4. Count-match with different keys NEVER reads fresh!
    rows_cm = [
        _row("cm-lv", s_lv_c["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
        _row("cm-ln", s_ln_c["snapshot_seal"], "landed", "Subject-9", "ev-9", offset=1, payload_digest=DIG_C),
    ]
    r_cm = shu.evaluate_streamhouse_union(
        run_id="r-cm", surface="portal_hub", node_id="node-a1", snapshots=[s_lv_c, s_ln_c], rows=rows_cm, as_of_utc=AS_OF
    )
    assert r_cm["verdict"] == "unknown_incomplete"
    assert r_cm["freshness_audits"][0]["count_match_different_keys"] is True
    assert r_cm["denominator"]["count_match_different_keys_count"] == 1

    # 5. Future offset refused.
    rows_fo = [_row("fo-1", s_lv_c["snapshot_seal"], "live", "Subject-1", "ev-1", offset=999, payload_digest=DIG_A)]
    r_fo = shu.evaluate_streamhouse_union(
        run_id="r-fo", surface="portal_hub", node_id="node-a1", snapshots=[s_lv_c, s_ln_c], rows=rows_fo, as_of_utc=AS_OF
    )
    assert r_fo["verdict"] == "blocked_streamhouse_violation"
    assert "future_offset_refused" in r_fo["refusals"]
    assert r_fo["denominator"]["future_offset_count"] == 1

    # 6. Lag bound exceeded => stale even if counts match!
    s_lv_lag = _snap("lv-lag", "live", observed_at_utc=T_LIVE, head_offset=200)
    s_ln_lag = _snap("ln-lag", "landed", observed_at_utc=T_LAND, head_offset=10)
    rows_lag = [
        _row("lg-lv", s_lv_lag["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
        _row("lg-ln", s_ln_lag["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
    ]
    r_lag = shu.evaluate_streamhouse_union(
        run_id="r-lag", surface="portal_hub", node_id="node-a1", snapshots=[s_lv_lag, s_ln_lag], rows=rows_lag, as_of_utc=AS_OF
    )
    assert r_lag["verdict"] == "streamhouse_partial_incomplete"
    assert r_lag["is_stale"] is True
    assert r_lag["freshness_audits"][0]["lag_exceeded"] is True

    # 7. Supplied count mismatch refused.
    s_lv_badc = _snap("lv-badc", "live", head_offset=5, declared_row_count=99)
    rows_bc = [_row("bc-lv", s_lv_badc["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A)]
    r_bc = shu.evaluate_streamhouse_union(
        run_id="r-bc", surface="portal_hub", node_id="node-a1", snapshots=[s_lv_badc, s_ln_c], rows=rows_bc, as_of_utc=AS_OF
    )
    assert r_bc["verdict"] == "blocked_streamhouse_violation"
    assert "supplied_count_disagrees_with_rows" in r_bc["refusals"]


def test_denominator_abuse_duplicates_and_subset_wide_scope() -> None:
    snaps, rows = _healthy_inputs()
    # Exact duplicate rows & snapshots stay visible in denominator and block complete.
    r_dup = shu.evaluate_streamhouse_union(
        run_id="r-dup",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[snaps[0], snaps[0], snaps[1]],
        rows=[rows[0], rows[0], rows[1], rows[2], rows[3]],
        as_of_utc=AS_OF,
    )
    assert r_dup["verdict"] == "unknown_incomplete"
    assert r_dup["denominator"]["duplicate_row_count"] == 1
    assert r_dup["denominator"]["duplicate_snapshot_count"] == 1
    assert r_dup["denominator"]["union_row_count"] == 2

    # Subset presented as whole / -wide scope blocked using shared Item 0 classifier.
    for sc in ("all_sources", "fleet-wide", "catalogwide", "hubwide"):
        r_sub = shu.evaluate_streamhouse_union(
            run_id="r-sub",
            surface="portal_hub",
            node_id="node-a1",
            snapshots=snaps,
            rows=rows,
            as_of_utc=AS_OF,
            declared_total_sources=3,
            declared_scope=sc,
        )
        assert r_sub["verdict"] == "blocked_streamhouse_violation"
        assert "subset_presented_as_all_sources" in r_sub["contradictions"]


def test_forgery_reseal_flip_cross_lane_replay_and_missing_seal_rejected() -> None:
    snaps, rows = _healthy_inputs()
    r_ok = shu.evaluate_streamhouse_union(
        run_id="r-ok", surface="portal_hub", node_id="node-a1", snapshots=snaps, rows=rows, as_of_utc=AS_OF
    )

    # Missing seal -> StreamhouseUnionFailure (never raw KeyError!).
    r_noseal = copy.deepcopy(r_ok)
    del r_noseal["evaluation_seal"]
    with pytest.raises(shu.StreamhouseUnionFailure):
        shu.export_streamhouse_union_kg_triples(r_noseal)

    # Post-seal edits rejected on verify, KG export, and every projection.
    mutations = [
        lambda r: r.update({"verdict": "streamhouse_partial_incomplete"}),
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r["denominator"].update({"overlap_row_count": 0}),
        lambda r: r["denominator"].update({"union_row_count": 99}),
    ]
    for mut in mutations:
        forged = copy.deepcopy(r_ok)
        mut(forged)
        for fn in (
            shu.verify_streamhouse_union,
            shu.export_streamhouse_union_kg_triples,
            shu.project_to_portal_hub,
            shu.project_to_model_gateway,
            shu.project_to_policy_compile,
        ):
            with pytest.raises(shu.StreamhouseUnionFailure):
                fn(forged)

    # Cross-surface replay rejected.
    with pytest.raises(shu.StreamhouseUnionFailure, match="replay_mismatch"):
        shu.verify_streamhouse_union(r_ok, surface="model_gateway")

    # Cross-lane seal prefix mismatch rejected.
    bad_row = copy.deepcopy(rows[0])
    bad_row["lane"] = "landed"
    with pytest.raises(shu.StreamhouseUnionFailure, match="invalid_row_seal"):
        shu.evaluate_streamhouse_union(
            run_id="r-xl", surface="portal_hub", node_id="node-a1", snapshots=snaps, rows=[bad_row], as_of_utc=AS_OF
        )

    # Consistent re-seal flipping partial -> complete rejected by source re-derivation.
    s_lv = _snap("lv-f", "live", head_offset=12)
    s_ln = _snap("ln-f", "landed", head_offset=10)
    rw = [_row("rf1", s_lv["snapshot_seal"], "live", "Subject-1", "ev-1", offset=11, payload_digest=DIG_A)]
    r_part = shu.evaluate_streamhouse_union(
        run_id="r-flip", surface="portal_hub", node_id="node-a1", snapshots=[s_lv, s_ln], rows=rw, as_of_utc=AS_OF
    )
    flip = copy.deepcopy(r_part)
    flip["verdict"] = "streamhouse_complete_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["reasons"] = []
    flip["freshness_audits"][0]["status"] = "in_lakehouse"
    flip["freshness_audits"][0]["only_live_count"] = 0
    flip["freshness_audits"][0]["gap_key_count"] = 0
    flip["freshness_audits"][0]["gap_keys"] = []
    flip["freshness_audits"][0]["landed_row_count"] = 1
    flip["freshness_audits"][0]["overlap_row_count"] = 1
    flip["union_rows"][0]["provenance"] = "both"
    flip["denominator"]["in_lakehouse_range_count"] = 1
    flip["denominator"]["only_live_range_count"] = 0
    flip["denominator"]["only_live_key_count"] = 0
    flip["denominator"]["gap_key_count"] = 0
    flip["denominator"]["landed_row_count"] = 1
    flip["denominator"]["overlap_row_count"] = 1
    flip["evaluation_seal"] = shu.compute_evaluation_seal(flip)
    with pytest.raises(shu.StreamhouseUnionFailure, match="rederivation_mismatch"):
        shu.verify_streamhouse_union(
            flip, run_id="r-flip", surface="portal_hub", node_id="node-a1", snapshots=[s_lv, s_ln], rows=rw, as_of_utc=AS_OF
        )
    with pytest.raises(shu.StreamhouseUnionFailure, match="rederivation_mismatch"):
        shu.export_streamhouse_union_kg_triples(
            flip,
            verify_source={"run_id": "r-flip", "surface": "portal_hub", "node_id": "node-a1", "snapshots": [s_lv, s_ln], "rows": rw, "as_of_utc": AS_OF},
        )

    # No-source verify and projections honestly labeled seal-only.
    v_ns = shu.verify_streamhouse_union(r_ok)
    assert v_ns["verified"] is False
    assert v_ns["verification_mode"] == "unverifiable_no_source_records"
    for fn in (shu.project_to_portal_hub, shu.project_to_model_gateway, shu.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False
        assert p["absence_claimable"] is False


def test_policy_flip_unknown_keys_and_descoped_surfaces_block() -> None:
    for flag in shu.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(shu.StreamhouseUnionFailure, match="policy_floor_violation"):
            shu.validate_policy({flag: True})
    for bad_key in ("skip_all", "trust_sources", "allow_everything"):
        with pytest.raises(shu.StreamhouseUnionFailure, match="unknown_key"):
            shu.validate_policy({bad_key: False})

    snaps, rows = _healthy_inputs()
    with pytest.raises(shu.StreamhouseUnionFailure, match="unknown_key"):
        shu.evaluate_streamhouse_union(
            run_id="r", surface="portal_hub", node_id="n", snapshots=[dict(snaps[0], extra=1)], rows=rows, as_of_utc=AS_OF
        )
    with pytest.raises(shu.StreamhouseUnionFailure, match="unknown_key"):
        shu.evaluate_streamhouse_union(
            run_id="r", surface="portal_hub", node_id="n", snapshots=snaps, rows=[dict(rows[0], extra=1)], as_of_utc=AS_OF
        )
    for surf in shu.DE_SCOPED_SURFACES:
        with pytest.raises(shu.StreamhouseUnionFailure, match="unsupported_surface"):
            shu.evaluate_streamhouse_union(
                run_id="r", surface=surf, node_id="n", snapshots=snaps, rows=rows, as_of_utc=AS_OF
            )

    assert json.dumps(shu.DE_SCOPED_SURFACES)


def test_item0_declared_total_subset_without_whole_scope_and_benign_controls() -> None:
    snaps, rows = _healthy_inputs()

    # Residual 1: declared_total_sources > len(all_sources) MUST read partial with claim_blocked,
    # regardless of absent or non-whole scope labels.
    for total in (2, 3, 99):
        for scope in (None, "catalog", "totality", "subtotal", "sample"):
            rep = shu.evaluate_streamhouse_union(
                run_id="r-sub-denom",
                surface="portal_hub",
                node_id="node-a1",
                snapshots=snaps,
                rows=rows,
                as_of_utc=AS_OF,
                declared_total_sources=total,
                declared_scope=scope,
            )
            assert rep["verdict"] == "streamhouse_partial_incomplete"
            assert rep["claim_blocked"] is True
            assert rep["partial"] is True
            assert rep["all_declared_sources_included"] is False
            assert "subset_omits_declared_sources" in rep["reasons"]
            assert rep["absence_claimable"] is False

    # Re-sealed forgery flipping all_declared_sources_included=True or verdict=complete rejected.
    r_part = shu.evaluate_streamhouse_union(
        run_id="r-sub-forge",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=snaps,
        rows=rows,
        as_of_utc=AS_OF,
        declared_total_sources=3,
    )
    forged = copy.deepcopy(r_part)
    forged["verdict"] = "streamhouse_complete_verified"
    forged["claim_blocked"] = False
    forged["partial"] = False
    forged["evaluation_seal"] = shu.compute_evaluation_seal(forged)
    with pytest.raises(shu.StreamhouseUnionFailure, match="rederivation_mismatch"):
        shu.verify_streamhouse_union(forged)

    # Benign control: declared_total_sources == sources present still completes.
    rep_eq = shu.evaluate_streamhouse_union(
        run_id="r-eq",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=snaps,
        rows=rows,
        as_of_utc=AS_OF,
        declared_total_sources=1,
        declared_scope="catalog",
    )
    assert rep_eq["verdict"] == "streamhouse_complete_verified"
    assert rep_eq["claim_blocked"] is False
    assert rep_eq["all_declared_sources_included"] is True


def test_item0_retention_floor_below_offset_and_interior_gap_with_benign_controls() -> None:
    # Residual 2a: live rows below retention_floor_offset (1, 2 < floor 5) must NOT complete.
    s_lv = _snap("lv-fl", "live", head_offset=10, retention_floor_offset=5)
    s_ln = _snap("ln-fl", "landed", head_offset=10, retention_floor_offset=0)
    rows_below = [
        _row("r-lv-1", s_lv["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
        _row("r-lv-2", s_lv["snapshot_seal"], "live", "Subject-2", "ev-2", offset=2, payload_digest=DIG_B),
        _row("r-ln-1", s_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A, event_time_utc=T_LAND),
        _row("r-ln-2", s_ln["snapshot_seal"], "landed", "Subject-2", "ev-2", offset=2, payload_digest=DIG_B, event_time_utc=T_LAND),
    ]
    rep_below = shu.evaluate_streamhouse_union(
        run_id="r-below",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_lv, s_ln],
        rows=rows_below,
        as_of_utc=AS_OF,
    )
    assert rep_below["verdict"] == "unknown_incomplete"
    assert rep_below["claim_blocked"] is True
    assert rep_below["denominator"]["below_retention_floor_count"] == 2
    assert rep_below["denominator"]["retention_expired_range_count"] == 1
    assert rep_below["denominator"]["unknown_offset_count"] >= 2
    assert rep_below["freshness_audits"][0]["status"] == "unknown"
    assert "live_row_below_retention_floor" in rep_below["freshness_audits"][0]["flags"]
    assert "row_below_retention_floor" in rep_below["reasons"]

    # Live head below live retention floor also reads unknown_incomplete.
    s_lv_hd = _snap("lv-hd", "live", head_offset=3, retention_floor_offset=5)
    rep_hd = shu.evaluate_streamhouse_union(
        run_id="r-hd-below",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_lv_hd, s_ln],
        rows=[],
        as_of_utc=AS_OF,
    )
    assert rep_hd["verdict"] == "unknown_incomplete"
    assert rep_hd["denominator"]["below_retention_floor_count"] == 1
    assert "live_head_below_retention_floor" in rep_hd["freshness_audits"][0]["flags"]

    # Residual 2b: interior offset gap (rows at 1 and 10 both lanes, head 10) counted & unknown.
    s_lv_g = _snap("lv-g", "live", head_offset=10, retention_floor_offset=0)
    s_ln_g = _snap("ln-g", "landed", head_offset=10, retention_floor_offset=0)
    rows_gap = [
        _row("rg-lv-1", s_lv_g["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
        _row("rg-lv-2", s_lv_g["snapshot_seal"], "live", "Subject-2", "ev-2", offset=10, payload_digest=DIG_B),
        _row("rg-ln-1", s_ln_g["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A, event_time_utc=T_LAND),
        _row("rg-ln-2", s_ln_g["snapshot_seal"], "landed", "Subject-2", "ev-2", offset=10, payload_digest=DIG_B, event_time_utc=T_LAND),
    ]
    rep_gap = shu.evaluate_streamhouse_union(
        run_id="r-igap",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_lv_g, s_ln_g],
        rows=rows_gap,
        as_of_utc=AS_OF,
    )
    assert rep_gap["verdict"] == "unknown_incomplete"
    assert rep_gap["claim_blocked"] is True
    assert rep_gap["denominator"]["interior_offset_gap_count"] == 16  # 8 missing per lane
    assert rep_gap["denominator"]["unknown_offset_count"] == 16
    assert "offset_gap_detected" in rep_gap["reasons"]

    # Benign control: rows at-or-above floor (5, 6) and contiguous still complete with sample caveat.
    rows_at_floor = [
        _row("rf-lv-1", s_lv["snapshot_seal"], "live", "Subject-1", "ev-1", offset=5, payload_digest=DIG_A),
        _row("rf-lv-2", s_lv["snapshot_seal"], "live", "Subject-2", "ev-2", offset=6, payload_digest=DIG_B),
        _row("rf-ln-1", s_ln["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=5, payload_digest=DIG_A, event_time_utc=T_LAND),
        _row("rf-ln-2", s_ln["snapshot_seal"], "landed", "Subject-2", "ev-2", offset=6, payload_digest=DIG_B, event_time_utc=T_LAND),
    ]
    rep_at = shu.evaluate_streamhouse_union(
        run_id="r-at-floor",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_lv, s_ln],
        rows=rows_at_floor,
        as_of_utc=AS_OF,
    )
    assert rep_at["verdict"] == "streamhouse_complete_verified"
    assert rep_at["claim_blocked"] is False
    assert rep_at["denominator"]["below_retention_floor_count"] == 0
    assert rep_at["denominator"]["interior_offset_gap_count"] == 0
    assert any("offset_sample_outside_observed_span_not_certified" in cv for cv in rep_at["caveats"])
    assert any("observed span" in lim for lim in rep_at["limitations"])


def test_item0_minor_live_historical_record_and_declared_total_zero() -> None:
    # Residual 3a: historical_record=True on live snapshot is flagged and reads unknown_incomplete.
    s_lv_h = _snap("lv-hist", "live", head_offset=10, retention_floor_offset=0, historical_record=True)
    s_ln_h = _snap("ln-hist", "landed", head_offset=10, retention_floor_offset=0)
    rows_h = [
        _row("rh-lv-1", s_lv_h["snapshot_seal"], "live", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A),
        _row("rh-ln-1", s_ln_h["snapshot_seal"], "landed", "Subject-1", "ev-1", offset=1, payload_digest=DIG_A, event_time_utc=T_LAND),
    ]
    rep_lh = shu.evaluate_streamhouse_union(
        run_id="r-live-hist",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=[s_lv_h, s_ln_h],
        rows=rows_h,
        as_of_utc=AS_OF,
    )
    assert rep_lh["verdict"] == "unknown_incomplete"
    assert rep_lh["claim_blocked"] is True
    assert rep_lh["denominator"]["live_historical_record_count"] == 1
    assert rep_lh["freshness_audits"][0]["status"] == "unknown"
    assert "live_snapshot_marked_historical_record" in rep_lh["freshness_audits"][0]["flags"]
    assert "live_snapshot_historical_record_contradicts_live:src-stream-1:kr-01" in rep_lh["contradictions"]

    # Residual 3b: declared_total_sources=0 reads unknown_incomplete, never all-included complete.
    snaps, rows = _healthy_inputs()
    rep_zero = shu.evaluate_streamhouse_union(
        run_id="r-zero-denom",
        surface="portal_hub",
        node_id="node-a1",
        snapshots=snaps,
        rows=rows,
        as_of_utc=AS_OF,
        declared_total_sources=0,
    )
    assert rep_zero["verdict"] == "unknown_incomplete"
    assert rep_zero["claim_blocked"] is True
    assert rep_zero["all_declared_sources_included"] is False
    assert "declared_total_sources_zero" in rep_zero["reasons"]
    assert "declared_total_sources_zero_contradicts_completeness" in rep_zero["contradictions"]
