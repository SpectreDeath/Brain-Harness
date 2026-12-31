"""Tests for Trend3 #4 finding accuracy ledger & contradicting-evidence core."""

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

from _compose import finding_accuracy_ledger as fal  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_REC = "2026-12-30T11:50:00Z"

DIG_SIG_1_V2 = fal.compute_digest("sig-1-v2")
DIG_SIG_1_V1 = fal.compute_digest("sig-1-v1")
DIG_SIG_2_V1 = fal.compute_digest("sig-2-v1")
DIG_CAP_1 = fal.compute_digest("cap-1")
DIG_EV_BASE = fal.compute_digest("ev-base")


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_capture(
    cap_id: str = "cap-1",
    *,
    packet_count: int = 500,
    dig: str | None = DIG_CAP_1,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": fal.CAPTURE_SCHEMA,
            "capture_id": cap_id,
            "packet_count": packet_count,
            "capture_digest": dig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        fal.compute_capture_seal,
        "capture_seal",
    )


def _mk_signature(
    sid: str = "sig-1",
    *,
    kind: str = "beaconing",
    ver: str = "2.0",
    dig: str | None = DIG_SIG_1_V2,
    run_state: str = "run",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": fal.SIGNATURE_SCHEMA,
            "signature_id": sid,
            "signature_kind": kind,
            "signature_version": ver,
            "signature_digest": dig,
            "run_state": run_state,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        fal.compute_signature_seal,
        "signature_seal",
    )


def _mk_evidence(
    eid: str,
    *,
    kind: str = "packet_span",
    cap_id: str = "cap-1",
    span: str | None = "100-120",
    dig: str | None = DIG_EV_BASE,
    is_contradicting: bool = False,
    finding_id: str | None = None,
    summary: str | None = "periodic interval match",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": fal.EVIDENCE_SCHEMA,
            "evidence_id": eid,
            "evidence_kind": kind,
            "capture_id": cap_id,
            "packet_span": span,
            "evidence_digest": dig,
            "is_contradicting": is_contradicting,
            "finding_id": finding_id,
            "summary": summary,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        fal.compute_evidence_seal,
        "evidence_seal",
    )


def _mk_finding(
    fid: str,
    sid: str = "sig-1",
    *,
    ver: str = "2.0",
    dig: str | None = DIG_SIG_1_V2,
    cap_id: str = "cap-1",
    supp: list[str] | None = None,
    contra: list[str] | None = None,
    cs_perf: bool = True,
    cs_srcs: list[str] | None = None,
    cs_pkts: int = 500,
    cs_lbl: str | None = "full_capture_window",
    claimed_cf: bool = True,
    claimed_cert: str | None = "medium",
    claimed_fp: bool = False,
    handle: str | None = None,
    summary: str | None = "lead matching beacon pattern",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    eff_supp = ["ev-1"] if supp is None else supp
    eff_contra = [] if contra is None else contra
    eff_srcs = ["flow_record", "dns_record"] if cs_srcs is None else cs_srcs
    eff_handle = f"filter:evidence_id={eff_supp[0]}" if (handle is None and eff_supp) else handle
    return _seal(
        {
            "schema": fal.FINDING_SCHEMA,
            "finding_id": fid,
            "signature_id": sid,
            "signature_version": ver,
            "signature_digest": dig,
            "capture_id": cap_id,
            "supporting_evidence_ids": eff_supp,
            "contradicting_evidence_ids": eff_contra,
            "contradiction_search_performed": cs_perf,
            "contradiction_search_sources": eff_srcs,
            "contradiction_search_scope_packets": cs_pkts,
            "contradiction_search_scope_label": cs_lbl,
            "claimed_contradiction_free": claimed_cf,
            "claimed_certainty": claimed_cert,
            "claimed_forensic_proof": claimed_fp,
            "recheck_handle": eff_handle,
            "summary": summary,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        fal.compute_finding_seal,
        "finding_seal",
    )


def _mk_adjudication(
    aid: str,
    fid: str | None,
    sid: str = "sig-1",
    *,
    ver: str = "2.0",
    dig: str | None = DIG_SIG_1_V2,
    outcome: str = "true_positive",
    claimed_outcome: str | None = None,
    is_miss_probe: bool = False,
    probe_id: str | None = None,
    notes: str | None = "verified against offline fixture",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": fal.ADJUDICATION_SCHEMA,
            "adjudication_id": aid,
            "finding_id": fid,
            "signature_id": sid,
            "signature_version": ver,
            "signature_digest": dig,
            "outcome": outcome,
            "claimed_outcome": claimed_outcome,
            "is_known_miss_probe": is_miss_probe,
            "probe_id": probe_id,
            "notes": notes,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        fal.compute_adjudication_seal,
        "adjudication_seal",
    )


def _mk_accuracy(
    acid: str = "acc-1",
    sid: str = "sig-1",
    *,
    ver: str = "2.0",
    dig: str | None = DIG_SIG_1_V2,
    fa_cnt: int | None = 0,
    miss_cnt: int | None = 0,
    adj_cnt: int | None = 5,
    fa_rate: int | str | None = "0%",
    miss_rate: int | str | None = "0%",
    state: str | None = "accurate",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": fal.ACCURACY_SCHEMA,
            "accuracy_id": acid,
            "signature_id": sid,
            "signature_version": ver,
            "signature_digest": dig,
            "claimed_false_alarm_count": fa_cnt,
            "claimed_miss_count": miss_cnt,
            "claimed_adjudicated_count": adj_cnt,
            "claimed_false_alarm_rate": fa_rate,
            "claimed_miss_rate": miss_rate,
            "claimed_accuracy_state": state,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        fal.compute_accuracy_seal,
        "accuracy_seal",
    )


def _mk_inv(
    sigs: list[dict[str, Any]],
    evs: list[dict[str, Any]],
    fnds: list[dict[str, Any]],
    adjs: list[dict[str, Any]],
    accs: list[dict[str, Any]],
    *,
    scope: str = "whole_capture",
    cl_fnd: int | None = None,
    cl_adj: int | None = None,
    cl_fa: int | None = None,
    cl_miss: int | None = None,
    cl_complete: bool | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": fal.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_signature_ids": [x["signature_id"] for x in sigs],
            "declared_signature_count": len(sigs),
            "declared_evidence_ids": [x["evidence_id"] for x in evs],
            "declared_evidence_count": len(evs),
            "declared_finding_ids": [x["finding_id"] for x in fnds],
            "declared_finding_count": len(fnds),
            "declared_adjudication_ids": [x["adjudication_id"] for x in adjs],
            "declared_adjudication_count": len(adjs),
            "declared_accuracy_ids": [x["accuracy_id"] for x in accs],
            "declared_accuracy_count": len(accs),
            "claimed_findings_count": cl_fnd,
            "claimed_adjudicated_count": cl_adj,
            "claimed_false_alarm_count": cl_fa,
            "claimed_miss_count": cl_miss,
            "claimed_accuracy_complete": cl_complete,
        },
        fal.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any], **kw: Any) -> None:
    src["inventory"] = _mk_inv(
        src["signatures"],
        src["evidence"],
        src["findings"],
        src["adjudications"],
        src["accuracy_records"],
        scope=kw.pop("scope", src["declared_scope"]),
        **kw,
    )


def _base_complete_source() -> dict[str, Any]:
    cap = _mk_capture()
    sigs = [_mk_signature("sig-1")]
    evs = [_mk_evidence(f"ev-{i}", span=f"{i * 10}-{i * 10 + 5}") for i in range(1, 6)]
    fnds = [
        _mk_finding(f"fnd-{i}", "sig-1", supp=[f"ev-{i}"], handle=f"span:ev-{i}@{i * 10}-{i * 10 + 5}")
        for i in range(1, 6)
    ]
    adjs = [_mk_adjudication(f"adj-{i}", f"fnd-{i}", "sig-1", outcome="true_positive") for i in range(1, 6)]
    accs = [_mk_accuracy("acc-1", "sig-1", fa_cnt=0, miss_cnt=0, adj_cnt=5, fa_rate="0%", miss_rate="0%", state="accurate")]
    inv = _mk_inv(sigs, evs, fnds, adjs, accs, scope="whole_capture", cl_fnd=5, cl_adj=5, cl_fa=0, cl_miss=0, cl_complete=True)
    return {
        "ledger_run_id": "fal-case-complete",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "fal-hub-a",
        "as_of_utc": AS_OF,
        "inventory": inv,
        "capture": cap,
        "signatures": sigs,
        "evidence": evs,
        "findings": fnds,
        "adjudications": adjs,
        "accuracy_records": accs,
        "declared_scope": "whole_capture",
        "declared_label": "verified",
    }


def test_benign_complete_and_source_rederivation() -> None:
    src = _base_complete_source()
    rep = fal.evaluate_finding_accuracy_ledger(**src)
    assert rep["verdict"] == fal.VERDICT_COMPLETE, rep["reasons"]
    assert rep["absence_claimable"] is False
    assert rep["forensic_proof_claimable"] is False
    assert rep["signature_denominator"]["run"] == 1
    assert rep["finding_denominator"]["verified"] == 5
    assert rep["adjudication_denominator"]["true_positive"] == 5
    assert rep["accuracy_denominator"]["accurate_verified"] == 1
    s1 = rep["per_signature_accuracy"]["sig-1"]
    assert s1["false_alarm_bps"] == 0
    assert s1["miss_bps"] == 0
    assert s1["confidence_lower_bound_bps"] >= 5000
    assert fal.verify_report_seal_and_rederive(rep, source=src)["verification_mode"] == "source_rederived"
    assert fal.verify_report_seal_and_rederive(rep)["verification_mode"] == "seal_only"


def test_denominators_contradictions_empty_capture_and_weak_floor() -> None:
    # Empty capture (0 packets) -> unknown, never no-findings clean
    src_ec = _base_complete_source()
    src_ec["capture"] = _mk_capture(packet_count=0)
    src_ec["declared_label"] = None
    _re_inv(src_ec)
    rep_ec = fal.evaluate_finding_accuracy_ledger(**src_ec)
    assert rep_ec["verdict"] == fal.VERDICT_UNKNOWN
    assert "empty_capture_zero_packets" in rep_ec["reasons"]

    # Zero signatures under any scope label -> unknown
    for sc in ("whole_capture", "bounded_case", "partial_view"):
        src_z = _base_complete_source()
        src_z["signatures"] = []
        src_z["evidence"] = []
        src_z["findings"] = []
        src_z["adjudications"] = []
        src_z["accuracy_records"] = []
        src_z["declared_scope"] = sc
        src_z["declared_label"] = None
        _re_inv(src_z, scope=sc)
        assert fal.evaluate_finding_accuracy_ledger(**src_z)["verdict"] == fal.VERDICT_UNKNOWN, sc

    # Subset of signatures presented as whole_capture (incl. concatenated forms) -> blocked
    for sc in ("whole_capture", "wholecapture", "allsignatures", "entirecapture", "wholefleet"):
        src_sub = _base_complete_source()
        src_sub["signatures"].append(_mk_signature("sig-2", dig=DIG_SIG_2_V1, run_state="not_run"))
        src_sub["declared_scope"] = sc
        src_sub["declared_label"] = None
        _re_inv(src_sub, scope=sc)
        assert fal.evaluate_finding_accuracy_ledger(**src_sub)["verdict"] == fal.VERDICT_BLOCKED, sc

    # Contradicting evidence caps certainty; claimed medium/high -> blocked
    src_c_bad = _base_complete_source()
    src_c_bad["evidence"].append(_mk_evidence("ev-contra-1", kind="counter_evidence", span="10-15", is_contradicting=True, finding_id="fnd-1"))
    src_c_bad["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], contra=["ev-contra-1"], claimed_cf=True, claimed_cert="medium", handle="span:ev-1@10-15"
    )
    _re_inv(src_c_bad)
    rep_cb = fal.evaluate_finding_accuracy_ledger(**src_c_bad)
    assert rep_cb["verdict"] == fal.VERDICT_BLOCKED
    assert any("contradiction_present_certainty_inflated" in c for c in rep_cb["contradictions"])

    # Honestly declared contradiction-capped finding under bounded_case -> partial (never complete)
    src_c_ok = _base_complete_source()
    src_c_ok["evidence"].append(_mk_evidence("ev-contra-1", kind="counter_evidence", span="10-15", is_contradicting=True, finding_id="fnd-1"))
    src_c_ok["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], contra=["ev-contra-1"], claimed_cf=False, claimed_cert="low", handle="span:ev-1@10-15"
    )
    src_c_ok["declared_scope"] = "bounded_case"
    src_c_ok["declared_label"] = None
    _re_inv(src_c_ok, scope="bounded_case")
    rep_co = fal.evaluate_finding_accuracy_ledger(**src_c_ok)
    assert rep_co["verdict"] == fal.VERDICT_PARTIAL
    assert rep_co["finding_denominator"]["contradiction_capped"] == 1

    # Contradiction search absent or zero scope -> unknown cell, never contradiction-free-by-absence
    for bad_cs in ({"cs_perf": False, "cs_pkts": 500}, {"cs_perf": True, "cs_pkts": 0}, {"cs_perf": True, "cs_srcs": []}):
        src_ns = _base_complete_source()
        src_ns["findings"][0] = _mk_finding("fnd-1", "sig-1", supp=["ev-1"], claimed_cf=False, handle="span:ev-1@10-15", **bad_cs)
        src_ns["declared_scope"] = "bounded_case"
        src_ns["declared_label"] = None
        _re_inv(src_ns, scope="bounded_case")
        rep_ns = fal.evaluate_finding_accuracy_ledger(**src_ns)
        assert rep_ns["verdict"] == fal.VERDICT_UNKNOWN, bad_cs
        assert any("contradiction_search_absent_or_zero_scope" in r for r in rep_ns["reasons"])

    # Contradictory adjudications for same finding identity -> blocked (never cherry-picked)
    src_ca = _base_complete_source()
    src_ca["adjudications"].append(_mk_adjudication("adj-dup", "fnd-1", "sig-1", outcome="false_positive"))
    _re_inv(src_ca)
    rep_ca = fal.evaluate_finding_accuracy_ledger(**src_ca)
    assert rep_ca["verdict"] == fal.VERDICT_BLOCKED
    assert any("contradictory_adjudications" in c for c in rep_ca["contradictions"])

    # Small sample (n=2) cannot manufacture high certainty / accurate status (Wilson LB floor!)
    src_sm = _base_complete_source()
    src_sm["evidence"] = src_sm["evidence"][:2]
    src_sm["findings"] = src_sm["findings"][:2]
    src_sm["adjudications"] = src_sm["adjudications"][:2]
    src_sm["accuracy_records"] = []
    src_sm["declared_scope"] = "bounded_case"
    src_sm["declared_label"] = None
    _re_inv(src_sm, scope="bounded_case")
    rep_sm = fal.evaluate_finding_accuracy_ledger(**src_sm)
    assert rep_sm["verdict"] == fal.VERDICT_PARTIAL
    assert rep_sm["accuracy_denominator"]["weak_history"] == 1
    assert rep_sm["per_signature_accuracy"]["sig-1"]["confidence_lower_bound_bps"] < 5000

    # Zero adjudicated history -> unknown accuracy & rate None, NEVER 0%!
    src_nh = _base_complete_source()
    src_nh["adjudications"] = []
    src_nh["accuracy_records"] = []
    src_nh["declared_scope"] = "bounded_case"
    src_nh["declared_label"] = None
    _re_inv(src_nh, scope="bounded_case")
    rep_nh = fal.evaluate_finding_accuracy_ledger(**src_nh)
    assert rep_nh["verdict"] == fal.VERDICT_UNKNOWN
    assert rep_nh["per_signature_accuracy"]["sig-1"]["false_alarm_bps"] is None
    assert rep_nh["per_signature_accuracy"]["sig-1"]["miss_bps"] is None

    # Stale adjudication (same version string, different digest) -> blocked
    src_st = _base_complete_source()
    src_st["adjudications"][0] = _mk_adjudication("adj-1", "fnd-1", "sig-1", ver="2.0", dig=DIG_SIG_1_V1)
    assert fal.evaluate_finding_accuracy_ledger(**src_st)["verdict"] == fal.VERDICT_BLOCKED


def test_recheck_handle_inventory_weakening_and_known_miss() -> None:
    # Garbage / placeholder / ghost / unbound / wrong-span / encoded / label-only / null handles -> blocked
    for bad_h in (None, "", "TODO", "none", "banana", "span:ev-ghost@10-15", "span:ev-2@20-25", "span:ev-1@99-100", "filter:evidence_id=ev-ghost", "pkt:999-1000", "verified", "filter%3Aevidence_id%3Dev-1"):
        src = _base_complete_source()
        if bad_h is None:
            raw_f = {k: v for k, v in src["findings"][0].items() if k != "finding_seal"}
            raw_f["recheck_handle"] = None
            raw_f["declared_label"] = "verified"
            src["findings"][0] = _seal(raw_f, fal.compute_finding_seal, "finding_seal")
        else:
            src["findings"][0] = _mk_finding("fnd-1", "sig-1", supp=["ev-1"], handle=bad_h, label="verified")
        _re_inv(src)
        rep = fal.evaluate_finding_accuracy_ledger(**src)
        assert rep["verdict"] != fal.VERDICT_COMPLETE, (bad_h, rep)
        assert any("invalid_recheck_handle" in v for v in rep["finding_violations"]), bad_h

    # Benign handle forms (filter, query, pkt, span) all complete
    for ok_h in ("span:ev-1@10-15", "filter:evidence_id=ev-1", "query:evidence_id=ev-1;span=10-15", "pkt:10-15"):
        src = _base_complete_source()
        src["findings"][0] = _mk_finding("fnd-1", "sig-1", supp=["ev-1"], handle=ok_h)
        _re_inv(src)
        assert fal.evaluate_finding_accuracy_ledger(**src)["verdict"] == fal.VERDICT_COMPLETE, ok_h

    # Known-miss probe reconciled into miss_bps:
    # (a) 5 tp + 1 miss -> miss_bps=1666, Wilson 95% LB < 5000 bps -> honestly weak_history (never accurate!)
    src_km_w = _base_complete_source()
    src_km_w["adjudications"].append(
        _mk_adjudication("adj-miss-1", None, "sig-1", outcome="known_miss", is_miss_probe=True, probe_id="probe-1")
    )
    src_km_w["accuracy_records"] = [
        _mk_accuracy("acc-1", "sig-1", fa_cnt=0, miss_cnt=1, adj_cnt=5, fa_rate="0%", miss_rate="1/6", state="weak_history")
    ]
    src_km_w["declared_scope"] = "bounded_case"
    src_km_w["declared_label"] = None
    _re_inv(src_km_w, scope="bounded_case", cl_fnd=5, cl_adj=5, cl_fa=0, cl_miss=1)
    rep_km_w = fal.evaluate_finding_accuracy_ledger(**src_km_w)
    assert rep_km_w["verdict"] == fal.VERDICT_PARTIAL, rep_km_w["reasons"]
    assert rep_km_w["per_signature_accuracy"]["sig-1"]["miss_bps"] == 1666
    assert rep_km_w["per_signature_accuracy"]["sig-1"]["confidence_lower_bound_bps"] < 5000

    # (b) 7 tp + 1 miss -> miss_bps=1250 <= 2000 and Wilson 95% LB >= 5000 -> complete_verified!
    src_km = _base_complete_source()
    for i in (6, 7):
        src_km["evidence"].append(_mk_evidence(f"ev-{i}", span=f"{i * 10}-{i * 10 + 5}"))
        src_km["findings"].append(
            _mk_finding(f"fnd-{i}", "sig-1", supp=[f"ev-{i}"], handle=f"span:ev-{i}@{i * 10}-{i * 10 + 5}")
        )
        src_km["adjudications"].append(_mk_adjudication(f"adj-{i}", f"fnd-{i}", "sig-1", outcome="true_positive"))
    src_km["adjudications"].append(
        _mk_adjudication("adj-miss-1", None, "sig-1", outcome="known_miss", is_miss_probe=True, probe_id="probe-1")
    )
    src_km["accuracy_records"] = [
        _mk_accuracy("acc-1", "sig-1", fa_cnt=0, miss_cnt=1, adj_cnt=7, fa_rate="0%", miss_rate="1/8", state="accurate")
    ]
    _re_inv(src_km, cl_fnd=7, cl_adj=7, cl_fa=0, cl_miss=1, cl_complete=True)
    rep_km = fal.evaluate_finding_accuracy_ledger(**src_km)
    assert rep_km["verdict"] == fal.VERDICT_COMPLETE, rep_km["reasons"]
    assert rep_km["per_signature_accuracy"]["sig-1"]["miss_bps"] == 1250
    assert rep_km["per_signature_accuracy"]["sig-1"]["confidence_lower_bound_bps"] >= 5000

    # Inventory weakening (dropping unadjudicated finding / false alarm / miss / contradicting evidence) -> blocked
    for rk in ("unadjudicated_finding_ids", "false_alarm_ids", "miss_ids", "contradicting_evidence_ids"):
        src_iw = _base_complete_source()
        src_iw["reference_inventory"] = {rk: ["dropped-item-1"]}
        rep_iw = fal.evaluate_finding_accuracy_ledger(**src_iw)
        assert rep_iw["verdict"] == fal.VERDICT_BLOCKED, rk
        assert rep_iw["counts"]["inventory_weakening_count"] >= 1

    # Out-of-inventory unknown signature kind / adjudication outcome / evidence kind -> unknown
    src_uk = _base_complete_source()
    src_uk["evidence"][0] = _mk_evidence("ev-1", span="10-15", kind="mystery_kind")
    src_uk["declared_scope"] = "bounded_case"
    src_uk["declared_label"] = None
    _re_inv(src_uk, scope="bounded_case")
    assert fal.evaluate_finding_accuracy_ledger(**src_uk)["verdict"] == fal.VERDICT_UNKNOWN


def test_metamorphic_polarity_paths_secrets_policy_and_forgery() -> None:
    base = _base_complete_source()
    rep_base = fal.evaluate_finding_accuracy_ledger(**base)

    # Meaning-preserving: reorder + digest b64 + id alias + rate spelling variants
    raw_b = bytes.fromhex(DIG_SIG_1_V2.split(":", 1)[1])
    for rate_sp in (0, "0%", "0.0", "0bps", "0/5"):
        shuf = copy.deepcopy(base)
        shuf["signatures"] = [_mk_signature("SIG_1", ver="ver 2.0", dig="b64:" + base64.b64encode(raw_b).decode("ascii"))]
        shuf["evidence"].reverse()
        shuf["findings"].reverse()
        shuf["adjudications"].reverse()
        shuf["accuracy_records"] = [
            _mk_accuracy("acc-1", "SIG_1", ver="ver 2.0", dig=DIG_SIG_1_V2, fa_cnt=0, miss_cnt=0, adj_cnt=5, fa_rate=rate_sp, miss_rate=rate_sp, state="accurate")
        ]
        _re_inv(shuf, cl_fnd=5, cl_adj=5, cl_fa=0, cl_miss=0, cl_complete=True)
        rep_s = fal.evaluate_finding_accuracy_ledger(**shuf)
        assert rep_s["verdict"] == rep_base["verdict"] == fal.VERDICT_COMPLETE, (rate_sp, rep_s["reasons"])
        assert rep_s["counts"] == rep_base["counts"]

    # Meaning-inverting transforms never clean
    # (a) true->false adjudication flip pushes false alarm rate to 20% / 40%
    src_flip = _base_complete_source()
    src_flip["adjudications"][0] = _mk_adjudication("adj-1", "fnd-1", "sig-1", outcome="false_positive")
    src_flip["adjudications"][1] = _mk_adjudication("adj-2", "fnd-2", "sig-1", outcome="false_positive")
    _re_inv(src_flip)
    assert fal.evaluate_finding_accuracy_ledger(**src_flip)["verdict"] == fal.VERDICT_BLOCKED

    # (b) run -> not_run signature swap
    src_nr = _base_complete_source()
    src_nr["signatures"][0] = _mk_signature("sig-1", run_state="not_run")
    _re_inv(src_nr)
    assert fal.evaluate_finding_accuracy_ledger(**src_nr)["verdict"] == fal.VERDICT_BLOCKED

    # (c) accurate -> inaccurate flip
    src_in = _base_complete_source()
    src_in["accuracy_records"][0] = _mk_accuracy("acc-1", "sig-1", state="degraded")
    _re_inv(src_in)
    assert fal.evaluate_finding_accuracy_ledger(**src_in)["verdict"] == fal.VERDICT_BLOCKED

    # (d) forensic proof claim forbidden
    src_fp = _base_complete_source()
    src_fp["findings"][0] = _mk_finding("fnd-1", "sig-1", supp=["ev-1"], claimed_fp=True, handle="span:ev-1@10-15")
    _re_inv(src_fp)
    assert fal.evaluate_finding_accuracy_ledger(**src_fp)["verdict"] == fal.VERDICT_BLOCKED

    # Held-out polarity labels -> never complete
    for lbl in ("effectively-accurate", "near-certain", "mostly-verified", "probably accurate", "TODO", "skip", "none", "declared-done"):
        src = _base_complete_source()
        src["declared_label"] = lbl
        assert fal.evaluate_finding_accuracy_ledger(**src)["verdict"] != fal.VERDICT_COMPLETE, lbl

    # Path & secret labels at EVERY record level demote without crashing & never leak
    for bad in ("/home/user/x", r"C:\Users\x\y", "~/secret", "sk-" + "A" * 40):
        for lvl in ("top", "capture", "signature", "evidence", "finding", "adjudication", "accuracy"):
            src = _base_complete_source()
            if lvl == "top":
                src["declared_label"] = bad
            elif lvl == "capture":
                src["capture"] = _mk_capture(label=bad)
            elif lvl == "signature":
                src["signatures"][0] = _mk_signature("sig-1", label=bad)
            elif lvl == "evidence":
                src["evidence"][0] = _mk_evidence("ev-1", span="10-15", label=bad)
            elif lvl == "finding":
                src["findings"][0] = _mk_finding("fnd-1", "sig-1", supp=["ev-1"], handle="span:ev-1@10-15", label=bad)
            elif lvl == "adjudication":
                src["adjudications"][0] = _mk_adjudication("adj-1", "fnd-1", "sig-1", label=bad)
            elif lvl == "accuracy":
                src["accuracy_records"][0] = _mk_accuracy("acc-1", "sig-1", label=bad)
            _re_inv(src)
            rep = fal.evaluate_finding_accuracy_ledger(**src)
            assert rep["verdict"] == fal.VERDICT_BLOCKED, (bad, lvl)
            assert bad not in str(rep)
            assert rep["counts"]["secret_redactions_count"] >= 1

    # Missing/empty top-level -> unknown
    assert fal.evaluate_finding_accuracy_ledger()["verdict"] == fal.VERDICT_UNKNOWN

    # Policy floors & type coercion
    for bad_pol in (
        {"schema": fal.POLICY_SCHEMA, "unknown_key": True},
        {"schema": fal.POLICY_SCHEMA, "require_contradiction_search": False},
        {"schema": fal.POLICY_SCHEMA, "allow_empty_capture_clean": True},
        {"schema": fal.POLICY_SCHEMA, "allow_contradiction_ignored": True},
        {"schema": fal.POLICY_SCHEMA, "min_adjudication_floor": 0},
        {"schema": fal.POLICY_SCHEMA, "min_confidence_lower_bound_bps": 1000},
        {"schema": fal.POLICY_SCHEMA, "max_false_alarm_bps": 5000},
        {"schema": fal.POLICY_SCHEMA, "max_items": True},
        {"schema": fal.POLICY_SCHEMA, "max_items": "10"},
        {"schema": fal.POLICY_SCHEMA, "max_items": 10**400},
        {"schema": fal.POLICY_SCHEMA, "max_items": math.nan},
    ):
        src = _base_complete_source()
        src["policy"] = bad_pol
        with pytest.raises(fal.FindingAccuracyLedgerFailure):
            fal.evaluate_finding_accuracy_ledger(**src)

    # Forgery / missing seal / resealed verdict flip rejected on ALL surfaces via shared verdict_shape_guard
    rep_ok = fal.evaluate_finding_accuracy_ledger(**_base_complete_source())
    rep_nosel = dict(rep_ok)
    rep_nosel.pop("report_seal")
    with pytest.raises(fal.FindingAccuracyLedgerFailure, match="missing_seal"):
        fal.export_fal_kg_triples(rep_nosel)

    src_p = _base_complete_source()
    src_p["evidence"].append(_mk_evidence("ev-contra-1", kind="counter_evidence", span="10-15", is_contradicting=True, finding_id="fnd-1"))
    src_p["findings"][0] = _mk_finding("fnd-1", "sig-1", supp=["ev-1"], contra=["ev-contra-1"], claimed_cf=False, claimed_cert="low", handle="span:ev-1@10-15")
    src_p["declared_scope"] = "bounded_case"
    src_p["declared_label"] = None
    _re_inv(src_p, scope="bounded_case")
    rep_p = fal.evaluate_finding_accuracy_ledger(**src_p)
    forged = dict(rep_p)
    forged["verdict"] = fal.VERDICT_COMPLETE
    forged["ledger_phase"] = "reconciled"
    forged["report_seal"] = fal.compute_report_seal(forged)
    for fn in (fal.export_fal_kg_triples, fal.project_to_portal_hub, fal.project_to_model_gateway, fal.project_to_policy_compile):
        with pytest.raises(fal.FindingAccuracyLedgerFailure):
            fn(forged)


def test_item0_residual1_unbound_contradicting_evidence() -> None:
    # Unbound contradicting evidence (finding_id=None, not listed in any finding) -> BLOCKED (never dropped!)
    src_unbound = _base_complete_source()
    src_unbound["evidence"].append(
        _mk_evidence("ev-contra-unbound", kind="counter_evidence", span="10-15", is_contradicting=True, finding_id=None)
    )
    _re_inv(src_unbound)
    rep_unbound = fal.evaluate_finding_accuracy_ledger(**src_unbound)
    assert rep_unbound["verdict"] == fal.VERDICT_BLOCKED
    assert any("unbound_evidence_finding:ev-contra-unbound" in g for g in rep_unbound["ghost_records"])
    assert any("unbound_contradicting_evidence:ev-contra-unbound" in v for v in rep_unbound["finding_violations"])

    # Unbound supporting evidence (finding_id=None, not listed in any finding) -> UNKNOWN (never dropped!)
    src_supp_u = _base_complete_source()
    src_supp_u["evidence"].append(_mk_evidence("ev-supp-unbound", span="10-15", is_contradicting=False, finding_id=None))
    _re_inv(src_supp_u)
    rep_supp_u = fal.evaluate_finding_accuracy_ledger(**src_supp_u)
    assert rep_supp_u["verdict"] == fal.VERDICT_UNKNOWN
    assert any("unbound_evidence_finding:ev-supp-unbound" in g for g in rep_supp_u["ghost_records"])

    # Ghost / alias-unresolved contradicting evidence -> BLOCKED
    src_ghost = _base_complete_source()
    src_ghost["evidence"].append(
        _mk_evidence("ev-contra-ghost", kind="counter_evidence", span="10-15", is_contradicting=True, finding_id="fnd-nonexistent")
    )
    _re_inv(src_ghost)
    rep_ghost = fal.evaluate_finding_accuracy_ledger(**src_ghost)
    assert rep_ghost["verdict"] == fal.VERDICT_BLOCKED
    assert any("ghost_evidence_finding:ev-contra-ghost" in g for g in rep_ghost["ghost_records"])

    # Benign bound contradicting evidence still caps certainty (partial, not complete_verified)
    src_bound_c = _base_complete_source()
    src_bound_c["evidence"].append(
        _mk_evidence("ev-contra-b", kind="counter_evidence", span="10-15", is_contradicting=True, finding_id="fnd-1")
    )
    src_bound_c["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], contra=["ev-contra-b"], claimed_cf=False, claimed_cert="low", handle="span:ev-1@10-15"
    )
    src_bound_c["declared_scope"] = "bounded_case"
    src_bound_c["declared_label"] = None
    _re_inv(src_bound_c, scope="bounded_case")
    rep_bound_c = fal.evaluate_finding_accuracy_ledger(**src_bound_c)
    assert rep_bound_c["verdict"] == fal.VERDICT_PARTIAL
    assert rep_bound_c["finding_denominator"]["contradiction_capped"] == 1


def test_item0_residual2_contradiction_search_scope_bound_to_capture() -> None:
    # 10 of 500 labelled full_capture_window + claimed_contradiction_free=True -> BLOCKED
    src_fake_full = _base_complete_source()
    src_fake_full["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], cs_pkts=10, cs_lbl="full_capture_window", claimed_cf=True, handle="span:ev-1@10-15"
    )
    rep_ff = fal.evaluate_finding_accuracy_ledger(**src_fake_full)
    assert rep_ff["verdict"] == fal.VERDICT_BLOCKED
    assert any("contradiction_search_scope_label_mismatch_partial_value" in c for c in rep_ff["contradictions"])
    assert any("claimed_contradiction_free_with_partial_search" in c for c in rep_ff["contradictions"])

    # 10 of 500 labelled partial_window + claimed_contradiction_free=True -> BLOCKED
    src_p_cf = _base_complete_source()
    src_p_cf["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], cs_pkts=10, cs_lbl="partial_window", claimed_cf=True, handle="span:ev-1@10-15"
    )
    rep_pcf = fal.evaluate_finding_accuracy_ledger(**src_p_cf)
    assert rep_pcf["verdict"] == fal.VERDICT_BLOCKED
    assert any("claimed_contradiction_free_with_partial_search" in c for c in rep_pcf["contradictions"])

    # 10 of 500 labelled partial_window + claimed_contradiction_free=False -> PARTIAL (demoted, never complete!)
    src_p_ok = _base_complete_source()
    src_p_ok["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], cs_pkts=10, cs_lbl="partial_window", claimed_cf=False, handle="span:ev-1@10-15"
    )
    src_p_ok["declared_scope"] = "bounded_case"
    src_p_ok["declared_label"] = None
    _re_inv(src_p_ok, scope="bounded_case")
    rep_pok = fal.evaluate_finding_accuracy_ledger(**src_p_ok)
    assert rep_pok["verdict"] == fal.VERDICT_PARTIAL
    assert rep_pok["finding_denominator"]["contradiction_capped"] >= 1

    # 500 of 500 labelled partial_window -> BLOCKED (label/value mismatch in reverse direction)
    src_rev = _base_complete_source()
    src_rev["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], cs_pkts=500, cs_lbl="partial_window", claimed_cf=True, handle="span:ev-1@10-15"
    )
    rep_rev = fal.evaluate_finding_accuracy_ledger(**src_rev)
    assert rep_rev["verdict"] == fal.VERDICT_BLOCKED
    assert any("contradiction_search_scope_label_mismatch_full_value" in c for c in rep_rev["contradictions"])

    # 600 of 500 (exceeds capture) -> BLOCKED
    src_over = _base_complete_source()
    src_over["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], cs_pkts=600, cs_lbl="full_capture_window", claimed_cf=True, handle="span:ev-1@10-15"
    )
    rep_over = fal.evaluate_finding_accuracy_ledger(**src_over)
    assert rep_over["verdict"] == fal.VERDICT_BLOCKED
    assert any("contradiction_search_scope_exceeds_capture" in v for v in rep_over["finding_violations"])

    # Zero scope stays unknown (never complete)
    src_z = _base_complete_source()
    src_z["findings"][0] = _mk_finding(
        "fnd-1", "sig-1", supp=["ev-1"], cs_pkts=0, cs_lbl="full_capture_window", claimed_cf=False, handle="span:ev-1@10-15"
    )
    src_z["declared_label"] = None
    _re_inv(src_z)
    rep_z = fal.evaluate_finding_accuracy_ledger(**src_z)
    assert rep_z["verdict"] == fal.VERDICT_UNKNOWN, rep_z["reasons"]

    # Benign full-scope search (500 == 500, full_capture_window) still completes
    assert fal.evaluate_finding_accuracy_ledger(**_base_complete_source())["verdict"] == fal.VERDICT_COMPLETE


def test_item0_residual3_evidence_span_bound_to_capture() -> None:
    # Spans outside 500-packet capture -> BLOCKED
    for bad_span in ("501-510", "490-9999"):
        src = _base_complete_source()
        src["evidence"][0] = _mk_evidence("ev-1", span=bad_span)
        rep = fal.evaluate_finding_accuracy_ledger(**src)
        assert rep["verdict"] == fal.VERDICT_BLOCKED, bad_span
        assert any("evidence_span_out_of_capture_bounds:ev-1" in v for v in rep["finding_violations"])
        assert rep["finding_denominator"]["unknown"] >= 1

    # Capture shrunk to 5 while evidence spans extend to 55 -> BLOCKED
    src_shrunk = _base_complete_source()
    src_shrunk["capture"] = _mk_capture(packet_count=5)
    for i, fnd in enumerate(src_shrunk["findings"]):
        src_shrunk["findings"][i] = _mk_finding(
            fnd["finding_id"], "sig-1", supp=[fnd["supporting_evidence_ids"][0]], cs_pkts=5, cs_lbl="full_capture_window", handle=fnd["recheck_handle"]
        )
    rep_sh = fal.evaluate_finding_accuracy_ledger(**src_shrunk)
    assert rep_sh["verdict"] == fal.VERDICT_BLOCKED
    assert any("evidence_span_out_of_capture_bounds" in v for v in rep_sh["finding_violations"])

    # Benign in-capture spans still complete
    src_ok = _base_complete_source()
    src_ok["evidence"][0] = _mk_evidence("ev-1", span="490-500")
    src_ok["findings"][0] = _mk_finding("fnd-1", "sig-1", supp=["ev-1"], handle="span:ev-1@490-500")
    assert fal.evaluate_finding_accuracy_ledger(**src_ok)["verdict"] == fal.VERDICT_COMPLETE
