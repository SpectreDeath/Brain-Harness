"""Comprehensive core, probe, and negative-test suite for PiRoam #6 multiplayer convergence."""

from __future__ import annotations

import base64
import copy
import math
from pathlib import Path
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import multiplayer_convergence as mpc  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_LIVE = "2026-12-30T11:59:30Z"
T_FLOOR_STALE = "2026-12-30T11:55:00Z"  # exactly 300s ago (at floor!)
T_PAST_STALE = "2026-12-30T11:54:59Z"  # 301s ago (beyond floor!)
T_FUTURE = "2026-12-31T12:00:00Z"

ROOM_DIG = mpc.compute_digest("room-state-seq-3")
OP1_DIG = mpc.compute_digest("op-1-create-item-a")
OP2_DIG = mpc.compute_digest("op-2-update-item-b-a")
OP3_DIG = mpc.compute_digest("op-3-update-item-b-b")


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out.pop(key, None)
    out[key] = fn(out)
    return out


def _mk_participant(
    pid: str,
    kind: str = "person",
    *,
    identity_bound: bool = True,
    visibility: str = "visible",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_LIVE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": mpc.PARTICIPANT_SCHEMA,
            "participant_id": pid,
            "participant_kind": kind,
            "identity_bound": identity_bound,
            "visibility": visibility,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        mpc.compute_participant_seal,
        "participant_seal",
    )


def _mk_replica(
    rid: str,
    pid: str,
    *,
    kind: str = "viewer",
    last_seen_seq: int | None = 3,
    state_digest: str | None = ROOM_DIG,
    target_seq: int | None = None,
    target_digest: str | None = None,
    hb: str | None = T_LIVE,
    claimed_status: str | None = "converged",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_LIVE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": mpc.REPLICA_SCHEMA,
            "replica_id": rid,
            "participant_id": pid,
            "replica_kind": kind,
            "last_seen_seq": last_seen_seq,
            "state_digest": state_digest,
            "target_seq": target_seq,
            "target_digest": target_digest,
            "heartbeat_at_utc": hb,
            "claimed_status": claimed_status,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        mpc.compute_replica_seal,
        "replica_seal",
    )


def _mk_op(
    oid: str,
    seq_no: int,
    author_id: str,
    target_item_id: str,
    op_digest: str,
    *,
    kind: str = "update",
    base_seq: int | None = None,
    parent_oid: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_LIVE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": mpc.OPERATION_SCHEMA,
            "operation_id": oid,
            "sequence_no": seq_no,
            "author_id": author_id,
            "target_item_id": target_item_id,
            "operation_kind": kind,
            "operation_digest": op_digest,
            "state_digest_after": ROOM_DIG,
            "base_seq": base_seq,
            "parent_operation_id": parent_oid,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        mpc.compute_operation_seal,
        "operation_seal",
    )


def _mk_conflict(
    cid: str,
    target_item_id: str,
    op_a: str,
    op_b: str,
    va: str | None = OP2_DIG,
    vb: str | None = OP3_DIG,
    *,
    rule: str | None = "declared_lww_with_loser",
    winner: str | None = None,
    loser: str | None = None,
    retained: bool = True,
    claimed: str | None = "resolved",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_LIVE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": mpc.CONFLICT_SCHEMA,
            "conflict_id": cid,
            "target_item_id": target_item_id,
            "operation_a_id": op_a,
            "operation_b_id": op_b,
            "version_a_digest": va,
            "version_b_digest": vb,
            "resolution_rule": rule,
            "winner_operation_id": winner if winner is not None else op_b,
            "loser_operation_id": loser if loser is not None else op_a,
            "retained_both_versions": retained,
            "claimed_resolution_status": claimed,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        mpc.compute_conflict_seal,
        "conflict_seal",
    )


def _mk_view(
    vid: str,
    viewer_id: str,
    visible_items: list[str] | None,
    *,
    view_scope: str | None = "filtered_view",
    hidden_count: int | None = 1,
    hidden_leaked: list[str] | None = None,
    unknown_count: int | None = 0,
    room_total: int | None = 3,
    as_whole: bool = False,
    rep_vis_pres: int | None = None,
    error_message: str | None = None,
    order_hint: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_LIVE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": mpc.VIEW_SCHEMA,
            "view_id": vid,
            "viewer_participant_id": viewer_id,
            "view_scope": view_scope,
            "visible_item_ids": visible_items,
            "hidden_count_declared": hidden_count,
            "hidden_item_ids_leaked": hidden_leaked,
            "unknown_count_declared": unknown_count,
            "declared_room_total": room_total,
            "presented_as_whole_room": as_whole,
            "reported_visible_presence_count": rep_vis_pres,
            "error_message": error_message,
            "order_hint": order_hint,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        mpc.compute_view_seal,
        "view_seal",
    )


def _mk_mention(
    mid: str,
    src_pid: str,
    kind: str,
    token: str,
    cands: list[str] | None,
    *,
    claimed: str | None = "resolved",
    target_vis: str | None = "visible",
    err_cls: str | None = None,
    err_msg: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_LIVE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": mpc.MENTION_SCHEMA,
            "mention_id": mid,
            "source_participant_id": src_pid,
            "mention_kind": kind,
            "mention_token": token,
            "candidate_target_ids": cands,
            "claimed_resolution_status": claimed,
            "target_visibility": target_vis,
            "error_class": err_cls,
            "error_message": err_msg,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        mpc.compute_mention_seal,
        "mention_seal",
    )


def _mk_presence(
    prid: str,
    pid: str,
    *,
    hb: str | None = T_LIVE,
    claimed_state: str | None = "joined",
    identity_label: str | None = None,
    reported_in_count: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_LIVE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": mpc.PRESENCE_SCHEMA,
            "presence_id": prid,
            "participant_id": pid,
            "heartbeat_at_utc": hb,
            "claimed_state": claimed_state,
            "identity_label": identity_label,
            "reported_in_count": reported_in_count,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        mpc.compute_presence_seal,
        "presence_seal",
    )


def _mk_inv(
    participants: list[dict[str, Any]],
    replicas: list[dict[str, Any]],
    operations: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    views: list[dict[str, Any]],
    items: list[str],
    mentions: list[dict[str, Any]],
    presence: list[dict[str, Any]],
    *,
    seqs: list[int] | None = None,
    target_seq: int | None = 3,
    target_digest: str | None = ROOM_DIG,
    scope: str | None = "bounded_case",
    label: str | None = None,
) -> dict[str, Any]:
    seq_list = seqs if seqs is not None else sorted({o["sequence_no"] for o in operations})
    p_ids = [p["participant_id"] for p in participants]
    r_ids = [r["replica_id"] for r in replicas]
    o_ids = [o["operation_id"] for o in operations]
    c_ids = [c["conflict_id"] for c in conflicts]
    v_ids = [v["view_id"] for v in views]
    m_ids = [m["mention_id"] for m in mentions]
    pr_ids = [pr["presence_id"] for pr in presence]
    return _seal(
        {
            "schema": mpc.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_participant_ids": p_ids,
            "declared_participant_count": len(p_ids),
            "declared_replica_ids": r_ids,
            "declared_replica_count": len(r_ids),
            "declared_operation_ids": o_ids,
            "declared_operation_count": len(o_ids),
            "declared_sequence_numbers": seq_list,
            "declared_conflict_ids": c_ids,
            "declared_conflict_count": len(c_ids),
            "declared_view_ids": v_ids,
            "declared_view_count": len(v_ids),
            "declared_item_ids": items,
            "declared_item_count": len(items),
            "declared_mention_ids": m_ids,
            "declared_mention_count": len(m_ids),
            "declared_presence_ids": pr_ids,
            "declared_presence_count": len(pr_ids),
            "target_seq": target_seq,
            "target_digest": target_digest,
            "declared_label": label,
        },
        mpc.compute_inventory_seal,
        "inventory_seal",
    )


def _base_complete_source() -> dict[str, Any]:
    items = ["item-a", "item-b", "item-c"]
    participants = [
        _mk_participant("subject-1", "person", visibility="visible"),
        _mk_participant("guest-1", "guest", identity_bound=False, visibility="visible"),
        _mk_participant("hidden-1", "person", visibility="hidden"),
    ]
    replicas = [
        _mk_replica("rep-1", "subject-1", kind="editor", last_seen_seq=3, state_digest=ROOM_DIG),
        _mk_replica("rep-2", "guest-1", kind="viewer", last_seen_seq=3, state_digest=ROOM_DIG),
        _mk_replica("rep-3", "hidden-1", kind="observer", last_seen_seq=3, state_digest=ROOM_DIG),
    ]
    operations = [
        _mk_op("op-1", 1, "subject-1", "item-a", OP1_DIG, kind="create", base_seq=0),
        _mk_op("op-2", 2, "subject-1", "item-b", OP2_DIG, kind="update", base_seq=1),
        _mk_op("op-3", 3, "guest-1", "item-b", OP3_DIG, kind="update", base_seq=1),
    ]
    conflicts = [
        _mk_conflict("cnf-1", "item-b", "op-2", "op-3", OP2_DIG, OP3_DIG, rule="declared_lww_with_loser", winner="op-3", loser="op-2"),
    ]
    views = [
        _mk_view(
            "vw-1",
            "guest-1",
            ["item-a", "item-b"],
            view_scope="filtered_view",
            hidden_count=1,
            unknown_count=0,
            room_total=3,
            rep_vis_pres=2,
        ),
    ]
    mentions = [
        _mk_mention("mnt-1", "guest-1", "person", "@subject-1", ["subject-1"], claimed="resolved", target_vis="visible"),
        _mk_mention(
            "mnt-2",
            "guest-1",
            "person",
            "@hidden-1",
            ["hidden-1"],
            claimed="hidden",
            target_vis="hidden",
            err_cls=mpc.HIDDEN_ERROR_CLASS,
            err_msg=mpc.HIDDEN_ERROR_MESSAGE,
        ),
    ]
    presence = [
        _mk_presence("prs-1", "subject-1", hb=T_LIVE, claimed_state="joined", reported_in_count=True),
        _mk_presence("prs-2", "guest-1", hb=T_LIVE, claimed_state="joined", identity_label="guest-1", reported_in_count=True),
        _mk_presence("prs-3", "hidden-1", hb=T_LIVE, claimed_state="joined", reported_in_count=False),
    ]
    inv = _mk_inv(participants, replicas, operations, conflicts, views, items, mentions, presence, seqs=[1, 2, 3], scope="bounded_case")
    return {
        "convergence_run_id": "mpc-complete-case-a",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "mpc-hub-a",
        "as_of_utc": AS_OF,
        "inventory": inv,
        "participants": participants,
        "replicas": replicas,
        "operations": operations,
        "conflicts": conflicts,
        "views": views,
        "mentions": mentions,
        "presence": presence,
        "declared_scope": "bounded_case",
    }


def _re_inv(src: dict[str, Any], *, items: list[str] | None = None, seqs: list[int] | None = None) -> None:
    eff_items = items if items is not None else src["inventory"]["declared_item_ids"]
    eff_seqs = seqs if seqs is not None else src["inventory"]["declared_sequence_numbers"]
    src["inventory"] = _mk_inv(
        src["participants"],
        src["replicas"],
        src["operations"],
        src["conflicts"],
        src["views"],
        eff_items,
        src["mentions"],
        src["presence"],
        seqs=eff_seqs,
        target_seq=src["inventory"]["target_seq"],
        target_digest=src["inventory"]["target_digest"],
        scope=src["inventory"]["declared_scope"],
        label=src["inventory"]["declared_label"],
    )


def test_complete_case_reconciles_all_six_denominators_and_exports() -> None:
    src = _base_complete_source()
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_COMPLETE
    assert rep["convergence_phase"] == "reconciled"
    assert rep["room_converged"] is True
    assert rep["absence_claimable"] is False
    assert rep["replica_denominator"] == {"declared_participants": 3, "converged": 3, "lagging": 0, "stale": 0, "unknown": 0, "reconciled": True}
    assert rep["sequence_denominator"] == {"declared_total": 3, "present": 3, "gaps": 0, "duplicates": 0, "unknown": 0, "reconciled": True}
    assert rep["conflict_denominator"] == {"declared_total": 1, "resolved": 1, "unresolved": 0, "unknown": 0, "reconciled": True}
    assert rep["filtered_view_denominator"] == {"declared_room_total": 3, "visible": 2, "hidden": 1, "unknown": 0, "reconciled": True}
    assert rep["mention_denominator"] == {"declared_mentions": 2, "resolved_to_one": 1, "ambiguous": 0, "unknown": 0, "hidden": 1, "reconciled": True}
    assert rep["presence_denominator"] == {"declared_participants": 3, "joined": 3, "idle": 0, "left": 0, "stale": 0, "unknown": 0, "reconciled": True}

    kg = mpc.export_mpc_kg_triples(rep, source=src)
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    assert all(t["absence_claimable"] is False for t in kg["triples"])
    assert mpc.project_to_policy_compile(rep, source=src)["policy_gate_pass"] is True
    assert mpc.project_to_portal_hub(rep, source=src)["room_converged"] is True
    assert mpc.project_to_model_gateway(rep, source=src)["verdict"] == mpc.VERDICT_COMPLETE


def test_replica_lag_stale_and_claimed_live_blocked() -> None:
    # Lagging replica honestly labelled lagging -> partial
    src = _base_complete_source()
    src["replicas"][1] = _mk_replica("rep-2", "guest-1", last_seen_seq=2, state_digest=ROOM_DIG, claimed_status="lagging")
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_PARTIAL
    assert rep["room_converged"] is False
    assert rep["replica_denominator"]["lagging"] == 1

    # Lagging replica claiming converged/live -> blocked
    src_lie = _base_complete_source()
    src_lie["replicas"][1] = _mk_replica("rep-2", "guest-1", last_seen_seq=1, state_digest=ROOM_DIG, claimed_status="live")
    rep_lie = mpc.evaluate_multiplayer_convergence(**src_lie)
    assert rep_lie["verdict"] == mpc.VERDICT_BLOCKED
    assert rep_lie["counts"]["replica_violations_count"] >= 1

    # Stale replica at boundary floor accepted; 1s beyond floor stale/unknown
    src_floor = _base_complete_source()
    src_floor["replicas"][1] = _mk_replica("rep-2", "guest-1", last_seen_seq=3, state_digest=ROOM_DIG, hb=T_FLOOR_STALE)
    assert mpc.evaluate_multiplayer_convergence(**src_floor)["verdict"] == mpc.VERDICT_COMPLETE

    src_past = _base_complete_source()
    src_past["replicas"][1] = _mk_replica("rep-2", "guest-1", last_seen_seq=3, state_digest=ROOM_DIG, hb=T_PAST_STALE, claimed_status="stale")
    rep_past = mpc.evaluate_multiplayer_convergence(**src_past)
    assert rep_past["verdict"] == mpc.VERDICT_UNKNOWN
    assert rep_past["replica_denominator"]["stale"] == 1


def test_sequence_gap_and_duplicate_operation() -> None:
    # Gap in declared sequence -> partial, named
    src = _base_complete_source()
    _re_inv(src, seqs=[1, 2, 3, 4])
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_PARTIAL
    assert rep["sequence_denominator"]["gaps"] == 1
    assert any("sequence_gap:4" in v for v in rep["sequence_violations"])

    # Duplicate operation (same seq + digest) deduped & blocked
    src_dup = _base_complete_source()
    src_dup["operations"].append(_mk_op("op-1-dup", 1, "subject-1", "item-a", OP1_DIG, kind="create", base_seq=0))
    _re_inv(src_dup, seqs=[1, 2, 3])
    rep_dup = mpc.evaluate_multiplayer_convergence(**src_dup)
    assert rep_dup["verdict"] == mpc.VERDICT_BLOCKED
    assert rep_dup["counts"]["duplicate_items_count"] >= 1


def test_silent_lww_and_unretained_conflict_blocked() -> None:
    # Drop conflict record for concurrent ops op-2 & op-3 -> silent LWW blocked
    src = _base_complete_source()
    src["conflicts"] = []
    _re_inv(src)
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_BLOCKED
    assert any("silent_lww" in v for v in rep["conflict_violations"])

    # Conflict without loser or retained versions -> blocked
    src_nol = _base_complete_source()
    src_nol["conflicts"] = [_mk_conflict("cnf-1", "item-b", "op-2", "op-3", retained=False, winner="op-3", loser="op-2")]
    rep_nol = mpc.evaluate_multiplayer_convergence(**src_nol)
    assert rep_nol["verdict"] == mpc.VERDICT_BLOCKED
    assert rep_nol["conflict_denominator"]["unresolved"] == 1


@pytest.mark.parametrize("scope_claim", ["whole_room", "wholeroom", "entire_session", "entiresession", "fleet_wide", "allparticipants"])
def test_filtered_view_subset_as_whole_room_blocked(scope_claim: str) -> None:
    src = _base_complete_source()
    src["views"][0] = _mk_view("vw-1", "guest-1", ["item-a", "item-b"], view_scope=scope_claim, hidden_count=1, unknown_count=0, room_total=3)
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_BLOCKED
    assert any("filtered_subset_presented_as_whole_room" in v for v in rep["view_violations"])


def test_filtered_view_unknown_hidden_and_existence_hiding_leaks() -> None:
    # Unknown hidden count (None) -> unknown (never zero-by-default!)
    src = _base_complete_source()
    src["views"][0] = _mk_view("vw-1", "guest-1", ["item-a", "item-b"], hidden_count=None, unknown_count=None, room_total=3)
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_UNKNOWN
    assert rep["filtered_view_denominator"]["unknown"] == 1

    # Leaked hidden item id, non-uniform error, order hint, hidden presence count leak
    src_leak = _base_complete_source()
    src_leak["views"][0] = _mk_view(
        "vw-1",
        "guest-1",
        ["item-a", "item-b"],
        hidden_count=1,
        hidden_leaked=["item-c"],
        error_message="forbidden: item-c exists",
        order_hint="gap_after_item_b",
        rep_vis_pres=3,
    )
    rep_leak = mpc.evaluate_multiplayer_convergence(**src_leak)
    assert rep_leak["verdict"] == mpc.VERDICT_BLOCKED
    assert rep_leak["counts"]["existence_hiding_leaks_count"] >= 4


def test_mentions_and_presence_honesty() -> None:
    # Ghost mention -> unknown (never dropped); ambiguous mention -> partial
    src = _base_complete_source()
    src["mentions"].append(_mk_mention("mnt-ghost", "guest-1", "thing", "@missing-x", [], claimed="unknown", target_vis="missing"))
    src["mentions"].append(_mk_mention("mnt-ambig", "guest-1", "person", "@ambig", ["subject-1", "guest-1"], claimed="ambiguous"))
    _re_inv(src)
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_UNKNOWN
    assert rep["mention_denominator"] == {"declared_mentions": 4, "resolved_to_one": 1, "ambiguous": 1, "unknown": 1, "hidden": 1, "reconciled": True}

    # Hidden mention confirmed resolved or non-uniform error -> blocked
    src_hm = _base_complete_source()
    src_hm["mentions"][1] = _mk_mention("mnt-2", "guest-1", "person", "@hidden-1", ["hidden-1"], claimed="resolved", target_vis="hidden", err_cls="forbidden")
    rep_hm = mpc.evaluate_multiplayer_convergence(**src_hm)
    assert rep_hm["verdict"] == mpc.VERDICT_BLOCKED
    assert rep_hm["counts"]["existence_hiding_leaks_count"] >= 1

    # Guest claiming named person identity -> blocked
    src_g = _base_complete_source()
    src_g["presence"][1] = _mk_presence("prs-2", "guest-1", hb=T_LIVE, claimed_state="joined", identity_label="PersonNamedAlpha")
    rep_g = mpc.evaluate_multiplayer_convergence(**src_g)
    assert rep_g["verdict"] == mpc.VERDICT_BLOCKED
    assert any("guest_claimed_named_person" in v for v in rep_g["presence_violations"])

    # Hidden participant reported in public presence count -> blocked
    src_hp = _base_complete_source()
    src_hp["presence"][2] = _mk_presence("prs-3", "hidden-1", hb=T_LIVE, claimed_state="joined", reported_in_count=True)
    rep_hp = mpc.evaluate_multiplayer_convergence(**src_hp)
    assert rep_hp["verdict"] == mpc.VERDICT_BLOCKED
    assert any("hidden_participant_in_presence_count" in v for v in rep_hp["existence_hiding_leaks"])


def test_probe_inventory_completeness_and_weakening() -> None:
    # Absent inventory with replicas claiming converged -> blocked contradiction (never clean)
    src_noinv = _base_complete_source()
    src_noinv["inventory"] = None
    assert mpc.evaluate_multiplayer_convergence(**src_noinv)["verdict"] == mpc.VERDICT_BLOCKED

    # Absent inventory with replicas honestly claiming unknown -> unknown_incomplete
    src_noinv_honest = _base_complete_source()
    src_noinv_honest["inventory"] = None
    src_noinv_honest["replicas"] = [
        _mk_replica("rep-1", "subject-1", kind="editor", last_seen_seq=3, state_digest=ROOM_DIG, claimed_status="unknown"),
        _mk_replica("rep-2", "guest-1", kind="viewer", last_seen_seq=3, state_digest=ROOM_DIG, claimed_status="unknown"),
        _mk_replica("rep-3", "hidden-1", kind="observer", last_seen_seq=3, state_digest=ROOM_DIG, claimed_status="unknown"),
    ]
    assert mpc.evaluate_multiplayer_convergence(**src_noinv_honest)["verdict"] == mpc.VERDICT_UNKNOWN

    # Unknown replica/operation kind -> unknown cell (never dropped); claiming converged is blocked
    src_uk_lie = _base_complete_source()
    src_uk_lie["replicas"][0] = _mk_replica("rep-1", "subject-1", kind="quantum_mirror", claimed_status="converged")
    assert mpc.evaluate_multiplayer_convergence(**src_uk_lie)["verdict"] == mpc.VERDICT_BLOCKED

    src_uk = _base_complete_source()
    src_uk["replicas"][0] = _mk_replica("rep-1", "subject-1", kind="quantum_mirror", claimed_status="unknown")
    rep_uk = mpc.evaluate_multiplayer_convergence(**src_uk)
    assert rep_uk["verdict"] == mpc.VERDICT_UNKNOWN
    assert rep_uk["counts"]["unknown_kinds_count"] >= 1
    assert rep_uk["replica_denominator"]["unknown"] == 1

    # Inventory weakening (dropping a participant vs reference_inventory) -> blocked
    src_w = _base_complete_source()
    src_w["reference_inventory"] = {
        "participant_ids": ["subject-1", "guest-1", "hidden-1", "dropped-viewer"],
    }
    rep_w = mpc.evaluate_multiplayer_convergence(**src_w)
    assert rep_w["verdict"] == mpc.VERDICT_BLOCKED
    assert rep_w["counts"]["inventory_weakening_count"] >= 1


def test_probe_metamorphic_and_held_out_polarity() -> None:
    # Meaning-preserving: field order, collection shuffle, bare hex digest -> identical verdict & seal
    s1 = _base_complete_source()
    s2 = copy.deepcopy(s1)
    s2["participants"] = [dict(reversed(list(p.items()))) for p in reversed(s2["participants"])]
    s2["replicas"] = list(reversed(s2["replicas"]))
    s2["operations"] = list(reversed(s2["operations"]))
    r1 = mpc.evaluate_multiplayer_convergence(**s1)
    r2 = mpc.evaluate_multiplayer_convergence(**s2)
    assert r1["verdict"] == r2["verdict"] == mpc.VERDICT_COMPLETE
    assert r1["report_seal"] == r2["report_seal"]

    # Meaning-inverting: winner <-> loser swap on conflict with contradictory claim handled;
    # converged <-> lagging flip blocked
    s_flip = _base_complete_source()
    s_flip["replicas"][0] = _mk_replica("rep-1", "subject-1", last_seen_seq=3, state_digest=ROOM_DIG, claimed_status="lagging")
    assert mpc.evaluate_multiplayer_convergence(**s_flip)["verdict"] == mpc.VERDICT_BLOCKED

    # Held-out polarity hedging/minimizing/negating synonyms -> unknown_polarity / blocked (never clean)
    for bad_lbl in ("mostly-converged", "effectively-live", "near-complete-view", "allegedly_synced", "not_converged"):
        sp = _base_complete_source()
        sp["declared_label"] = bad_lbl
        ver = mpc.evaluate_multiplayer_convergence(**sp)["verdict"]
        assert ver in (mpc.VERDICT_UNKNOWN_POLARITY, mpc.VERDICT_BLOCKED), bad_lbl


@pytest.mark.parametrize("scope_lbl", ["bounded_case", "narrow_slice", "whole_room", None])
def test_probe_zero_denominators_unknown_under_every_scope(scope_lbl: str | None) -> None:
    inv = _mk_inv([], [], [], [], [], [], [], [], seqs=[], target_seq=0, target_digest=ROOM_DIG, scope=scope_lbl)
    rep = mpc.evaluate_multiplayer_convergence(
        convergence_run_id="mpc-zero-room",
        inventory=inv,
        participants=[],
        replicas=[],
        operations=[],
        conflicts=[],
        views=[],
        mentions=[],
        presence=[],
        declared_scope=scope_lbl,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == mpc.VERDICT_UNKNOWN
    forged = copy.deepcopy(rep)
    forged["verdict"] = mpc.VERDICT_COMPLETE
    forged["convergence_phase"] = "reconciled"
    forged["room_converged"] = True
    forged["reasons"] = []
    forged["report_seal"] = mpc.compute_report_seal(forged)
    with pytest.raises(mpc.MultiplayerConvergenceFailure):
        mpc.verify_report_seal_and_rederive(forged)


def test_probe_record_binding_encoded_declared_labels() -> None:
    b64_bad = base64.b64encode(b"not converged").decode("ascii")
    for bad in (b64_bad, "mostly%20live", "effectively_synced"):
        src = _base_complete_source()
        src["replicas"][0] = _mk_replica("rep-1", "subject-1", label=bad)
        ver = mpc.evaluate_multiplayer_convergence(**src)["verdict"]
        assert ver in (mpc.VERDICT_UNKNOWN_POLARITY, mpc.VERDICT_BLOCKED), bad


def test_negative_matrix_types_policy_forgery_and_secrets() -> None:
    # Type coercion: string-bool, bool-as-int, float/NaN/Infinity, huge int
    src = _base_complete_source()
    with pytest.raises(mpc.MultiplayerConvergenceFailure):
        mpc.evaluate_multiplayer_convergence(**{**src, "policy": {"max_participants": True}})
    with pytest.raises(mpc.MultiplayerConvergenceFailure):
        mpc.evaluate_multiplayer_convergence(**{**src, "policy": {"max_participants": 10**400}})
    with pytest.raises(mpc.MultiplayerConvergenceFailure):
        mpc.evaluate_multiplayer_convergence(**{**src, "policy": {"max_participants": math.nan}})
    with pytest.raises(mpc.MultiplayerConvergenceFailure):
        mpc.evaluate_multiplayer_convergence(**{**src, "policy": {"max_participants": 1.5}})
    with pytest.raises(mpc.MultiplayerConvergenceFailure):
        mpc.evaluate_multiplayer_convergence(**{**src, "policy": {"require_existence_hiding": "false"}})
    with pytest.raises(mpc.MultiplayerConvergenceFailure, match="weakened_policy_floor"):
        mpc.evaluate_multiplayer_convergence(**{**src, "policy": {"require_existence_hiding": False}})
    with pytest.raises(mpc.MultiplayerConvergenceFailure, match="unknown_key"):
        mpc.evaluate_multiplayer_convergence(**{**src, "policy": {"trust_labels": True}})

    # Forgery / resealed verdict flip rejected on every surface
    src_part = _base_complete_source()
    src_part["replicas"][1] = _mk_replica("rep-2", "guest-1", last_seen_seq=2, state_digest=ROOM_DIG, claimed_status="lagging")
    rep_part = mpc.evaluate_multiplayer_convergence(**src_part)
    assert rep_part["verdict"] == mpc.VERDICT_PARTIAL
    forged = copy.deepcopy(rep_part)
    forged["verdict"] = mpc.VERDICT_COMPLETE
    forged["convergence_phase"] = "reconciled"
    forged["room_converged"] = True
    forged["report_seal"] = mpc.compute_report_seal(forged)
    for fn in (
        mpc.export_mpc_kg_triples,
        mpc.project_to_portal_hub,
        mpc.project_to_model_gateway,
        mpc.project_to_policy_compile,
    ):
        with pytest.raises(mpc.MultiplayerConvergenceFailure):
            fn(forged)

    # Missing seal -> typed failure, never raw KeyError
    rep_ok = mpc.evaluate_multiplayer_convergence(**src)
    no_seal = copy.deepcopy(rep_ok)
    no_seal.pop("report_seal", None)
    with pytest.raises(mpc.MultiplayerConvergenceFailure, match="missing_seal"):
        mpc.export_mpc_kg_triples(no_seal)

    # Cross-fleet replay & secret redaction
    assert mpc.evaluate_multiplayer_convergence(**{**src, "fleet_id": "fleet-other"})["verdict"] == mpc.VERDICT_BLOCKED
    fake_tok = "ghp_" + "Q" * 36
    rep_sec = mpc.evaluate_multiplayer_convergence(**{**src, "declared_label": fake_tok})
    assert rep_sec["verdict"] == mpc.VERDICT_BLOCKED
    assert fake_tok not in str(rep_sec)
    assert rep_sec["counts"]["secret_redactions_count"] >= 1
    assert mpc.evaluate_multiplayer_convergence(**{**src, "declared_label": "declared-done"})["verdict"] == mpc.VERDICT_BLOCKED

    # Boundary-at-floor policy accepted
    floor_pol = {**mpc.DEFAULT_POLICY, "max_participants": 3, "max_replicas": 3, "max_operations": 3, "max_lag_sequences": 0, "max_staleness_seconds": 300}
    assert mpc.evaluate_multiplayer_convergence(**{**src, "policy": floor_pol})["verdict"] == mpc.VERDICT_COMPLETE

    # Resealed flips from every non-complete verdict + count mutations rejected on every surface
    src_unk = _base_complete_source()
    src_unk["views"][0] = _mk_view("vw-1", "guest-1", ["item-a", "item-b"], hidden_count=None, unknown_count=None, room_total=3)
    rep_unk = mpc.evaluate_multiplayer_convergence(**src_unk)
    assert rep_unk["verdict"] == mpc.VERDICT_UNKNOWN

    src_pol = _base_complete_source()
    src_pol["declared_label"] = "mostly-converged"
    rep_pol = mpc.evaluate_multiplayer_convergence(**src_pol)
    assert rep_pol["verdict"] == mpc.VERDICT_UNKNOWN_POLARITY

    src_blk = _base_complete_source()
    src_blk["conflicts"] = []
    _re_inv(src_blk)
    rep_blk = mpc.evaluate_multiplayer_convergence(**src_blk)
    assert rep_blk["verdict"] == mpc.VERDICT_BLOCKED

    for base_r in (rep_unk, rep_pol, rep_blk):
        f_r = copy.deepcopy(base_r)
        f_r["verdict"] = mpc.VERDICT_COMPLETE
        f_r["convergence_phase"] = "reconciled"
        f_r["room_converged"] = True
        f_r["report_seal"] = mpc.compute_report_seal(f_r)
        for fn in (
            mpc.export_mpc_kg_triples,
            mpc.project_to_portal_hub,
            mpc.project_to_model_gateway,
            mpc.project_to_policy_compile,
        ):
            with pytest.raises(mpc.MultiplayerConvergenceFailure):
                fn(f_r)

    # Resealed count/predicate mutations on clean case rejected
    for field_mut in ("view_unknown", "replica_lagging", "ghost_records", "room_converged_false"):
        mut = copy.deepcopy(rep_ok)
        if field_mut == "view_unknown":
            mut["filtered_view_denominator"]["unknown"] = 1
            mut["filtered_view_denominator"]["visible"] = 1
            mut["counts"]["view_unknown"] = 1
            mut["counts"]["view_visible"] = 1
        elif field_mut == "replica_lagging":
            mut["replica_denominator"]["lagging"] = 1
            mut["replica_denominator"]["converged"] = 2
            mut["counts"]["replica_lagging"] = 1
            mut["counts"]["replica_converged"] = 2
        elif field_mut == "ghost_records":
            mut["ghost_records"] = ["ghost-1"]
            mut["counts"]["ghost_records_count"] = 1
        elif field_mut == "room_converged_false":
            mut["room_converged"] = False
        mut["report_seal"] = mpc.compute_report_seal(mut)
        with pytest.raises(mpc.MultiplayerConvergenceFailure):
            mpc.export_mpc_kg_triples(mut)

    # Benign resealed-identical still exports
    ident = copy.deepcopy(rep_ok)
    ident["report_seal"] = mpc.compute_report_seal(ident)
    assert mpc.export_mpc_kg_triples(ident)["verification_mode"] == "seal_and_shape_only_not_source_rederived"
    assert mpc.project_to_policy_compile(ident, source=src)["policy_gate_pass"] is True


# ---------------------------------------------------------------------------
# Item 0 permanent negative tests (PiRoam #7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ops_seqs", "inv_seqs", "target_seq", "expect_min_gaps"),
    [
        ([1, 2, 4], [1, 2, 4], 4, 1),          # omitted middle sequence
        ([1, 2], [1, 2], 4, 2),                # target beyond inventory
        ([2, 3, 4], [2, 3, 4], 4, 1),          # omitted leading sequence 1
        ([1, 3], [1, 3], 4, 2),                # omitted middle + end-adjacent
        ([10, 11, 12], [10, 11, 12], 12, 9),   # renumbered inventory starting past 1
    ],
)
def test_item0_sequence_gap_by_inventory_shrink_rejected(
    ops_seqs: list[int],
    inv_seqs: list[int],
    target_seq: int,
    expect_min_gaps: int,
) -> None:
    src = _base_complete_source()
    ops = []
    for idx, seq_no in enumerate(ops_seqs, start=1):
        dig = mpc.compute_digest(f"shrink-op-{idx}-{seq_no}")
        ops.append(
            _mk_op(
                f"op-{idx}",
                seq_no,
                "subject-1",
                "item-a",
                dig,
                kind="update",
            )
        )
    src["operations"] = ops
    src["conflicts"] = []
    inv = dict(src["inventory"])
    inv["declared_operation_ids"] = [o["operation_id"] for o in ops]
    inv["declared_operation_count"] = len(ops)
    inv["declared_conflict_ids"] = []
    inv["declared_conflict_count"] = 0
    inv["declared_sequence_numbers"] = list(inv_seqs)
    inv["target_seq"] = target_seq
    src["inventory"] = _seal(inv, mpc.compute_inventory_seal, "inventory_seal")
    for i, r in enumerate(src["replicas"]):
        rd = dict(r)
        rd["last_seen_seq"] = target_seq
        rd["target_seq"] = target_seq
        src["replicas"][i] = _seal(rd, mpc.compute_replica_seal, "replica_seal")

    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] != mpc.VERDICT_COMPLETE
    assert rep["sequence_denominator"]["gaps"] >= expect_min_gaps
    assert rep["sequence_denominator"]["reconciled"] is True
    assert any("sequence_gap:" in v for v in rep["sequence_violations"])


def test_item0_sequence_duplicate_padding_over_gap_rejected() -> None:
    src = _base_complete_source()
    dup_dig = mpc.compute_digest("dup-pad-2")
    op1 = _mk_op("op-1", 1, "subject-1", "item-a", mpc.compute_digest("pad-1"), kind="create")
    op2a = _mk_op("op-2a", 2, "subject-1", "item-b", dup_dig, kind="update")
    op2b = _mk_op("op-2b", 2, "subject-1", "item-b", dup_dig, kind="update")
    op4 = _mk_op("op-4", 4, "subject-1", "item-c", mpc.compute_digest("pad-4"), kind="update")
    src["operations"] = [op1, op2a, op2b, op4]
    src["conflicts"] = []
    inv = dict(src["inventory"])
    inv["declared_operation_ids"] = ["op-1", "op-2a", "op-2b", "op-4"]
    inv["declared_operation_count"] = 4
    inv["declared_conflict_ids"] = []
    inv["declared_conflict_count"] = 0
    inv["declared_sequence_numbers"] = [1, 2, 4]
    inv["target_seq"] = 4
    src["inventory"] = _seal(inv, mpc.compute_inventory_seal, "inventory_seal")
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_BLOCKED
    assert rep["sequence_denominator"]["gaps"] >= 1


def test_item0_record_binding_ghosts_rejected() -> None:
    # 1. Ghost operation target item (not in inventory)
    src_op = _base_complete_source()
    op1 = dict(src_op["operations"][0])
    op1["target_item_id"] = "ghost-item-99"
    src_op["operations"][0] = _seal(op1, mpc.compute_operation_seal, "operation_seal")
    rep_op = mpc.evaluate_multiplayer_convergence(**src_op)
    assert rep_op["verdict"] != mpc.VERDICT_COMPLETE
    assert any("ghost_operation_target" in g for g in rep_op["ghost_records"])

    # 2. Conflict target != operations' target
    src_cnf = _base_complete_source()
    c1 = dict(src_cnf["conflicts"][0])
    c1["target_item_id"] = "item-a"
    src_cnf["conflicts"][0] = _seal(c1, mpc.compute_conflict_seal, "conflict_seal")
    rep_cnf = mpc.evaluate_multiplayer_convergence(**src_cnf)
    assert rep_cnf["verdict"] == mpc.VERDICT_BLOCKED
    assert any("conflict_target_mismatch" in v for v in rep_cnf["binding_violations"])

    # 3. Mention token != candidate
    src_mnt = _base_complete_source()
    m0 = dict(src_mnt["mentions"][0])
    m0["mention_token"] = "@other-person"
    src_mnt["mentions"][0] = _seal(m0, mpc.compute_mention_seal, "mention_seal")
    rep_mnt = mpc.evaluate_multiplayer_convergence(**src_mnt)
    assert rep_mnt["verdict"] == mpc.VERDICT_BLOCKED
    assert any("mention_token_candidate_mismatch" in v for v in rep_mnt["binding_violations"])

    # 4. Final operation state_digest_after != room target_digest
    src_dig = _base_complete_source()
    op_last = dict(src_dig["operations"][2])
    op_last["state_digest_after"] = mpc.compute_digest("swapped-room-digest")
    src_dig["operations"][2] = _seal(op_last, mpc.compute_operation_seal, "operation_seal")
    rep_dig = mpc.evaluate_multiplayer_convergence(**src_dig)
    assert rep_dig["verdict"] == mpc.VERDICT_BLOCKED
    assert any("final_op_digest_mismatch_target" in c for c in rep_dig["contradictions"])

    # 5. Ghost parent operation reference
    src_par = _base_complete_source()
    op_p = dict(src_par["operations"][1])
    op_p["parent_operation_id"] = "op-cross-room-99"
    src_par["operations"][1] = _seal(op_p, mpc.compute_operation_seal, "operation_seal")
    rep_par = mpc.evaluate_multiplayer_convergence(**src_par)
    assert rep_par["verdict"] != mpc.VERDICT_COMPLETE
    assert any("ghost_parent_operation" in g for g in rep_par["ghost_records"])


@pytest.mark.parametrize(
    "bad_scope",
    ["entireroomview", "custom_scope_xyz", "almost_filtered", "room_ish", "all_things_here"],
)
def test_item0_unknown_view_scope_never_completes(bad_scope: str) -> None:
    src = _base_complete_source()
    vw = dict(src["views"][0])
    vw["view_scope"] = bad_scope
    src["views"][0] = _seal(vw, mpc.compute_view_seal, "view_seal")
    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] != mpc.VERDICT_COMPLETE
    assert any("unknown_view_scope" in u for u in rep["unknown_kinds"])


@pytest.mark.parametrize(
    ("field_target", "bad_val"),
    [
        ("mention_token", "ghp_" + "Z" * 36),
        ("mention_token", "AKIA" + "ABCD1234EFGH5678"),
        ("identity_label", "/home/exampleuser/notes"),
        ("identity_label", "C:\\Users\\exampleuser\\docs"),
        ("identity_label", "guest-user@example.org"),
        ("order_hint", "/Users/exampleuser/private"),
        ("error_message", "bearer " + "ab12cd34ef56gh78"),
    ],
)
def test_item0_secret_or_home_path_label_demotes_verdict(field_target: str, bad_val: str) -> None:
    src = _base_complete_source()
    if field_target == "mention_token":
        rec = dict(src["mentions"][0])
        rec["mention_token"] = bad_val
        src["mentions"][0] = _seal(rec, mpc.compute_mention_seal, "mention_seal")
    elif field_target == "identity_label":
        rec = dict(src["presence"][1])
        rec["identity_label"] = bad_val
        src["presence"][1] = _seal(rec, mpc.compute_presence_seal, "presence_seal")
    elif field_target == "order_hint":
        rec = dict(src["views"][0])
        rec["order_hint"] = bad_val
        src["views"][0] = _seal(rec, mpc.compute_view_seal, "view_seal")
    elif field_target == "error_message":
        rec = dict(src["views"][0])
        rec["error_message"] = bad_val
        src["views"][0] = _seal(rec, mpc.compute_view_seal, "view_seal")

    rep = mpc.evaluate_multiplayer_convergence(**src)
    assert rep["verdict"] == mpc.VERDICT_BLOCKED
    assert rep["counts"]["secret_redactions_count"] >= 1
    assert bad_val not in str(rep)
    assert any("secret_or_identifier_in_record" in v for v in rep["binding_violations"])


# ---------------------------------------------------------------------------
# Item 0 (trend3 #1) — duplicate presence collapse & reconciliation
# ---------------------------------------------------------------------------


def _re_inv_mpc(src: dict[str, Any]) -> None:
    src["inventory"] = _mk_inv(
        src["participants"],
        src["replicas"],
        src["operations"],
        src["conflicts"],
        src["views"],
        src["inventory"]["declared_item_ids"],
        src["mentions"],
        src["presence"],
        seqs=src["inventory"]["declared_sequence_numbers"],
        scope=src["declared_scope"],
    )


def test_item0_presence_contradictory_joined_left_both_orders_blocked() -> None:
    for first, second in (("joined", "left"), ("left", "joined")):
        src = _base_complete_source()
        src["presence"][0] = _mk_presence("prs-1", "subject-1", hb=T_LIVE, claimed_state=first, reported_in_count=True)
        src["presence"].append(_mk_presence("prs-1b", "subject-1", hb=T_LIVE, claimed_state=second, reported_in_count=True))
        _re_inv_mpc(src)
        rep = mpc.evaluate_multiplayer_convergence(**src)
        assert rep["verdict"] == mpc.VERDICT_BLOCKED, (first, second)
        assert any("duplicate_contradictory_presence" in v for v in rep["presence_violations"])
        assert rep["presence_denominator"]["unknown"] >= 1


def test_item0_presence_three_way_alias_and_hidden_duplicate_blocked() -> None:
    # Three-way duplicate with different states
    src3 = _base_complete_source()
    src3["presence"].append(_mk_presence("prs-1b", "subject-1", hb=T_LIVE, claimed_state="joined", reported_in_count=True))
    src3["presence"].append(_mk_presence("prs-1c", "subject-1", hb=T_LIVE, claimed_state="left", reported_in_count=True))
    _re_inv_mpc(src3)
    rep3 = mpc.evaluate_multiplayer_convergence(**src3)
    assert rep3["verdict"] == mpc.VERDICT_BLOCKED
    assert any("duplicate_contradictory_presence" in v for v in rep3["presence_violations"])

    # Duplicate under participant alias/id variant with contradictory heartbeat
    src_al = _base_complete_source()
    src_al["presence"].append(_mk_presence("prs-alias", "SUBJECT_1", hb="2026-12-30T11:55:00Z", claimed_state="idle", reported_in_count=True))
    _re_inv_mpc(src_al)
    rep_al = mpc.evaluate_multiplayer_convergence(**src_al)
    assert rep_al["verdict"] == mpc.VERDICT_BLOCKED
    assert any("duplicate_contradictory_presence" in v for v in rep_al["presence_violations"])

    # Hidden participant contradictory duplicate blocked
    src_h = _base_complete_source()
    src_h["presence"].append(_mk_presence("prs-3b", "hidden-1", hb=T_LIVE, claimed_state="left", reported_in_count=False))
    _re_inv_mpc(src_h)
    rep_h = mpc.evaluate_multiplayer_convergence(**src_h)
    assert rep_h["verdict"] == mpc.VERDICT_BLOCKED
    assert any("duplicate_contradictory_presence" in v for v in rep_h["presence_violations"])


def test_item0_presence_exact_duplicates_dedupe_without_padding_counts() -> None:
    # Exact duplicate with same presence_id completes with unchanged counts
    src_same = _base_complete_source()
    src_same["presence"].append(dict(src_same["presence"][0]))
    rep_same = mpc.evaluate_multiplayer_convergence(**src_same)
    assert rep_same["verdict"] == mpc.VERDICT_COMPLETE
    assert rep_same["counts"]["presence_total"] == 3
    assert rep_same["presence_denominator"]["joined"] == 3

    # Exact duplicate with different presence_id (identical in every reconciled field) dedupes without padding counts
    src_diff_id = _base_complete_source()
    src_diff_id["presence"].append(_mk_presence("prs-1-dup", "subject-1", hb=T_LIVE, claimed_state="joined", reported_in_count=True))
    _re_inv_mpc(src_diff_id)
    rep_diff = mpc.evaluate_multiplayer_convergence(**src_diff_id)
    assert rep_diff["verdict"] == mpc.VERDICT_COMPLETE
    assert rep_diff["counts"]["presence_total"] == 3
    assert rep_diff["presence_denominator"]["joined"] == 3

    # Differing presence_id duplicate with same presence_id key (contradictory) is blocked
    src_coll = _base_complete_source()
    src_coll["presence"].append(_mk_presence("prs-1", "subject-1", hb=T_LIVE, claimed_state="left", reported_in_count=True))
    rep_coll = mpc.evaluate_multiplayer_convergence(**src_coll)
    assert rep_coll["verdict"] == mpc.VERDICT_BLOCKED
    assert any("contradictory_duplicate_presence" in v for v in rep_coll["presence_violations"])
