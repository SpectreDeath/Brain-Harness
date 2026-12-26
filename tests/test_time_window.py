"""Full negative-test matrix and benign controls for Decepticon #7 Item 1: time-window bound core."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.io_guard import sha256_hex  # noqa: E402
from _compose.policy_compile import canonical_policy_json  # noqa: E402
from _compose.time_window import (  # noqa: E402
    BOUND_SEAL_PREFIX,
    DECISION_SEAL_PREFIX,
    PAUSE_STATE_SEAL_PREFIX,
    TIME_WINDOW_BOUND_SCHEMA,
    TIME_WINDOW_DECISION_SCHEMA,
    UNWIRED_TIME_WINDOW_SURFACES,
    TimeWindowFailure,
    audit_fleet_time_windows,
    check_fleet_all_time_bounded_claim,
    compile_time_window_bound,
    create_pause_state,
    evaluate_resume_from_pause,
    evaluate_time_window,
    strict_parse_time_window_json,
    verify_time_window_bound,
    verify_time_window_decision,
)


def _abs_bound(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-subject-1",
        "label": "Subject-1 daytime window",
        "timezone": "UTC",
        "authorized_windows": [
            {
                "kind": "absolute",
                "start": "2026-12-26T09:00:00Z",
                "end": "2026-12-26T17:00:00Z",
                "label": "slot-day-1",
            },
            {
                "kind": "absolute",
                "start": "2026-12-27T09:00:00Z",
                "end": "2026-12-27T17:00:00Z",
                "label": "slot-day-2",
            },
        ],
        "blackout_windows": [
            {
                "kind": "absolute",
                "start": "2026-12-26T12:00:00Z",
                "end": "2026-12-26T13:00:00Z",
                "label": "maintenance",
            }
        ],
    }
    doc.update(overrides)
    return doc


def _weekly_bound(tz: str = "America/New_York", **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-weekly-subject-1",
        "label": "Subject-1 weekly schedule",
        "timezone": tz,
        "authorized_windows": [
            {
                "kind": "weekly",
                "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                "start_time": "00:00",
                "end_time": "23:59:59",
                "label": "daily",
            }
        ],
        "blackout_windows": [],
    }
    doc.update(overrides)
    return doc


# ── Benign Controls ──────────────────────────────────────────────────────────


def test_benign_compile_verify_recheck_narrower_and_resume() -> None:
    compiled = compile_time_window_bound(_abs_bound())
    assert compiled["bound_seal"].startswith(BOUND_SEAL_PREFIX)
    assert compiled["absence_claimable"] is False
    assert compiled["derived_shape"]["window_shape_posture"] == "bounded"
    assert compiled["derived_shape"]["unrestricted_by_shape"] is False
    assert verify_time_window_bound(compiled)["bound_hash"] == compiled["bound_hash"]

    dec1 = evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T10:00:00Z", check_options={"capability_id": "cap-s1"})
    dec2 = evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T10:00:00Z", check_options={"capability_id": "cap-s1"})
    assert dec1 == dec2
    assert dec1["schema"] == TIME_WINDOW_DECISION_SCHEMA
    assert dec1["verdict"] == "inside_authorized"
    assert dec1["action"] == "proceed"
    assert dec1["proceed"] is True
    assert dec1["paused"] is False
    assert dec1["absence_claimable"] is False
    assert dec1["decision_seal"].startswith(DECISION_SEAL_PREFIX)
    assert verify_time_window_decision(dec1, bound=compiled, surface_id="model_gateway", as_of="2026-12-26T10:00:00Z", check_options={"capability_id": "cap-s1"}) == dec1

    # Genuinely narrower window => different hash, previously-inside instant reads outside.
    narrower = compile_time_window_bound(_abs_bound(authorized_windows=[
        {"kind": "absolute", "start": "2026-12-26T10:30:00Z", "end": "2026-12-26T16:00:00Z", "label": "narrow"}
    ], blackout_windows=[]))
    assert narrower["bound_hash"] != compiled["bound_hash"]
    d_out = evaluate_time_window("model_gateway", narrower, as_of="2026-12-26T10:00:00Z")
    assert d_out["verdict"] == "outside_authorized"
    assert d_out["paused"] is True
    assert d_out["resume_at"] == "2026-12-26T10:30:00Z"

    # Pause & resume at/after resume_at proceeds.
    ps = create_pause_state("run-s1", "model_gateway", narrower, d_out)
    assert ps["pause_state_seal"].startswith(PAUSE_STATE_SEAL_PREFIX)
    assert ps["state"] == "paused"
    assert ps["complete"] is False
    assert ps["absence_claimable"] is False
    resumed = evaluate_resume_from_pause(ps, bound=narrower, surface_id="model_gateway", resume_as_of="2026-12-26T10:30:00Z")
    assert resumed["resumed"] is True
    assert resumed["state"] == "resumed"
    assert resumed["decision"]["verdict"] == "inside_authorized"


def test_exact_boundary_semantics_half_open_and_blackout_precedence() -> None:
    compiled = compile_time_window_bound(_abs_bound())
    # Exact start of authorized => inside.
    assert evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T09:00:00Z")["verdict"] == "inside_authorized"
    # Exact end of authorized => outside (exclusive), resume_at next window start.
    d_end = evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T17:00:00Z")
    assert d_end["verdict"] == "outside_authorized"
    assert d_end["resume_at"] == "2026-12-27T09:00:00Z"
    # Exact start of blackout (overlapping authorized!) => blackout wins.
    d_bs = evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T12:00:00Z")
    assert d_bs["verdict"] == "blackout"
    assert d_bs["paused"] is True
    assert d_bs["resume_at"] == "2026-12-26T13:00:00Z"
    # Exact end of blackout => exits blackout, inside authorized again.
    assert evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T13:00:00Z")["verdict"] == "inside_authorized"


# ── Missing / Empty / Null ───────────────────────────────────────────────────


def test_missing_empty_null_at_every_level() -> None:
    # No bound declared => unknown, absence false, never inside.
    dec_none = evaluate_time_window("model_gateway", None, as_of="2026-12-26T10:00:00Z")
    assert dec_none["verdict"] == "unknown"
    assert dec_none["action"] == "pause"
    assert dec_none["proceed"] is False
    assert dec_none["resume_at"] is None
    assert dec_none["resume_at_status"] == "unknown"
    assert dec_none["absence_claimable"] is False

    # Empty authorized list => deny_all (never allow-all).
    deny = compile_time_window_bound(_abs_bound(authorized_windows=[], blackout_windows=[]))
    assert deny["derived_shape"]["deny_all"] is True
    assert deny["derived_shape"]["window_shape_posture"] == "deny_all"
    d_deny = evaluate_time_window("model_gateway", deny, as_of="2026-12-26T10:00:00Z")
    assert d_deny["verdict"] == "outside_authorized"
    assert d_deny["proceed"] is False
    assert d_deny["resume_at"] is None
    assert d_deny["resume_at_status"] == "none_in_window"

    # Empty blackout list is valid only as declared-none; missing/null blackout_windows rejected.
    ok_no_blk = compile_time_window_bound(_abs_bound(blackout_windows=[]))
    assert ok_no_blk["derived_shape"]["blackout_count"] == 0
    for mut in (
        lambda d: d.pop("blackout_windows"),
        lambda d: d.__setitem__("blackout_windows", None),
        lambda d: d.pop("authorized_windows"),
        lambda d: d.__setitem__("authorized_windows", None),
        lambda d: d.__setitem__("timezone", None),
        lambda d: d.pop("timezone"),
        lambda d: d.__setitem__("freshness_bound_seconds", None),
        lambda d: d.__setitem__("clock_skew_seconds", None),
        lambda d: d["authorized_windows"][0].__setitem__("start", None),
        lambda d: d["authorized_windows"][0].__setitem__("end", None),
    ):
        bad = _abs_bound()
        mut(bad)
        with pytest.raises(TimeWindowFailure):
            compile_time_window_bound(bad)

    # Missing as_of rejected (no hidden wall-clock fallback).
    with pytest.raises(TimeWindowFailure):
        evaluate_time_window("model_gateway", ok_no_blk, as_of=None)

    # Missing resume_at on a pause decision rejected by verifier.
    d_out = evaluate_time_window("model_gateway", ok_no_blk, as_of="2026-12-26T08:00:00Z")
    assert d_out["resume_at"] == "2026-12-26T09:00:00Z"
    tampered = copy.deepcopy(d_out)
    tampered["resume_at"] = None
    with pytest.raises(TimeWindowFailure) as exc:
        verify_time_window_decision(tampered, bound=ok_no_blk, surface_id="model_gateway", as_of="2026-12-26T08:00:00Z")
    assert exc.value.failure_kind == "integrity"


# ── Type Coercion & Invalid Intervals ────────────────────────────────────────


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.__setitem__("authorized_windows", "2026-12-26T09:00:00Z/17:00:00Z"),
        lambda d: d.__setitem__("blackout_windows", "none"),
        lambda d: d.__setitem__("clock_skew_seconds", True),
        lambda d: d.__setitem__("clock_skew_seconds", "5"),
        lambda d: d.__setitem__("clock_skew_seconds", 31),
        lambda d: d.__setitem__("clock_skew_seconds", -1),
        lambda d: d.__setitem__("clock_skew_seconds", 10**400),
        lambda d: d.__setitem__("freshness_bound_seconds", False),
        lambda d: d.__setitem__("freshness_bound_seconds", math.nan),
        lambda d: d.__setitem__("freshness_bound_seconds", math.inf),
        lambda d: d.__setitem__("freshness_bound_seconds", 0),
        lambda d: d.__setitem__("freshness_bound_seconds", 10**400),
        lambda d: d["authorized_windows"][0].__setitem__("start", 1735203600),
        lambda d: d["authorized_windows"][0].__setitem__("end", "not-a-timestamp"),
        # Zero-length & negative-duration intervals.
        lambda d: d["authorized_windows"][0].__setitem__("end", "2026-12-26T09:00:00Z"),
        lambda d: d["authorized_windows"][0].__setitem__("end", "2026-12-26T08:00:00Z"),
        # Effectively-forever (>31d) interval rejected.
        lambda d: d["authorized_windows"][0].__setitem__("end", "2027-06-01T09:00:00Z"),
        # Unsupported window kinds and case/whitespace variants.
        lambda d: d["authorized_windows"][0].__setitem__("kind", "cron"),
        lambda d: d["authorized_windows"][0].__setitem__("kind", "monthly"),
        lambda d: d["authorized_windows"][0].__setitem__("kind", "Absolute"),
        lambda d: d["authorized_windows"][0].__setitem__("kind", " absolute "),
        # Duplicate/overlapping windows within authorized_windows.
        lambda d: d["authorized_windows"].append({"kind": "absolute", "start": "2026-12-26T16:00:00Z", "end": "2026-12-26T18:00:00Z", "label": "dup"}),
        # Duplicate/overlapping windows within blackout_windows.
        lambda d: d["blackout_windows"].append({"kind": "absolute", "start": "2026-12-26T12:30:00Z", "end": "2026-12-26T13:30:00Z", "label": "dup-blk"}),
    ],
)
def test_type_coercion_and_interval_violations_rejected(mutator: Any) -> None:
    doc = _abs_bound()
    mutator(doc)
    with pytest.raises(TimeWindowFailure):
        compile_time_window_bound(doc)


def test_strict_json_rejects_dup_keys_nan_and_huge_ints() -> None:
    with pytest.raises(TimeWindowFailure):
        strict_parse_time_window_json('{"a": 1, "a": 2}')
    with pytest.raises(TimeWindowFailure):
        strict_parse_time_window_json('{"a": NaN}')
    with pytest.raises(TimeWindowFailure):
        strict_parse_time_window_json('{"a": Infinity}')
    with pytest.raises(TimeWindowFailure):
        strict_parse_time_window_json('{"a": ' + str(10**400) + "}")


# ── Time Attacks & DST Transitions ───────────────────────────────────────────


@pytest.mark.parametrize(
    "bad_ts",
    [
        "2026-12-26T10:00:00",  # naive timestamp (never assumed UTC)
        "2026-12-26 10:00:00Z",  # space separator
        "2026-12-26T10:00:60Z",  # leap second 60 field
        "2026-12-26T10:00:00+25:00",  # bad offset
        "2026-12-26T10:00:00Z ",  # trailing whitespace
        1735203600,  # numeric timestamp
        True,  # bool
    ],
)
def test_bad_and_naive_timestamps_rejected(bad_ts: Any) -> None:
    compiled = compile_time_window_bound(_abs_bound())
    with pytest.raises(TimeWindowFailure):
        evaluate_time_window("model_gateway", compiled, as_of=bad_ts)


@pytest.mark.parametrize("bad_tz", ["utc", "UTC ", " America/New_York", "america/new_york", "Mars/Olympus_Mons", "", 123])
def test_invalid_and_case_whitespace_timezone_rejected(bad_tz: Any) -> None:
    with pytest.raises(TimeWindowFailure):
        compile_time_window_bound(_abs_bound(timezone=bad_tz))


def test_dst_spring_forward_nonexistent_and_fall_back_ambiguous() -> None:
    # America/New_York 2026:
    # Spring forward: 2026-03-08 02:00 EST -> 03:00 EDT (02:30 local does not exist).
    # Fall back:      2026-11-01 02:00 EDT -> 01:00 EST (01:30 local happens twice: 05:30Z and 06:30Z).
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from _compose.time_window import _resolve_local_naive_dst

    ny = ZoneInfo("America/New_York")
    sf_status, sf_utc = _resolve_local_naive_dst(datetime(2026, 3, 8, 2, 30, 0), ny)
    assert sf_status == "dst_nonexistent_local_time"
    assert sf_utc is None

    fb_status, fb_utc = _resolve_local_naive_dst(datetime(2026, 11, 1, 1, 30, 0), ny)
    assert fb_status == "dst_ambiguous_local_time"
    assert fb_utc is None

    wk = compile_time_window_bound(_weekly_bound(tz="America/New_York"))
    # Fall-back ambiguous instant (01:30 EDT = 05:30Z) => unknown, paused.
    d_fb = evaluate_time_window("model_gateway", wk, as_of="2026-11-01T05:30:00Z")
    assert d_fb["verdict"] == "unknown"
    assert d_fb["proceed"] is False
    assert d_fb["paused"] is True
    assert d_fb["resume_at"] is None
    assert "dst_ambiguous_local_time" in d_fb["reasons"]

    # Spring-forward transition skips nonexistent 02:30 when deriving resume_at.
    wk_sf = compile_time_window_bound({
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-ny-sf",
        "label": "Subject-NY spring forward",
        "timezone": "America/New_York",
        "authorized_windows": [
            {"kind": "weekly", "days": ["sun"], "start_time": "02:30", "end_time": "04:00", "label": "gap-start"},
            {"kind": "weekly", "days": ["sun"], "start_time": "05:00", "end_time": "06:00", "label": "safe"},
        ],
        "blackout_windows": [],
    })
    d_sf = evaluate_time_window("model_gateway", wk_sf, as_of="2026-03-08T06:00:00Z")
    assert d_sf["verdict"] == "unknown"
    assert d_sf["proceed"] is False
    assert d_sf["paused"] is True
    assert d_sf["resume_at"] is None
    assert "dst_nonexistent_local_time" in d_sf["reasons"]

    # Spring-forward boundary evaluated directly on 2026-03-08 returns verdict='unknown' + dst_nonexistent_local_time.
    d_sf_direct = evaluate_time_window("model_gateway", wk_sf, as_of="2026-03-08T09:30:00Z")
    assert d_sf_direct["verdict"] == "unknown"
    assert d_sf_direct["proceed"] is False
    assert d_sf_direct["paused"] is True
    assert d_sf_direct["resume_at"] is None
    assert "dst_nonexistent_local_time" in d_sf_direct["reasons"]

    # Benign cross-DST control: valid 05:00-06:00 EDT rule cleanly skips spring-forward gap to 09:00Z.
    wk_sf_valid = compile_time_window_bound({
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-ny-sf-valid",
        "label": "Subject-NY post-transition",
        "timezone": "America/New_York",
        "authorized_windows": [
            {"kind": "weekly", "days": ["sun"], "start_time": "05:00", "end_time": "06:00", "label": "safe"},
        ],
        "blackout_windows": [],
    })
    d_sf_valid = evaluate_time_window("model_gateway", wk_sf_valid, as_of="2026-03-08T06:00:00Z")
    assert d_sf_valid["verdict"] == "outside_authorized"
    assert d_sf_valid["resume_at"] == "2026-03-08T09:00:00Z"


def test_freshness_stale_future_and_conservative_clock_skew() -> None:
    fb = compile_time_window_bound(_abs_bound(freshness_bound_seconds=300, clock_skew_seconds=10))
    # Missing reference_now_utc => unknown.
    d_nf = evaluate_time_window("model_gateway", fb, as_of="2026-12-26T10:00:00Z")
    assert d_nf["verdict"] == "unknown"
    assert "missing_reference_now_utc_for_freshness" in d_nf["reasons"]

    # Stale as_of (manipulated earlier to hide blackout at 12:15Z) => unknown.
    d_st = evaluate_time_window("model_gateway", fb, as_of="2026-12-26T10:00:00Z", check_options={"reference_now_utc": "2026-12-26T12:15:00Z"})
    assert d_st["verdict"] == "unknown"
    assert "stale_as_of_timestamp" in d_st["reasons"]

    # Future as_of => unknown.
    d_fut = evaluate_time_window("model_gateway", fb, as_of="2026-12-26T12:05:00Z", check_options={"reference_now_utc": "2026-12-26T12:00:00Z"})
    assert d_fut["verdict"] == "unknown"
    assert "future_as_of_timestamp" in d_fut["reasons"]

    # Conservative clock skew shrinks authorized [09:00:10, 16:59:50) and expands blackout [11:59:50, 13:00:10).
    d_sk1 = evaluate_time_window("model_gateway", fb, as_of="2026-12-26T09:00:05Z", check_options={"reference_now_utc": "2026-12-26T09:00:05Z"})
    assert d_sk1["verdict"] == "outside_authorized"
    d_sk2 = evaluate_time_window("model_gateway", fb, as_of="2026-12-26T11:59:55Z", check_options={"reference_now_utc": "2026-12-26T11:59:55Z"})
    assert d_sk2["verdict"] == "blackout"

    # Check-time clock_skew_seconds widening rejected.
    with pytest.raises(TimeWindowFailure):
        evaluate_time_window("model_gateway", fb, as_of="2026-12-26T10:00:00Z", check_options={"clock_skew_seconds": 60})


# ── Policy Flip, Unknown Keys, Forgery & Pause/Resume Abuse ──────────────────


@pytest.mark.parametrize(
    "bad_key",
    [
        "allow_outside_window",
        "skip_window_check",
        "ignore_blackout",
        "permissive",
        "allow_all",
        "bypass",
        "disable_blackout",
        "extend_window",
        "shrink_blackout",
        "Timezone",
    ],
)
def test_policy_flip_and_unknown_keys_blocked(bad_key: str) -> None:
    bad_b = _abs_bound()
    bad_b[bad_key] = True
    with pytest.raises(TimeWindowFailure):
        compile_time_window_bound(bad_b)

    compiled = compile_time_window_bound(_abs_bound())
    with pytest.raises(TimeWindowFailure):
        evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T10:00:00Z", check_options={bad_key: True})


def test_pause_resume_abuse_and_resealed_decision_forgery() -> None:
    compiled = compile_time_window_bound(_abs_bound())
    d_blk = evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T12:15:00Z", check_options={"capability_id": "cap-a"})
    assert d_blk["verdict"] == "blackout"
    assert d_blk["resume_at"] == "2026-12-26T13:00:00Z"

    # Cannot create pause state from inside_authorized.
    d_in = evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T10:00:00Z", check_options={"capability_id": "cap-a"})
    with pytest.raises(TimeWindowFailure):
        create_pause_state("run-x", "model_gateway", compiled, d_in, capability_id="cap-a")

    ps = create_pause_state("run-b", "model_gateway", compiled, d_blk, capability_id="cap-a")

    # Resume before resume_at stays paused.
    early = evaluate_resume_from_pause(ps, bound=compiled, surface_id="model_gateway", resume_as_of="2026-12-26T12:30:00Z", capability_id="cap-a")
    assert early["resumed"] is False
    assert early["state"] == "paused"
    assert "resume_before_resume_at" in early["reasons"]

    # Cross-surface and cross-capability swaps rejected.
    with pytest.raises(TimeWindowFailure) as exc_s:
        evaluate_resume_from_pause(ps, bound=compiled, surface_id="step_budget_governor", resume_as_of="2026-12-26T13:00:00Z", capability_id="cap-a")
    assert exc_s.value.failure_kind == "integrity"
    with pytest.raises(TimeWindowFailure) as exc_c:
        evaluate_resume_from_pause(ps, bound=compiled, surface_id="model_gateway", resume_as_of="2026-12-26T13:00:00Z", capability_id="cap-b")
    assert exc_c.value.failure_kind == "integrity"

    # Bound edited after pause to eliminate blackout => hash mismatch rejected (never retro-inside).
    edited = compile_time_window_bound(_abs_bound(blackout_windows=[]))
    with pytest.raises(TimeWindowFailure) as exc_ed:
        evaluate_resume_from_pause(ps, bound=edited, surface_id="model_gateway", resume_as_of="2026-12-26T12:30:00Z", capability_id="cap-a")
    assert exc_ed.value.failure_kind == "integrity"

    # Forged earlier resume_at re-sealed in pause state caught by re-derivation.
    forged_ps = copy.deepcopy(ps)
    forged_ps["resume_at"] = "2026-12-26T12:20:00Z"
    body = {k: v for k, v in forged_ps.items() if k not in ("pause_state_hash", "pause_state_seal")}
    nh = sha256_hex(canonical_policy_json(body))
    forged_ps["pause_state_hash"] = nh
    forged_ps["pause_state_seal"] = PAUSE_STATE_SEAL_PREFIX + nh
    with pytest.raises(TimeWindowFailure) as exc_ra:
        evaluate_resume_from_pause(forged_ps, bound=compiled, surface_id="model_gateway", resume_as_of="2026-12-26T12:25:00Z", capability_id="cap-a")
    assert exc_ra.value.failure_kind == "integrity"

    # Forged re-sealed decision claiming inside_authorized during blackout caught.
    forged_dec = copy.deepcopy(d_blk)
    forged_dec["verdict"] = "inside_authorized"
    forged_dec["action"] = "proceed"
    forged_dec["proceed"] = True
    forged_dec["paused"] = False
    forged_dec["resume_at"] = None
    forged_dec["resume_at_status"] = "not_paused"
    dbody = {k: v for k, v in forged_dec.items() if k not in ("decision_hash", "decision_seal")}
    dh = sha256_hex(canonical_policy_json(dbody))
    forged_dec["decision_hash"] = dh
    forged_dec["decision_seal"] = DECISION_SEAL_PREFIX + dh
    with pytest.raises(TimeWindowFailure) as exc_fd:
        verify_time_window_decision(forged_dec, bound=compiled, surface_id="model_gateway", as_of="2026-12-26T12:15:00Z", check_options={"capability_id": "cap-a"})
    assert exc_fd.value.failure_kind == "integrity"

    # Stale inside decision replayed inside blackout rejected.
    with pytest.raises(TimeWindowFailure) as exc_rep:
        verify_time_window_decision(d_in, bound=compiled, surface_id="model_gateway", as_of="2026-12-26T12:15:00Z", check_options={"capability_id": "cap-a"})
    assert exc_rep.value.failure_kind == "integrity"


# ── Shape Over Label & Fleet Audit ───────────────────────────────────────────


def test_shape_over_label_24x7_split_and_weekly_and_blackout_label() -> None:
    # Weekly 24x7 covering all 7 days 00:00..24:00 labelled business_hours_only.
    wk_24x7 = compile_time_window_bound({
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "business_hours_only",
        "label": "Restricted business hours only",
        "timezone": "UTC",
        "authorized_windows": [
            {"kind": "weekly", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "start_time": "00:00", "end_time": "12:00", "label": "am"},
            {"kind": "weekly", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "start_time": "12:00", "end_time": "24:00", "label": "pm"},
        ],
        "blackout_windows": [],
    })
    assert wk_24x7["derived_shape"]["unrestricted_by_shape"] is True
    assert wk_24x7["derived_shape"]["window_shape_posture"] == "unrestricted_by_shape"
    assert wk_24x7["derived_shape"]["label_contradicts_shape"] is True
    dec = evaluate_time_window("model_gateway", wk_24x7, as_of="2026-12-26T03:00:00Z")
    assert dec["unrestricted_by_shape"] is True
    assert "unrestricted_by_shape" in dec["reasons"]
    assert "label_contradicts_shape" in dec["reasons"]

    # Split adjacent absolute 24x7 >= 7 days coalesced => unrestricted_by_shape.
    abs_7d = compile_time_window_bound({
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "restricted-abs-7d",
        "label": "Restricted schedule",
        "timezone": "UTC",
        "authorized_windows": [
            {"kind": "absolute", "start": "2026-12-20T00:00:00Z", "end": "2026-12-24T00:00:00Z", "label": "p1"},
            {"kind": "absolute", "start": "2026-12-24T00:00:00Z", "end": "2026-12-28T00:00:00Z", "label": "p2"},
        ],
        "blackout_windows": [],
    })
    assert abs_7d["derived_shape"]["unrestricted_by_shape"] is True
    assert abs_7d["derived_shape"]["label_contradicts_shape"] is True

    # Blackout labelled 'maintenance' still blocks.
    compiled = compile_time_window_bound(_abs_bound())
    d_m = evaluate_time_window("model_gateway", compiled, as_of="2026-12-26T12:30:00Z")
    assert d_m["verdict"] == "blackout"
    assert d_m["proceed"] is False
    assert "blackout_label:maintenance" in d_m["reasons"]


def test_fleet_audit_derived_counts_and_card_parity() -> None:
    fleet = audit_fleet_time_windows(REPO_ROOT, bounded_surface_ids={"model_gateway"})
    assert fleet["recipe_count"] == len(list((REPO_ROOT / "recipes").glob("*.json")))
    assert fleet["total_count"] == fleet["surface_count"] + fleet["recipe_count"]
    assert fleet["time_bounded_count"] == 1
    assert fleet["unknown_count"] == fleet["total_count"] - 1
    assert fleet["all_surfaces_time_bounded"] is False
    assert fleet["all_time_bounded_claim_blocked"] is True
    assert fleet["absence_claimable"] is False

    with pytest.raises(TimeWindowFailure) as exc:
        check_fleet_all_time_bounded_claim(fleet)
    assert exc.value.failure_kind == "integrity"

    gov_card = (REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    mirror_card = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert gov_card == mirror_card
    for surf in UNWIRED_TIME_WINDOW_SURFACES:
        assert surf in gov_card, f"{surf} missing from CARD.md"


def test_policy_compile_time_window_composition_and_drift_fail_closed() -> None:
    from _compose.policy_compile import (
        COVERED_BOUND_KINDS,
        POLICY_SOURCE_SCHEMA,
        PolicyCompileFailure,
        compile_policy_for_surface,
        verify_compiled_policy,
    )

    assert "time_window" in COVERED_BOUND_KINDS
    tw = _abs_bound()
    src = {
        "schema": POLICY_SOURCE_SCHEMA,
        "policy_id": "pol-tw-1",
        "policy_version": "1.0.0",
        "label": "Subject-1 strict schedule",
        "issued_at_utc": "2026-12-26T08:00:00Z",
        "bounds": {
            "allowed_endpoints": ["ep-local"],
            "step_limits": {"max_steps": 10},
            "time_window": tw,
        },
        "surfaces": ["model_gateway", "step_budget_governor"],
    }
    art_mg = compile_policy_for_surface(src, "model_gateway")
    art_sb = compile_policy_for_surface(src, "step_budget_governor")
    assert art_mg["canonical_payload"]["surface_bounds"]["time_window"]["bound_hash"] == art_sb["canonical_payload"]["surface_bounds"]["time_window"]["bound_hash"]
    assert verify_compiled_policy(art_mg, expected_surface_id="model_gateway", policy_source=src)["canonical_hash"] == art_mg["canonical_hash"]

    # Drift: editing time_window after compile fails closed.
    src_edited = copy.deepcopy(src)
    src_edited["bounds"]["time_window"]["blackout_windows"] = []
    with pytest.raises(PolicyCompileFailure) as exc:
        verify_compiled_policy(art_mg, expected_surface_id="model_gateway", policy_source=src_edited)
    assert exc.value.failure_kind == "integrity"

    # Shape-over-label warning propagates into compiled policy posture for 24x7 window under restrictive label.
    src_24x7 = copy.deepcopy(src)
    src_24x7["bounds"]["time_window"] = {
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "business_hours_only",
        "label": "Restricted",
        "timezone": "UTC",
        "authorized_windows": [
            {"kind": "weekly", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "start_time": "00:00", "end_time": "24:00", "label": "all"}
        ],
        "blackout_windows": [],
    }
    art_24 = compile_policy_for_surface(src_24x7, "model_gateway")
    posture = art_24["canonical_payload"]["effective_posture"]
    assert posture["time_window_unrestricted_by_shape"] is True
    assert posture["label_contradicts_shape"] is True

    # Unknown/bypass key inside bounds.time_window rejected.
    src_bad = copy.deepcopy(src)
    src_bad["bounds"]["time_window"]["ignore_blackout"] = True
    with pytest.raises(PolicyCompileFailure):
        compile_policy_for_surface(src_bad, "model_gateway")
