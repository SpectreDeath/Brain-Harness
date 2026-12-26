"""Core unit tests & full negative-test matrix for Strata #3 side-request slot protection + shared-prefix batching."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import slot_protection as sp  # noqa: E402

AS_OF = "2026-12-26T12:00:00Z"
FRESH_TS = "2026-12-26T11:50:00Z"
STALE_TS = "2026-12-20T00:00:00Z"
FUTURE_TS = "2026-12-27T12:00:00Z"
DIG_PFX_A = "sha256:" + ("a" * 64)
DIG_PFX_B = "sha256:" + ("b" * 64)
DIG_STEP_1 = "sha256:" + ("1" * 64)
DIG_STEP_2 = "sha256:" + ("2" * 64)
DIG_STEP_3 = "sha256:" + ("3" * 64)


def _default_slots() -> list[dict]:
    return [
        {"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": 8192, "is_primary_main": True},
        {"slot_id": "slot-main-1", "slot_role": "main", "capacity_tokens": 8192},
        {"slot_id": "slot-side-1", "slot_role": "side", "capacity_tokens": 1024},
    ]


def _req(
    rid: str,
    sess: str,
    step: int,
    *,
    cls: str = "side_summary",
    role: str | None = None,
    tokens: int = 256,
    turns: int = 1,
    ts: str = FRESH_TS,
    access_mode: str = "admit_or_hit",
    batch_id: str | None = None,
    prefix_id: str | None = None,
    prefix_digest: str | None = None,
    shared_prefix_tokens: int | None = None,
    step_content_digest: str | None = None,
    declared_label: str | None = None,
    source_surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    sealed: bool = False,
) -> dict:
    if sealed:
        return sp.build_request_record(
            request_id=rid,
            session_id=sess,
            step=step,
            recorded_at_utc=ts,
            declared_class=cls,
            declared_role=role,
            payload_tokens=tokens,
            turn_count=turns,
            access_mode=access_mode,
            batch_id=batch_id,
            prefix_id=prefix_id,
            prefix_digest=prefix_digest,
            shared_prefix_tokens=shared_prefix_tokens,
            step_content_digest=step_content_digest,
            declared_label=declared_label,
            source_surface=source_surface,
            fleet_id=fleet_id,
            capability_id=capability_id,
        )
    out: dict = {
        "schema": sp.REQUEST_SCHEMA,
        "request_id": rid,
        "session_id": sess,
        "step": step,
        "recorded_at_utc": ts,
        "declared_class": cls,
        "payload_tokens": tokens,
        "turn_count": turns,
        "access_mode": access_mode,
    }
    if role is not None:
        out["declared_role"] = role
    if batch_id is not None:
        out["batch_id"] = batch_id
    if prefix_id is not None:
        out["prefix_id"] = prefix_id
    if prefix_digest is not None:
        out["prefix_digest"] = prefix_digest
    if shared_prefix_tokens is not None:
        out["shared_prefix_tokens"] = shared_prefix_tokens
    if step_content_digest is not None:
        out["step_content_digest"] = step_content_digest
    if declared_label is not None:
        out["declared_label"] = declared_label
    if source_surface is not None:
        out["source_surface"] = source_surface
    if fleet_id is not None:
        out["fleet_id"] = fleet_id
    if capability_id is not None:
        out["capability_id"] = capability_id
    return out


# ---------------------------------------------------------------------------
# 1. Missing / empty / null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_inputs_never_fabricate_protected() -> None:
    # No input at all
    r0 = sp.evaluate_slot_protection()
    assert r0["verdict"] == "unknown"
    assert r0["main_protected"] is False
    assert r0["absence_claimable"] is False

    # Empty slots
    r1 = sp.evaluate_slot_protection(
        case_id="case-empty-slots",
        as_of_utc=AS_OF,
        slots=[],
        requests=[_req("r1", "s1", 1)],
    )
    assert r1["verdict"] == "unknown"
    assert "empty_slots" in r1["reasons"]
    assert r1["absence_claimable"] is False

    # Empty requests
    r2 = sp.evaluate_slot_protection(
        case_id="case-empty-reqs",
        as_of_utc=AS_OF,
        slots=_default_slots(),
        requests=[],
    )
    assert r2["verdict"] == "unknown"
    assert "empty_requests" in r2["reasons"]
    assert r2["absence_claimable"] is False

    # Null slots & null requests
    r3 = sp.evaluate_slot_protection(
        case_id="case-null-both",
        as_of_utc=AS_OF,
        slots=None,
        requests=None,
    )
    assert r3["verdict"] == "unknown"
    assert r3["absence_claimable"] is False

    # Missing as_of_utc / surface / fleet_id -> incomplete
    r4 = sp.evaluate_slot_protection(
        case_id="case-missing-ts",
        as_of_utc=None,
        surface=None,
        fleet_id=None,
        slots=_default_slots(),
        requests=[_req("r1", "s1", 1)],
    )
    assert r4["verdict"] == "incomplete"
    assert "missing_as_of_utc" in r4["reasons"]
    assert "missing_surface" in r4["reasons"]
    assert "missing_fleet_id" in r4["reasons"]
    assert r4["absence_claimable"] is False

    # Pool missing side role or main role fails closed
    with pytest.raises(sp.SlotProtectionFailure, match="missing_required_slot_role"):
        sp.evaluate_slot_protection(
            case_id="case-no-side",
            as_of_utc=AS_OF,
            slots=[{"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": 4096}],
            requests=[_req("r1", "s1", 1)],
        )
    with pytest.raises(sp.SlotProtectionFailure, match="missing_required_slot_role"):
        sp.evaluate_slot_protection(
            case_id="case-no-main",
            as_of_utc=AS_OF,
            slots=[{"slot_id": "slot-side-1", "slot_role": "side", "capacity_tokens": 1024}],
            requests=[_req("r1", "s1", 1)],
        )


# ---------------------------------------------------------------------------
# 2. Type coercion & strict JSON parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_cap",
    [True, False, "1024", 1024.5, float("nan"), float("inf"), float("-inf"), 0, -1, 10**400, None],
)
def test_slot_capacity_type_and_bound_coercion_rejected(bad_cap: object) -> None:
    slots = [
        {"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": bad_cap},
        {"slot_id": "slot-side-1", "slot_role": "side", "capacity_tokens": 1024},
    ]
    with pytest.raises(sp.SlotProtectionFailure):
        sp.evaluate_slot_protection(
            case_id="case-bad-cap",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[_req("r1", "s1", 1)],
        )


def test_string_bools_bool_as_int_floats_huge_and_wrong_timestamps_rejected() -> None:
    # String-bool on policy.allow_shared_prefix_batching ("false" truthy trap!)
    with pytest.raises(sp.SlotProtectionFailure, match="type_error"):
        sp.validate_policy({"allow_shared_prefix_batching": "false"})
    with pytest.raises(sp.SlotProtectionFailure, match="type_error"):
        sp.validate_policy({"allow_shared_prefix_batching": "true"})

    # String-bool on slot.is_primary_main
    with pytest.raises(sp.SlotProtectionFailure, match="type_error"):
        sp.evaluate_slot_protection(
            case_id="c-strbool",
            as_of_utc=AS_OF,
            slots=[
                {"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": 4096, "is_primary_main": "false"},
                {"slot_id": "slot-side-1", "slot_role": "side", "capacity_tokens": 1024},
            ],
            requests=[_req("r1", "s1", 1)],
        )

    # Bool-as-int, NaN, Inf, negative, zero, huge (10**400) on policy & requests
    for bad in (True, False, 1.5, float("nan"), float("inf"), 0, -5, 10**400):
        with pytest.raises(sp.SlotProtectionFailure):
            sp.validate_policy({"side_max_payload_tokens": bad})
        with pytest.raises(sp.SlotProtectionFailure):
            sp.evaluate_slot_protection(
                case_id="c-bad-req-tok",
                as_of_utc=AS_OF,
                slots=_default_slots(),
                requests=[_req("r1", "s1", 1, tokens=bad)],  # type: ignore[arg-type]
            )

    # NaN / Inf / bool on main_decay
    for bad_d in (True, False, float("nan"), float("inf"), -0.1, 0.0, 1.0, "0.85"):
        with pytest.raises(sp.SlotProtectionFailure):
            sp.validate_policy({"main_decay": bad_d})

    # Wrong-type timestamps & IDs
    for bad_ts in (12345, True, "2026-12-26 12:00:00", "2026-12-26T12:00:00", "not-a-date", None):
        with pytest.raises(sp.SlotProtectionFailure):
            sp.evaluate_slot_protection(
                case_id="c-bad-ts",
                as_of_utc=AS_OF,
                slots=_default_slots(),
                requests=[_req("r1", "s1", 1, ts=bad_ts)],  # type: ignore[arg-type]
            )
    for bad_id in (123, True, "", "bad id with spaces", "homoglyph\u200bid"):
        with pytest.raises(sp.SlotProtectionFailure):
            sp.evaluate_slot_protection(
                case_id="c-bad-id",
                as_of_utc=AS_OF,
                slots=_default_slots(),
                requests=[_req(bad_id, "s1", 1)],  # type: ignore[arg-type]
            )

    # strict_loads rejects duplicate JSON keys and NaN/Infinity
    with pytest.raises(sp.SlotProtectionFailure, match="duplicate_json_key"):
        sp.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(sp.SlotProtectionFailure, match="non_finite_json"):
        sp.strict_loads('{"a": NaN}')
    with pytest.raises(sp.SlotProtectionFailure, match="non_finite_json"):
        sp.strict_loads('{"a": Infinity}')


# ---------------------------------------------------------------------------
# 3. Label trust & label abuse (shape over label)
# ---------------------------------------------------------------------------


def test_shape_over_label_oversize_side_and_main_label_on_side() -> None:
    slots = _default_slots()
    init_res = [
        {"session_id": "main-chat-active", "slot_id": "slot-0", "payload_tokens": 4096, "last_use_step": 0},
    ]

    # Oversize payload labelled "side" -> reclassified to "main" by shape
    rep_ov = sp.evaluate_slot_protection(
        case_id="case-oversize-side",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=[
            _req("req-big-side", "sess-big-side", 1, cls="side_summary", role="side", tokens=4096, declared_label="side"),
            _req("req-main-hit", "main-chat-active", 2, cls="main_chat", role="main", tokens=4096, turns=6),
        ],
        declared_label="clean",
    )
    assert rep_ov["oversize_side_reclassified_count"] == 1
    assert rep_ov["reclassified_count"] == 1
    assert rep_ov["label_contradicts_shape"] is True
    assert any("side_label_contradicts_main_shape" in c for c in rep_ov["contradictions"])
    r_big = next(r for r in rep_ov["request_results"] if r["request_id"] == "req-big-side")
    assert r_big["effective_role"] == "main"
    assert r_big["assigned_slot_id"] == "slot-main-1"  # placed in free main slot, slot-0 untouched
    assert rep_ov["slots"]["slot-0"]["hits"] == 1

    # Main label on side payload -> denied main protection, routed to side slot
    rep_ml = sp.evaluate_slot_protection(
        case_id="case-main-label-on-side",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=[
            _req("req-fake-main", "sess-tiny-title", 1, cls="side_title", role="main", tokens=180, turns=1, declared_label="protected"),
            _req("req-fake-main-2", "sess-tiny-work", 2, cls="main_work", role="main", tokens=120, turns=1, declared_label="main"),
            _req("req-main-hit", "main-chat-active", 3, cls="main_chat", role="main", tokens=4096, turns=6),
        ],
        declared_label="verified",
    )
    assert rep_ml["main_protection_denied_count"] == 2
    assert rep_ml["reclassified_count"] == 2
    assert rep_ml["label_contradicts_shape"] is True
    for rid in ("req-fake-main", "req-fake-main-2"):
        row = next(r for r in rep_ml["request_results"] if r["request_id"] == rid)
        assert row["effective_role"] == "side"
        assert row["main_protection_denied"] is True
        assert row["assigned_slot_id"] == "slot-side-1"

    # Favourable labels ("clean", "verified", "full", "latest", "safe") on miss/empty contradict shape
    for lbl in ("clean", "verified", "full", "latest", "safe"):
        rep_miss = sp.evaluate_slot_protection(
            case_id=f"case-fav-{lbl}",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[_req("r-miss", "sess-absent", 1, access_mode="lookup_only", declared_label=lbl)],
            declared_label=lbl,
        )
        assert rep_miss["verdict"] == "partial"
        assert rep_miss["label_contradicts_shape"] is True
        assert rep_miss["contradictions"]


def test_duplicate_slot_ids_and_side_claiming_primary_main_rejected() -> None:
    with pytest.raises(sp.SlotProtectionFailure, match="duplicate_slot_id"):
        sp.evaluate_slot_protection(
            case_id="c-dupslot",
            as_of_utc=AS_OF,
            slots=[
                {"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": 4096},
                {"slot_id": "slot-0", "slot_role": "side", "capacity_tokens": 1024},
            ],
            requests=[_req("r1", "s1", 1)],
        )
    with pytest.raises(sp.SlotProtectionFailure, match="side_slot_cannot_be_primary_main"):
        sp.evaluate_slot_protection(
            case_id="c-side-prim",
            as_of_utc=AS_OF,
            slots=[
                {"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": 4096},
                {"slot_id": "slot-side-1", "slot_role": "side", "capacity_tokens": 1024, "is_primary_main": True},
            ],
            requests=[_req("r1", "s1", 1)],
        )


# ---------------------------------------------------------------------------
# 4. Eviction abuse (side flood, side overflow spill, shared-prefix zero/double)
# ---------------------------------------------------------------------------


def test_side_flood_and_side_overflow_never_evict_or_spill_into_main() -> None:
    slots = [
        {"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": 8192, "is_primary_main": True},
        {"slot_id": "slot-side-1", "slot_role": "side", "capacity_tokens": 512},
    ]
    init_res = [
        {"session_id": "main-working-set", "slot_id": "slot-0", "payload_tokens": 6000, "last_use_step": 0},
    ]
    # Flood 30 distinct small side requests (each 200 tokens -> forces repeated side evictions in 512-cap side slot)
    reqs = [
        _req(f"side-flood-{i:02d}", f"sess-side-{i:02d}", i + 1, cls="side_triage", role="side", tokens=200)
        for i in range(30)
    ]
    # Follow up with a main chat access at step 31 -> MUST HIT slot-0!
    reqs.append(_req("main-check", "main-working-set", 31, cls="main_chat", role="main", tokens=6000, turns=10))

    rep = sp.evaluate_slot_protection(
        case_id="case-side-flood",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=reqs,
    )
    assert rep["verdict"] == "protected"
    assert rep["main_protected"] is True
    assert rep["main_evictions_by_side"] == 0
    assert rep["main_eviction_count"] == 0
    assert rep["side_eviction_count"] >= 28
    assert rep["main_hits"] == 1
    assert "main-working-set" in rep["slots"]["slot-0"]["residents"]
    assert all(ev["eviction_tier"] == "side" and ev["triggered_by_effective_role"] == "side" for ev in rep["evictions"])

    # Side request within side_max_payload_tokens (2048) but larger than side slot capacity (512) ->
    # MUST be rejected, NEVER spilled into slot-0 (main, 8192)!
    rep_spill = sp.evaluate_slot_protection(
        case_id="case-side-overflow-no-spill",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=[
            _req("side-oversize-for-slot", "sess-side-big", 1, cls="side_summary", role="side", tokens=1024),
            _req("main-still-there", "main-working-set", 2, cls="main_chat", role="main", tokens=6000, turns=10),
        ],
    )
    assert rep_spill["verdict"] == "partial"
    assert rep_spill["admit_rejected_count"] == 1
    assert rep_spill["main_evictions_by_side"] == 0
    assert rep_spill["main_hits"] == 1
    assert rep_spill["slots"]["slot-0"]["residents"] == ["main-working-set"]
    r_ov = next(r for r in rep_spill["request_results"] if r["request_id"] == "side-oversize-for-slot")
    assert r_ov["outcome"] == "rejected_exceeds_slot_capacity"
    assert r_ov["assigned_slot_id"] is None
    assert r_ov["miss_status"] == "unknown"


def test_shared_prefix_batching_no_double_count_no_zero_count_and_exact_per_step_share() -> None:
    slots = _default_slots()
    # Zero shared_prefix_tokens rejected at validation!
    with pytest.raises(sp.SlotProtectionFailure, match="out_of_bounds"):
        sp.evaluate_slot_protection(
            case_id="c-zero-pfx",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[
                _req(
                    "p1",
                    "sp-1",
                    1,
                    cls="main_work",
                    tokens=600,
                    batch_id="b-zero",
                    prefix_id="pfx-1",
                    prefix_digest=DIG_PFX_A,
                    shared_prefix_tokens=0,
                )
            ],
        )

    # 3 parallel steps sharing 1200-token prefix + 300 unique each (payload=1500 each)
    reqs = [
        _req(
            f"par-{i}",
            f"sess-par-{i}",
            1,
            cls="main_work",
            role="main",
            tokens=1500,
            batch_id="batch-par-1",
            prefix_id="pfx-skills",
            prefix_digest=DIG_PFX_A,
            shared_prefix_tokens=1200,
            step_content_digest=dig,
        )
        for i, dig in enumerate((DIG_STEP_1, DIG_STEP_2, DIG_STEP_3), start=1)
    ]
    rep = sp.evaluate_slot_protection(case_id="case-shared-pfx", as_of_utc=AS_OF, slots=slots, requests=reqs)
    assert rep["verdict"] == "protected"
    assert rep["shared_prefix_batch_count"] == 1
    b = rep["shared_prefix_batches"][0]
    assert b["batching_applied"] is True
    assert b["shared_prefix_charge_count"] == 1  # paid strictly once (not double-counted, not zero!)
    assert b["shared_prefix_paid_once"] == 1200
    assert b["total_unique_tokens"] == 900
    assert b["unbatched_total_tokens"] == 4500
    assert b["batched_total_tokens"] == 2100
    assert b["saved_tokens"] == 2400
    assert b["per_step_shared_share"] == 400.0
    assert len(b["per_step_shares"]) == 3
    assert all(row["effective_step_tokens"] == 700.0 for row in b["per_step_shares"])
    assert math.isclose(sum(row["effective_step_tokens"] for row in b["per_step_shares"]), 2100.0)
    # Slot occupancy equals shared prefix ONCE + unique tokens = 2100 (never 4500, never 900!)
    assert rep["slots"]["slot-0"]["used_tokens"] == 2100

    # Forged re-sealed zero-count or double-count shared-prefix report rejected by KG export!
    forged_zero = copy.deepcopy(rep)
    forged_zero["shared_prefix_batches"][0]["shared_prefix_paid_once"] = 0
    forged_zero["shared_prefix_batches"][0]["batched_total_tokens"] = 900
    forged_zero["shared_prefix_batches"][0]["saved_tokens"] = 3600
    forged_zero["total_shared_prefix_saved_tokens"] = 3600
    forged_zero["evaluation_seal"] = sp.compute_evaluation_seal(forged_zero)
    with pytest.raises(sp.SlotProtectionFailure, match="rederivation_mismatch"):
        sp.export_slot_protection_kg_triples(forged_zero)

    forged_double = copy.deepcopy(rep)
    forged_double["shared_prefix_batches"][0]["shared_prefix_charge_count"] = 2
    forged_double["shared_prefix_batches"][0]["shared_prefix_paid_once"] = 2400
    forged_double["shared_prefix_batches"][0]["batched_total_tokens"] = 3300
    forged_double["shared_prefix_batches"][0]["saved_tokens"] = 1200
    forged_double["total_shared_prefix_saved_tokens"] = 1200
    forged_double["evaluation_seal"] = sp.compute_evaluation_seal(forged_double)
    with pytest.raises(sp.SlotProtectionFailure, match="rederivation_mismatch"):
        sp.export_slot_protection_kg_triples(forged_double)

    # Non-parallel steps in same batch_id, conflicting prefix_digest, and mixed roles rejected
    with pytest.raises(sp.SlotProtectionFailure, match="non_parallel_batch_steps"):
        sp.evaluate_slot_protection(
            case_id="c-nonpar",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[
                _req("p1", "s1", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1200),
                _req("p2", "s2", 2, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1200),
            ],
        )
    with pytest.raises(sp.SlotProtectionFailure, match="conflicting_shared_prefix_claim"):
        sp.evaluate_slot_protection(
            case_id="c-confdig",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[
                _req("p1", "s1", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1200),
                _req("p2", "s2", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p", prefix_digest=DIG_PFX_B, shared_prefix_tokens=1200),
            ],
        )
    with pytest.raises(sp.SlotProtectionFailure, match="mixed_role_shared_prefix_batch"):
        sp.evaluate_slot_protection(
            case_id="c-mixrole",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[
                _req("p1", "s1", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p", prefix_digest=DIG_PFX_A, shared_prefix_tokens=200),
                _req("p2", "s2", 1, cls="side_summary", tokens=300, batch_id="b1", prefix_id="p", prefix_digest=DIG_PFX_A, shared_prefix_tokens=200),
            ],
        )

    # Batching disabled by policy charges unbatched (0 savings)
    rep_off = sp.evaluate_slot_protection(
        case_id="c-batch-off",
        as_of_utc=AS_OF,
        slots=slots,
        requests=reqs,
        policy={"allow_shared_prefix_batching": False},
    )
    assert rep_off["shared_prefix_batches"][0]["batching_applied"] is False
    assert rep_off["shared_prefix_batches"][0]["saved_tokens"] == 0
    assert rep_off["shared_prefix_batches"][0]["batched_total_tokens"] == 4500


# ---------------------------------------------------------------------------
# 5. Forgery, re-sealed verdict flips, replay, stale, supplied counts, KG guard
# ---------------------------------------------------------------------------


def test_forgery_reseal_replay_stale_and_kg_export_fail_closed() -> None:
    slots = _default_slots()
    init_res = [{"session_id": "main-1", "slot_id": "slot-0", "payload_tokens": 4096, "last_use_step": 0}]
    reqs = [
        _req("r-side", "s-side", 1, cls="side_summary", tokens=200, source_surface="context_economizer", fleet_id="fleet-1", capability_id="cap-a", sealed=True),
        _req("r-miss", "s-absent", 2, cls="main_chat", tokens=4096, access_mode="lookup_only", source_surface="context_economizer", fleet_id="fleet-1", capability_id="cap-a", sealed=True),
    ]
    source_kwargs = dict(
        case_id="case-verify-1",
        surface="context_economizer",
        fleet_id="fleet-1",
        capability_id="cap-a",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=reqs,
    )
    rep = sp.evaluate_slot_protection(**source_kwargs)
    assert rep["verdict"] == "partial"

    # Legitimate verification & KG export pass
    v = sp.verify_evaluation_receipt(rep, **source_kwargs)
    assert v["verified"] is True
    assert v["absence_claimable"] is False
    kg = sp.export_slot_protection_kg_triples(rep, verify_source=source_kwargs)
    assert kg["absence_claimable"] is False
    assert any(t["predicate"] == "slot_protection_export_verification" and t["object"] == "source_rederived" for t in kg["triples"])

    # Post-seal edit on evaluation report rejected
    edited = copy.deepcopy(rep)
    edited["total_hits"] = 99
    with pytest.raises(sp.SlotProtectionFailure, match="forged_evaluation_seal"):
        sp.export_slot_protection_kg_triples(edited)

    # Re-sealed verdict flip ("partial" -> "protected") rejected even WITHOUT verify_source!
    flipped = copy.deepcopy(rep)
    flipped["verdict"] = "protected"
    flipped["evaluation_seal"] = sp.compute_evaluation_seal(flipped)
    with pytest.raises(sp.SlotProtectionFailure, match="rederivation_mismatch"):
        sp.export_slot_protection_kg_triples(flipped)

    # Re-sealed fabricated clean report with dropped miss rejected WITH verify_source!
    forged_clean = sp.evaluate_slot_protection(
        case_id="case-verify-1",
        surface="context_economizer",
        fleet_id="fleet-1",
        capability_id="cap-a",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=[reqs[0]],  # dropped miss!
    )
    assert forged_clean["verdict"] == "protected"
    with pytest.raises(sp.SlotProtectionFailure, match="rederivation_mismatch"):
        sp.export_slot_protection_kg_triples(forged_clean, verify_source=source_kwargs)

    # Forged re-sealed report claiming side evicted main rejected
    bad_ev = copy.deepcopy(rep)
    bad_ev["evictions"] = [
        {
            "schema": sp.EVICTION_SCHEMA,
            "eviction_id": "evict-9999",
            "eviction_tier": "main",
            "slot_id": "slot-0",
            "evicted_session_id": "main-1",
            "triggered_by_request_id": "r-side",
            "triggered_by_effective_role": "side",
            "eviction_policy": "side_lru",
            "strata1_residency_applied": False,
            "strata1_plan_seal": None,
            "reason": "illegal",
            "step": 1,
            "measured_last_use_step": 0,
            "measured_hit_count": 1,
            "measured_decay_score": 1.0,
            "freed_tokens": 4096,
            "absence_claimable": False,
        }
    ]
    bad_ev["eviction_count"] = 1
    bad_ev["main_eviction_count"] = 1
    bad_ev["main_evictions_by_side"] = 1
    bad_ev["slots"]["slot-0"]["evictions"] = 1
    bad_ev["evaluation_seal"] = sp.compute_evaluation_seal(bad_ev)
    with pytest.raises(sp.SlotProtectionFailure, match="side_evicted_main_violation"):
        sp.export_slot_protection_kg_triples(bad_ev)

    # Missing seal passed to KG export raises SlotProtectionFailure, NEVER raw KeyError!
    with pytest.raises(sp.SlotProtectionFailure, match="missing_report_fields"):
        sp.export_slot_protection_kg_triples({"case_id": "minimal", "verdict": "protected"})

    # Post-seal edit on individual sealed request rejected
    tampered_req = copy.deepcopy(reqs[0])
    tampered_req["payload_tokens"] = 100
    with pytest.raises(sp.SlotProtectionFailure, match="forged_request_seal"):
        sp.evaluate_slot_protection(
            case_id="case-tampered-req",
            surface="context_economizer",
            fleet_id="fleet-1",
            capability_id="cap-a",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[tampered_req],
        )

    # Cross-surface / cross-fleet / cross-capability replay rejected
    with pytest.raises(sp.SlotProtectionFailure, match="cross_surface_replay"):
        sp.evaluate_slot_protection(
            case_id="case-xsurf",
            surface="patchbay_session_graph",
            fleet_id="fleet-1",
            capability_id="cap-a",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[reqs[0]],
        )
    with pytest.raises(sp.SlotProtectionFailure, match="cross_capability_replay"):
        sp.evaluate_slot_protection(
            case_id="case-xcap",
            surface="context_economizer",
            fleet_id="fleet-1",
            capability_id="cap-other",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[reqs[0]],
        )
    with pytest.raises(sp.SlotProtectionFailure, match="replay_mismatch"):
        sp.verify_evaluation_receipt(rep, **{**source_kwargs, "surface": "patchbay_session_graph"})

    # Stale record presented as "latest" -> verdict="stale", label_contradicts_shape=True
    rep_stale = sp.evaluate_slot_protection(
        case_id="case-stale",
        as_of_utc=AS_OF,
        slots=slots,
        requests=[_req("r-old", "s-old", 1, ts=STALE_TS, declared_label="latest")],
        declared_label="latest",
    )
    assert rep_stale["verdict"] == "stale"
    assert rep_stale["stale_record_count"] == 1
    assert rep_stale["label_contradicts_shape"] is True

    # Future record rejected
    with pytest.raises(sp.SlotProtectionFailure, match="future_timestamp"):
        sp.evaluate_slot_protection(
            case_id="case-future",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[_req("r-fut", "s-fut", 1, ts=FUTURE_TS)],
        )

    # Supplied counts/savings fields on requests rejected as unknown_key
    bad_req = _req("r-sup", "s-sup", 1)
    bad_req["claimed_savings"] = 9999
    with pytest.raises(sp.SlotProtectionFailure, match="unknown_key"):
        sp.evaluate_slot_protection(case_id="c-sup", as_of_utc=AS_OF, slots=slots, requests=[bad_req])


# ---------------------------------------------------------------------------
# 6. Denominator abuse (duplicates inflating, subset presented as fleet/whole)
# ---------------------------------------------------------------------------


def test_denominator_abuse_duplicates_and_subset_as_fleet() -> None:
    slots = _default_slots()

    # Duplicate request_id rejected
    with pytest.raises(sp.SlotProtectionFailure, match="duplicate_request_id"):
        sp.evaluate_slot_protection(
            case_id="c-dupreq",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[_req("r1", "s1", 1), _req("r1", "s2", 2)],
        )

    # Duplicate session_id inside shared-prefix batch inflating K rejected
    with pytest.raises(sp.SlotProtectionFailure, match="duplicate_batch_session_id"):
        sp.evaluate_slot_protection(
            case_id="c-dupsess",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[
                _req("r1", "s-same", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p1", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1200),
                _req("r2", "s-same", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p1", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1200),
            ],
        )

    # Duplicate step_content_digest inside shared-prefix batch inflating K rejected
    with pytest.raises(sp.SlotProtectionFailure, match="duplicate_batch_step_digest"):
        sp.evaluate_slot_protection(
            case_id="c-dupdig",
            as_of_utc=AS_OF,
            slots=slots,
            requests=[
                _req("r1", "s1", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p1", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1200, step_content_digest=DIG_STEP_1),
                _req("r2", "s2", 1, cls="main_work", tokens=1500, batch_id="b1", prefix_id="p1", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1200, step_content_digest=DIG_STEP_1),
            ],
        )

    # Subset presented as fleet/whole -> fleet_wide_verified=False, contradiction named, unwired enumerated unknown
    rep_fleet = sp.evaluate_slot_protection(
        case_id="case-subset-fleet",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=[{"session_id": "main-1", "slot_id": "slot-0", "payload_tokens": 4096, "last_use_step": 0}],
        requests=[_req("r1", "main-1", 1, cls="main_chat", tokens=4096, turns=5)],
        declared_scope="whole_fleet",
    )
    assert rep_fleet["fleet_wide_verified"] is False
    assert rep_fleet["label_contradicts_shape"] is True
    assert "subset_presented_as_fleet_whole" in rep_fleet["contradictions"]
    assert rep_fleet["unwired_surfaces_status"] == {s: "unknown" for s in sp.DE_SCOPED_SURFACES}


# ---------------------------------------------------------------------------
# 7. Policy flip & floor enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_key",
    ["evict_main", "share_all", "ignore_slots", "allow_side_evict_main", "bypass_shape", "trust_label"],
)
def test_policy_flip_unknown_keys_and_null_fields_block(bad_key: str) -> None:
    with pytest.raises(sp.SlotProtectionFailure, match="unknown_key"):
        sp.validate_policy({bad_key: True})


def test_policy_null_defaults_and_null_field_blocking() -> None:
    # policy=None applies bounded defaults (never weaker)
    eff = sp.validate_policy(None)
    assert eff == sp.DEFAULT_POLICY

    # Individual null policy field blocked
    for k in sp.DEFAULT_POLICY:
        with pytest.raises(sp.SlotProtectionFailure, match="null_policy_field"):
            sp.validate_policy({k: None})

    # Contradictory bounds (main_min > side_max) blocked
    with pytest.raises(sp.SlotProtectionFailure, match="contradictory_policy_bounds"):
        sp.validate_policy({"main_min_payload_tokens": 2048, "side_max_payload_tokens": 512})


# ---------------------------------------------------------------------------
# 8. Benign controls: LRU protects recent main (Strata #1), determinism, boundaries, CARD parity
# ---------------------------------------------------------------------------


def test_lru_protects_recent_main_and_uses_strata1_main_eviction_policy() -> None:
    slots = _default_slots()
    init_res = [
        {"session_id": "main-recent", "slot_id": "slot-0", "payload_tokens": 6000, "last_use_step": 20, "hit_count": 8},
        {"session_id": "main-old", "slot_id": "slot-main-1", "payload_tokens": 6000, "last_use_step": 2, "hit_count": 1},
    ]
    reqs = [
        _req("req-new-main", "main-new-task", 21, cls="main_work", role="main", tokens=5000, turns=4),
        _req("req-recent-hit", "main-recent", 22, cls="main_chat", role="main", tokens=6000, turns=12),
    ]
    rep = sp.evaluate_slot_protection(
        case_id="case-lru-main",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=reqs,
    )
    assert rep["verdict"] == "protected"
    assert rep["main_protected"] is True
    assert rep["main_evictions_by_side"] == 0
    assert rep["main_eviction_count"] == 1
    ev = rep["evictions"][0]
    assert ev["eviction_tier"] == "main"
    assert ev["triggered_by_effective_role"] == "main"
    assert ev["slot_id"] == "slot-main-1"
    assert ev["evicted_session_id"] == "main-old"
    assert ev["eviction_policy"] == "strata1_residency"
    assert ev["strata1_residency_applied"] is True
    assert ev["strata1_plan_seal"].startswith("rspl:")
    assert "main-recent" in rep["slots"]["slot-0"]["residents"]
    assert rep["slots"]["slot-0"]["hits"] == 1


def test_shuffled_inputs_produce_identical_verdict_and_seal() -> None:
    slots = _default_slots()
    init_res = [
        {"session_id": "main-recent", "slot_id": "slot-0", "payload_tokens": 4096, "last_use_step": 5},
        {"session_id": "side-warm", "slot_id": "slot-side-1", "payload_tokens": 256, "last_use_step": 3},
    ]
    reqs = [
        _req("r1", "s-sum-1", 6, cls="side_summary", tokens=256),
        _req("r2", "main-recent", 7, cls="main_chat", tokens=4096, turns=6),
        _req("r3", "p-a", 8, cls="main_work", tokens=1400, batch_id="b1", prefix_id="pfx", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1000),
        _req("r4", "p-b", 8, cls="main_work", tokens=1400, batch_id="b1", prefix_id="pfx", prefix_digest=DIG_PFX_A, shared_prefix_tokens=1000),
    ]
    base = sp.evaluate_slot_protection(
        case_id="case-shuffle",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=init_res,
        requests=reqs,
    )

    rng = random.Random(42)
    for _ in range(5):
        s_shuf = list(slots)
        i_shuf = list(init_res)
        r_shuf = list(reqs)
        rng.shuffle(s_shuf)
        rng.shuffle(i_shuf)
        rng.shuffle(r_shuf)
        cur = sp.evaluate_slot_protection(
            case_id="case-shuffle",
            as_of_utc=AS_OF,
            slots=s_shuf,
            initial_residents=i_shuf,
            requests=r_shuf,
        )
        assert cur["verdict"] == base["verdict"]
        assert cur["evaluation_seal"] == base["evaluation_seal"]
        assert cur == base


def test_boundary_values_at_exact_floors_accepted() -> None:
    pol = sp.validate_policy(
        {
            "side_max_payload_tokens": sp.SIDE_MAX_PAYLOAD_FLOOR,
            "main_min_payload_tokens": sp.MAIN_MIN_PAYLOAD_FLOOR,
            "side_max_turns": sp.SIDE_MAX_TURNS_FLOOR,
            "main_decay": sp.MAIN_DECAY_FLOOR,
            "max_record_age_seconds": sp.MAX_RECORD_AGE_FLOOR,
            "max_step_gap": sp.MAX_STEP_GAP_FLOOR,
            "min_shared_prefix_tokens": sp.MIN_SHARED_PREFIX_FLOOR,
        }
    )
    assert pol["side_max_payload_tokens"] == 1
    assert pol["max_record_age_seconds"] == 60

    # Exact boundary age == 60s accepted as current (not stale); exact payload == side_max stays side!
    rep = sp.evaluate_slot_protection(
        case_id="case-boundary",
        as_of_utc="2026-12-26T12:01:00Z",
        slots=[
            {"slot_id": "slot-0", "slot_role": "main", "capacity_tokens": 100, "is_primary_main": True},
            {"slot_id": "slot-side-1", "slot_role": "side", "capacity_tokens": 10},
        ],
        initial_residents=[{"session_id": "m0", "slot_id": "slot-0", "payload_tokens": 50, "last_use_step": 0}],
        requests=[
            _req("r-at-floor", "s-edge", 1, cls="side_title", tokens=1, turns=1, ts="2026-12-26T12:00:00Z"),
            _req("r-main-hit", "m0", 2, cls="main_chat", tokens=50, turns=2, ts="2026-12-26T12:00:30Z"),
        ],
        policy=pol,
    )
    assert rep["verdict"] == "protected"
    assert rep["stale_record_count"] == 0
    assert rep["reclassified_count"] == 0
    r0 = next(r for r in rep["request_results"] if r["request_id"] == "r-at-floor")
    assert r0["effective_role"] == "side"


def test_item0_resident_claim_gaming_rejected_across_core_kg_and_projections() -> None:
    """Strata #3 Item 0 residual 1: future-step resident, huge hit_count, and gaming vs recent main."""
    slots = _default_slots()

    # 1a. Future-step resident alone must fail (never read 'protected').
    with pytest.raises(sp.SlotProtectionFailure, match="future_resident_step"):
        sp.evaluate_slot_protection(
            case_id="case-future-res",
            as_of_utc=AS_OF,
            slots=slots,
            initial_residents=[
                {
                    "session_id": "sess-future",
                    "slot_id": "slot-0",
                    "payload_tokens": 4096,
                    "last_use_step": 10**6,
                    "hit_count": 5,
                    "declared_class": "main_chat",
                }
            ],
            requests=[_req("r-1", "sess-side-1", 1, cls="side_summary", tokens=256)],
        )

    # 1b. Huge hit_count (e.g. 999) rejected as implausible_resident_hit_count.
    with pytest.raises(sp.SlotProtectionFailure, match="implausible_resident_hit_count"):
        sp.evaluate_slot_protection(
            case_id="case-huge-hits",
            as_of_utc=AS_OF,
            slots=slots,
            initial_residents=[
                {
                    "session_id": "sess-gamer",
                    "slot_id": "slot-main-1",
                    "payload_tokens": 6000,
                    "last_use_step": 1,
                    "hit_count": 999,
                    "declared_class": "main_chat",
                }
            ],
            requests=[_req("r-1", "sess-new", 21, cls="main_work", tokens=5000, turns=3)],
        )

    # 1c. Gaming resident (last_use_step=10**6, hit_count=999) vs genuinely recent main (step 20) rejected.
    with pytest.raises(sp.SlotProtectionFailure, match="implausible_resident_hit_count|future_resident_step"):
        sp.evaluate_slot_protection(
            case_id="case-gaming-vs-recent",
            as_of_utc=AS_OF,
            slots=slots,
            initial_residents=[
                {
                    "session_id": "sess-main-recent",
                    "slot_id": "slot-0",
                    "payload_tokens": 6000,
                    "last_use_step": 20,
                    "hit_count": 8,
                    "declared_class": "main_chat",
                },
                {
                    "session_id": "sess-main-gamer",
                    "slot_id": "slot-main-1",
                    "payload_tokens": 6000,
                    "last_use_step": 10**6,
                    "hit_count": 999,
                    "declared_class": "main_chat",
                },
            ],
            requests=[
                _req("r-new", "sess-new-main", 21, cls="main_work", tokens=5000, turns=3),
                _req("r-recent", "sess-main-recent", 22, cls="main_chat", tokens=6000, turns=10),
            ],
        )

    # 1d. Forged/re-sealed report with future slot last_use_step rejected on KG export AND projections.
    honest = sp.evaluate_slot_protection(
        case_id="case-honest-base",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=[
            {
                "session_id": "sess-main-1",
                "slot_id": "slot-0",
                "payload_tokens": 4096,
                "last_use_step": 0,
                "hit_count": 2,
                "declared_class": "main_chat",
            }
        ],
        requests=[_req("r-hit", "sess-main-1", 1, cls="main_chat", tokens=4096, turns=5)],
    )
    forged_future = copy.deepcopy(honest)
    forged_future["slots"]["slot-0"]["last_use_step"] = 10**6
    forged_future["evaluation_seal"] = sp.compute_evaluation_seal(forged_future)
    with pytest.raises(sp.SlotProtectionFailure, match="future_resident_step"):
        sp.export_slot_protection_kg_triples(forged_future)
    with pytest.raises(sp.SlotProtectionFailure, match="future_resident_step"):
        sp.project_to_context_economizer_budget(forged_future)
    with pytest.raises(sp.SlotProtectionFailure, match="future_resident_step"):
        sp.project_to_patchbay_session_annotations(forged_future)


def test_item0_side_resident_in_main_slot_flagged_across_core_kg_and_projections() -> None:
    """Strata #3 Item 0 residual 2: side_summary resident in slot-0 must surface contradiction and never read clean 'protected'."""
    slots = _default_slots()
    rep = sp.evaluate_slot_protection(
        case_id="case-side-in-main",
        as_of_utc=AS_OF,
        slots=slots,
        initial_residents=[
            {
                "session_id": "sess-side-squatter",
                "slot_id": "slot-0",
                "payload_tokens": 512,
                "last_use_step": 0,
                "hit_count": 1,
                "declared_class": "side_summary",
            }
        ],
        requests=[
            _req("r-main-1", "sess-main-new", 1, cls="main_chat", tokens=4096, turns=4),
            _req("r-main-2", "sess-main-new", 2, cls="main_chat", tokens=4096, turns=5),
        ],
    )
    assert rep["verdict"] == "partial"
    assert rep["verdict"] != "protected"
    assert rep["label_contradicts_shape"] is True
    assert "side_resident_occupying_main_slot" in rep["reasons"]
    assert any("side_class_side_summary_in_main_slot_slot-0" in c for c in rep["contradictions"])
    assert rep["absence_claimable"] is False

    # KG export surfaces partial verdict and named contradiction verbatim.
    kg = sp.export_slot_protection_kg_triples(rep)
    assert any(t["predicate"] == "slot_protection_verdict" and t["object"] == "partial" for t in kg["triples"])
    assert any(
        t["predicate"] == "slot_protection_contradiction" and "side_class_side_summary_in_main_slot_slot-0" in t["object"]
        for t in kg["triples"]
    )

    # Both projections carry partial verdict and contradictions (never clean protected).
    budget = sp.project_to_context_economizer_budget(rep)
    assert budget["verdict"] == "partial"
    assert any("side_class_side_summary_in_main_slot_slot-0" in c for c in budget["contradictions"])
    pb = sp.project_to_patchbay_session_annotations(rep)
    assert pb["verdict"] == "partial"
    assert any("side_class_side_summary_in_main_slot_slot-0" in c for c in pb["contradictions"])

    # Forged re-seal attempting to flip verdict back to 'protected' rejected on KG export & projections.
    flipped = copy.deepcopy(rep)
    flipped["verdict"] = "protected"
    flipped["evaluation_seal"] = sp.compute_evaluation_seal(flipped)
    with pytest.raises(sp.SlotProtectionFailure, match="rederivation_mismatch"):
        sp.export_slot_protection_kg_triples(flipped)
    with pytest.raises(sp.SlotProtectionFailure, match="rederivation_mismatch"):
        sp.project_to_context_economizer_budget(flipped)
    with pytest.raises(sp.SlotProtectionFailure, match="rederivation_mismatch"):
        sp.project_to_patchbay_session_annotations(flipped)


def test_item0_verify_evaluation_receipt_without_source_records_returns_unknown() -> None:
    """Strata #3 Item 0 residual 3: honest report without source records returns unknown/unverifiable instead of raising."""
    rep = sp.evaluate_slot_protection(
        case_id="case-honest-nosrc",
        surface="context_economizer",
        fleet_id="fleet-ctx-1",
        as_of_utc=AS_OF,
        slots=_default_slots(),
        initial_residents=[{"session_id": "m1", "slot_id": "slot-0", "payload_tokens": 4096, "last_use_step": 0}],
        requests=[_req("r1", "m1", 1, cls="main_chat", tokens=4096, turns=4, source_surface="context_economizer", fleet_id="fleet-ctx-1")],
    )
    assert rep["verdict"] == "protected"

    # Without source records: returns honest unknown/unverifiable instead of raising.
    res = sp.verify_evaluation_receipt(rep)
    assert res["verified"] is False
    assert res["verdict"] == "unknown"
    assert res["reported_verdict"] == "protected"
    assert res["verification_mode"] == "unverifiable_no_source_records"
    assert res["absence_claimable"] is False

    # Still rejects tampered reports even when source records are omitted.
    tampered = copy.deepcopy(rep)
    tampered["total_hits"] = 999
    with pytest.raises(sp.SlotProtectionFailure, match="forged_evaluation_seal"):
        sp.verify_evaluation_receipt(tampered)

    # Still rejects explicit replay binding mismatch when source records are omitted.
    with pytest.raises(sp.SlotProtectionFailure, match="replay_mismatch"):
        sp.verify_evaluation_receipt(rep, surface="patchbay_session_graph")


def test_card_both_copies_identical_and_declare_item1_limits() -> None:
    c1 = (_REPO_ROOT / "harness-context-economizer" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-context-economizer.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.slot_protection",
        "main_evictions_by_side == 0",
        "strata1_residency",
        "absence_claimable: false",
        "live_model_gateway",
        "live_kv_cache_allocator",
        "live_streaming_scheduler",
        "MAX_INITIAL_RESIDENT_HIT_COUNT",
        "side_resident_occupying_main_slot",
        "unverifiable_no_source_records",
    ):
        assert marker in c1
