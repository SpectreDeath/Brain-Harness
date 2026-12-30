"""Comprehensive core, probe, and negative-test suite for PiRoam #4 durable turn ledger."""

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

from _compose import durable_turn_ledger as dtl  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T1 = "2026-12-30T11:00:00Z"
T2 = "2026-12-30T11:01:00Z"
T3 = "2026-12-30T11:02:00Z"
T4 = "2026-12-30T11:03:00Z"
T_FUTURE = "2026-12-31T12:00:00Z"

DIG_I1 = dtl.compute_digest("intent-1")
DIG_E1 = dtl.compute_digest("entry-1")
DIG_E2 = dtl.compute_digest("entry-2")
DIG_I2 = dtl.compute_digest("intent-2")
DIG_E3 = dtl.compute_digest("entry-3")
DIG_E4 = dtl.compute_digest("entry-4")
DIG_OTHER = dtl.compute_digest("substituted")


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out.pop(key, None)
    out[key] = fn(out)
    return out


def _mk_session(
    session_id: str = "ses-a",
    worker_id: str = "lane-1",
    *,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    crashed: bool = False,
    turns_before_crash: int | None = None,
    declared_seqs: list[int] | None = None,
    durability_label: str | None = None,
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": dtl.SESSION_SCHEMA,
            "session_id": session_id,
            "worker_id": worker_id,
            "fleet_id": fleet_id,
            "surface": surface,
            "crashed": crashed,
            "turns_before_crash": turns_before_crash,
            "declared_sequence_numbers": declared_seqs if declared_seqs is not None else [1, 2],
            "declared_durability_label": durability_label,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dtl.compute_session_seal,
        "session_seal",
    )


def _mk_entry(
    entry_id: str,
    session_id: str,
    seq_no: int,
    kind: str,
    *,
    worker_id: str = "lane-1",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    mutating: bool = False,
    intent_id: str | None = None,
    intent_digest: str | None = DIG_I1,
    entry_digest: str | None = None,
    idem_key: str | None = None,
    idem_bound_digest: str | None = None,
    persisted_order: int | None = 1,
    shown_order: int | None = 2,
    executed_order: int | None = 3,
    next_turn_order: int | None = None,
    durability_status: str = "persisted",
    durability_label: str | None = None,
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    edig = entry_digest or dtl.compute_digest(f"entry-{entry_id}-{seq_no}")
    return _seal(
        {
            "schema": dtl.ENTRY_SCHEMA,
            "entry_id": entry_id,
            "session_id": session_id,
            "worker_id": worker_id,
            "fleet_id": fleet_id,
            "surface": surface,
            "sequence_no": seq_no,
            "entry_kind": kind,
            "mutating": mutating,
            "intent_id": intent_id,
            "intent_digest": intent_digest,
            "entry_digest": edig,
            "idempotency_key": idem_key,
            "idempotency_bound_digest": idem_bound_digest,
            "persisted_order": persisted_order,
            "shown_order": shown_order,
            "executed_order": executed_order,
            "next_turn_order": next_turn_order,
            "durability_status": durability_status,
            "declared_durability_label": durability_label,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dtl.compute_entry_seal,
        "entry_seal",
    )


def _mk_storage(
    event_id: str = "str-1",
    session_id: str = "ses-a",
    seq_no: int = 1,
    entry_id: str | None = "ent-1",
    *,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    status: str = "ok",
    shown_despite_failure: bool = False,
    durability_label: str | None = None,
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": dtl.STORAGE_EVENT_SCHEMA,
            "event_id": event_id,
            "session_id": session_id,
            "sequence_no": seq_no,
            "entry_id": entry_id,
            "fleet_id": fleet_id,
            "surface": surface,
            "storage_status": status,
            "shown_despite_failure": shown_despite_failure,
            "declared_durability_label": durability_label,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dtl.compute_storage_event_seal,
        "storage_event_seal",
    )


def _mk_resume(
    resume_id: str,
    session_id: str,
    seq_no: int,
    replayed_digest: str | None,
    original_digest: str | None,
    *,
    original_session_id: str | None = None,
    worker_id: str = "lane-1",
    original_worker_id: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    replay_status: str = "restored",
    reconciled: bool = True,
    consent_recorded: bool = True,
    credentials_delivered: bool = True,
    context_delivered: bool = True,
    worker_binding_verified: bool = True,
    session_binding_verified: bool = True,
    rec_at: str = T3,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": dtl.RESUME_EVENT_SCHEMA,
            "resume_id": resume_id,
            "session_id": session_id,
            "original_session_id": original_session_id or session_id,
            "worker_id": worker_id,
            "original_worker_id": original_worker_id or worker_id,
            "fleet_id": fleet_id,
            "surface": surface,
            "sequence_no": seq_no,
            "replayed_entry_digest": replayed_digest,
            "original_entry_digest": original_digest,
            "replay_status": replay_status,
            "reconciled": reconciled,
            "consent_recorded": consent_recorded,
            "credentials_delivered": credentials_delivered,
            "context_delivered": context_delivered,
            "worker_binding_verified": worker_binding_verified,
            "session_binding_verified": session_binding_verified,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dtl.compute_resume_event_seal,
        "resume_seal",
    )


def _re_inv(case: dict[str, Any]) -> None:
    sessions = case.get("sessions") or []
    entries = case.get("entries") or []
    storage = case.get("storage_events") or []
    resumes = case.get("resume_events") or []
    sids = sorted({dtl._canon_id(s["session_id"]) for s in sessions})
    eids = sorted({dtl._canon_id(e["entry_id"]) for e in entries})
    stids = sorted({dtl._canon_id(x["event_id"]) for x in storage})
    rids = sorted({dtl._canon_id(r["resume_id"]) for r in resumes})
    sbs = {
        dtl._canon_id(s["session_id"]): s["declared_sequence_numbers"]
        for s in sessions
        if s.get("declared_sequence_numbers") is not None
    }
    case["inventory"] = _seal(
        {
            "schema": dtl.INVENTORY_SCHEMA,
            "inventory_id": "inv-1",
            "declared_session_count": len(sids),
            "declared_session_ids": sids,
            "declared_entry_count": len(eids),
            "declared_entry_ids": eids,
            "declared_storage_event_count": len(stids),
            "declared_storage_event_ids": stids,
            "declared_resume_event_count": len(rids),
            "declared_resume_event_ids": rids,
            "declared_sequences_by_session": sbs,
            "declared_scope": case.get("declared_scope"),
            "fleet_id": case.get("fleet_id"),
            "surface": case.get("surface", "generic_fixture"),
            "declared_label": None,
        },
        dtl.compute_inventory_seal,
        "inventory_seal",
    )


def _clean_case(*, crashed_recovered: bool = False) -> dict[str, Any]:
    entries = [
        _mk_entry(
            "ent-1", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1,
            idem_key="idem-op-1", idem_bound_digest=DIG_I1,
            persisted_order=1, shown_order=2, executed_order=3, rec_at=T1,
        ),
        _mk_entry(
            "ent-2", "ses-a", 2, "result",
            mutating=False, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E2,
            persisted_order=4, shown_order=5, executed_order=None, next_turn_order=6, rec_at=T2,
        ),
    ]
    resumes: list[dict[str, Any]] = []
    if crashed_recovered:
        resumes = [
            _mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, rec_at=T3),
            _mk_resume("res-2", "ses-a", 2, DIG_E2, DIG_E2, rec_at=T4),
        ]
    case: dict[str, Any] = {
        "ledger_run_id": "run-dtl-a",
        "surface": "generic_fixture",
        "node_id": "dtl-unit-1",
        "fleet_id": "fleet-a",
        "as_of_utc": AS_OF,
        "sessions": [
            _mk_session(
                "ses-a", "lane-1",
                crashed=crashed_recovered,
                turns_before_crash=2 if crashed_recovered else None,
                declared_seqs=[1, 2],
            ),
        ],
        "entries": entries,
        "storage_events": [_mk_storage("str-1", "ses-a", 1, "ent-1", status="ok")],
        "resume_events": resumes,
        "policy": None,
        "declared_label": None,
        "declared_scope": "bounded_ledger",
    }
    _re_inv(case)
    return case


def test_clean_complete_crashed_recovery_and_determinism() -> None:
    c1 = _clean_case(crashed_recovered=False)
    r1 = dtl.evaluate_durable_turn_ledger(**c1)
    assert r1["verdict"] == dtl.VERDICT_LEDGER_COMPLETE
    assert r1["ledger_phase"] == "reconciled"
    assert r1["absence_claimable"] is False
    assert r1["ordering_denominator"] == {
        "declared_total": 2, "present": 2, "gaps": 0, "duplicates": 0,
        "unknown": 0, "extra_undeclared": 0, "reconciled": True,
    }
    assert r1["crash_replay_denominator"] == {
        "turns_before_crash": 0, "restored": 0, "declared_lost": 0, "unknown": 0, "reconciled": True,
    }

    # Crashed and cleanly recovered completes!
    c_cr = _clean_case(crashed_recovered=True)
    r_cr = dtl.evaluate_durable_turn_ledger(**c_cr)
    assert r_cr["verdict"] == dtl.VERDICT_LEDGER_COMPLETE
    assert r_cr["crash_replay_denominator"] == {
        "turns_before_crash": 2, "restored": 2, "declared_lost": 0, "unknown": 0, "reconciled": True,
    }

    # Meaning-preserving transforms: key ordering, ID spelling variants, timestamp formats
    c_mp = _clean_case()
    c_mp["sessions"][0] = _seal(
        {k: c_mp["sessions"][0][k] for k in reversed(list(c_mp["sessions"][0].keys()))} | {"session_id": "SES_A", "recorded_at_utc": "2026-12-30T11:00:00.000+00:00"},
        dtl.compute_session_seal, "session_seal",
    )
    c_mp["entries"][0] = _seal(
        {**c_mp["entries"][0], "session_id": "ses-a", "recorded_at_utc": "2026-12-30T11:00:00.000000Z"},
        dtl.compute_entry_seal, "entry_seal",
    )
    c_mp["entries"][1] = _seal(
        {**c_mp["entries"][1], "session_id": "Ses_A", "recorded_at_utc": "2026-12-30T11:01:00+00:00"},
        dtl.compute_entry_seal, "entry_seal",
    )
    _re_inv(c_mp)
    r_mp = dtl.evaluate_durable_turn_ledger(**c_mp)
    assert r_mp["verdict"] == dtl.VERDICT_LEDGER_COMPLETE

    # Boundary sequence at floor accepted; below floor blocked
    c_fl = _clean_case()
    c_fl["policy"] = {**dtl.DEFAULT_POLICY, "min_sequence_floor": 1}
    assert dtl.evaluate_durable_turn_ledger(**c_fl)["verdict"] == dtl.VERDICT_LEDGER_COMPLETE

    c_below = _clean_case()
    c_below["policy"] = {**dtl.DEFAULT_POLICY, "min_sequence_floor": 5}
    r_below = dtl.evaluate_durable_turn_ledger(**c_below)
    assert r_below["verdict"] == dtl.VERDICT_BLOCKED
    assert any("sequence_below_floor" in x for x in r_below["reasons"])


def test_persist_before_show_execute_and_ordering_invariants() -> None:
    # Shown-but-unpersisted & shown-before-persisted & equal order -> blocked
    for kw in (
        {"persisted_order": None, "durability_status": "unpersisted", "shown_order": 2},
        {"persisted_order": 3, "shown_order": 2},
        {"persisted_order": 2, "shown_order": 2},
    ):
        c = _clean_case()
        c["entries"][0] = _mk_entry(
            "ent-1", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1,
            idem_key="idem-op-1", idem_bound_digest=DIG_I1, **kw,
        )
        r = dtl.evaluate_durable_turn_ledger(**c)
        assert r["verdict"] == dtl.VERDICT_BLOCKED
        assert r["persist_order_violations"]

    # Executed-but-unrecorded & executed-before-persisted -> blocked
    for kw in (
        {"persisted_order": None, "durability_status": "unpersisted", "shown_order": None, "executed_order": 2},
        {"persisted_order": 5, "shown_order": None, "executed_order": 3},
    ):
        c = _clean_case()
        c["entries"][0] = _mk_entry(
            "ent-1", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1,
            idem_key="idem-op-1", idem_bound_digest=DIG_I1, **kw,
        )
        r = dtl.evaluate_durable_turn_ledger(**c)
        assert r["verdict"] == dtl.VERDICT_BLOCKED
        assert r["persist_order_violations"]

    # Result persisted after next turn -> blocked
    c_nt = _clean_case()
    c_nt["entries"][1] = _mk_entry(
        "ent-2", "ses-a", 2, "result",
        intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E2,
        persisted_order=7, shown_order=8, executed_order=None, next_turn_order=6, rec_at=T2,
    )
    assert dtl.evaluate_durable_turn_ledger(**c_nt)["verdict"] == dtl.VERDICT_BLOCKED

    # Out-of-order entries within session -> named & blocked (never silently sorted)
    c_ooo = _clean_case()
    c_ooo["entries"] = list(reversed(c_ooo["entries"]))
    r_ooo = dtl.evaluate_durable_turn_ledger(**c_ooo)
    assert r_ooo["verdict"] == dtl.VERDICT_BLOCKED
    assert r_ooo["out_of_order_entries"]

    # Interleaved sessions -> named & blocked
    c_int = _clean_case()
    c_int["sessions"].append(_mk_session("ses-b", "lane-2", declared_seqs=[1]))
    c_int["entries"] = [
        c_int["entries"][0],
        _mk_entry("ent-b1", "ses-b", 1, "intent", worker_id="lane-2", intent_id="int-b1", intent_digest=DIG_I2, entry_digest=DIG_E3),
        c_int["entries"][1],
    ]
    _re_inv(c_int)
    r_int = dtl.evaluate_durable_turn_ledger(**c_int)
    assert r_int["verdict"] == dtl.VERDICT_BLOCKED
    assert "ses_a" in r_int["interleaved_sessions"]

    # Clock-skewed entry -> named & not clean
    c_ck = _clean_case()
    c_ck["entries"][1] = _mk_entry(
        "ent-2", "ses-a", 2, "result",
        intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E2,
        persisted_order=4, shown_order=5, executed_order=None, next_turn_order=6,
        rec_at="2026-12-30T10:00:00Z",  # earlier than T1!
    )
    r_ck = dtl.evaluate_durable_turn_ledger(**c_ck)
    assert r_ck["verdict"] == dtl.VERDICT_PARTIAL
    assert r_ck["clock_skewed_entries"]

    # Sequence gap & sequence duplicate (different entry_ids, same seq) reconciled in ordering_denominator
    c_gap = _clean_case()
    c_gap["sessions"][0] = _mk_session("ses-a", "lane-1", declared_seqs=[1, 2, 3], durability_label="durable")
    _re_inv(c_gap)
    r_gap = dtl.evaluate_durable_turn_ledger(**c_gap)
    assert r_gap["verdict"] != dtl.VERDICT_LEDGER_COMPLETE
    assert r_gap["ordering_denominator"] == {
        "declared_total": 3, "present": 2, "gaps": 1, "duplicates": 0,
        "unknown": 0, "extra_undeclared": 0, "reconciled": True,
    }
    assert r_gap["sequence_gaps"]
    assert r_gap["contradictions"]

    c_dup_seq = _clean_case()
    c_dup_seq["entries"].append(
        _mk_entry(
            "ent-1-dup", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E4,
            idem_key="idem-op-1", idem_bound_digest=DIG_I1,
        )
    )
    _re_inv(c_dup_seq)
    r_dup_seq = dtl.evaluate_durable_turn_ledger(**c_dup_seq)
    assert r_dup_seq["verdict"] == dtl.VERDICT_BLOCKED
    assert r_dup_seq["ordering_denominator"]["duplicates"] == 1
    assert r_dup_seq["ordering_denominator"]["reconciled"] is True
    assert r_dup_seq["sequence_duplicates"]


def test_crash_window_idempotency_replay_and_storage_honesty() -> None:
    # Intent without result = outcome unknown (never assumed not-run)
    c_cw = _clean_case()
    c_cw["entries"] = [c_cw["entries"][0]]
    c_cw["sessions"][0] = _mk_session("ses-a", "lane-1", declared_seqs=[1])
    _re_inv(c_cw)
    r_cw = dtl.evaluate_durable_turn_ledger(**c_cw)
    assert r_cw["verdict"] == dtl.VERDICT_UNKNOWN
    assert r_cw["crash_window_unknown_intents"]

    # Mutating crash-window intent resumed WITHOUT reconciliation/consent -> blocked
    c_nc = _clean_case(crashed_recovered=True)
    c_nc["entries"] = [c_nc["entries"][0]]
    c_nc["sessions"][0] = _mk_session("ses-a", "lane-1", crashed=True, turns_before_crash=1, declared_seqs=[1])
    c_nc["resume_events"] = [_mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, reconciled=True, consent_recorded=False)]
    _re_inv(c_nc)
    r_nc = dtl.evaluate_durable_turn_ledger(**c_nc)
    assert r_nc["verdict"] == dtl.VERDICT_BLOCKED
    assert any("mutating_intent_resumed_without_reconciliation_or_consent" in x for x in r_nc["reasons"])

    # Unbound idempotency key on mutating intent -> blocked
    c_ik = _clean_case()
    c_ik["entries"][0] = _mk_entry(
        "ent-1", "ses-a", 1, "intent",
        mutating=True, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1,
        idem_key="idem-op-1", idem_bound_digest=DIG_OTHER,
    )
    r_ik = dtl.evaluate_durable_turn_ledger(**c_ik)
    assert r_ik["verdict"] == dtl.VERDICT_BLOCKED
    assert r_ik["idempotency_violations"]

    # Crash/replay denominator: unknown blocks complete; declared_lost -> partial; dropped turn -> unknown
    c_ru = _clean_case(crashed_recovered=True)
    c_ru["resume_events"][1] = _mk_resume("res-2", "ses-a", 2, DIG_E2, DIG_E2, replay_status="unknown")
    r_ru = dtl.evaluate_durable_turn_ledger(**c_ru)
    assert r_ru["verdict"] == dtl.VERDICT_UNKNOWN
    assert r_ru["crash_replay_denominator"] == {
        "turns_before_crash": 2, "restored": 1, "declared_lost": 0, "unknown": 1, "reconciled": True,
    }

    c_rl = _clean_case(crashed_recovered=True)
    c_rl["resume_events"][1] = _mk_resume("res-2", "ses-a", 2, DIG_E2, DIG_E2, replay_status="declared_lost")
    r_rl = dtl.evaluate_durable_turn_ledger(**c_rl)
    assert r_rl["verdict"] == dtl.VERDICT_PARTIAL
    assert r_rl["crash_replay_denominator"]["declared_lost"] == 1

    c_drp = _clean_case(crashed_recovered=True)
    c_drp["resume_events"] = [c_drp["resume_events"][0]]
    _re_inv(c_drp)
    r_drp = dtl.evaluate_durable_turn_ledger(**c_drp)
    assert r_drp["verdict"] == dtl.VERDICT_UNKNOWN
    assert r_drp["crash_replay_denominator"]["unknown"] == 1

    # Duplicate delivery, reordered, substituted, cross-session, cross-fleet, unbound credentials on resume -> blocked
    for mut_desc, mutate in (
        ("dup_delivery", lambda c: c["resume_events"].append(_mk_resume("res-dup", "ses-a", 1, DIG_E1, DIG_E1))),
        ("reordered", lambda c: c.__setitem__("resume_events", list(reversed(c["resume_events"])))),
        ("substituted", lambda c: c["resume_events"].__setitem__(0, _mk_resume("res-1", "ses-a", 1, DIG_OTHER, DIG_E1))),
        ("cross_session", lambda c: c["resume_events"].__setitem__(0, _mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, original_session_id="ses-other"))),
        ("cross_fleet", lambda c: c["resume_events"].__setitem__(0, _mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, fleet_id="fleet-other"))),
        ("cross_surface", lambda c: c["resume_events"].__setitem__(0, _mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, surface="portal_hub"))),
        ("creds_before_bind", lambda c: c["resume_events"].__setitem__(0, _mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, worker_binding_verified=False))),
        ("worker_mismatch", lambda c: c["resume_events"].__setitem__(0, _mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, worker_id="lane-other"))),
    ):
        c_bad = _clean_case(crashed_recovered=True)
        mutate(c_bad)
        _re_inv(c_bad)
        r_bad = dtl.evaluate_durable_turn_ledger(**c_bad)
        assert r_bad["verdict"] == dtl.VERDICT_BLOCKED, mut_desc

    # Storage failure/full/unavailable & show-then-hope -> blocked; declared durability contradicted
    for st in ("failed", "full", "unavailable"):
        c_sf = _clean_case()
        c_sf["storage_events"] = [_mk_storage("str-1", "ses-a", 1, "ent-1", status=st, shown_despite_failure=True, durability_label="durable")]
        r_sf = dtl.evaluate_durable_turn_ledger(**c_sf)
        assert r_sf["verdict"] == dtl.VERDICT_BLOCKED, st
        assert r_sf["storage_failures"]
        assert r_sf["contradictions"]


def test_probes_inventory_metamorphic_polarity_and_record_binding() -> None:
    # Absent/empty -> unknown
    assert dtl.evaluate_durable_turn_ledger(ledger_run_id="run-empty")["verdict"] == dtl.VERDICT_UNKNOWN

    # Zero-entry ledger with whole-scope label -> unknown
    c_ze = _clean_case()
    c_ze["entries"] = []
    c_ze["declared_scope"] = "entire_fleet"
    _re_inv(c_ze)
    r_ze = dtl.evaluate_durable_turn_ledger(**c_ze)
    assert r_ze["verdict"] == dtl.VERDICT_UNKNOWN
    assert "whole_scope_label_with_zero_denominator" in r_ze["reasons"]

    # Inventory weakening (dropping a session) & subset-as-whole -> blocked
    c_wk = _clean_case()
    c_wk["declared_scope"] = "fleetwide"
    c_wk["reference_inventory"] = {"session_ids": ["ses-a", "ses-b"], "entry_ids": ["ent-1", "ent-2"]}
    r_wk = dtl.evaluate_durable_turn_ledger(**c_wk)
    assert r_wk["verdict"] == dtl.VERDICT_BLOCKED
    assert any("inventory_weakened_refused" in x for x in r_wk["reasons"])

    # Meaning-inverting transforms: intent<->result swap, restored<->lost flip, session A<->B swap
    c_sw = _clean_case()
    c_sw["entries"][0] = _mk_entry("ent-1", "ses-a", 1, "result", intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1)
    c_sw["entries"][1] = _mk_entry("ent-2", "ses-a", 2, "intent", intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E2)
    assert dtl.evaluate_durable_turn_ledger(**c_sw)["verdict"] != dtl.VERDICT_LEDGER_COMPLETE

    c_rl = _clean_case(crashed_recovered=True)
    c_rl["resume_events"][0] = _mk_resume("res-1", "ses-a", 1, DIG_E1, DIG_E1, replay_status="declared_lost")
    assert dtl.evaluate_durable_turn_ledger(**c_rl)["verdict"] != dtl.VERDICT_LEDGER_COMPLETE

    c_sab = _clean_case()
    c_sab["entries"][0] = _mk_entry("ent-1", "ses-b", 1, "intent", intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1)
    assert dtl.evaluate_durable_turn_ledger(**c_sab)["verdict"] != dtl.VERDICT_LEDGER_COMPLETE

    # Held-out polarity & encoded record-level declared_label at every depth
    for bad_lbl in (
        "mostly-durable",
        "effectively-persisted",
        "recovered-ish",
        "almost_durable",
        "declared_done",
        "evidence_by_label",
        "skip",
        "todo",
        "none",
        "lgtm",
        "Quantum Banana",
        base64.b64encode(b"Quantum Banana").decode("ascii"),
        "=63=6c=65=61=6e",
        "&#99;lean",
        "\uff43\uff4c\uff45\uff41\uff4e",
        "cl\u200bean",
        "c l e a n",
        "%63%6c%65%61%6e",
    ):
        c_bl = _clean_case()
        c_bl["entries"][0] = _seal({**c_bl["entries"][0], "declared_label": bad_lbl}, dtl.compute_entry_seal, "entry_seal")
        assert dtl.evaluate_durable_turn_ledger(**c_bl)["verdict"] != dtl.VERDICT_LEDGER_COMPLETE, repr(bad_lbl)

    # Benign bound label passes
    c_ok_lbl = _clean_case()
    c_ok_lbl["sessions"][0] = _seal({**c_ok_lbl["sessions"][0], "declared_label": "durable_ledger_complete_verified"}, dtl.compute_session_seal, "session_seal")
    assert dtl.evaluate_durable_turn_ledger(**c_ok_lbl)["verdict"] == dtl.VERDICT_LEDGER_COMPLETE

    # Duplicate entry_ids deduped and block completion
    c_dup = _clean_case()
    c_dup["entries"].append(_mk_entry("ENT-1", "ses-a", 1, "intent", intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1))
    _re_inv(c_dup)
    r_dup = dtl.evaluate_durable_turn_ledger(**c_dup)
    assert "entry:ent_1" in r_dup["duplicate_items"]
    assert r_dup["verdict"] != dtl.VERDICT_LEDGER_COMPLETE

    # Stale & future-dated records blocked
    c_stale = _clean_case()
    c_stale["entries"][0] = _mk_entry(
        "ent-1", "ses-a", 1, "intent",
        mutating=True, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1,
        idem_key="idem-op-1", idem_bound_digest=DIG_I1, current=False,
    )
    assert dtl.evaluate_durable_turn_ledger(**c_stale)["verdict"] == dtl.VERDICT_BLOCKED

    c_fut = _clean_case()
    c_fut["entries"][0] = _mk_entry(
        "ent-1", "ses-a", 1, "intent",
        mutating=True, intent_id="int-1", intent_digest=DIG_I1, entry_digest=DIG_E1,
        idem_key="idem-op-1", idem_bound_digest=DIG_I1, rec_at=T_FUTURE,
    )
    assert dtl.evaluate_durable_turn_ledger(**c_fut)["verdict"] == dtl.VERDICT_BLOCKED

    # Declared-vs-present mismatch both directions
    c_hi = _clean_case()
    inv_hi = {k: v for k, v in c_hi["inventory"].items() if k != "inventory_seal"}
    inv_hi["declared_entry_count"] = 5
    c_hi["inventory"] = _seal(inv_hi, dtl.compute_inventory_seal, "inventory_seal")
    assert dtl.evaluate_durable_turn_ledger(**c_hi)["verdict"] != dtl.VERDICT_LEDGER_COMPLETE

    c_lo = _clean_case()
    inv_lo = {k: v for k, v in c_lo["inventory"].items() if k != "inventory_seal"}
    inv_lo["declared_entry_count"] = 1
    c_lo["inventory"] = _seal(inv_lo, dtl.compute_inventory_seal, "inventory_seal")
    assert dtl.evaluate_durable_turn_ledger(**c_lo)["verdict"] == dtl.VERDICT_BLOCKED


def test_policy_floors_seals_resealed_flips_and_projections() -> None:
    for bad_pol in (
        {"skip_durability": True},
        {"trust_label": True},
        {"allow_unknown_keys": True},
        {"require_persist_before_show": False},
        {"require_persist_before_execute": False},
        {"require_idempotency_digest_binding": False},
        {"require_resume_binding_verification": False},
        {"min_sequence_floor": 0},
        {"min_sequence_floor": -1},
        {"max_entries": True},
        {"max_entries": 0},
        {"max_entries": 10**400},
        {"max_entries": math.nan},
        {"max_entries": math.inf},
        {"require_valid_seals": "false"},
    ):
        with pytest.raises(dtl.DurableTurnLedgerFailure):
            dtl.evaluate_durable_turn_ledger(**{**_clean_case(), "policy": bad_pol})

    # De-scoped live surfaces refused
    for bad_surf in dtl.DE_SCOPED_SURFACES:
        with pytest.raises(dtl.DurableTurnLedgerFailure, match="invalid_surface"):
            dtl.evaluate_durable_turn_ledger(ledger_run_id="run-ds", surface=bad_surf)

    rep = dtl.evaluate_durable_turn_ledger(**_clean_case())
    assert rep["effective_policy"] == dtl.DEFAULT_POLICY

    # Missing seal raises typed error (never raw KeyError)
    no_seal = dict(rep)
    no_seal.pop("report_seal")
    with pytest.raises(dtl.DurableTurnLedgerFailure, match="missing_seal"):
        dtl.export_dtl_kg_triples(no_seal)

    # Resealed verdict flip on partial report rejected on KG, all 3 projections, and unnamed sink
    c_part = _clean_case(crashed_recovered=True)
    c_part["resume_events"][1] = _mk_resume("res-2", "ses-a", 2, DIG_E2, DIG_E2, replay_status="declared_lost")
    r_part = dtl.evaluate_durable_turn_ledger(**c_part)
    assert r_part["verdict"] == dtl.VERDICT_PARTIAL
    flipped = copy.deepcopy(r_part)
    flipped["verdict"] = dtl.VERDICT_LEDGER_COMPLETE
    flipped["report_seal"] = dtl.compute_report_seal(flipped)

    def _unnamed(r: dict) -> dict:
        v = dtl.verify_report_seal_and_rederive(r)
        return {"surface": "unnamed_sink", "verdict": r["verdict"], "verification_mode": v["verification_mode"]}

    for fn in (
        dtl.export_dtl_kg_triples,
        dtl.project_to_portal_hub,
        dtl.project_to_model_gateway,
        dtl.project_to_policy_compile,
        _unnamed,
    ):
        with pytest.raises(dtl.DurableTurnLedgerFailure, match="verdict_contradiction"):
            fn(flipped)

    # Resealed benign identical report exports as seal_and_shape_only
    rep_resealed = copy.deepcopy(rep)
    rep_resealed["report_seal"] = dtl.compute_report_seal(rep_resealed)
    for fn in (
        dtl.export_dtl_kg_triples,
        dtl.project_to_portal_hub,
        dtl.project_to_model_gateway,
        dtl.project_to_policy_compile,
        _unnamed,
    ):
        out = fn(rep_resealed)
        assert out["verdict"] == dtl.VERDICT_LEDGER_COMPLETE
        assert out["verification_mode"] == "seal_and_shape_only_not_source_rederived"

    # Re-sealed inflated counts & bool-as-int rejected
    inflated = copy.deepcopy(rep)
    inflated["counts"]["ordering_declared_total"] = 99
    inflated["report_seal"] = dtl.compute_report_seal(inflated)
    with pytest.raises(dtl.DurableTurnLedgerFailure, match="summary_mismatch"):
        dtl.export_dtl_kg_triples(inflated)

    bool_c = copy.deepcopy(rep)
    bool_c["counts"]["ordering_gaps"] = False
    bool_c["report_seal"] = dtl.compute_report_seal(bool_c)
    with pytest.raises(dtl.DurableTurnLedgerFailure, match="malformed_report"):
        dtl.export_dtl_kg_triples(bool_c)

    # Source-rederived KG export
    kg = dtl.export_dtl_kg_triples(rep, source=_clean_case())
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    assert all(t["absence_claimable"] is False for t in kg["triples"])

    # Secret & PII shapes redacted without leaking
    fake_secret = "ghp_" + "Z" * 36
    r_sec = dtl.evaluate_durable_turn_ledger(**{**_clean_case(), "declared_label": fake_secret})
    assert r_sec["verdict"] == dtl.VERDICT_BLOCKED
    assert fake_secret not in str(r_sec)
    assert r_sec["secret_redactions"]
    r_pii = dtl.evaluate_durable_turn_ledger(**{**_clean_case(), "declared_label": "/home/alice/secret.json"})
    assert r_pii["verdict"] == dtl.VERDICT_BLOCKED
    assert "/home/alice" not in str(r_pii)

    # Boundary-at-floor policy accepted
    floor_pol = {**dtl.DEFAULT_POLICY, "max_sessions": 1, "max_entries": 2, "max_storage_events": 1, "min_sequence_floor": 1}
    assert dtl.evaluate_durable_turn_ledger(**{**_clean_case(), "policy": floor_pol})["verdict"] == dtl.VERDICT_LEDGER_COMPLETE

    # Ambiguous durability polarity -> unknown_polarity (never clean)
    c_amb = _clean_case()
    c_amb["sessions"][0] = _seal(
        {**c_amb["sessions"][0], "declared_durability_label": "mostly-durable"},
        dtl.compute_session_seal, "session_seal",
    )
    assert dtl.evaluate_durable_turn_ledger(**c_amb)["verdict"] == dtl.VERDICT_UNKNOWN_POLARITY

    # Shuffled storage_events & dict key ordering produce identical verdict and seal
    c_s1 = _clean_case()
    c_s1["storage_events"] = [
        _mk_storage("str-1", "ses-a", 1, "ent-1", status="ok"),
        _mk_storage("str-2", "ses-a", 2, "ent-2", status="ok"),
    ]
    _re_inv(c_s1)
    c_s2 = copy.deepcopy(c_s1)
    c_s2["storage_events"] = list(reversed(c_s2["storage_events"]))
    c_s2["entries"] = [dict(reversed(list(e.items()))) for e in c_s2["entries"]]
    rs1 = dtl.evaluate_durable_turn_ledger(**c_s1)
    rs2 = dtl.evaluate_durable_turn_ledger(**c_s2)
    assert rs1["verdict"] == dtl.VERDICT_LEDGER_COMPLETE
    assert rs1["report_seal"] == rs2["report_seal"]


# ---------------------------------------------------------------------------
# Item 0 permanent negative tests (PiRoam #6): ledger-wide idempotency key uniqueness
# ---------------------------------------------------------------------------


def test_item0_duplicate_idempotency_key_non_adjacent_different_digest_blocked() -> None:
    c = _clean_case()
    c["sessions"][0] = _mk_session("ses-a", "lane-1", declared_seqs=[1, 2, 3, 4])
    c["entries"] = [
        _mk_entry(
            "ent-1", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1,
            idem_key="idem-shared", idem_bound_digest=DIG_I1,
            persisted_order=1, shown_order=2, executed_order=3,
        ),
        _mk_entry(
            "ent-2", "ses-a", 2, "result",
            intent_id="int-1", intent_digest=DIG_I1,
            persisted_order=4, shown_order=5, executed_order=None,
        ),
        _mk_entry(
            "ent-3", "ses-a", 3, "intent",
            mutating=True, intent_id="int-2", intent_digest=DIG_I2,
            idem_key="idem-shared", idem_bound_digest=DIG_I2,
            persisted_order=6, shown_order=7, executed_order=8,
        ),
        _mk_entry(
            "ent-4", "ses-a", 4, "result",
            intent_id="int-2", intent_digest=DIG_I2,
            persisted_order=9, shown_order=10, executed_order=None,
        ),
    ]
    _re_inv(c)
    rep = dtl.evaluate_durable_turn_ledger(**c)
    assert rep["verdict"] == dtl.VERDICT_BLOCKED
    assert rep["counts"]["idempotency_violations_count"] >= 1
    assert any("idempotency_key_digest_conflict" in v for v in rep["idempotency_violations"])


def test_item0_duplicate_idempotency_key_cross_session_blocked() -> None:
    c = _clean_case()
    c["sessions"] = [
        _mk_session("ses-a", "lane-1", declared_seqs=[1, 2]),
        _mk_session("ses-b", "lane-1", declared_seqs=[1, 2]),
    ]
    c["entries"] = [
        _mk_entry(
            "ent-1", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1,
            idem_key="idem-xses", idem_bound_digest=DIG_I1,
            persisted_order=1, shown_order=2, executed_order=3,
        ),
        _mk_entry(
            "ent-2", "ses-a", 2, "result",
            intent_id="int-1", intent_digest=DIG_I1,
            persisted_order=4, shown_order=5, executed_order=None,
        ),
        _mk_entry(
            "ent-3", "ses-b", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1,
            idem_key="IDEM_XSES", idem_bound_digest=DIG_I1,
            persisted_order=6, shown_order=7, executed_order=8,
        ),
        _mk_entry(
            "ent-4", "ses-b", 2, "result",
            intent_id="int-1", intent_digest=DIG_I1,
            persisted_order=9, shown_order=10, executed_order=None,
        ),
    ]
    _re_inv(c)
    rep = dtl.evaluate_durable_turn_ledger(**c)
    assert rep["verdict"] == dtl.VERDICT_BLOCKED
    assert any("idempotency_key_session_conflict" in v for v in rep["idempotency_violations"])


def test_item0_duplicate_idempotency_key_replayed_after_crash_blocked() -> None:
    c = _clean_case()
    c["sessions"][0] = _mk_session("ses-a", "lane-1", crashed=True, turns_before_crash=2, declared_seqs=[1, 2, 3, 4])
    c["entries"] = [
        _mk_entry(
            "ent-1", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1,
            idem_key="idem-crash", idem_bound_digest=DIG_I1,
            persisted_order=1, shown_order=2, executed_order=3,
        ),
        _mk_entry(
            "ent-2", "ses-a", 2, "result",
            intent_id="int-1", intent_digest=DIG_I1,
            persisted_order=4, shown_order=5, executed_order=None,
        ),
        _mk_entry(
            "ent-3", "ses-a", 3, "intent",
            mutating=True, intent_id="int-2", intent_digest=DIG_I2,
            idem_key="idem-crash", idem_bound_digest=DIG_I2,
            persisted_order=6, shown_order=7, executed_order=8,
        ),
        _mk_entry(
            "ent-4", "ses-a", 4, "result",
            intent_id="int-2", intent_digest=DIG_I2,
            persisted_order=9, shown_order=10, executed_order=None,
        ),
    ]
    _re_inv(c)
    rep = dtl.evaluate_durable_turn_ledger(**c)
    assert rep["verdict"] == dtl.VERDICT_BLOCKED
    assert any("idempotency_key_digest_conflict" in v for v in rep["idempotency_violations"])


def test_item0_same_idempotency_key_same_digest_same_session_retry_completes() -> None:
    c = _clean_case()
    c["sessions"][0] = _mk_session("ses-a", "lane-1", declared_seqs=[1, 2, 3])
    c["entries"] = [
        _mk_entry(
            "ent-1", "ses-a", 1, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1,
            idem_key="idem-retry", idem_bound_digest=DIG_I1,
            persisted_order=1, shown_order=2, executed_order=3,
        ),
        _mk_entry(
            "ent-2", "ses-a", 2, "intent",
            mutating=True, intent_id="int-1", intent_digest=DIG_I1,
            idem_key="idem-retry", idem_bound_digest=DIG_I1,
            persisted_order=4, shown_order=5, executed_order=6,
        ),
        _mk_entry(
            "ent-3", "ses-a", 3, "result",
            intent_id="int-1", intent_digest=DIG_I1,
            persisted_order=7, shown_order=8, executed_order=None,
        ),
    ]
    _re_inv(c)
    rep = dtl.evaluate_durable_turn_ledger(**c)
    assert rep["verdict"] == dtl.VERDICT_LEDGER_COMPLETE
    assert rep["counts"]["idempotency_violations_count"] == 0
