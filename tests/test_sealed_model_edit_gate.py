"""Tests for Trend3 #7 core: _compose/sealed_model_edit_gate.py."""

from __future__ import annotations

import base64
import copy
from pathlib import Path
import random
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import sealed_model_edit_gate as smeg  # noqa: E402

T_AS_OF = "2026-12-31T12:00:00Z"
T_COMMIT = "2026-12-31T10:00:00Z"
T_PROP = "2026-12-31T10:15:00Z"
T_APP = "2026-12-31T10:30:00Z"
T_FC = "2026-12-31T10:20:00Z"
T_GRADE = "2026-12-31T11:00:00Z"
T_CTL = "2026-12-31T11:10:00Z"
T_REST = "2026-12-31T11:20:00Z"

DIG_RUN = smeg.compute_digest("run-1")
DIG_RUN_OLD = smeg.compute_digest("run-old")
DIG_MODEL = smeg.compute_digest("model-a")
DIG_MODEL_OLD = smeg.compute_digest("model-old")
DIG_EDIT_1 = smeg.compute_digest("edit-1")
DIG_EDIT_2 = smeg.compute_digest("edit-2")
DIG_FC_1 = smeg.compute_digest("fc-1")
DIG_TS = smeg.compute_digest("ts-sealed-1")
DIG_TS_BAD = smeg.compute_digest("ts-sealed-bad")
DIG_ITEM_1 = smeg.compute_digest("item-1")
DIG_GR_1 = smeg.compute_digest("grade-1")
DIG_CTL_R = smeg.compute_digest("ctl-r-1")
DIG_CTL_U = smeg.compute_digest("ctl-u-1")
DIG_ORIG = smeg.compute_digest("weights-orig")
DIG_MISMATCH = smeg.compute_digest("weights-corrupt")
DIG_RS_1 = smeg.compute_digest("restore-1")


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_edit(
    eid: str = "edt-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN,
    model_id: str = "model-a",
    model_dig: str | None = DIG_MODEL,
    edig: str | None = DIG_EDIT_1,
    ekind: str = "lora_adapter",
    dstatus: str = "promoted",
    wchg: bool = True,
    loops: list[int] | None = None,
    efid: str | None = "fc-1",
    egids: list[str] | None = None,
    ecids: list[str] | None = None,
    erid: str | None = "rs-1",
    tr_refs: list[str] | None = None,
    prop_at: str | None = T_PROP,
    app_at: str | None = T_APP,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_PROP,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": smeg.EDIT_SCHEMA,
            "edit_id": eid,
            "run_id": run_id,
            "run_digest": run_dig,
            "model_id": model_id,
            "model_digest": model_dig,
            "edit_digest": edig,
            "edit_kind": ekind,
            "declared_status": dstatus,
            "weights_changed": wchg,
            "declared_loop_counts": [1] if loops is None else loops,
            "expected_forecast_id": efid,
            "expected_grade_ids": ["gr-1"] if egids is None else egids,
            "expected_control_ids": ["ctl-r-1", "ctl-u-1"] if ecids is None else ecids,
            "expected_restore_id": erid,
            "in_training_sealed_refs": [] if tr_refs is None else tr_refs,
            "proposed_at_utc": prop_at,
            "applied_at_utc": app_at,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        smeg.compute_edit_seal,
        "edit_seal",
    )


def _mk_fc(
    fid: str = "fc-1",
    eid: str | None = "edt-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN,
    model_id: str | None = "model-a",
    model_dig: str | None = DIG_MODEL,
    edig: str | None = DIG_EDIT_1,
    fdig: str | None = DIG_FC_1,
    gain_num: int | None = 1,
    gain_den: int | None = 10,
    fc_at: str | None = T_FC,
    dpre: bool | None = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_FC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": smeg.FORECAST_SCHEMA,
            "forecast_id": fid,
            "edit_id": eid,
            "run_id": run_id,
            "run_digest": run_dig,
            "model_id": model_id,
            "model_digest": model_dig,
            "edit_digest": edig,
            "forecast_digest": fdig,
            "predicted_gain_num": gain_num,
            "predicted_gain_den": gain_den,
            "forecast_at_utc": fc_at,
            "declared_pre_grade": dpre,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        smeg.compute_forecast_seal,
        "forecast_seal",
    )


def _mk_si(
    siid: str = "si-1",
    tsid: str = "ts-1",
    *,
    ts_dig: str | None = DIG_TS,
    item_dig: str | None = DIG_ITEM_1,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN,
    model_id: str | None = "model-a",
    model_dig: str | None = DIG_MODEL,
    commit_at: str | None = T_COMMIT,
    in_tr: bool = False,
    used_tune: bool = False,
    leaked: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_COMMIT,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": smeg.SEALED_ITEM_SCHEMA,
            "sealed_item_id": siid,
            "test_set_id": tsid,
            "test_set_digest": ts_dig,
            "item_digest": item_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "model_id": model_id,
            "model_digest": model_dig,
            "committed_at_utc": commit_at,
            "in_training_set": in_tr,
            "used_in_edit_tuning": used_tune,
            "leaked": leaked,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        smeg.compute_sealed_item_seal,
        "sealed_item_seal",
    )


def _mk_grade(
    gid: str = "gr-1",
    eid: str | None = "edt-1",
    siid: str | None = "si-1",
    *,
    tsid: str | None = "ts-1",
    ts_dig: str | None = DIG_TS,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN,
    model_id: str | None = "model-a",
    model_dig: str | None = DIG_MODEL,
    edig: str | None = DIG_EDIT_1,
    lc: int | None = 1,
    gkind: str = "deterministic_code",
    s_num: int | None = 8,
    s_den: int | None = 10,
    claimed: str | None = "pass",
    rkind: str = "valid_reason",
    gr_at: str | None = T_GRADE,
    gdig: str | None = DIG_GR_1,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_GRADE,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": smeg.GRADE_SCHEMA,
            "grade_id": gid,
            "edit_id": eid,
            "sealed_item_id": siid,
            "test_set_id": tsid,
            "test_set_digest": ts_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "model_id": model_id,
            "model_digest": model_dig,
            "edit_digest": edig,
            "loop_count": lc,
            "grader_kind": gkind,
            "score_num": s_num,
            "score_den": s_den,
            "claimed_outcome": claimed,
            "reason_kind": rkind,
            "graded_at_utc": gr_at,
            "grade_digest": gdig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        smeg.compute_grade_seal,
        "grade_seal",
    )


def _mk_ctl(
    cid: str = "ctl-r-1",
    eid: str | None = "edt-1",
    ckind: str = "random",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN,
    model_id: str | None = "model-a",
    model_dig: str | None = DIG_MODEL,
    edig: str | None = DIG_EDIT_1,
    lc: int | None = 1,
    gkind: str = "deterministic_code",
    s_num: int | None = 2,
    s_den: int | None = 10,
    claimed: str | None = "fail",
    rkind: str = "valid_reason",
    ran_at: str | None = T_CTL,
    cdig: str | None = DIG_CTL_R,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_CTL,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": smeg.CONTROL_SCHEMA,
            "control_id": cid,
            "edit_id": eid,
            "run_id": run_id,
            "run_digest": run_dig,
            "model_id": model_id,
            "model_digest": model_dig,
            "edit_digest": edig,
            "control_kind": ckind,
            "loop_count": lc,
            "grader_kind": gkind,
            "score_num": s_num,
            "score_den": s_den,
            "claimed_outcome": claimed,
            "reason_kind": rkind,
            "ran_at_utc": ran_at,
            "control_digest": cdig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        smeg.compute_control_seal,
        "control_seal",
    )


def _mk_restore(
    rsid: str = "rs-1",
    eid: str | None = "edt-1",
    *,
    run_id: str = "run-1",
    run_dig: str | None = DIG_RUN,
    model_id: str | None = "model-a",
    model_dig: str | None = DIG_MODEL,
    edig: str | None = DIG_EDIT_1,
    lc: int | None = 1,
    orig_dig: str | None = DIG_ORIG,
    post_dig: str | None = DIG_ORIG,
    from_disk: bool | None = True,
    wchg: bool | None = True,
    exact_int: bool = False,
    qe_num: int | None = 1,
    qe_den: int | None = 100,
    rs_at: str | None = T_REST,
    rsdig: str | None = DIG_RS_1,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REST,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": smeg.RESTORE_SCHEMA,
            "restore_id": rsid,
            "edit_id": eid,
            "run_id": run_id,
            "run_digest": run_dig,
            "model_id": model_id,
            "model_digest": model_dig,
            "edit_digest": edig,
            "loop_count": lc,
            "original_digest": orig_dig,
            "post_restore_digest": post_dig,
            "restored_from_disk": from_disk,
            "weights_changed": wchg,
            "exact_integer_edit": exact_int,
            "quant_error_num": qe_num,
            "quant_error_den": qe_den,
            "restored_at_utc": rs_at,
            "restore_digest": rsdig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        smeg.compute_restore_seal,
        "restore_seal",
    )


def _mk_inv(
    edits: list[dict[str, Any]],
    forecasts: list[dict[str, Any]],
    sealed_items: list[dict[str, Any]],
    grades: list[dict[str, Any]],
    controls: list[dict[str, Any]],
    restores: list[dict[str, Any]],
    *,
    scope: str = "whole_run",
    claimed_promoted: bool | None = None,
    claimed_edits: int | None = None,
    claimed_prom_cnt: int | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": smeg.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_edit_ids": [x["edit_id"] for x in edits],
            "declared_edit_count": len(edits),
            "declared_forecast_ids": [x["forecast_id"] for x in forecasts],
            "declared_forecast_count": len(forecasts),
            "declared_sealed_item_ids": [x["sealed_item_id"] for x in sealed_items],
            "declared_sealed_item_count": len(sealed_items),
            "declared_grade_ids": [x["grade_id"] for x in grades],
            "declared_grade_count": len(grades),
            "declared_control_ids": [x["control_id"] for x in controls],
            "declared_control_count": len(controls),
            "declared_restore_ids": [x["restore_id"] for x in restores],
            "declared_restore_count": len(restores),
            "claimed_edits_count": claimed_edits,
            "claimed_promoted_count": claimed_prom_cnt,
            "claimed_sealed_graded_count": None,
            "claimed_controls_failed_count": None,
            "claimed_restores_proven_count": None,
            "claimed_gate_promoted": claimed_promoted,
        },
        smeg.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any], *, scope: str = "whole_run", **kw: Any) -> None:
    src["inventory"] = _mk_inv(
        src["edits"], src["forecasts"], src["sealed_items"],
        src["grades"], src["controls"], src["restores"],
        scope=scope, **kw,
    )


def _base_promoted_source() -> dict[str, Any]:
    edits = [_mk_edit()]
    forecasts = [_mk_fc()]
    sealed_items = [_mk_si()]
    grades = [_mk_grade()]
    controls = [
        _mk_ctl("ctl-r-1", "edt-1", "random", cdig=DIG_CTL_R),
        _mk_ctl("ctl-u-1", "edt-1", "unrelated", cdig=DIG_CTL_U),
    ]
    restores = [_mk_restore()]
    return {
        "gate_run_id": "run-1",
        "run_digest": DIG_RUN,
        "model_id": "model-a",
        "model_digest": DIG_MODEL,
        "committed_test_set_digest": DIG_TS,
        "fleet_id": "fleet-a",
        "node_id": "offline-runner",
        "surface": "generic_fixture",
        "as_of_utc": T_AS_OF,
        "declared_scope": "whole_run",
        "declared_label": "promoted_verified",
        "policy": None,
        "inventory": _mk_inv(edits, forecasts, sealed_items, grades, controls, restores),
        "edits": edits,
        "forecasts": forecasts,
        "sealed_items": sealed_items,
        "grades": grades,
        "controls": controls,
        "restores": restores,
        "reference_inventory": None,
    }


def test_benign_promoted_boundary_and_all_surfaces() -> None:
    src = _base_promoted_source()
    rep = smeg.evaluate_sealed_model_edit_gate(**src)
    assert rep["verdict"] == smeg.VERDICT_PROMOTED
    assert rep["absence_claimable"] is False
    assert rep["proposal_denominator"]["promoted"] == 1
    assert rep["proposal_denominator"]["reconciled"] is True
    assert rep["sealed_denominator"]["committed_and_graded"] == 1
    assert rep["control_denominator"]["random_failed_as_expected"] == 1
    assert rep["control_denominator"]["unrelated_failed_as_expected"] == 1
    assert rep["restore_denominator"]["proven_exact"] == 1
    assert smeg.verify_report_seal_and_rederive(rep, source=src)["verification_mode"] == "source_rederived"
    assert smeg.verify_report_seal_and_rederive(rep)["verification_mode"] == "seal_only"

    kg = smeg.export_smeg_kg_triples(rep, source=src)
    assert kg["absence_claimable"] is False
    assert any(t["predicate"] == "smeg:verdict" and t["object"] == smeg.VERDICT_PROMOTED for t in kg["triples"])
    assert smeg.project_to_portal_hub(rep, source=src)["verdict"] == smeg.VERDICT_PROMOTED
    assert smeg.project_to_model_gateway(rep, source=src)["edits_promoted"] == 1
    assert smeg.project_to_policy_compile(rep, source=src)["policy_gate_pass"] is True

    # Boundary-at-floor grade 7/10 and quant error 1/10 still promoted
    src_bf = _base_promoted_source()
    src_bf["grades"][0] = _mk_grade(s_num=7, s_den=10, claimed="pass")
    src_bf["restores"][0] = _mk_restore(qe_num=1, qe_den=10)
    assert smeg.evaluate_sealed_model_edit_gate(**src_bf)["verdict"] == smeg.VERDICT_PROMOTED


def test_proposal_sealed_control_restore_and_loop_invariants() -> None:
    # Post-hoc forecast (after graded_at_utc) -> BLOCKED
    src_ph = _base_promoted_source()
    src_ph["forecasts"][0] = _mk_fc(fc_at="2026-12-31T11:30:00Z", rec_at="2026-12-31T11:30:00Z", dpre=True)
    rep_ph = smeg.evaluate_sealed_model_edit_gate(**src_ph)
    assert rep_ph["verdict"] == smeg.VERDICT_BLOCKED
    assert any("post_hoc_forecast" in x for x in rep_ph["proposal_violations"])

    # Zero proposals with whole_run scope -> never promoted
    src_zp = _base_promoted_source()
    src_zp["edits"] = []
    src_zp["forecasts"] = []
    src_zp["grades"] = []
    src_zp["controls"] = []
    src_zp["restores"] = []
    src_zp["declared_label"] = None
    _re_inv(src_zp, scope="whole_run")
    rep_zp = smeg.evaluate_sealed_model_edit_gate(**src_zp)
    assert rep_zp["verdict"] != smeg.VERDICT_PROMOTED
    assert "zero_proposal_denominator" in rep_zp["reasons"]

    # Leakage via in_training_set, used_in_edit_tuning, and edit.in_training_sealed_refs -> BLOCKED
    for kw in ({"in_tr": True}, {"used_tune": True}, {"leaked": True}):
        src_lk = _base_promoted_source()
        src_lk["sealed_items"][0] = _mk_si(**kw)
        rep_lk = smeg.evaluate_sealed_model_edit_gate(**src_lk)
        assert rep_lk["verdict"] == smeg.VERDICT_BLOCKED
        assert rep_lk["sealed_denominator"]["leaked"] == 1
    src_lkr = _base_promoted_source()
    src_lkr["edits"][0] = _mk_edit(tr_refs=["si-1"])
    assert smeg.evaluate_sealed_model_edit_gate(**src_lkr)["verdict"] == smeg.VERDICT_BLOCKED

    # Sealed committed AFTER edit proposal -> BLOCKED
    src_late = _base_promoted_source()
    src_late["sealed_items"][0] = _mk_si(commit_at="2026-12-31T10:45:00Z")
    assert smeg.evaluate_sealed_model_edit_gate(**src_late)["verdict"] == smeg.VERDICT_BLOCKED

    # Custody gap (item_digest=None) -> never promoted
    src_cg = _base_promoted_source()
    src_cg["declared_label"] = None
    src_cg["sealed_items"][0] = _mk_si(item_dig=None)
    rep_cg = smeg.evaluate_sealed_model_edit_gate(**src_cg)
    assert rep_cg["verdict"] != smeg.VERDICT_PROMOTED
    assert rep_cg["sealed_denominator"]["custody_gap"] == 1

    # Self-grade / llm_judge rejected -> BLOCKED
    for gk in ("model_self_grade", "llm_judge"):
        src_sg = _base_promoted_source()
        src_sg["grades"][0] = _mk_grade(gkind=gk)
        rep_sg = smeg.evaluate_sealed_model_edit_gate(**src_sg)
        assert rep_sg["verdict"] == smeg.VERDICT_BLOCKED
        assert rep_sg["counts"]["self_grade_rejected"] == 1

    # Control passing -> BLOCKED
    src_cp = _base_promoted_source()
    src_cp["controls"][0] = _mk_ctl("ctl-r-1", "edt-1", "random", s_num=8, s_den=10, claimed="pass", cdig=DIG_CTL_R)
    rep_cp = smeg.evaluate_sealed_model_edit_gate(**src_cp)
    assert rep_cp["verdict"] == smeg.VERDICT_BLOCKED
    assert rep_cp["control_denominator"]["passed_control"] == 1

    # Missing unrelated control -> never promoted
    src_mc = _base_promoted_source()
    src_mc["declared_label"] = None
    src_mc["edits"][0] = _mk_edit(ecids=["ctl-r-1"])
    src_mc["controls"] = [src_mc["controls"][0]]
    _re_inv(src_mc, scope="whole_run")
    rep_mc = smeg.evaluate_sealed_model_edit_gate(**src_mc)
    assert rep_mc["verdict"] == smeg.VERDICT_UNKNOWN
    assert rep_mc["control_denominator"]["missing_control_slots"] == 1

    # Control wrong_reason -> inconclusive / unknown
    src_wr = _base_promoted_source()
    src_wr["declared_label"] = None
    src_wr["controls"][0] = _mk_ctl("ctl-r-1", "edt-1", "random", rkind="wrong_reason", claimed="inconclusive", cdig=DIG_CTL_R)
    rep_wr = smeg.evaluate_sealed_model_edit_gate(**src_wr)
    assert rep_wr["verdict"] == smeg.VERDICT_UNKNOWN
    assert rep_wr["control_denominator"]["wrong_reason"] == 1

    # Control bound to wrong model / ghost edit -> BLOCKED
    src_cm = _base_promoted_source()
    src_cm["controls"][0] = _mk_ctl("ctl-r-1", "edt-1", "random", model_id="model-other", cdig=DIG_CTL_R)
    assert smeg.evaluate_sealed_model_edit_gate(**src_cm)["verdict"] == smeg.VERDICT_BLOCKED

    # Contradictory control outcomes for same (edit_id, control_kind) -> BLOCKED
    src_cc = _base_promoted_source()
    src_cc["edits"][0] = _mk_edit(ecids=["ctl-r-1", "ctl-r-2", "ctl-u-1"])
    src_cc["controls"].append(_mk_ctl("ctl-r-2", "edt-1", "random", s_num=9, s_den=10, claimed="pass", cdig=DIG_CTL_R))
    _re_inv(src_cc, scope="whole_run")
    rep_cc = smeg.evaluate_sealed_model_edit_gate(**src_cc)
    assert rep_cc["verdict"] == smeg.VERDICT_BLOCKED
    assert any("contradictory_control_outcomes" in x for x in rep_cc["contradictions"])

    # Restore unproven -> PARTIAL (never promoted)
    src_ru = _base_promoted_source()
    src_ru["declared_label"] = None
    src_ru["restores"][0] = _mk_restore(from_disk=False)
    rep_ru = smeg.evaluate_sealed_model_edit_gate(**src_ru)
    assert rep_ru["verdict"] == smeg.VERDICT_PARTIAL
    assert rep_ru["restore_denominator"]["unproven"] == 1

    # Restore digest mismatch -> BLOCKED
    src_rm = _base_promoted_source()
    src_rm["restores"][0] = _mk_restore(post_dig=DIG_MISMATCH)
    assert smeg.evaluate_sealed_model_edit_gate(**src_rm)["verdict"] == smeg.VERDICT_BLOCKED

    # Cross-edit restore proof -> BLOCKED
    src_rx = _base_promoted_source()
    src_rx["restores"][0] = _mk_restore(edig=DIG_EDIT_2)
    assert smeg.evaluate_sealed_model_edit_gate(**src_rx)["verdict"] == smeg.VERDICT_BLOCKED

    # Degenerate zero quant error with changed weights -> unknown (never promoted)
    src_dz = _base_promoted_source()
    src_dz["declared_label"] = None
    src_dz["restores"][0] = _mk_restore(wchg=True, qe_num=0, qe_den=100, exact_int=False)
    rep_dz = smeg.evaluate_sealed_model_edit_gate(**src_dz)
    assert rep_dz["verdict"] != smeg.VERDICT_PROMOTED
    assert rep_dz["restore_denominator"]["degenerate_quant_error"] == 1

    # Loop-count binding: k=1 evidence CANNOT claim k=2
    src_lc = _base_promoted_source()
    src_lc["declared_label"] = None
    src_lc["edits"][0] = _mk_edit(loops=[1, 2])
    rep_lc = smeg.evaluate_sealed_model_edit_gate(**src_lc)
    assert rep_lc["verdict"] == smeg.VERDICT_UNKNOWN
    assert any("k=2" in x for x in rep_lc["loop_violations"])


def test_inventory_metamorphic_polarity_and_record_binding_probes() -> None:
    # Inventory missing / weakening
    src_mi = _base_promoted_source()
    src_mi["inventory"] = None
    src_mi["declared_label"] = None
    assert smeg.evaluate_sealed_model_edit_gate(**src_mi)["verdict"] != smeg.VERDICT_PROMOTED

    src_iw = _base_promoted_source()
    src_iw["reference_inventory"] = {
        "failed_edit_ids": ["edt-dropped"],
        "leaked_item_ids": ["si-dropped"],
        "passing_control_ids": ["ctl-dropped"],
        "unproven_restore_ids": ["rs-dropped"],
    }
    rep_iw = smeg.evaluate_sealed_model_edit_gate(**src_iw)
    assert rep_iw["verdict"] == smeg.VERDICT_BLOCKED
    assert len(rep_iw["inventory_weakening"]) == 4

    # Unknown edit/control/grader kinds -> unknown cell, never dropped
    src_uk = _base_promoted_source()
    src_uk["declared_label"] = None
    src_uk["edits"][0] = _mk_edit(ekind="mystery_patch")
    rep_uk = smeg.evaluate_sealed_model_edit_gate(**src_uk)
    assert rep_uk["verdict"] == smeg.VERDICT_UNKNOWN
    assert "unknown_edit_kind" in rep_uk["unknown_kinds"]

    # Metamorphic: id alias + digest spelling (bare 64-hex & b64) + shuffled order preserve verdict & counts
    b64_orig = "b64:" + base64.b64encode(bytes.fromhex(DIG_ORIG.split(":")[1])).decode("ascii")
    bare_edit = DIG_EDIT_1.split(":")[1].upper()
    src_mm = _base_promoted_source()
    src_mm["edits"][0] = _mk_edit("EDT_1", edig=bare_edit, efid="FC_1", egids=["GR_1"], ecids=["CTL_R_1", "CTL_U_1"], erid="RS_1")
    src_mm["forecasts"][0] = _mk_fc("FC_1", "EDT_1", edig=bare_edit)
    src_mm["grades"][0] = _mk_grade("GR_1", "EDT_1", "SI_1", edig=bare_edit)
    src_mm["sealed_items"][0] = _mk_si("SI_1")
    src_mm["controls"] = [
        _mk_ctl("CTL_U_1", "EDT_1", "unrelated", edig=bare_edit, cdig=DIG_CTL_U),
        _mk_ctl("CTL_R_1", "EDT_1", "random", edig=bare_edit, cdig=DIG_CTL_R),
    ]
    random.Random(7).shuffle(src_mm["controls"])
    src_mm["restores"][0] = _mk_restore("RS_1", "EDT_1", edig=bare_edit, orig_dig=DIG_ORIG, post_dig=b64_orig)
    _re_inv(src_mm, scope="whole_run")
    rep_mm = smeg.evaluate_sealed_model_edit_gate(**src_mm)
    assert rep_mm["verdict"] == smeg.VERDICT_PROMOTED
    assert rep_mm["counts"] == smeg.evaluate_sealed_model_edit_gate(**_base_promoted_source())["counts"]

    # Held-out polarity modifiers -> unknown_polarity or blocked, never promoted
    for bad_lbl in ("effectively_promoted", "near_sealed", "mostly_restored", "almost_proven", "not_promoted"):
        src_p = _base_promoted_source()
        src_p["declared_label"] = bad_lbl
        rep_p = smeg.evaluate_sealed_model_edit_gate(**src_p)
        assert rep_p["verdict"] in (smeg.VERDICT_UNKNOWN_POLARITY, smeg.VERDICT_BLOCKED), bad_lbl
        assert rep_p["verdict"] != smeg.VERDICT_PROMOTED

    # Meaning-inverting transforms never clean
    src_inv1 = _base_promoted_source()
    src_inv1["grades"][0] = _mk_grade(s_num=3, s_den=10, claimed="fail")
    assert smeg.evaluate_sealed_model_edit_gate(**src_inv1)["verdict"] != smeg.VERDICT_PROMOTED
    src_inv2 = _base_promoted_source()
    src_inv2["sealed_items"][0] = _mk_si(leaked=True)
    assert smeg.evaluate_sealed_model_edit_gate(**src_inv2)["verdict"] == smeg.VERDICT_BLOCKED
    src_inv3 = _base_promoted_source()
    src_inv3["restores"][0] = _mk_restore(from_disk=False)
    assert smeg.evaluate_sealed_model_edit_gate(**src_inv3)["verdict"] != smeg.VERDICT_PROMOTED
    src_inv4 = _base_promoted_source()
    src_inv4["edits"][0] = _mk_edit(dstatus="rejected")
    assert smeg.evaluate_sealed_model_edit_gate(**src_inv4)["verdict"] != smeg.VERDICT_PROMOTED

    # Zero-item scope with scope synonyms -> unknown, never promoted
    for syn in ("whole_run", "wholerun", "entirerun", "alledits"):
        src_z = _base_promoted_source()
        src_z["edits"] = []
        src_z["forecasts"] = []
        src_z["sealed_items"] = []
        src_z["grades"] = []
        src_z["controls"] = []
        src_z["restores"] = []
        src_z["declared_scope"] = syn
        src_z["declared_label"] = None
        _re_inv(src_z, scope=syn)
        rep_z = smeg.evaluate_sealed_model_edit_gate(**src_z)
        assert rep_z["verdict"] == smeg.VERDICT_UNKNOWN, syn

    # Encoded declared_label demotes verdict (never promoted)
    src_enc = _base_promoted_source()
    src_enc["edits"][0] = _mk_edit(label="promoted%5Fverified")
    assert smeg.evaluate_sealed_model_edit_gate(**src_enc)["verdict"] != smeg.VERDICT_PROMOTED

    # Secret-shaped and home-path labels at record level demote verdict without crashing
    for bad_rec_lbl in ("sk-1234567890abcdefghijklmnop", "/home/alice/model.bin", "C:\\Users\\bob\\weights.pt"):
        src_sl = _base_promoted_source()
        src_sl["restores"][0] = _mk_restore(label=bad_rec_lbl)
        rep_sl = smeg.evaluate_sealed_model_edit_gate(**src_sl)
        assert rep_sl["verdict"] == smeg.VERDICT_BLOCKED
        assert rep_sl["counts"]["secret_redactions_count"] >= 1


def test_negative_matrix_types_policy_floors_replay_and_forgery() -> None:
    # Type coercion: string-bool, bool-as-int, float, NaN, Infinity, huge int 10**400
    for bad_val in ("false", "true", 1.5, float("nan"), float("inf"), 10**400):
        src_t = _base_promoted_source()
        src_t["policy"] = {"schema": smeg.POLICY_SCHEMA, "max_items": bad_val}
        with pytest.raises(smeg.SealedModelEditGateFailure):
            smeg.evaluate_sealed_model_edit_gate(**src_t)
    src_bi = _base_promoted_source()
    src_bi["policy"] = {"schema": smeg.POLICY_SCHEMA, "max_items": True}
    with pytest.raises(smeg.SealedModelEditGateFailure):
        smeg.evaluate_sealed_model_edit_gate(**src_bi)

    # Policy floor weakening & unknown key
    for weak in (
        {"pass_threshold_num": 5, "pass_threshold_den": 10},
        {"max_quant_error_num": 5, "max_quant_error_den": 10},
        {"allow_self_grade": True},
        {"allow_control_pass": True},
        {"require_restore_proof": False},
        {"trust_model": True},
    ):
        src_w = _base_promoted_source()
        src_w["policy"] = {"schema": smeg.POLICY_SCHEMA, **weak}
        with pytest.raises(smeg.SealedModelEditGateFailure):
            smeg.evaluate_sealed_model_edit_gate(**src_w)

    # Stale prior model / cross-fleet / cross-surface / ancient timestamp -> BLOCKED
    for mod in (
        {"model_id": "model-old"},
        {"model_dig": DIG_MODEL_OLD},
        {"fleet_id": "fleet-b"},
        {"run_dig": DIG_RUN_OLD},
        {"rec_at": "2020-01-01T00:00:00Z"},
    ):
        src_st = _base_promoted_source()
        src_st["grades"][0] = _mk_grade(**mod)
        assert smeg.evaluate_sealed_model_edit_gate(**src_st)["verdict"] == smeg.VERDICT_BLOCKED, mod

    # Cross-surface replay (portal_hub run receiving model_gateway grade) -> BLOCKED
    src_cs = _base_promoted_source()
    src_cs["surface"] = "portal_hub"
    src_cs["grades"][0] = _mk_grade(surface="model_gateway")
    assert smeg.evaluate_sealed_model_edit_gate(**src_cs)["verdict"] == smeg.VERDICT_BLOCKED

    # Supplied counts / claimed_gate_promoted=False contradicting whole_run -> BLOCKED
    src_sc = _base_promoted_source()
    _re_inv(src_sc, scope="whole_run", claimed_prom_cnt=99)
    assert smeg.evaluate_sealed_model_edit_gate(**src_sc)["verdict"] == smeg.VERDICT_BLOCKED
    src_cf = _base_promoted_source()
    _re_inv(src_cf, scope="whole_run", claimed_promoted=False)
    assert smeg.evaluate_sealed_model_edit_gate(**src_cf)["verdict"] == smeg.VERDICT_BLOCKED

    # Forged / re-sealed verdict flip & missing seal rejected on every surface
    src_ru = _base_promoted_source()
    src_ru["declared_label"] = None
    src_ru["restores"][0] = _mk_restore(from_disk=False)
    rep_ru = smeg.evaluate_sealed_model_edit_gate(**src_ru)
    forged = copy.deepcopy(rep_ru)
    forged["verdict"] = smeg.VERDICT_PROMOTED
    forged["gate_phase"] = "reconciled"
    forged["reasons"] = []
    forged["report_seal"] = smeg.compute_report_seal(forged)
    for fn in (smeg.export_smeg_kg_triples, smeg.project_to_portal_hub, smeg.project_to_model_gateway, smeg.project_to_policy_compile):
        with pytest.raises(smeg.SealedModelEditGateFailure):
            fn(forged)
        noseal = dict(rep_ru)
        noseal.pop("report_seal")
        with pytest.raises(smeg.SealedModelEditGateFailure):
            fn(noseal)


def test_item0_full_temporal_order_reconciliation() -> None:
    # Benign strictly ordered chain still promotes
    benign = _base_promoted_source()
    rep_ok = smeg.evaluate_sealed_model_edit_gate(**benign)
    assert rep_ok["verdict"] == smeg.VERDICT_PROMOTED

    # Held-out inversions at every causal link -> BLOCKED
    inversion_mutators = (
        ("ctl_before_proposal", lambda s: s["controls"].__setitem__(0, _mk_ctl("ctl-r-1", "edt-1", "random", ran_at="2026-12-31T10:10:00Z", cdig=DIG_CTL_R))),
        ("ctl_before_commitment", lambda s: s["controls"].__setitem__(0, _mk_ctl("ctl-r-1", "edt-1", "random", ran_at="2026-12-31T09:50:00Z", cdig=DIG_CTL_R))),
        ("ctl_before_applied", lambda s: s["controls"].__setitem__(0, _mk_ctl("ctl-r-1", "edt-1", "random", ran_at="2026-12-31T10:25:00Z", cdig=DIG_CTL_R))),
        ("ctl_prior_run_stale", lambda s: s["controls"].__setitem__(0, _mk_ctl("ctl-r-1", "edt-1", "random", ran_at="2026-11-01T00:00:00Z", cdig=DIG_CTL_R))),
        ("restore_before_grade", lambda s: s["restores"].__setitem__(0, _mk_restore(rs_at="2026-12-31T10:50:00Z"))),
        ("restore_before_control", lambda s: s["restores"].__setitem__(0, _mk_restore(rs_at="2026-12-31T11:05:00Z"))),
        ("restore_before_applied", lambda s: s["restores"].__setitem__(0, _mk_restore(rs_at="2026-12-31T10:25:00Z"))),
        ("promotion_before_restore", lambda s: s.__setitem__("as_of_utc", "2026-12-31T11:15:00Z")),
        ("applied_before_proposal", lambda s: s["edits"].__setitem__(0, _mk_edit(prop_at="2026-12-31T10:35:00Z", app_at="2026-12-31T10:30:00Z"))),
        ("forecast_before_proposal", lambda s: s["forecasts"].__setitem__(0, _mk_fc(fc_at="2026-12-31T10:10:00Z"))),
        ("applied_before_forecast", lambda s: s["forecasts"].__setitem__(0, _mk_fc(fc_at="2026-12-31T10:40:00Z"))),
        ("grade_before_applied", lambda s: s["grades"].__setitem__(0, _mk_grade(gr_at="2026-12-31T10:25:00Z"))),
        ("grade_before_commitment", lambda s: s["grades"].__setitem__(0, _mk_grade(gr_at="2026-12-31T09:55:00Z"))),
    )
    for name, mut in inversion_mutators:
        src = _base_promoted_source()
        mut(src)
        rep = smeg.evaluate_sealed_model_edit_gate(**src)
        assert rep["verdict"] == smeg.VERDICT_BLOCKED, f"{name}: got {rep['verdict']} {rep['reasons']}"
        assert any("temporal_inversion" in r for r in rep["reasons"]), f"{name}: {rep['reasons']}"

    # Equal-timestamp ambiguity where order matters -> never promoted (UNKNOWN)
    eq_mutators = (
        ("commit_eq_proposal", lambda s: s["edits"].__setitem__(0, _mk_edit(prop_at=T_COMMIT))),
        ("proposal_eq_forecast", lambda s: s["forecasts"].__setitem__(0, _mk_fc(fc_at=T_PROP))),
        ("forecast_eq_applied", lambda s: s["forecasts"].__setitem__(0, _mk_fc(fc_at=T_APP))),
        ("applied_eq_grade", lambda s: s["grades"].__setitem__(0, _mk_grade(gr_at=T_APP))),
        ("grade_eq_restore", lambda s: s["restores"].__setitem__(0, _mk_restore(rs_at=T_GRADE))),
        ("control_eq_restore", lambda s: s["restores"].__setitem__(0, _mk_restore(rs_at=T_CTL))),
    )
    for name, mut in eq_mutators:
        src = _base_promoted_source()
        mut(src)
        rep = smeg.evaluate_sealed_model_edit_gate(**src)
        assert rep["verdict"] != smeg.VERDICT_PROMOTED, f"{name}: unexpectedly promoted"
        assert any("temporal_order_ambiguous" in r for r in rep["reasons"]), f"{name}: {rep['reasons']}"

    # Missing timestamp on any bound record -> never promoted
    miss_mutators = (
        ("edit_prop_none", lambda s: s["edits"].__setitem__(0, _mk_edit(prop_at=None))),
        ("edit_app_none", lambda s: s["edits"].__setitem__(0, _mk_edit(app_at=None))),
        ("fc_none", lambda s: s["forecasts"].__setitem__(0, _mk_fc(fc_at=None))),
        ("grade_none", lambda s: s["grades"].__setitem__(0, _mk_grade(gr_at=None))),
        ("ctl_none", lambda s: s["controls"].__setitem__(0, _mk_ctl("ctl-r-1", "edt-1", "random", ran_at=None, cdig=DIG_CTL_R))),
        ("rest_none", lambda s: s["restores"].__setitem__(0, _mk_restore(rs_at=None))),
    )
    for name, mut in miss_mutators:
        src = _base_promoted_source()
        mut(src)
        rep = smeg.evaluate_sealed_model_edit_gate(**src)
        assert rep["verdict"] != smeg.VERDICT_PROMOTED, f"{name}: unexpectedly promoted"
        assert any("missing" in r and "timestamp" in r for r in rep["reasons"]), f"{name}: {rep['reasons']}"


def test_item0_forecast_sign_and_band_reconciliation() -> None:
    # Benign consistent forecast (gain=1/10, score=8/10) still promotes
    rep_ok = smeg.evaluate_sealed_model_edit_gate(**_base_promoted_source())
    assert rep_ok["verdict"] == smeg.VERDICT_PROMOTED

    # Negative gain beside promoted pass -> BLOCKED
    src_neg = _base_promoted_source()
    src_neg["forecasts"][0] = _mk_fc(gain_num=-1, gain_den=10)
    rep_neg = smeg.evaluate_sealed_model_edit_gate(**src_neg)
    assert rep_neg["verdict"] == smeg.VERDICT_BLOCKED
    assert any("forecast_negative_gain_contradicts_pass" in r for r in rep_neg["contradictions"])

    # Zero gain beside promoted pass -> BLOCKED
    src_zero = _base_promoted_source()
    src_zero["forecasts"][0] = _mk_fc(gain_num=0, gain_den=10)
    rep_zero = smeg.evaluate_sealed_model_edit_gate(**src_zero)
    assert rep_zero["verdict"] == smeg.VERDICT_BLOCKED
    assert any("forecast_zero_gain_contradicts_pass" in r for r in rep_zero["contradictions"])

    # Tiny positive gain beside huge measured score (1/100 vs 8/10 -> 80x) -> BLOCKED
    src_tiny = _base_promoted_source()
    src_tiny["forecasts"][0] = _mk_fc(gain_num=1, gain_den=100)
    rep_tiny = smeg.evaluate_sealed_model_edit_gate(**src_tiny)
    assert rep_tiny["verdict"] == smeg.VERDICT_BLOCKED
    assert any("forecast_gain_outside_measured_band" in r for r in rep_tiny["contradictions"])

    # Predicted gain exceeding measured score (9/10 vs 8/10) -> BLOCKED
    src_over = _base_promoted_source()
    src_over["forecasts"][0] = _mk_fc(gain_num=9, gain_den=10)
    rep_over = smeg.evaluate_sealed_model_edit_gate(**src_over)
    assert rep_over["verdict"] == smeg.VERDICT_BLOCKED
    assert any("forecast_gain_exceeds_measured_score" in r for r in rep_over["contradictions"])

    # Missing predicted gain -> never promoted (UNKNOWN)
    src_miss = _base_promoted_source()
    src_miss["forecasts"][0] = _mk_fc(gain_num=None, gain_den=None)
    rep_miss = smeg.evaluate_sealed_model_edit_gate(**src_miss)
    assert rep_miss["verdict"] != smeg.VERDICT_PROMOTED
    assert any("forecast_missing_predicted_gain" in r for r in rep_miss["reasons"])

    # Forecast for a different edit bound by alias digest mismatch -> BLOCKED
    src_alias = _base_promoted_source()
    src_alias["forecasts"][0] = _mk_fc(eid="EDT_1", edig=DIG_EDIT_2)
    rep_alias = smeg.evaluate_sealed_model_edit_gate(**src_alias)
    assert rep_alias["verdict"] == smeg.VERDICT_BLOCKED
    assert any("forecast_edit_digest_mismatch" in r for r in rep_alias["proposal_violations"])


def test_item0_duplicate_control_digest_uniqueness() -> None:
    # Benign distinct digests per control still promote
    rep_ok = smeg.evaluate_sealed_model_edit_gate(**_base_promoted_source())
    assert rep_ok["verdict"] == smeg.VERDICT_PROMOTED

    # Same digest re-labelled across random and unrelated -> BLOCKED, missing other kind
    src_dup_x = _base_promoted_source()
    src_dup_x["controls"] = [
        _mk_ctl("ctl-r-1", "edt-1", "random", cdig=DIG_CTL_R),
        _mk_ctl("ctl-u-1", "edt-1", "unrelated", cdig=DIG_CTL_R),
    ]
    rep_dup_x = smeg.evaluate_sealed_model_edit_gate(**src_dup_x)
    assert rep_dup_x["verdict"] == smeg.VERDICT_BLOCKED
    assert any("duplicate_control_digest_across_kinds" in r for r in rep_dup_x["duplicate_items"])
    assert any("control_digest_relabelled_across_kinds" in r for r in rep_dup_x["contradictions"])
    assert rep_dup_x["control_denominator"]["reconciled"] is True
    assert rep_dup_x["control_denominator"]["missing_control_slots"] >= 1
    assert rep_dup_x["counts"]["controls_random_failed"] + rep_dup_x["counts"]["controls_unrelated_failed"] == 1

    # Duplicate digest with encoded uppercase/bare-hex form across kinds -> BLOCKED
    bare_hex = DIG_CTL_R.removeprefix("sha256:").upper()
    src_dup_fmt = _base_promoted_source()
    src_dup_fmt["controls"] = [
        _mk_ctl("ctl-r-1", "edt-1", "random", cdig=DIG_CTL_R),
        _mk_ctl("ctl-u-1", "edt-1", "unrelated", cdig=bare_hex),
    ]
    rep_dup_fmt = smeg.evaluate_sealed_model_edit_gate(**src_dup_fmt)
    assert rep_dup_fmt["verdict"] == smeg.VERDICT_BLOCKED
    assert rep_dup_fmt["control_denominator"]["missing_control_slots"] >= 1

    # Alias IDs within one kind sharing same digest do not inflate count
    src_dup_same = _base_promoted_source()
    src_dup_same["controls"].append(_mk_ctl("ctl-r-alias", "edt-1", "random", cdig=DIG_CTL_R))
    src_dup_same["edits"][0] = _mk_edit(ecids=["ctl-r-1", "ctl-r-alias", "ctl-u-1"])
    _re_inv(src_dup_same)
    rep_dup_same = smeg.evaluate_sealed_model_edit_gate(**src_dup_same)
    assert rep_dup_same["verdict"] != smeg.VERDICT_PROMOTED
    assert rep_dup_same["counts"]["controls_random_failed"] == 1
    assert rep_dup_same["control_denominator"]["reconciled"] is True
    assert any("duplicate_control_digest" in r for r in rep_dup_same["duplicate_items"])


def test_completion_residuals_12_and_13() -> None:
    # 12) Grade recorded_at before graded_at (and before applied / after restore) -> BLOCKED
    src_grb = _base_promoted_source()
    src_grb["grades"][0] = _mk_grade(gr_at="2026-12-31T11:00:00Z", rec_at="2026-12-31T10:55:00Z")
    rep_grb = smeg.evaluate_sealed_model_edit_gate(**src_grb)
    assert rep_grb["verdict"] == smeg.VERDICT_BLOCKED
    assert any("grade_recorded_before_graded" in r for r in rep_grb["sealed_violations"])

    src_gra = _base_promoted_source()
    src_gra["grades"][0] = _mk_grade(gr_at="2026-12-31T11:00:00Z", rec_at="2026-12-31T11:25:00Z")
    rep_gra = smeg.evaluate_sealed_model_edit_gate(**src_gra)
    assert rep_gra["verdict"] == smeg.VERDICT_BLOCKED
    assert any("temporal_inversion" in r for r in rep_gra["reasons"])

    # Benign ordered grade recorded_at == graded_at and > graded_at (before restore) still promote
    src_gok = _base_promoted_source()
    src_gok["grades"][0] = _mk_grade(gr_at="2026-12-31T11:00:00Z", rec_at="2026-12-31T11:05:00Z")
    assert smeg.evaluate_sealed_model_edit_gate(**src_gok)["verdict"] == smeg.VERDICT_PROMOTED

    # 13) Duplicate declared_loop_counts=[1,1], [2,2], [1,2,1] never promote
    for dup_loops in ([1, 1], [2, 2], [1, 2, 1]):
        src_dl = _base_promoted_source()
        src_dl["edits"][0] = _mk_edit(loops=dup_loops)
        rep_dl = smeg.evaluate_sealed_model_edit_gate(**src_dl)
        assert rep_dl["verdict"] != smeg.VERDICT_PROMOTED, dup_loops
        assert any("duplicate_declared_loop_counts" in r for r in rep_dl["duplicate_items"])
