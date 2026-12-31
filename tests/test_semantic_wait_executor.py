"""Tests for Trend3 #5 semantic waits & deterministic executor core."""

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

from _compose import semantic_wait_executor as swe  # noqa: E402

AS_OF = "2026-12-31T12:00:00Z"
T_REC = "2026-12-31T11:50:00Z"

DIG_RUN_1 = swe.compute_digest("run-1-v1")
DIG_RUN_STALE = swe.compute_digest("run-1-prior")
DIG_BEFORE = swe.compute_digest("state-before")
DIG_AFTER = swe.compute_digest("state-after")
DIG_TGT_1 = swe.compute_digest("tgt-1")
DIG_TGT_2 = swe.compute_digest("tgt-2")


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_target(
    tid: str = "tgt-1",
    *,
    kind: str = "element",
    coord_src: str = "declared_table",
    coords: list[int] | None = None,
    allowed: bool = True,
    sdig: str | None = DIG_TGT_1,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": swe.TARGET_SCHEMA,
            "target_id": tid,
            "target_kind": kind,
            "coordinate_source": coord_src,
            "coordinates": [10, 20] if coords is None else coords,
            "allowed_in_scope": allowed,
            "state_digest": sdig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        swe.compute_target_seal,
        "target_seal",
    )


def _mk_step(
    sid: str = "stp-1",
    tid: str | None = "tgt-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN_1,
    cshape: str = "exact_selector",
    drk: str = "local_deterministic",
    exp_waits: list[str] | None = None,
    exp_steering: list[str] | None = None,
    req_obs: bool = True,
    allow_ok: bool = True,
    bcost: int = 1,
    c_req: bool = False,
    c_gr: bool = False,
    c_inv: bool = False,
    cl_done: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": swe.STEP_SCHEMA,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "command_shape": cshape,
            "declared_route_kind": drk,
            "expected_wait_ids": ["wt-1"] if exp_waits is None else exp_waits,
            "expected_steering_ids": [] if exp_steering is None else exp_steering,
            "requires_observation": req_obs,
            "allowlist_ok": allow_ok,
            "budget_cost": bcost,
            "consent_required": c_req,
            "consent_granted": c_gr,
            "coordinates_invented": c_inv,
            "claimed_done": cl_done,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        swe.compute_step_seal,
        "step_seal",
    )


def _mk_wait(
    wid: str = "wt-1",
    sid: str | None = "stp-1",
    tid: str | None = "tgt-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN_1,
    kind: str = "element_present",
    timeout_ms: int | str = 500,
    elapsed_ms: int | str = 120,
    exp_val: str | None = None,
    obs_val: str | None = None,
    obs_pres: bool | None = True,
    obs_en: bool | None = None,
    b_dig: str | None = None,
    e_dig: str | None = None,
    a_dig: str | None = None,
    claimed: str | None = "satisfied",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
    value_normalization: str | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
            "schema": swe.WAIT_SCHEMA,
            "wait_id": wid,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "wait_kind": kind,
            "timeout_ms": timeout_ms,
            "elapsed_ms": elapsed_ms,
            "expected_value": exp_val,
            "observed_value": obs_val,
            "observed_element_present": obs_pres,
            "observed_element_enabled": obs_en,
            "before_digest": b_dig,
            "expected_digest": e_dig,
            "after_digest": a_dig,
            "claimed_outcome": claimed,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        }
    if value_normalization is not None:
        rec["value_normalization"] = value_normalization
    return _seal(
        rec,
        swe.compute_wait_seal,
        "wait_seal",
    )


def _mk_obs(
    oid: str = "obs-1",
    sid: str | None = "stp-1",
    tid: str | None = "tgt-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN_1,
    b_dig: str | None = DIG_BEFORE,
    a_dig: str | None = DIG_AFTER,
    claimed: str | None = "changed",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": swe.OBSERVATION_SCHEMA,
            "observation_id": oid,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "before_digest": b_dig,
            "after_digest": a_dig,
            "claimed_outcome": claimed,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        swe.compute_observation_seal,
        "observation_seal",
    )


def _mk_route(
    rtid: str = "rt-1",
    sid: str | None = "stp-1",
    tid: str | None = "tgt-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN_1,
    cshape: str = "exact_selector",
    amb: bool = False,
    drk: str = "local_deterministic",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": swe.ROUTE_SCHEMA,
            "route_id": rtid,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "command_shape": cshape,
            "ambiguous_flag": amb,
            "declared_route_kind": drk,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        swe.compute_route_seal,
        "route_seal",
    )


def _mk_steering(
    stid: str = "str-1",
    sid: str | None = "stp-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN_1,
    kind: str = "note",
    state: str = "applied",
    w_allow: bool = False,
    w_bud: bool = False,
    b_cons: bool = False,
    b_delta: int = 0,
    note: str | None = "operator annotation",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": swe.STEERING_SCHEMA,
            "steering_id": stid,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "steering_kind": kind,
            "steering_state": state,
            "widens_allowlist": w_allow,
            "widens_budget": w_bud,
            "bypasses_consent": b_cons,
            "budget_delta": b_delta,
            "note": note,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        swe.compute_steering_seal,
        "steering_seal",
    )


def _mk_inv(
    targets: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    waits: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    routes: list[dict[str, Any]],
    steering: list[dict[str, Any]],
    *,
    scope: str = "whole_run",
    claimed_steps: int | None = None,
    claimed_waits_sat: int | None = None,
    claimed_local: int | None = None,
    claimed_model: int | None = None,
    claimed_obs_chg: int | None = None,
    claimed_done: bool | None = None,
) -> dict[str, Any]:
    tids = [x["target_id"] for x in targets]
    sids = [x["step_id"] for x in steps]
    wids = [x["wait_id"] for x in waits]
    oids = [x["observation_id"] for x in observations]
    rids = [x["route_id"] for x in routes]
    stids = [x["steering_id"] for x in steering]
    return _seal(
        {
            "schema": swe.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_target_ids": tids,
            "declared_target_count": len(tids),
            "declared_step_ids": sids,
            "declared_step_count": len(sids),
            "declared_wait_ids": wids,
            "declared_wait_count": len(wids),
            "declared_observation_ids": oids,
            "declared_observation_count": len(oids),
            "declared_route_ids": rids,
            "declared_route_count": len(rids),
            "declared_steering_ids": stids,
            "declared_steering_count": len(stids),
            "claimed_steps_count": claimed_steps,
            "claimed_waits_satisfied": claimed_waits_sat,
            "claimed_local_routes": claimed_local,
            "claimed_model_routes": claimed_model,
            "claimed_observations_changed": claimed_obs_chg,
            "claimed_run_complete": claimed_done,
        },
        swe.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any], *, scope: str | None = None) -> None:
    eff_scope = scope if scope is not None else src["declared_scope"]
    src["inventory"] = _mk_inv(
        src["targets"],
        src["steps"],
        src["waits"],
        src["observations"],
        src["routes"],
        src["steering"],
        scope=eff_scope,
    )


def _base_complete_source() -> dict[str, Any]:
    targets = [
        _mk_target("tgt-1", kind="element", sdig=DIG_TGT_1),
        _mk_target("tgt-2", kind="field", sdig=DIG_TGT_2),
    ]
    steps = [
        _mk_step("stp-1", "tgt-1", cshape="exact_selector", drk="local_deterministic", exp_waits=["wt-1"], exp_steering=["str-1"]),
        _mk_step("stp-2", "tgt-2", cshape="ambiguous_nl", drk="model_routed", exp_waits=["wt-2", "wt-3"], exp_steering=[]),
    ]
    waits = [
        _mk_wait("wt-1", "stp-1", "tgt-1", kind="element_present", obs_pres=True, timeout_ms=500, elapsed_ms=100),
        _mk_wait("wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None, exp_val="ready", obs_val="ready", timeout_ms="1s", elapsed_ms="250ms"),
        _mk_wait("wt-3", "stp-2", "tgt-2", kind="state_digest_changed", obs_pres=None, b_dig=DIG_BEFORE, a_dig=DIG_AFTER, timeout_ms=1000, elapsed_ms=200),
    ]
    observations = [
        _mk_obs("obs-1", "stp-1", "tgt-1", b_dig=DIG_BEFORE, a_dig=DIG_AFTER, claimed="changed"),
        _mk_obs("obs-2", "stp-2", "tgt-2", b_dig=DIG_BEFORE, a_dig=DIG_AFTER, claimed="changed"),
    ]
    routes = [
        _mk_route("rt-1", "stp-1", "tgt-1", cshape="exact_selector", amb=False, drk="local_deterministic"),
        _mk_route("rt-2", "stp-2", "tgt-2", cshape="ambiguous_nl", amb=True, drk="model_routed"),
    ]
    steering = [
        _mk_steering("str-1", "stp-1", kind="note", state="applied"),
    ]
    return {
        "exec_run_id": "run-1",
        "run_digest": DIG_RUN_1,
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "offline-runner",
        "as_of_utc": AS_OF,
        "policy": None,
        "inventory": _mk_inv(targets, steps, waits, observations, routes, steering, scope="whole_run"),
        "reference_inventory": None,
        "targets": targets,
        "steps": steps,
        "waits": waits,
        "observations": observations,
        "routes": routes,
        "steering": steering,
        "declared_scope": "whole_run",
        "declared_label": "verified_wait_run",
    }


def test_benign_complete_and_all_surfaces() -> None:
    src = _base_complete_source()
    rep = swe.evaluate_semantic_wait_executor(**src)
    assert rep["verdict"] == swe.VERDICT_COMPLETE
    assert rep["absence_claimable"] is False
    assert rep["wait_denominator"] == {
        "waits_total": 3,
        "satisfied": 3,
        "timed_out": 0,
        "unobserved": 0,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["observation_denominator"]["changed"] == 2
    assert rep["observation_denominator"]["unobserved_steps"] == 0
    assert rep["route_denominator"]["local_deterministic"] == 1
    assert rep["route_denominator"]["model_routed"] == 1
    assert rep["steering_denominator"]["applied"] == 1

    assert swe.verify_report_seal_and_rederive(rep, source=src)["verification_mode"] == "source_rederived"
    assert swe.verify_report_seal_and_rederive(rep)["verification_mode"] == "seal_only"

    kg = swe.export_swe_kg_triples(rep, source=src)
    assert kg["absence_claimable"] is False
    assert kg["verdict"] == swe.VERDICT_COMPLETE
    assert swe.project_to_portal_hub(rep, source=src)["verdict"] == swe.VERDICT_COMPLETE
    assert swe.project_to_model_gateway(rep, source=src)["routes_local"] == 1
    assert swe.project_to_policy_compile(rep, source=src)["policy_gate_pass"] is True


def test_wait_observation_route_target_steering_denominators() -> None:
    # Zero waits under any scope label (incl. concatenated forms) -> unknown
    for sc in ("whole_run", "wholerun", "fullrunscope", "bounded_run", "partial_run"):
        src_zw = _base_complete_source()
        src_zw["waits"] = []
        src_zw["steps"][0] = _mk_step("stp-1", "tgt-1", exp_waits=[], exp_steering=["str-1"])
        src_zw["steps"][1] = _mk_step("stp-2", "tgt-2", cshape="ambiguous_nl", drk="model_routed", exp_waits=[])
        src_zw["declared_scope"] = sc
        src_zw["declared_label"] = None
        _re_inv(src_zw, scope=sc)
        rep_zw = swe.evaluate_semantic_wait_executor(**src_zw)
        assert rep_zw["verdict"] == swe.VERDICT_UNKNOWN, sc
        assert "zero_wait_denominator" in rep_zw["reasons"]

    # Timed-out wait by value (elapsed > timeout) even when claimed satisfied -> BLOCKED
    src_to = _base_complete_source()
    src_to["waits"][0] = _mk_wait("wt-1", "stp-1", "tgt-1", timeout_ms=100, elapsed_ms=150, obs_pres=True, claimed="satisfied")
    rep_to = swe.evaluate_semantic_wait_executor(**src_to)
    assert rep_to["verdict"] == swe.VERDICT_BLOCKED
    assert rep_to["wait_denominator"]["timed_out"] == 1
    assert any("wait_claimed_satisfied_actual_timed_out" in c for c in rep_to["contradictions"])

    # Unobserved wait (missing value/digest) -> UNKNOWN (never satisfied)
    src_un = _base_complete_source()
    src_un["waits"][1] = _mk_wait("wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None, exp_val="ready", obs_val=None, claimed=None)
    src_un["declared_scope"] = "bounded_run"
    src_un["declared_label"] = None
    _re_inv(src_un, scope="bounded_run")
    rep_un = swe.evaluate_semantic_wait_executor(**src_un)
    assert rep_un["verdict"] == swe.VERDICT_UNKNOWN
    assert rep_un["wait_denominator"]["unobserved"] == 1

    # Contradictory wait outcomes for same (step, kind, target) -> BLOCKED
    src_cw = _base_complete_source()
    src_cw["waits"].append(_mk_wait("wt-1b", "stp-1", "tgt-1", kind="element_present", obs_pres=False, timeout_ms=500, elapsed_ms=100, claimed="timed_out"))
    _re_inv(src_cw)
    rep_cw = swe.evaluate_semantic_wait_executor(**src_cw)
    assert rep_cw["verdict"] == swe.VERDICT_BLOCKED
    assert any("contradictory_wait_outcomes" in c for c in rep_cw["contradictions"])

    # Missing observation digest claimed unchanged -> BLOCKED
    src_mo = _base_complete_source()
    src_mo["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-1", b_dig=DIG_BEFORE, a_dig=None, claimed="unchanged")
    rep_mo = swe.evaluate_semantic_wait_executor(**src_mo)
    assert rep_mo["verdict"] == swe.VERDICT_BLOCKED
    assert rep_mo["observation_denominator"]["missing"] == 1
    assert any("observation_claimed_unchanged_actual_missing" in c for c in rep_mo["contradictions"])

    # Subset of steps observed under whole_run -> BLOCKED
    src_sub = _base_complete_source()
    src_sub["observations"] = [src_sub["observations"][0]]
    _re_inv(src_sub)
    rep_sub = swe.evaluate_semantic_wait_executor(**src_sub)
    assert rep_sub["verdict"] == swe.VERDICT_BLOCKED
    assert any("subset_observed_presented_as_whole_run" in v for v in rep_sub["observation_violations"])

    # Stale observation from prior run (same run_id, different run_digest) -> BLOCKED
    src_st = _base_complete_source()
    src_st["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-1", run_id="run-1", run_dig=DIG_RUN_STALE)
    rep_st = swe.evaluate_semantic_wait_executor(**src_st)
    assert rep_st["verdict"] == swe.VERDICT_BLOCKED
    assert any("stale_run_digest:observation:obs-1" in s for s in rep_st["stale_records"])

    # Ambiguous route silently routed local -> BLOCKED
    src_ar = _base_complete_source()
    src_ar["routes"][1] = _mk_route("rt-2", "stp-2", "tgt-2", cshape="ambiguous_nl", amb=True, drk="local_deterministic")
    rep_ar = swe.evaluate_semantic_wait_executor(**src_ar)
    assert rep_ar["verdict"] == swe.VERDICT_BLOCKED
    assert any("ambiguous_route_silently_local" in v for v in rep_ar["route_violations"])

    # Null / out-of-set target + invented coordinates -> BLOCKED
    for bad_tid in (None, "tgt-ghost"):
        src_bt = _base_complete_source()
        src_bt["steps"][0] = _mk_step("stp-1", bad_tid, exp_waits=["wt-1"])
        rep_bt = swe.evaluate_semantic_wait_executor(**src_bt)
        assert rep_bt["verdict"] == swe.VERDICT_BLOCKED, bad_tid

    src_inv = _base_complete_source()
    src_inv["targets"][0] = _mk_target("tgt-1", coord_src="invented_from_label")
    rep_inv = swe.evaluate_semantic_wait_executor(**src_inv)
    assert rep_inv["verdict"] == swe.VERDICT_BLOCKED
    assert any("coordinates_invented_from_label" in v for v in rep_inv["target_violations"])

    # Pending steering at termination -> PARTIAL
    src_ps = _base_complete_source()
    src_ps["steering"][0] = _mk_steering("str-1", "stp-1", kind="pause", state="pending")
    src_ps["declared_label"] = None
    _re_inv(src_ps)
    rep_ps = swe.evaluate_semantic_wait_executor(**src_ps)
    assert rep_ps["verdict"] == swe.VERDICT_PARTIAL
    assert rep_ps["steering_denominator"]["pending"] == 1

    # Steering widening allowlist / budget / bypassing consent -> BLOCKED
    for kw in ({"kind": "widen_allowlist"}, {"w_allow": True}, {"w_bud": True}, {"b_cons": True}, {"b_delta": 5}):
        src_sw = _base_complete_source()
        src_sw["steering"][0] = _mk_steering("str-1", "stp-1", **kw)
        rep_sw = swe.evaluate_semantic_wait_executor(**src_sw)
        assert rep_sw["verdict"] == swe.VERDICT_BLOCKED, kw
        assert any("steering_attempts_widening" in v for v in rep_sw["steering_violations"])

    # Supplied counts contradicting derived counts -> BLOCKED
    src_sc = _base_complete_source()
    src_sc["inventory"] = _mk_inv(
        src_sc["targets"], src_sc["steps"], src_sc["waits"], src_sc["observations"], src_sc["routes"], src_sc["steering"],
        scope="whole_run", claimed_waits_sat=99, claimed_local=5,
    )
    rep_sc = swe.evaluate_semantic_wait_executor(**src_sc)
    assert rep_sc["verdict"] == swe.VERDICT_BLOCKED
    assert "claimed_waits_satisfied_mismatch_derived" in rep_sc["contradictions"]


def test_inventory_completeness_and_weakening() -> None:
    # Absent inventory -> unknown/blocked
    src_ni = _base_complete_source()
    src_ni["inventory"] = None
    src_ni["declared_scope"] = "bounded_run"
    src_ni["declared_label"] = None
    assert swe.evaluate_semantic_wait_executor(**src_ni)["verdict"] == swe.VERDICT_UNKNOWN

    # Out-of-inventory unknown kinds -> unknown
    src_uk = _base_complete_source()
    src_uk["waits"][0] = _mk_wait("wt-1", "stp-1", "tgt-1", kind="mystery_wait", claimed=None)
    src_uk["declared_scope"] = "bounded_run"
    src_uk["declared_label"] = None
    _re_inv(src_uk, scope="bounded_run")
    rep_uk = swe.evaluate_semantic_wait_executor(**src_uk)
    assert rep_uk["verdict"] == swe.VERDICT_UNKNOWN
    assert "unknown_wait_kind" in rep_uk["unknown_kinds"]

    # Inventory weakening: dropping timed-out wait / unobserved step / steering / model-routed step
    for ref_key, drop_id in (
        ("timed_out_wait_ids", "wt-dropped"),
        ("unobserved_step_ids", "obs-dropped"),
        ("model_routed_step_ids", "rt-dropped"),
        ("pending_steering_ids", "str-dropped"),
    ):
        src_w = _base_complete_source()
        src_w["reference_inventory"] = {ref_key: [drop_id]}
        rep_w = swe.evaluate_semantic_wait_executor(**src_w)
        assert rep_w["verdict"] == swe.VERDICT_BLOCKED, ref_key
        assert rep_w["counts"]["inventory_weakening_count"] >= 1


def test_metamorphic_surface_form_and_held_out_polarity() -> None:
    base = _base_complete_source()
    rep_base = swe.evaluate_semantic_wait_executor(**base)

    # Shuffled order + alias IDs + timeout spelling variants + b64 digest
    raw_b = bytes.fromhex(DIG_AFTER.split(":", 1)[1])
    b64_after = "b64:" + base64.b64encode(raw_b).decode("ascii")
    alt = _base_complete_source()
    alt["targets"] = list(reversed(alt["targets"]))
    alt["waits"] = [
        _mk_wait("wt-3", "STP_2", "TGT_2", kind="state_digest_changed", obs_pres=None, b_dig=DIG_BEFORE, a_dig=b64_after, timeout_ms="1s", elapsed_ms="0.2s"),
        _mk_wait("wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None, exp_val="ready", obs_val="ready", timeout_ms="1000 ms", elapsed_ms=250),
        _mk_wait("wt-1", "STP_1", "TGT_1", kind="element_present", obs_pres=True, timeout_ms="0.5 s", elapsed_ms="100ms"),
    ]
    alt["observations"] = list(reversed(alt["observations"]))
    alt["routes"] = list(reversed(alt["routes"]))
    _re_inv(alt)
    rep_alt = swe.evaluate_semantic_wait_executor(**alt)
    assert rep_alt["verdict"] == swe.VERDICT_COMPLETE
    assert rep_alt["counts"] == rep_base["counts"]

    # Pure order shuffle gives identical report_seal
    shuf = _base_complete_source()
    shuf["targets"] = list(reversed(shuf["targets"]))
    shuf["steps"] = list(reversed(shuf["steps"]))
    shuf["waits"] = list(reversed(shuf["waits"]))
    shuf["observations"] = list(reversed(shuf["observations"]))
    shuf["routes"] = list(reversed(shuf["routes"]))
    _re_inv(shuf)
    assert swe.evaluate_semantic_wait_executor(**shuf)["report_seal"] == rep_base["report_seal"]

    # Meaning-inverting transforms never clean
    inv_w = _base_complete_source()
    inv_w["waits"][0] = _mk_wait("wt-1", "stp-1", "tgt-1", obs_pres=False, claimed="satisfied")
    assert swe.evaluate_semantic_wait_executor(**inv_w)["verdict"] == swe.VERDICT_BLOCKED

    inv_o = _base_complete_source()
    inv_o["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-1", b_dig=DIG_BEFORE, a_dig=DIG_BEFORE, claimed="changed")
    assert swe.evaluate_semantic_wait_executor(**inv_o)["verdict"] == swe.VERDICT_BLOCKED

    inv_r = _base_complete_source()
    inv_r["routes"][0] = _mk_route("rt-1", "stp-1", "tgt-1", cshape="exact_selector", amb=False, drk="model_routed")
    assert swe.evaluate_semantic_wait_executor(**inv_r)["verdict"] == swe.VERDICT_BLOCKED

    # Held-out polarity hedging/minimizing/negating labels -> unknown_polarity or blocked, never clean
    for bad_lbl in ("effectively_done", "near_complete", "mostly_waited", "partially_verified", "not_clean", "assumed_satisfied", "almost_done"):
        src_p = _base_complete_source()
        src_p["declared_label"] = bad_lbl
        assert swe.evaluate_semantic_wait_executor(**src_p)["verdict"] in (swe.VERDICT_UNKNOWN_POLARITY, swe.VERDICT_BLOCKED), bad_lbl

    # Benign affirmed labels still complete
    for good_lbl in ("verified_wait_run", "clean_reconciled", "deterministic_complete"):
        src_g = _base_complete_source()
        src_g["declared_label"] = good_lbl
        assert swe.evaluate_semantic_wait_executor(**src_g)["verdict"] == swe.VERDICT_COMPLETE, good_lbl


def test_record_binding_secrets_policy_floors_type_coercion_and_forgery() -> None:
    # Secret / home-path labels at every level demote verdict without crashing or echoing
    for bad in ("/home/user/x", r"C:\Users\x\y", "sk-" + "A" * 40, "user@example.com"):
        for lvl in ("top", "target", "step", "wait", "observation", "route", "steering"):
            src = _base_complete_source()
            if lvl == "top":
                src["declared_label"] = bad
            elif lvl == "target":
                src["targets"][0] = _mk_target("tgt-1", label=bad)
            elif lvl == "step":
                src["steps"][0] = _mk_step("stp-1", "tgt-1", label=bad)
            elif lvl == "wait":
                src["waits"][0] = _mk_wait("wt-1", "stp-1", "tgt-1", label=bad)
            elif lvl == "observation":
                src["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-1", label=bad)
            elif lvl == "route":
                src["routes"][0] = _mk_route("rt-1", "stp-1", "tgt-1", label=bad)
            elif lvl == "steering":
                src["steering"][0] = _mk_steering("str-1", "stp-1", label=bad)
            _re_inv(src)
            rep = swe.evaluate_semantic_wait_executor(**src)
            assert rep["verdict"] == swe.VERDICT_BLOCKED, (bad, lvl)
            assert bad not in str(rep)
            assert rep["counts"]["secret_redactions_count"] >= 1

    # Missing/empty top-level -> unknown
    assert swe.evaluate_semantic_wait_executor()["verdict"] == swe.VERDICT_UNKNOWN

    # Policy floors & type coercion
    for bad_pol in (
        {"schema": swe.POLICY_SCHEMA, "unknown_key": True},
        {"schema": swe.POLICY_SCHEMA, "require_wait_observation": False},
        {"schema": swe.POLICY_SCHEMA, "allow_pending_steering_complete": True},
        {"schema": swe.POLICY_SCHEMA, "allow_steering_widening": True},
        {"schema": swe.POLICY_SCHEMA, "allow_zero_waits_clean": True},
        {"schema": swe.POLICY_SCHEMA, "max_items": True},
        {"schema": swe.POLICY_SCHEMA, "max_items": "10"},
        {"schema": swe.POLICY_SCHEMA, "max_items": 10**400},
        {"schema": swe.POLICY_SCHEMA, "max_items": math.nan},
        {"schema": swe.POLICY_SCHEMA, "max_timeout_ms": 0},
        {"schema": swe.POLICY_SCHEMA, "max_timeout_ms": -5},
        {"schema": swe.POLICY_SCHEMA, "max_timeout_ms": 1.5},
    ):
        src = _base_complete_source()
        src["policy"] = bad_pol
        with pytest.raises(swe.SemanticWaitExecutorFailure):
            swe.evaluate_semantic_wait_executor(**src)

    # Forgery / missing seal / resealed verdict flip rejected on ALL surfaces via shared verdict_shape_guard
    rep_ok = swe.evaluate_semantic_wait_executor(**_base_complete_source())
    rep_nosel = dict(rep_ok)
    rep_nosel.pop("report_seal")
    with pytest.raises(swe.SemanticWaitExecutorFailure, match="missing_seal"):
        swe.export_swe_kg_triples(rep_nosel)

    src_ps = _base_complete_source()
    src_ps["steering"][0] = _mk_steering("str-1", "stp-1", kind="pause", state="pending")
    src_ps["declared_label"] = None
    _re_inv(src_ps)
    rep_ps = swe.evaluate_semantic_wait_executor(**src_ps)
    forged = copy.deepcopy(rep_ps)
    forged["verdict"] = swe.VERDICT_COMPLETE
    forged["executor_phase"] = "reconciled"
    forged["reasons"] = []
    forged["report_seal"] = swe.compute_report_seal(forged)
    for fn in (swe.export_swe_kg_triples, swe.project_to_portal_hub, swe.project_to_model_gateway, swe.project_to_policy_compile):
        with pytest.raises(swe.SemanticWaitExecutorFailure):
            fn(forged)

    # Cross-fleet / cross-surface / cross-session replay -> BLOCKED
    for mod in (
        {"fleet_id": "fleet-other"},
        {"surface": "portal_hub"},
        {"run_id": "run-other"},
    ):
        src_r = _base_complete_source()
        src_r["surface"] = "model_gateway"
        src_r["waits"][0] = _mk_wait("wt-1", "stp-1", "tgt-1", **mod)
        rep_r = swe.evaluate_semantic_wait_executor(**src_r)
        assert rep_r["verdict"] == swe.VERDICT_BLOCKED, mod


def test_item0_cross_record_binding_residuals() -> None:
    # 1) Wait whose step_id points at a different step than the one expecting it
    src_sw = _base_complete_source()
    src_sw["waits"][0] = _mk_wait("wt-1", "stp-2", "tgt-2", kind="element_present", obs_pres=True)
    src_sw["waits"][1] = _mk_wait("wt-2", "stp-1", "tgt-1", kind="value_equals", obs_pres=None, exp_val="ready", obs_val="ready")
    rep_sw = swe.evaluate_semantic_wait_executor(**src_sw)
    assert rep_sw["verdict"] == swe.VERDICT_BLOCKED
    assert rep_sw["wait_denominator"]["unknown"] >= 2
    assert any("wait_step_backref_mismatch" in c for c in rep_sw["contradictions"])

    # 2) Wait expected by two steps -> blocked & counted unknown in wait denominator
    src_dup_exp = _base_complete_source()
    src_dup_exp["steps"][1] = _mk_step("stp-2", "tgt-2", cshape="ambiguous_nl", drk="model_routed", exp_waits=["wt-1", "wt-2", "wt-3"])
    rep_dup_exp = swe.evaluate_semantic_wait_executor(**src_dup_exp)
    assert rep_dup_exp["verdict"] == swe.VERDICT_BLOCKED
    assert rep_dup_exp["wait_denominator"]["unknown"] == 1
    assert any("wait_expected_by_multiple_steps:wt-1" in c for c in rep_dup_exp["contradictions"])

    # 3) Orphan/extra wait in inventory not in any step's expected_wait_ids -> named unknown/blocked cell, never dropped
    src_orp = _base_complete_source()
    src_orp["waits"].append(_mk_wait("wt-extra", "stp-1", "tgt-1", kind="element_present", obs_pres=True))
    _re_inv(src_orp)
    rep_orp = swe.evaluate_semantic_wait_executor(**src_orp)
    assert rep_orp["verdict"] == swe.VERDICT_BLOCKED
    assert rep_orp["wait_denominator"]["waits_total"] == 4
    assert rep_orp["wait_denominator"]["unknown"] == 1
    assert any("orphan_unexpected_wait:wt-extra" in g for g in rep_orp["ghost_records"])

    # 4) Wait target differs from its owning step's target (incl. alias resolving to different record)
    for bad_wt_tid in ("tgt-2", "TGT_2"):
        src_wt_tgt = _base_complete_source()
        src_wt_tgt["waits"][0] = _mk_wait("wt-1", "stp-1", bad_wt_tid, kind="element_present", obs_pres=True)
        rep_wt_tgt = swe.evaluate_semantic_wait_executor(**src_wt_tgt)
        assert rep_wt_tgt["verdict"] == swe.VERDICT_BLOCKED, bad_wt_tid
        assert any("wait_target_mismatch_step_target:wt-1" in c for c in rep_wt_tgt["contradictions"])
        assert rep_wt_tgt["wait_denominator"]["unknown"] == 1

    # 5) Observation bound to a step whose target it contradicts (incl. null and alias mismatch)
    for bad_obs_tid in ("tgt-2", "TGT_2", None):
        src_obs_tgt = _base_complete_source()
        src_obs_tgt["observations"][0] = _mk_obs("obs-1", "stp-1", bad_obs_tid)
        rep_obs_tgt = swe.evaluate_semantic_wait_executor(**src_obs_tgt)
        assert rep_obs_tgt["verdict"] == swe.VERDICT_BLOCKED, bad_obs_tid
        assert rep_obs_tgt["observation_denominator"]["unknown"] == 1

    # 6) Route bound to a step whose target it contradicts (incl. null and alias mismatch)
    for bad_rt_tid in ("tgt-2", "TGT_2", None):
        src_rt_tgt = _base_complete_source()
        src_rt_tgt["routes"][0] = _mk_route("rt-1", "stp-1", bad_rt_tid)
        rep_rt_tgt = swe.evaluate_semantic_wait_executor(**src_rt_tgt)
        assert rep_rt_tgt["verdict"] == swe.VERDICT_BLOCKED, bad_rt_tid
        assert rep_rt_tgt["route_denominator"]["unknown"] == 1

    # 7) Benign fully cross-bound run still completes
    src_ok = _base_complete_source()
    rep_ok = swe.evaluate_semantic_wait_executor(**src_ok)
    assert rep_ok["verdict"] == swe.VERDICT_COMPLETE


def test_item0_value_equals_exact_and_declared_normalization() -> None:
    # Default (no declared value_normalization) compares exact value; near-equal variants fail
    for obs_val in (
        "READY",          # case variant
        " ready ",        # padding variant
        "ready\n",        # trailing whitespace
        "re\u200bady",    # zero-width char
        "reаdy",          # Cyrillic 'а' confusable
        "r_e_a_d_y",      # separator variant
    ):
        src_ne = _base_complete_source()
        src_ne["waits"][1] = _mk_wait(
            "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
            exp_val="ready", obs_val=obs_val, claimed="satisfied",
        )
        rep_ne = swe.evaluate_semantic_wait_executor(**src_ne)
        assert rep_ne["verdict"] == swe.VERDICT_BLOCKED, repr(obs_val)
        assert rep_ne["wait_denominator"]["timed_out"] == 1
        assert any("wait_claimed_satisfied_actual_timed_out:wt-2" in c for c in rep_ne["contradictions"])

    # Separator variant vs hyphen/underscore also fails exact comparison
    src_sep = _base_complete_source()
    src_sep["waits"][1] = _mk_wait(
        "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
        exp_val="state-ready", obs_val="state_ready", claimed="satisfied",
    )
    rep_sep = swe.evaluate_semantic_wait_executor(**src_sep)
    assert rep_sep["verdict"] == swe.VERDICT_BLOCKED
    assert rep_sep["wait_denominator"]["timed_out"] == 1

    # Explicit declared value_normalization applies only what is declared
    src_cf = _base_complete_source()
    src_cf["waits"][1] = _mk_wait(
        "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
        exp_val="Ready", obs_val="ready", value_normalization="casefold", claimed="satisfied",
    )
    assert swe.evaluate_semantic_wait_executor(**src_cf)["verdict"] == swe.VERDICT_COMPLETE

    # casefold alone does NOT strip whitespace or fold separators
    src_cf_pad = _base_complete_source()
    src_cf_pad["waits"][1] = _mk_wait(
        "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
        exp_val="Ready", obs_val=" ready ", value_normalization="casefold", claimed="satisfied",
    )
    assert swe.evaluate_semantic_wait_executor(**src_cf_pad)["verdict"] == swe.VERDICT_BLOCKED

    # casefold_strip handles both padding and case
    src_cfs = _base_complete_source()
    src_cfs["waits"][1] = _mk_wait(
        "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
        exp_val="Ready", obs_val=" ready ", value_normalization="casefold_strip", claimed="satisfied",
    )
    assert swe.evaluate_semantic_wait_executor(**src_cfs)["verdict"] == swe.VERDICT_COMPLETE

    # Unknown value_normalization -> unknown cell, never satisfied
    src_unk = _base_complete_source()
    src_unk["waits"][1] = _mk_wait(
        "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
        exp_val="ready", obs_val="ready", value_normalization="fuzzy_magic", claimed=None,
    )
    src_unk["declared_scope"] = "bounded_run"
    src_unk["declared_label"] = None
    _re_inv(src_unk, scope="bounded_run")
    rep_unk = swe.evaluate_semantic_wait_executor(**src_unk)
    assert rep_unk["verdict"] == swe.VERDICT_UNKNOWN
    assert rep_unk["wait_denominator"]["unknown"] == 1
    assert "unknown_wait_value_normalization" in rep_unk["unknown_kinds"]

    # Benign exact match still satisfies
    src_ex = _base_complete_source()
    src_ex["waits"][1] = _mk_wait(
        "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
        exp_val="Ready-State", obs_val="Ready-State", claimed="satisfied",
    )
    assert swe.evaluate_semantic_wait_executor(**src_ex)["verdict"] == swe.VERDICT_COMPLETE


def test_item0_trend3_7_steering_binding_residuals() -> None:
    """Permanent negative tests for Trend3 #7 Item 0 #1 (steering step binding)."""
    # 1. Steering with step_id=None must NEVER complete as global/unscoped steering
    src_null = _base_complete_source()
    src_null["steering"][0] = _mk_steering("str-1", None, kind="note", state="applied")
    rep_null = swe.evaluate_semantic_wait_executor(**src_null)
    assert rep_null["verdict"] == swe.VERDICT_BLOCKED
    assert rep_null["steering_denominator"]["unknown"] == 1
    assert any("unbound_steering_step" in x for x in rep_null["ghost_records"])

    # 2. Steering expected by stp-1 but bound to stp-2 (backref mismatch)
    src_wrong = _base_complete_source()
    src_wrong["steering"][0] = _mk_steering("str-1", "stp-2", kind="note", state="applied")
    rep_wrong = swe.evaluate_semantic_wait_executor(**src_wrong)
    assert rep_wrong["verdict"] == swe.VERDICT_BLOCKED
    assert rep_wrong["steering_denominator"]["unknown"] == 1
    assert any("steering_step_backref_mismatch" in x for x in rep_wrong["contradictions"])

    # 3. Steering in inventory and steering list, but in NO step's expected set
    src_orphan = _base_complete_source()
    src_orphan["steering"].append(_mk_steering("str-orphan", "stp-2", kind="note", state="applied"))
    _re_inv(src_orphan, scope="whole_run")
    rep_orphan = swe.evaluate_semantic_wait_executor(**src_orphan)
    assert rep_orphan["verdict"] == swe.VERDICT_BLOCKED
    assert rep_orphan["steering_denominator"]["unknown"] == 1
    assert any("orphan_unexpected_steering" in x for x in rep_orphan["ghost_records"])

    # 4. Duplicate steering for one step with contradictory directives
    src_dup = _base_complete_source()
    src_dup["steps"][0] = _mk_step(
        "stp-1", "tgt-1", cshape="exact_selector", drk="local_deterministic",
        exp_waits=["wt-1"], exp_steering=["str-1", "str-2"],
    )
    src_dup["steering"].append(_mk_steering("str-2", "stp-1", kind="cancel", state="pending"))
    _re_inv(src_dup, scope="whole_run")
    rep_dup = swe.evaluate_semantic_wait_executor(**src_dup)
    assert rep_dup["verdict"] == swe.VERDICT_BLOCKED
    assert rep_dup["steering_denominator"]["unknown"] == 2
    assert any("contradictory_step_steering" in x for x in rep_dup["contradictions"])

    # 5. Steering bound to step whose target_id it contradicts
    src_tgt = _base_complete_source()
    raw_st = dict(src_tgt["steering"][0])
    raw_st["target_id"] = "tgt-2"  # stp-1 owns tgt-1
    raw_st["steering_seal"] = swe.compute_steering_seal(raw_st)
    src_tgt["steering"][0] = raw_st
    rep_tgt = swe.evaluate_semantic_wait_executor(**src_tgt)
    assert rep_tgt["verdict"] == swe.VERDICT_BLOCKED
    assert rep_tgt["steering_denominator"]["unknown"] == 1
    assert any("steering_target_mismatch_step_target" in x for x in rep_tgt["contradictions"])

    # 6. Steering with explicit target_id=None rejected as unbound
    src_ntgt = _base_complete_source()
    raw_st2 = dict(src_ntgt["steering"][0])
    raw_st2["target_id"] = None
    raw_st2["steering_seal"] = swe.compute_steering_seal(raw_st2)
    src_ntgt["steering"][0] = raw_st2
    rep_ntgt = swe.evaluate_semantic_wait_executor(**src_ntgt)
    assert rep_ntgt["verdict"] == swe.VERDICT_BLOCKED
    assert any("unbound_steering_target" in x for x in rep_ntgt["ghost_records"])

    # 7. Benign steering with matching target_id and expected_steering_ids still completes
    src_ok = _base_complete_source()
    raw_ok = dict(src_ok["steering"][0])
    raw_ok["target_id"] = "tgt-1"
    raw_ok["steering_seal"] = swe.compute_steering_seal(raw_ok)
    src_ok["steering"][0] = raw_ok
    rep_ok = swe.evaluate_semantic_wait_executor(**src_ok)
    assert rep_ok["verdict"] == swe.VERDICT_COMPLETE
    assert rep_ok["steering_denominator"]["applied"] == 1


def test_item0_trend3_7_weaker_degenerate_shapes() -> None:
    """Permanent negative tests for Trend3 #7 Item 0 #2 (degenerate shapes)."""
    # 1. Empty-string and whitespace-only value_equals must NOT satisfy unless explicitly allowed
    for ev, ov in (("", ""), ("   ", "   "), ("", "   ")):
        src_e = _base_complete_source()
        src_e["declared_scope"] = "bounded_run"
        src_e["declared_label"] = None
        src_e["waits"][1] = _mk_wait(
            "wt-2", "stp-2", "tgt-2", kind="value_equals", obs_pres=None,
            exp_val=ev, obs_val=ov, claimed=None,
        )
        _re_inv(src_e, scope="bounded_run")
        rep_e = swe.evaluate_semantic_wait_executor(**src_e)
        assert rep_e["verdict"] != swe.VERDICT_COMPLETE
        assert rep_e["wait_denominator"]["unknown"] == 1
        assert any("degenerate_empty_wait_value" in x for x in rep_e["reasons"])

    # 2. claimed_done=False beside whole_run/complete claim -> BLOCKED contradiction
    src_cd = _base_complete_source()
    src_cd["steps"][0] = _mk_step(
        "stp-1", "tgt-1", cshape="exact_selector", drk="local_deterministic",
        exp_waits=["wt-1"], exp_steering=["str-1"], cl_done=False,
    )
    rep_cd = swe.evaluate_semantic_wait_executor(**src_cd)
    assert rep_cd["verdict"] == swe.VERDICT_BLOCKED
    assert any("step_claimed_done_false_contradicts_claim" in x for x in rep_cd["contradictions"])

    # 3. Target state_digest=None -> never complete
    src_td = _base_complete_source()
    src_td["targets"][0] = _mk_target("tgt-1", kind="element", sdig=None)
    rep_td = swe.evaluate_semantic_wait_executor(**src_td)
    assert rep_td["verdict"] != swe.VERDICT_COMPLETE
    assert rep_td["counts"]["targets_unknown"] == 1
    assert any("target_missing_state_digest" in x for x in rep_td["reasons"])

    # 4. Ancient recorded_at_utc (2020) presented current -> stale / BLOCKED
    src_old = _base_complete_source()
    src_old["observations"][0] = _mk_obs(
        "obs-1", "stp-1", "tgt-1", b_dig=DIG_BEFORE, a_dig=DIG_AFTER,
        claimed="changed", rec_at="2020-01-01T00:00:00Z",
    )
    rep_old = swe.evaluate_semantic_wait_executor(**src_old)
    assert rep_old["verdict"] == swe.VERDICT_BLOCKED
    assert any("stale_ancient_recorded_at" in x for x in rep_old["stale_records"])

    # 5. Inventory claimed_run_complete=False beside whole_run scope -> BLOCKED contradiction
    src_invf = _base_complete_source()
    src_invf["inventory"] = _mk_inv(
        src_invf["targets"], src_invf["steps"], src_invf["waits"],
        src_invf["observations"], src_invf["routes"], src_invf["steering"],
        scope="whole_run", claimed_done=False,
    )
    rep_invf = swe.evaluate_semantic_wait_executor(**src_invf)
    assert rep_invf["verdict"] == swe.VERDICT_BLOCKED
    assert "claimed_run_complete_false_contradicts_claim" in rep_invf["contradictions"]

    # 6. Policy cannot weaken max_record_age_seconds beyond default 7-day floor
    with pytest.raises(swe.SemanticWaitExecutorFailure) as exc:
        swe.evaluate_semantic_wait_executor(
            **_base_complete_source() | {
                "policy": {
                    "schema": swe.POLICY_SCHEMA,
                    "max_record_age_seconds": 86_400 * 365 * 10,
                }
            }
        )
    assert exc.value.code == "out_of_bounds"

    # 7. Benign control with empty_value_match explicitly declared still completes
    src_b = _base_complete_source()
    raw_w = dict(src_b["waits"][1])
    raw_w["expected_value"] = ""
    raw_w["observed_value"] = ""
    raw_w["allow_empty_value_match"] = True
    raw_w["wait_seal"] = swe.compute_wait_seal(raw_w)
    src_b["waits"][1] = raw_w
    assert swe.evaluate_semantic_wait_executor(**src_b)["verdict"] == swe.VERDICT_COMPLETE
