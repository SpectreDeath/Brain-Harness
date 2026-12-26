"""Unit & full negative-test matrix for Trend2 #4 Item 1: bi-temporal edge core."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.bitemporal import (  # noqa: E402
    BiTemporalFailure,
    add_edge,
    build_snapshot,
    compute_query_seal,
    compute_snapshot_seal,
    export_bitemporal_kg_triples,
    independent_active_support_edges,
    ingest_edge,
    invalidate_edge,
    query_as_of_known,
    query_as_of_valid,
    strict_loads,
    verify_as_of_result,
    verify_snapshot,
)


def _edge(eid: str, subj: str = "Subject-1", pred: str = "status_in_case", obj: str = "Case-A", **kw):
    base = {
        "edge_id": eid,
        "subject": subj,
        "predicate": pred,
        "object": obj,
        "source_ref": "src-1",
        "episode_id": "ep-1",
    }
    base.update(kw)
    return base


# --- Benign controls & required fixture scenarios (a)-(d) ---


def test_scenario_a_valid_2020_2023_learned_2024():
    e = ingest_edge(
        _edge(
            "e1",
            valid_at="2020-01-01T00:00:00Z",
            invalid_at="2023-01-01T00:00:00Z",
            invalid_at_state="bounded",
        ),
        system_now_utc="2024-01-01T00:00:00Z",
    )
    snap = build_snapshot([e], snapshot_id="snap-a")
    assert verify_snapshot(snap) is None

    # as_of_valid(2021) includes
    qv = query_as_of_valid(snap, "2021-06-01T00:00:00Z")
    assert [x["edge_id"] for x in qv["active_edges"]] == ["e1"]
    assert qv["absence_claimable"] is False
    assert verify_as_of_result(qv, snap) == qv

    # as_of_known(2021) excludes (not yet learned!)
    qk_2021 = query_as_of_known(snap, "2021-06-01T00:00:00Z")
    assert qk_2021["active_edges"] == []
    assert qk_2021["excluded_before_count"] == 1
    assert qk_2021["absence_claimable"] is False

    # as_of_known(2025) includes (learned in 2024, still believed), valid_at ended in 2023
    qk_2025 = query_as_of_known(snap, "2025-06-01T00:00:00Z")
    assert [x["edge_id"] for x in qk_2025["active_edges"]] == ["e1"]
    qv_2025 = query_as_of_valid(snap, "2025-06-01T00:00:00Z")
    assert [x["edge_id"] for x in qv_2025["historical_edges"]] == ["e1"]


def test_scenario_b_and_d_coexistence_until_gated_invalidation():
    e1 = ingest_edge(_edge("e1", obj="val-1", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open"), system_now_utc="2024-01-01T00:00:00Z")
    snap = build_snapshot([e1])
    # Bare newer edge arrives with different object => NO auto-invalidation; both coexist as conflict!
    snap2 = add_edge(
        snap,
        _edge("e2", obj="val-2", valid_at="2024-06-01T00:00:00Z", invalid_at_state="open", episode_id="ep-2", source_ref="src-2"),
        system_now_utc="2024-06-01T00:00:00Z",
    )
    assert snap2["edge_count"] == 2
    assert snap2["conflict_count"] == 1
    qk_conflict = query_as_of_known(snap2, "2024-07-01T00:00:00Z")
    assert len(qk_conflict["active_edges"]) == 2
    assert qk_conflict["conflict_count"] == 1

    # Gated invalidation with reason_class + evidence_ref resolves conflict without deleting e1
    snap3 = invalidate_edge(
        snap2,
        {
            "edge_id": "e1",
            "reason_class": "contradiction_resolved",
            "evidence_ref": "ev-audit-1",
            "superseding_edge_id": "e2",
            "invalid_at": "2024-06-01T00:00:00Z",
            "system_now_utc": "2024-08-01T00:00:00Z",
        },
    )
    assert snap3["edge_count"] == 2  # NEVER deleted
    assert snap3["conflict_count"] == 0
    assert [x["edge_id"] for x in query_as_of_known(snap3, "2024-07-01T00:00:00Z")["active_edges"]] == ["e1", "e2"]
    assert [x["edge_id"] for x in query_as_of_known(snap3, "2024-09-01T00:00:00Z")["active_edges"]] == ["e2"]
    assert [x["edge_id"] for x in query_as_of_known(snap3, "2024-09-01T00:00:00Z")["historical_edges"]] == ["e1"]


def test_scenario_c_unknown_valid_at_never_dated_by_created_at():
    e = ingest_edge(_edge("e-unk", valid_at=None), system_now_utc="2024-05-01T00:00:00Z")
    assert e["valid_at"] is None
    assert e["created_at"] == "2024-05-01T00:00:00Z"
    snap = build_snapshot([e])
    qv = query_as_of_valid(snap, "2024-06-01T00:00:00Z")
    assert qv["active_edges"] == []
    assert [x["edge_id"] for x in qv["unknown_edges"]] == ["e-unk"]


def test_resnapshotted_identical_edge_set_identical_seal():
    e1 = ingest_edge(_edge("e1", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open"), system_now_utc="2024-01-01T00:00:00Z")
    e2 = ingest_edge(_edge("e2", obj="Case-B", valid_at="2024-02-01T00:00:00Z", invalid_at_state="open"), system_now_utc="2024-02-01T00:00:00Z")
    s1 = build_snapshot([e1, e2], snapshot_id="same")
    s2 = build_snapshot([e2, e1], snapshot_id="same")
    assert s1["snapshot_seal"] == s2["snapshot_seal"]


# --- Negative-test matrix ---


def test_missing_empty_null_and_partial_provenance():
    snap_empty = build_snapshot([])
    q_empty = query_as_of_valid(snap_empty, "2025-01-01T00:00:00Z")
    assert q_empty["active_edges"] == [] and q_empty["absence_claimable"] is False

    for field in ("subject", "predicate", "object"):
        with pytest.raises(BiTemporalFailure):
            ingest_edge(_edge("e1", **{field: None}), system_now_utc="2025-01-01T00:00:00Z")

    # All timestamps null => unknown on both axes, never current
    e_all_null = ingest_edge(_edge("e-null", episode_id=None, source_ref=None), system_now_utc=None)
    assert e_all_null["provenance_status"] == "partial"
    assert e_all_null["missing_episode_link"] is True
    snap_n = build_snapshot([e_all_null])
    assert len(query_as_of_valid(snap_n, "2025-01-01T00:00:00Z")["unknown_edges"]) == 1
    assert len(query_as_of_known(snap_n, "2025-01-01T00:00:00Z")["unknown_edges"]) == 1

    with pytest.raises(BiTemporalFailure):
        query_as_of_valid(snap_empty, None)  # type: ignore[arg-type]


def test_interval_boundaries_zero_length_and_inverted():
    e = ingest_edge(
        _edge("e-b", valid_at="2024-01-01T00:00:00Z", invalid_at="2024-02-01T00:00:00Z", invalid_at_state="bounded"),
        system_now_utc="2024-01-01T00:00:00Z",
    )
    snap = build_snapshot([e])
    # Half-open [start, end): start inclusive, end exclusive
    assert len(query_as_of_valid(snap, "2024-01-01T00:00:00Z")["active_edges"]) == 1
    assert len(query_as_of_valid(snap, "2024-02-01T00:00:00Z")["historical_edges"]) == 1
    assert len(query_as_of_known(snap, "2024-01-01T00:00:00Z")["active_edges"]) == 1

    # Inverted interval rejected
    with pytest.raises(BiTemporalFailure):
        ingest_edge(
            _edge("e-inv", valid_at="2024-05-01T00:00:00Z", invalid_at="2024-04-01T00:00:00Z", invalid_at_state="bounded"),
            system_now_utc="2024-05-01T00:00:00Z",
        )
    # Zero-length interval [t, t) is empty (active at no instant)
    e_zero = ingest_edge(
        _edge("e-z", valid_at="2024-05-01T00:00:00Z", invalid_at="2024-05-01T00:00:00Z", invalid_at_state="bounded"),
        system_now_utc="2024-05-01T00:00:00Z",
    )
    assert e_zero["valid_interval_empty"] is True
    sz = build_snapshot([e_zero])
    qz = query_as_of_valid(sz, "2024-05-01T00:00:00Z")
    assert qz["active_edges"] == [] and qz["excluded_empty_count"] == 1


def test_type_coercion_timezone_and_json_constants():
    for bad_ts in ("2024-01-01", "2024-01-01T00:00:00", "2026-02-30T00:00:00Z", True, 123, 10**400, float("nan"), float("inf")):
        with pytest.raises(BiTemporalFailure):
            ingest_edge(_edge("e-bad", valid_at=bad_ts), system_now_utc="2026-03-01T00:00:00Z")

    # Timezone offset normalized canonically to UTC
    e_tz = ingest_edge(_edge("e-tz", valid_at="2024-01-01T05:00:00+05:00"), system_now_utc="2024-01-01T00:00:00Z")
    assert e_tz["valid_at"] == "2024-01-01T00:00:00Z"

    # Duplicate JSON keys and NaN rejected
    with pytest.raises(BiTemporalFailure):
        strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(BiTemporalFailure):
        strict_loads('{"a": NaN}')


def test_policy_flips_invalidation_gates_and_supersede_cycles():
    for bad_key in ("auto_invalidate", "new_wins", "delete_expired", "assume_valid_from_created"):
        with pytest.raises(BiTemporalFailure):
            ingest_edge(_edge("e1", **{bad_key: True}), system_now_utc="2024-01-01T00:00:00Z")
        with pytest.raises(BiTemporalFailure):
            build_snapshot([], policy={bad_key: True})

    e1 = ingest_edge(_edge("e1", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open"), system_now_utc="2024-01-01T00:00:00Z")
    e2 = ingest_edge(_edge("e2", valid_at="2024-02-01T00:00:00Z", invalid_at_state="open"), system_now_utc="2024-02-01T00:00:00Z")
    snap = build_snapshot([e1, e2])

    # Invalidation without reason or evidence refused
    with pytest.raises(BiTemporalFailure):
        invalidate_edge(snap, {"edge_id": "e1", "evidence_ref": "ev-1", "system_now_utc": "2024-03-01T00:00:00Z"})
    with pytest.raises(BiTemporalFailure):
        invalidate_edge(snap, {"edge_id": "e1", "reason_class": "retraction", "system_now_utc": "2024-03-01T00:00:00Z"})

    # Self-supersede cycle refused
    with pytest.raises(BiTemporalFailure):
        invalidate_edge(snap, {"edge_id": "e1", "reason_class": "retraction", "evidence_ref": "ev-1", "superseding_edge_id": "e1", "system_now_utc": "2024-03-01T00:00:00Z"})

    # Already-expired edge refused
    snap_exp = invalidate_edge(snap, {"edge_id": "e1", "reason_class": "retraction", "evidence_ref": "ev-1", "superseding_edge_id": "e2", "system_now_utc": "2024-03-01T00:00:00Z"})
    with pytest.raises(BiTemporalFailure):
        invalidate_edge(snap_exp, {"edge_id": "e1", "reason_class": "retraction", "evidence_ref": "ev-2", "system_now_utc": "2024-04-01T00:00:00Z"})

    # Mutual supersede cycle (e1 -> e2 -> e1) refused
    with pytest.raises(BiTemporalFailure):
        invalidate_edge(snap_exp, {"edge_id": "e2", "reason_class": "retraction", "evidence_ref": "ev-3", "superseding_edge_id": "e1", "system_now_utc": "2024-04-01T00:00:00Z"})


def test_history_rewriting_backdating_label_trust_and_whitespace_variants():
    # Backdated created_at flagged; system_now_utc governs
    e_bd = ingest_edge(
        _edge("e-bd", created_at="2020-01-01T00:00:00Z", valid_at="2024-01-01T00:00:00Z", invalid_at="2024-02-01T00:00:00Z", invalid_at_state="bounded", claimed_status="current"),
        system_now_utc="2024-06-01T00:00:00Z",
    )
    assert e_bd["created_at"] == "2024-06-01T00:00:00Z"
    assert e_bd["claimed_created_at"] == "2020-01-01T00:00:00Z"
    assert e_bd["created_at_backdate_flagged"] is True

    snap = build_snapshot([e_bd])
    # Label says "current", interval says ended => label_contradicts_interval True
    qv = query_as_of_valid(snap, "2024-07-01T00:00:00Z")
    assert qv["historical_edges"][0]["derived_status"] == "ended"
    assert qv["historical_edges"][0]["label_contradicts_interval"] is True

    # Whitespace variants rejected; case variants stay distinct
    with pytest.raises(BiTemporalFailure):
        ingest_edge(_edge("e-ws", subject=" Subject-1 "), system_now_utc="2024-06-01T00:00:00Z")
    e_lc = ingest_edge(_edge("e-lc", subject="subject-1"), system_now_utc="2024-06-01T00:00:00Z")
    assert e_lc["subject"] != e_bd["subject"]

    # Tampered snapshot & re-sealed forged query result rejected
    forged_snap = copy.deepcopy(snap)
    forged_snap["edges"][0]["valid_at"] = "2024-05-01T00:00:00Z"
    with pytest.raises(BiTemporalFailure):
        verify_snapshot(forged_snap)
    forged_snap["snapshot_seal"] = compute_snapshot_seal(forged_snap)
    with pytest.raises(BiTemporalFailure):
        verify_snapshot(forged_snap)  # edge_digest still catches!

    forged_q = copy.deepcopy(qv)
    forged_q["active_edges"] = forged_q["historical_edges"]
    forged_q["historical_edges"] = []
    forged_q["query_seal"] = compute_query_seal(forged_q)
    with pytest.raises(BiTemporalFailure):
        verify_as_of_result(forged_q, snap)


def test_corroboration_interplay_and_kg_export():
    e1 = ingest_edge(_edge("e1", obj="val-1", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open", source_ref="src-1", episode_id="ep-1"), system_now_utc="2024-01-01T00:00:00Z")
    e2 = ingest_edge(_edge("e2", obj="val-1", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open", source_ref="src-2", episode_id="ep-2"), system_now_utc="2024-01-01T00:00:00Z")
    snap = build_snapshot([e1, e2])
    snap_sup = invalidate_edge(snap, {"edge_id": "e1", "reason_class": "superseded_with_evidence", "evidence_ref": "ev-sup", "superseding_edge_id": "e2", "system_now_utc": "2024-03-01T00:00:00Z"})

    # Superseded edge e1 excluded from independent support count!
    sup_check = independent_active_support_edges(snap_sup, subject="Subject-1", predicate="status_in_case", as_of_valid_t="2024-04-01T00:00:00Z", as_of_known_t="2024-04-01T00:00:00Z")
    assert sup_check["eligible_edge_ids"] == ["e2"]
    assert sup_check["independent_group_count"] == 1
    assert sup_check["excluded_expired_count"] == 1

    kg = export_bitemporal_kg_triples(snap_sup, as_of_utc="2024-04-01T00:00:00Z")
    assert kg["triple_count"] == 2
    assert kg["absence_claimable"] is False
    by_id = {t["edge_id"]: t for t in kg["triples"]}
    assert by_id["e1"]["derived_status_known"] == "ended"
    assert by_id["e2"]["derived_status_known"] == "active"


def test_extra_negative_matrix_coverage():
    # Gap then re-valid same relation = TWO distinct edges, never resurrected one
    e1 = ingest_edge(
        _edge("e-gap-1", valid_at="2020-01-01T00:00:00Z", invalid_at="2021-01-01T00:00:00Z", invalid_at_state="bounded"),
        system_now_utc="2020-01-01T00:00:00Z",
    )
    e2 = ingest_edge(
        _edge("e-gap-2", valid_at="2022-01-01T00:00:00Z", invalid_at_state="open", episode_id="ep-2"),
        system_now_utc="2022-01-01T00:00:00Z",
    )
    snap = build_snapshot([e1, e2])
    assert query_as_of_valid(snap, "2020-06-01T00:00:00Z")["active_edges"][0]["edge_id"] == "e-gap-1"
    assert query_as_of_valid(snap, "2021-06-01T00:00:00Z")["active_edges"] == []
    assert query_as_of_valid(snap, "2022-06-01T00:00:00Z")["active_edges"][0]["edge_id"] == "e-gap-2"

    # Genuinely different interval => different as-of answers
    e_alt = ingest_edge(
        _edge("e-gap-1", valid_at="2020-01-01T00:00:00Z", invalid_at="2021-12-01T00:00:00Z", invalid_at_state="bounded"),
        system_now_utc="2020-01-01T00:00:00Z",
    )
    snap_alt = build_snapshot([e_alt, e2])
    assert len(query_as_of_valid(snap_alt, "2021-06-01T00:00:00Z")["active_edges"]) == 1

    # t before all edges => empty + absence_claimable=false
    q_before = query_as_of_valid(snap, "2019-01-01T00:00:00Z")
    assert q_before["active_edges"] == [] and q_before["absence_claimable"] is False

    # Future as_of valid still works cleanly without claiming absence
    q_fut = query_as_of_valid(snap, "2035-01-01T00:00:00Z")
    assert q_fut["absence_claimable"] is False and len(q_fut["active_edges"]) == 1

    # Future valid_at beyond skew rejected at ingest
    with pytest.raises(BiTemporalFailure):
        ingest_edge(_edge("e-fut", valid_at="2030-01-01T00:00:00Z"), system_now_utc="2025-01-01T00:00:00Z")

    # Axis confusion (valid answer relabelled as known & re-sealed) rejected
    qv = query_as_of_valid(snap, "2020-06-01T00:00:00Z")
    forged_axis = copy.deepcopy(qv)
    forged_axis["axis"] = "known"
    forged_axis["query_seal"] = compute_query_seal(forged_axis)
    # Valid-axis snapshot happened to match active? Pick 2021-06 where known & valid differ!
    qv_2021 = query_as_of_valid(snap, "2021-06-01T00:00:00Z")
    forged_axis2 = copy.deepcopy(qv_2021)
    forged_axis2["axis"] = "known"
    forged_axis2["query_seal"] = compute_query_seal(forged_axis2)
    with pytest.raises(BiTemporalFailure):
        verify_as_of_result(forged_axis2, snap)

    # Expired edge resurrected by clearing expired_at caught by edge_digest
    snap_exp = invalidate_edge(
        snap,
        {"edge_id": "e-gap-1", "reason_class": "world_state_ended", "evidence_ref": "ev-1", "system_now_utc": "2023-01-01T00:00:00Z"},
    )
    resurrected = copy.deepcopy(snap_exp)
    resurrected["edges"][0]["expired_at"] = None
    resurrected["edges"][0]["expired_at_state"] = "open"
    resurrected["snapshot_seal"] = compute_snapshot_seal(resurrected)
    with pytest.raises(BiTemporalFailure):
        verify_snapshot(resurrected)

    # Re-sealed snapshot with edge removed without updating edge_count rejected
    removed = copy.deepcopy(snap)
    removed["edges"] = removed["edges"][:1]
    removed["snapshot_seal"] = compute_snapshot_seal(removed)
    with pytest.raises(BiTemporalFailure):
        verify_snapshot(removed)

    # Conflict edges collapsed to one in query result rejected
    c1 = ingest_edge(_edge("ec1", obj="A", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open"), system_now_utc="2024-01-01T00:00:00Z")
    c2 = ingest_edge(_edge("ec2", obj="B", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open", episode_id="ep-2"), system_now_utc="2024-01-01T00:00:00Z")
    snap_c = build_snapshot([c1, c2])
    qc = query_as_of_known(snap_c, "2024-02-01T00:00:00Z")
    forged_c = copy.deepcopy(qc)
    forged_c["active_edges"] = forged_c["active_edges"][:1]
    forged_c["conflicts"] = []
    forged_c["conflict_count"] = 0
    forged_c["query_seal"] = compute_query_seal(forged_c)
    with pytest.raises(BiTemporalFailure):
        verify_as_of_result(forged_c, snap_c)


def test_item0_snapshot_rederivation_forged_edges_support_and_minor_guards():
    e1 = ingest_edge(_edge("e1", obj="A", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open", source_ref="src-1", episode_id="ep-1"), system_now_utc="2024-01-01T00:00:00Z")
    e2 = ingest_edge(_edge("e2", obj="B", valid_at="2024-01-01T00:00:00Z", invalid_at_state="open", source_ref="src-1", episode_id="ep-2"), system_now_utc="2024-01-01T00:00:00Z")
    snap = build_snapshot([e1, e2])
    assert snap["conflict_count"] == 1

    # Re-sealed snapshot with conflict_count zeroed rejected.
    bad_cc = copy.deepcopy(snap)
    bad_cc["conflict_count"] = 0
    bad_cc["snapshot_seal"] = compute_snapshot_seal(bad_cc)
    with pytest.raises(BiTemporalFailure, match="conflict_count_mismatch"):
        verify_snapshot(bad_cc)

    # Re-sealed snapshot with conflicts emptied rejected.
    bad_cl = copy.deepcopy(snap)
    bad_cl["conflicts"] = []
    bad_cl["conflict_count"] = 0
    bad_cl["snapshot_seal"] = compute_snapshot_seal(bad_cl)
    with pytest.raises(BiTemporalFailure, match="conflict_count_mismatch"):
        verify_snapshot(bad_cl)

    # Re-sealed snapshot with unknown key rejected.
    bad_uk = copy.deepcopy(snap)
    bad_uk["skip_validation"] = True
    bad_uk["snapshot_seal"] = compute_snapshot_seal(bad_uk)
    with pytest.raises(BiTemporalFailure, match="unknown_key"):
        verify_snapshot(bad_uk)

    # Re-sealed snapshot with edge removed + counts adjusted rejected against pinned seal/edge_ids.
    subset = build_snapshot([e1], snapshot_id=snap["snapshot_id"])
    with pytest.raises(BiTemporalFailure, match="expected_seal_mismatch"):
        verify_snapshot(subset, expected_seal=snap["snapshot_seal"])
    with pytest.raises(BiTemporalFailure, match="edge_set_mismatch"):
        verify_snapshot(subset, expected_edge_ids={"e1", "e2"})

    # Minimal/malformed forged edge dict raises BiTemporalFailure (never raw KeyError).
    with pytest.raises(BiTemporalFailure):
        build_snapshot([{"schema": "bitemporal.edge/1", "edge_id": "forged"}])

    # Forged backdated edge (claimed_created_at != created_at with flag flipped to False) rejected.
    from _compose.bitemporal import compute_edge_digest

    bad_bd = copy.deepcopy(e1)
    bad_bd["claimed_created_at"] = "2020-01-01T00:00:00Z"
    bad_bd["created_at_backdate_flagged"] = False
    bad_bd["edge_digest"] = compute_edge_digest(bad_bd)
    with pytest.raises(BiTemporalFailure, match="backdate_flag_mismatch"):
        build_snapshot([bad_bd])

    # Forged edge with invalid timestamp type rejected on build_snapshot even with recomputed digest.
    bad_ts = copy.deepcopy(e1)
    bad_ts["valid_at"] = 12345
    bad_ts["edge_digest"] = compute_edge_digest(bad_ts)
    with pytest.raises(BiTemporalFailure, match="invalid_timestamp"):
        build_snapshot([bad_ts])

    # Support counting: all-unknown edge excluded; conflicting same-source edges collapse to ONE group with conflict surfaced.
    e_unk = ingest_edge(_edge("e-all-unk", obj="A", valid_at=None, source_ref=None, episode_id=None), system_now_utc=None)
    snap_sup = build_snapshot([e1, e2, e_unk])
    sup = independent_active_support_edges(snap_sup, subject="Subject-1", predicate="status_in_case")
    assert sup["independent_group_count"] == 1
    assert sup["excluded_all_unknown_count"] == 1
    assert sup["same_source_conflict_count"] == 1
    assert sup["same_source_conflicts"][0]["source_ref"] == "src-1"
    assert sup["absence_claimable"] is False

    # Pre-expired ingest without invalidation evidence rejected.
    with pytest.raises(BiTemporalFailure, match="pre_expired_without_evidence"):
        ingest_edge(_edge("e-preexp", expired_at="2024-02-01T00:00:00Z"), system_now_utc="2024-01-01T00:00:00Z")
    with pytest.raises(BiTemporalFailure, match="pre_expired_without_evidence"):
        ingest_edge(_edge("e-preexp2", expired_at_state="bounded"), system_now_utc="2024-01-01T00:00:00Z")

    # Future valid_at without system_now_utc cannot be clock-skew checked (declared limit; created_at stays None/unknown).
    e_noclock = ingest_edge(_edge("e-noclock", valid_at="2099-01-01T00:00:00Z"), system_now_utc=None)
    assert e_noclock["created_at"] is None
    assert e_noclock["valid_at"] == "2099-01-01T00:00:00Z"
