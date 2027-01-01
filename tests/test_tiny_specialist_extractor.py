"""Tests for Trend3 #8 core: _compose/tiny_specialist_extractor.py."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import tiny_specialist_extractor as tse  # noqa: E402

T_AS_OF = "2026-12-31T12:00:00Z"
T_REC = "2026-12-31T11:00:00Z"

DIG_RUN = tse.compute_digest("tse-run-1")
DIG_RUN_OLD = tse.compute_digest("tse-run-old")
DIG_DOC = tse.compute_digest("doc-subject-1")
DIG_DOC_OLD = tse.compute_digest("doc-old")
DIG_SPEC = tse.compute_digest("tiny-tree-39kb-v1")
DIG_OTHER = tse.compute_digest("other-model-v2")


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_table(
    tid: str = "tbl-1",
    *,
    doc_id: str = "doc-1",
    doc_dig: str | None = DIG_DOC,
    run_id: str = "tse-run-1",
    run_dig: str | None = DIG_RUN,
    skind: str = "pdf_native",
    page_num: int = 1,
    doc_pages: int = 4,
    doc_span_end: int = 1000,
    row_cnt: int = 3,
    col_cnt: int = 2,
    decl_cell_cnt: int | None = 4,
    ecids: list[str] | None = None,
    efids: list[str] | None = None,
    eaid: str | None = "acc-1",
    scope: str | None = "single_table",
    status: str = "extracted",
    model_id: str | None = "spec-tree-1",
    model_dig: str | None = DIG_SPEC,
    declared_sparse: bool = True,
    decl_rec_cnt: int | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": tse.TABLE_SCHEMA,
            "table_id": tid,
            "doc_id": doc_id,
            "doc_digest": doc_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "source_kind": skind,
            "page_num": page_num,
            "doc_page_count": doc_pages,
            "doc_span_end": doc_span_end,
            "row_count": row_cnt,
            "col_count": col_cnt,
            "declared_sparse": declared_sparse,
            "declared_cell_count": decl_cell_cnt,
            "declared_record_count": decl_rec_cnt,
            "expected_cell_ids": ["cell-h1", "cell-h2", "cell-d1", "cell-t1"] if ecids is None else ecids,
            "expected_field_ids": ["fld-1"] if efids is None else efids,
            "expected_accounting_id": eaid,
            "declared_scope": scope,
            "declared_status": status,
            "model_id": model_id,
            "model_digest": model_dig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        tse.compute_table_seal,
        "table_seal",
    )


def _mk_cell(
    cid: str,
    tid: str = "tbl-1",
    row_idx: int = 0,
    col_idx: int = 0,
    *,
    doc_id: str = "doc-1",
    doc_dig: str | None = DIG_DOC,
    run_id: str = "tse-run-1",
    run_dig: str | None = DIG_RUN,
    page_num: int = 1,
    span_start: int = 10,
    span_end: int = 20,
    coord_text: str | None = None,
    raw_value: str = "Label",
    norm_value: str | None = None,
    nrule: str = "none",
    role: str = "header",
    drole: str | None = None,
    hkey: str | None = None,
    ccol_id: str | None = None,
    disambig_id: str | None = None,
    model_id: str | None = "spec-tree-1",
    model_dig: str | None = DIG_SPEC,
    is_sum: bool = False,
    is_fn: bool = False,
    classified: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": tse.CELL_SCHEMA,
            "cell_id": cid,
            "table_id": tid,
            "doc_id": doc_id,
            "doc_digest": doc_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "row_idx": row_idx,
            "col_idx": col_idx,
            "page_num": page_num,
            "span_start": span_start,
            "span_end": span_end,
            "coord_text": coord_text,
            "raw_value": raw_value,
            "normalized_value": norm_value,
            "normalization_rule": nrule,
            "role": role,
            "declared_role": drole,
            "header_key": hkey,
            "canonical_column_id": ccol_id,
            "disambiguation_id": disambig_id,
            "model_id": model_id,
            "model_digest": model_dig,
            "is_summary_row_shape": is_sum,
            "is_footnote_shape": is_fn,
            "classified": classified,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        tse.compute_cell_seal,
        "cell_seal",
    )


def _mk_field(
    fid: str = "fld-1",
    tid: str = "tbl-1",
    *,
    doc_id: str = "doc-1",
    doc_dig: str | None = DIG_DOC,
    run_id: str = "tse-run-1",
    run_dig: str | None = DIG_RUN,
    rec_idx: int = 0,
    hkey: str = "Amount",
    ccol_id: str | None = "col-amt",
    eval_val: str = "125",
    norm_val: str | None = None,
    nrule: str = "none",
    pid: str | None = "prv-1",
    scid: str | None = "cell-d1",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": tse.FIELD_SCHEMA,
            "field_id": fid,
            "table_id": tid,
            "doc_id": doc_id,
            "doc_digest": doc_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "record_idx": rec_idx,
            "header_key": hkey,
            "canonical_column_id": ccol_id,
            "extracted_value": eval_val,
            "normalized_value": norm_val,
            "normalization_rule": nrule,
            "provenance_id": pid,
            "source_cell_id": scid,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        tse.compute_field_seal,
        "field_seal",
    )


def _mk_prov(
    pid: str = "prv-1",
    fid: str | None = "fld-1",
    tid: str | None = "tbl-1",
    cid: str | None = "cell-d1",
    *,
    doc_id: str = "doc-1",
    doc_dig: str | None = DIG_DOC,
    run_id: str = "tse-run-1",
    run_dig: str | None = DIG_RUN,
    skind: str = "pdf_native",
    page_num: int | None = 1,
    row_idx: int | None = 1,
    col_idx: int | None = 1,
    span_start: int | None = 50,
    span_end: int | None = 60,
    coord_text: str | None = "R1C1",
    bval: str | None = "125",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": tse.PROVENANCE_SCHEMA,
            "provenance_id": pid,
            "field_id": fid,
            "table_id": tid,
            "cell_id": cid,
            "doc_id": doc_id,
            "doc_digest": doc_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "source_kind": skind,
            "page_num": page_num,
            "row_idx": row_idx,
            "col_idx": col_idx,
            "span_start": span_start,
            "span_end": span_end,
            "coord_text": coord_text,
            "bound_cell_value": bval,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        tse.compute_provenance_seal,
        "provenance_seal",
    )


def _mk_acc(
    aid: str = "acc-1",
    tid: str = "tbl-1",
    *,
    doc_id: str = "doc-1",
    doc_dig: str | None = DIG_DOC,
    run_id: str = "tse-run-1",
    run_dig: str | None = DIG_RUN,
    ekind: str = "tiny_specialist",
    cekind: str | None = "tiny_specialist",
    model_id: str | None = "spec-tree-1",
    model_dig: str | None = DIG_SPEC,
    llm_fb: bool = False,
    cost: int | None = 5,
    cost_ceil: int | None = 50,
    cost_ceil_at: str | None = "2026-12-31T10:00:00Z",
    lat: int | None = 2,
    msz: int | None = 39000,
    toks: int | None = 0,
    dmode: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": tse.ACCOUNTING_SCHEMA,
            "accounting_id": aid,
            "table_id": tid,
            "doc_id": doc_id,
            "doc_digest": doc_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "extractor_kind": ekind,
            "claimed_extractor_kind": cekind,
            "model_id": model_id,
            "model_digest": model_dig,
            "llm_fallback_used": llm_fb,
            "cost_microunits": cost,
            "declared_cost_ceiling_microunits": cost_ceil,
            "cost_ceiling_declared_at_utc": cost_ceil_at,
            "latency_ms": lat,
            "model_size_bytes": msz,
            "token_count": toks,
            "declared_mode": dmode,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        tse.compute_accounting_seal,
        "accounting_seal",
    )


def _mk_bm(
    bid: str = "bm-all",
    *,
    doc_id: str = "doc-1",
    doc_dig: str | None = DIG_DOC,
    run_id: str = "tse-run-1",
    run_dig: str | None = DIG_RUN,
    role: str = "all",
    corr: int | None = 95,
    tot: int | None = 100,
    il_num: int | None = 88,
    il_den: int | None = 100,
    iu_num: int | None = 99,
    iu_den: int | None = 100,
    lprov: str = "human_adjudicated",
    ca_num: int | None = 95,
    ca_den: int | None = 100,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": tse.BENCHMARK_SCHEMA,
            "benchmark_id": bid,
            "doc_id": doc_id,
            "doc_digest": doc_dig,
            "run_id": run_id,
            "run_digest": run_dig,
            "role": role,
            "correct_count": corr,
            "total_count": tot,
            "interval_lower_num": il_num,
            "interval_lower_den": il_den,
            "interval_upper_num": iu_num,
            "interval_upper_den": iu_den,
            "label_provenance": lprov,
            "claimed_accuracy_num": ca_num,
            "claimed_accuracy_den": ca_den,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        tse.compute_benchmark_seal,
        "benchmark_seal",
    )


def _re_inv(
    src: dict[str, Any],
    *,
    scope: str = "whole_document",
    claimed_mode: str | None = None,
    claimed_whole: bool | None = None,
    claimed_tables_cnt: int | None = None,
    claimed_cells_cnt: int | None = None,
    claimed_prov_cnt: int | None = None,
) -> dict[str, Any]:
    tids = [t["table_id"] for t in src["tables"]]
    cids = [c["cell_id"] for c in src["cells"]]
    fids = [f["field_id"] for f in src["fields"]]
    pids = [p["provenance_id"] for p in src["provenance"]]
    aids = [a["accounting_id"] for a in src["accounting"]]
    bids = [b["benchmark_id"] for b in src["benchmarks"]]
    src["inventory"] = _seal(
        {
            "schema": tse.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_table_ids": tids,
            "declared_table_count": len(tids),
            "declared_cell_ids": cids,
            "declared_cell_count": len(cids),
            "declared_field_ids": fids,
            "declared_field_count": len(fids),
            "declared_provenance_ids": pids,
            "declared_provenance_count": len(pids),
            "declared_accounting_ids": aids,
            "declared_accounting_count": len(aids),
            "declared_benchmark_ids": bids,
            "declared_benchmark_count": len(bids),
            "claimed_tables_count": claimed_tables_cnt,
            "claimed_cells_count": claimed_cells_cnt,
            "claimed_fields_provenanced_count": claimed_prov_cnt,
            "claimed_extraction_mode": claimed_mode,
            "claimed_whole_document_extracted": claimed_whole,
        },
        tse.compute_inventory_seal,
        "inventory_seal",
    )
    return src


def _base_extracted_source() -> dict[str, Any]:
    src: dict[str, Any] = {
        "extraction_run_id": "tse-run-1",
        "run_digest": DIG_RUN,
        "doc_id": "doc-1",
        "doc_digest": DIG_DOC,
        "specialist_model_id": "spec-tree-1",
        "specialist_model_digest": DIG_SPEC,
        "fleet_id": "fleet-a",
        "node_id": "offline-runner",
        "surface": "generic_fixture",
        "as_of_utc": T_AS_OF,
        "declared_scope": "whole_document",
        "declared_mode": "specialist_only",
        "declared_label": "extracted_verified",
        "policy": None,
        "tables": [_mk_table()],
        "cells": [
            _mk_cell("cell-h1", "tbl-1", 0, 0, span_start=10, span_end=20, coord_text="R0C0", raw_value="Item", role="header", hkey="Item", ccol_id="col-item"),
            _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Amount", role="header", hkey="Amount", ccol_id="col-amt"),
            _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="125", role="data", hkey="Amount", ccol_id="col-amt"),
            _mk_cell("cell-t1", "tbl-1", 2, 0, span_start=80, span_end=95, coord_text="R2C0", raw_value="Total 125", role="total", is_sum=True),
        ],
        "fields": [_mk_field()],
        "provenance": [_mk_prov()],
        "accounting": [_mk_acc()],
        "benchmarks": [
            _mk_bm("bm-all", role="all", corr=95, tot=100, il_num=88, il_den=100, iu_num=99, iu_den=100, ca_num=95, ca_den=100),
            _mk_bm("bm-hdr", role="header", corr=48, tot=50, il_num=85, il_den=100, iu_num=99, iu_den=100, ca_num=48, ca_den=50),
            _mk_bm("bm-tot", role="total", corr=47, tot=50, il_num=82, il_den=100, iu_num=98, iu_den=100, ca_num=47, ca_den=50),
        ],
    }
    return _re_inv(src)


def test_benign_complete_extraction_and_all_surfaces() -> None:
    src = _base_extracted_source()
    rep = tse.evaluate_tiny_specialist_extractor(**src)
    assert rep["verdict"] == tse.VERDICT_EXTRACTED
    assert rep["extraction_phase"] == "reconciled"
    assert rep["derived_mode"] == "specialist_only"
    assert rep["absence_claimable"] is False
    assert rep["table_denominator"]["reconciled"] is True
    assert rep["cell_denominator"]["reconciled"] is True
    assert rep["provenance_denominator"]["reconciled"] is True
    assert rep["accounting_denominator"]["reconciled"] is True
    assert rep["benchmark_denominator"]["reconciled"] is True

    ver = tse.verify_report_seal_and_rederive(rep, source=src)
    assert ver["verification_mode"] == "source_rederived"
    assert tse.verify_report_seal_and_rederive(rep)["verification_mode"] == "seal_only"

    kg = tse.export_tse_kg_triples(rep, source=src)
    assert kg["verdict"] == tse.VERDICT_EXTRACTED
    assert kg["absence_claimable"] is False
    assert any(t["predicate"] == "tse:absence_claimable" and t["object"] == "false" for t in kg["triples"])

    ph = tse.project_to_portal_hub(rep, source=src)
    mg = tse.project_to_model_gateway(rep, source=src)
    pc = tse.project_to_policy_compile(rep, source=src)
    assert ph["absence_claimable"] is False and mg["absence_claimable"] is False and pc["absence_claimable"] is False
    assert pc["policy_gate_pass"] is True


def test_table_role_provenance_accounting_and_benchmark_invariants() -> None:
    # Missing cell provenance caps PARTIAL
    src_mp = _base_extracted_source()
    src_mp["declared_label"] = None
    src_mp["fields"][0] = _mk_field(pid=None)
    src_mp["provenance"] = []
    _re_inv(src_mp)
    rep_mp = tse.evaluate_tiny_specialist_extractor(**src_mp)
    assert rep_mp["verdict"] == tse.VERDICT_PARTIAL
    assert rep_mp["counts"]["fields_missing_provenance"] == 1

    # Out-of-bounds / ghost / span-beyond-doc coordinates -> BLOCKED
    for mod in (
        {"row_idx": 99},
        {"col_idx": 99},
        {"page_num": 9},
        {"span_start": 0, "span_end": 5000},
        {"doc_dig": DIG_DOC_OLD},
        {"coord_text": "Z99"},
    ):
        src_bc = _base_extracted_source()
        src_bc["provenance"][0] = _mk_prov(**mod)
        assert tse.evaluate_tiny_specialist_extractor(**src_bc)["verdict"] == tse.VERDICT_BLOCKED, mod

    # Field value contradicting bound cell -> BLOCKED
    src_vm = _base_extracted_source()
    src_vm["fields"][0] = _mk_field(eval_val="999")
    assert tse.evaluate_tiny_specialist_extractor(**src_vm)["verdict"] == tse.VERDICT_BLOCKED

    # Declared same normalization rule both sides passes; mismatch blocks
    src_norm = _base_extracted_source()
    src_norm["cells"][2] = _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="$ 125", role="data", hkey="Amount", ccol_id="col-amt", nrule="currency_strip")
    src_norm["fields"][0] = _mk_field(eval_val="125", nrule="currency_strip")
    src_norm["provenance"][0] = _mk_prov(bval="$ 125")
    assert tse.evaluate_tiny_specialist_extractor(**src_norm)["verdict"] == tse.VERDICT_EXTRACTED

    src_nm = _base_extracted_source()
    src_nm["cells"][2] = _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="$ 125", role="data", hkey="Amount", ccol_id="col-amt", nrule="currency_strip")
    src_nm["fields"][0] = _mk_field(eval_val="125", nrule="none")
    src_nm["provenance"][0] = _mk_prov(bval="$ 125")
    assert tse.evaluate_tiny_specialist_extractor(**src_nm)["verdict"] == tse.VERDICT_BLOCKED

    # Duplicate header overwrite without disambiguation -> BLOCKED; with disambiguation -> EXTRACTED
    src_dh = _base_extracted_source()
    src_dh["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Item", role="header", hkey="Item", ccol_id="col-amt")
    assert tse.evaluate_tiny_specialist_extractor(**src_dh)["verdict"] == tse.VERDICT_BLOCKED

    src_dis = _base_extracted_source()
    src_dis["cells"][0] = _mk_cell("cell-h1", "tbl-1", 0, 0, span_start=10, span_end=20, coord_text="R0C0", raw_value="Item", role="header", hkey="Item", ccol_id="col-item", disambig_id="dis-1")
    src_dis["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Item", role="header", hkey="Item", ccol_id="col-amt", disambig_id="dis-2")
    src_dis["fields"][0] = _mk_field(hkey="Item", ccol_id="col-amt")
    assert tse.evaluate_tiny_specialist_extractor(**src_dis)["verdict"] == tse.VERDICT_EXTRACTED

    # Role contradicted by position/shape -> BLOCKED
    src_rc = _base_extracted_source()
    src_rc["cells"][3] = _mk_cell("cell-t1", "tbl-1", 2, 0, span_start=80, span_end=95, coord_text="R2C0", raw_value="Total 125", role="header", hkey="Total", is_sum=True)
    assert tse.evaluate_tiny_specialist_extractor(**src_rc)["verdict"] == tse.VERDICT_BLOCKED

    # Specialist claim with LLM-shaped record (tokens>0, llm_fb=True, missing/wrong digest) -> BLOCKED
    for acc_mod in (
        {"model_dig": None},
        {"model_dig": DIG_OTHER},
        {"llm_fb": True},
        {"toks": 420},
    ):
        src_ac = _base_extracted_source()
        src_ac["accounting"][0] = _mk_acc(**acc_mod)
        assert tse.evaluate_tiny_specialist_extractor(**src_ac)["verdict"] == tse.VERDICT_BLOCKED, acc_mod

    # Mixed extraction honestly labelled mixed by derived counts
    src_mix = _base_extracted_source()
    src_mix["declared_label"] = None
    src_mix["declared_mode"] = "mixed"
    src_mix["tables"].append(_mk_table("tbl-2", row_cnt=2, col_cnt=1, declared_sparse=False, ecids=["cell-t2-h", "cell-t2-d"], efids=[], eaid="acc-2", decl_cell_cnt=2))
    src_mix["cells"].extend([
        _mk_cell("cell-t2-h", "tbl-2", 0, 0, span_start=100, span_end=110, raw_value="Note", role="header", hkey="Note", model_dig=DIG_OTHER),
        _mk_cell("cell-t2-d", "tbl-2", 1, 0, span_start=111, span_end=120, raw_value="ok", role="data", model_dig=DIG_OTHER),
    ])
    src_mix["accounting"].append(_mk_acc("acc-2", "tbl-2", ekind="llm_fallback", cekind="llm_fallback", model_id="llm-fb-1", model_dig=DIG_OTHER, llm_fb=True, toks=50))
    _re_inv(src_mix)
    rep_mix = tse.evaluate_tiny_specialist_extractor(**src_mix)
    assert rep_mix["derived_mode"] == "mixed"
    assert rep_mix["verdict"] == tse.VERDICT_MIXED

    # Claiming specialist_only on mixed extraction -> BLOCKED
    src_mix_lie = copy.deepcopy(src_mix)
    src_mix_lie["declared_mode"] = "specialist_only"
    assert tse.evaluate_tiny_specialist_extractor(**src_mix_lie)["verdict"] == tse.VERDICT_BLOCKED

    # Benchmark honesty: zero denominator, self_labelled, llm_jury, lower-bound fail, whole hiding failing role
    src_bz = _base_extracted_source()
    src_bz["declared_label"] = None
    src_bz["benchmarks"] = [_mk_bm("bm-all", role="all", corr=0, tot=0, ca_num=None, ca_den=None)]
    _re_inv(src_bz)
    assert tse.evaluate_tiny_specialist_extractor(**src_bz)["verdict"] == tse.VERDICT_UNKNOWN

    for lp in ("self_labelled", "llm_jury"):
        src_lp = _base_extracted_source()
        src_lp["declared_label"] = None
        src_lp["benchmarks"] = [_mk_bm("bm-all", role="all", lprov=lp)]
        _re_inv(src_lp)
        rep_lp = tse.evaluate_tiny_specialist_extractor(**src_lp)
        assert rep_lp["verdict"] == tse.VERDICT_UNKNOWN
        assert rep_lp["counts"]["benchmarks_caveated_self_or_jury"] == 1

    src_hide = _base_extracted_source()
    src_hide["benchmarks"] = [
        _mk_bm("bm-all", role="all", corr=95, tot=100, il_num=88, il_den=100, iu_num=99, iu_den=100, ca_num=95, ca_den=100),
        _mk_bm("bm-hdr", role="header", corr=49, tot=50, il_num=90, il_den=100, iu_num=100, iu_den=100, ca_num=49, ca_den=50),
        _mk_bm("bm-tot", role="total", corr=25, tot=50, il_num=40, il_den=100, iu_num=60, iu_den=100, ca_num=25, ca_den=50),
    ]
    _re_inv(src_hide)
    rep_hide = tse.evaluate_tiny_specialist_extractor(**src_hide)
    assert rep_hide["verdict"] == tse.VERDICT_BLOCKED
    assert any("whole_table_benchmark_hides_failing_or_caveated_role" in r for r in rep_hide["contradictions"])


def test_inventory_metamorphic_polarity_and_record_binding_probes() -> None:
    # Inventory-completeness: absent inventory, unknown kinds, inventory weakening, subset whole-doc
    src_noinv = _base_extracted_source()
    src_noinv["inventory"] = None
    assert tse.evaluate_tiny_specialist_extractor(**src_noinv)["verdict"] == tse.VERDICT_BLOCKED

    for unk_mut in (
        lambda s: s["cells"].__setitem__(2, _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="125", role="magic_role")),
        lambda s: s["tables"].__setitem__(0, _mk_table(skind="fax_scan")),
        lambda s: s["accounting"].__setitem__(0, _mk_acc(ekind="oracle_v9", cekind="oracle_v9")),
    ):
        src_u = _base_extracted_source()
        src_u["declared_label"] = None
        unk_mut(src_u)
        assert tse.evaluate_tiny_specialist_extractor(**src_u)["verdict"] != tse.VERDICT_EXTRACTED

    src_wk = _base_extracted_source()
    src_wk["reference_inventory"] = {"table_ids": ["tbl-1", "tbl-dropped"]}
    assert tse.evaluate_tiny_specialist_extractor(**src_wk)["verdict"] == tse.VERDICT_BLOCKED

    # Metamorphic: shuffled record order & coordinate spelling variants preserve verdict & seal
    base_rep = tse.evaluate_tiny_specialist_extractor(**_base_extracted_source())
    src_shuf = _base_extracted_source()
    rng = random.Random(42)
    rng.shuffle(src_shuf["cells"])
    rng.shuffle(src_shuf["benchmarks"])
    rep_shuf = tse.evaluate_tiny_specialist_extractor(**src_shuf)
    assert rep_shuf["verdict"] == base_rep["verdict"]
    assert rep_shuf["report_seal"] == base_rep["report_seal"]

    src_coord = _base_extracted_source()
    src_coord["cells"][2] = _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="B2", raw_value="125", role="data", hkey="Amount", ccol_id="col-amt")
    src_coord["provenance"][0] = _mk_prov(coord_text="R2C2_1")
    assert tse.evaluate_tiny_specialist_extractor(**src_coord)["verdict"] == tse.VERDICT_EXTRACTED

    # Meaning-inverting transforms never clean
    src_swap = _base_extracted_source()
    src_swap["cells"][0] = _mk_cell("cell-h1", "tbl-1", 0, 0, span_start=10, span_end=20, coord_text="R0C0", raw_value="Item", role="total")
    assert tse.evaluate_tiny_specialist_extractor(**src_swap)["verdict"] == tse.VERDICT_BLOCKED

    src_neg = _base_extracted_source()
    src_neg["fields"][0] = _mk_field(eval_val="-125")
    assert tse.evaluate_tiny_specialist_extractor(**src_neg)["verdict"] == tse.VERDICT_BLOCKED

    src_drop = _base_extracted_source()
    src_drop["tables"][0] = _mk_table(status="dropped")
    assert tse.evaluate_tiny_specialist_extractor(**src_drop)["verdict"] == tse.VERDICT_BLOCKED

    # Held-out polarity hedging/minimizing synonyms -> UNKNOWN_POLARITY (never clean)
    for hedge in ("effectively_extracted", "near_complete", "mostly_provenanced", "quasi_clean", "almost_verified"):
        src_p = _base_extracted_source()
        src_p["declared_label"] = hedge
        rep_p = tse.evaluate_tiny_specialist_extractor(**src_p)
        assert rep_p["verdict"] == tse.VERDICT_UNKNOWN_POLARITY, hedge

    # Record binding: encoded declared_label, secret-shaped, and home-path labels demote without crashing
    src_enc = _base_extracted_source()
    src_enc["cells"][0] = _mk_cell("cell-h1", "tbl-1", 0, 0, span_start=10, span_end=20, coord_text="R0C0", raw_value="Item", role="header", hkey="Item", ccol_id="col-item", label="extracted%5Fverified")
    assert tse.evaluate_tiny_specialist_extractor(**src_enc)["verdict"] != tse.VERDICT_EXTRACTED

    for bad_lbl in ("sk-1234567890abcdefghijklmnop", "/home/alice/table.pdf", "C:\\Users\\bob\\doc.pdf"):
        src_sl = _base_extracted_source()
        src_sl["fields"][0] = _mk_field(label=bad_lbl)
        rep_sl = tse.evaluate_tiny_specialist_extractor(**src_sl)
        assert rep_sl["verdict"] == tse.VERDICT_BLOCKED
        assert rep_sl["counts"]["secret_redactions_count"] >= 1


def test_negative_matrix_empty_types_policy_replay_and_forgery() -> None:
    # Empty / zero cells under whole-doc scope synonyms -> UNKNOWN (never vacuously extracted)
    for syn in ("whole_document", "full_doc", "entire_document", "all_tables", "wholeDocScope"):
        src_z = _base_extracted_source()
        src_z["tables"] = []
        src_z["cells"] = []
        src_z["fields"] = []
        src_z["provenance"] = []
        src_z["accounting"] = []
        src_z["benchmarks"] = []
        src_z["declared_scope"] = syn
        src_z["declared_mode"] = None
        src_z["declared_label"] = None
        _re_inv(src_z, scope=syn)
        assert tse.evaluate_tiny_specialist_extractor(**src_z)["verdict"] == tse.VERDICT_UNKNOWN, syn

    # Type coercion: string-bool, bool-as-int, float, NaN, Inf, huge int 10**400
    for bad_val in ("false", "true", 1.5, float("nan"), float("inf"), 10**400):
        src_t = _base_extracted_source()
        src_t["policy"] = {"schema": tse.POLICY_SCHEMA, "max_items": bad_val}
        with pytest.raises(tse.TinySpecialistExtractorFailure):
            tse.evaluate_tiny_specialist_extractor(**src_t)
    src_bi = _base_extracted_source()
    src_bi["policy"] = {"schema": tse.POLICY_SCHEMA, "max_items": True}
    with pytest.raises(tse.TinySpecialistExtractorFailure):
        tse.evaluate_tiny_specialist_extractor(**src_bi)

    # Policy floor weakening & unknown key
    for weak in (
        {"min_accuracy_lower_num": 5, "min_accuracy_lower_den": 10},
        {"allow_llm_as_specialist": True},
        {"allow_self_labelled_benchmark": True},
        {"require_cell_provenance": False},
        {"trust_model": True},
    ):
        src_w = _base_extracted_source()
        src_w["policy"] = {"schema": tse.POLICY_SCHEMA, **weak}
        with pytest.raises(tse.TinySpecialistExtractorFailure):
            tse.evaluate_tiny_specialist_extractor(**src_w)

    # Stale prior doc / cross-fleet / cross-surface / cross-session / ancient timestamp -> BLOCKED
    for mod in (
        {"doc_id": "doc-old"},
        {"doc_dig": DIG_DOC_OLD},
        {"fleet_id": "fleet-b"},
        {"run_dig": DIG_RUN_OLD},
        {"rec_at": "2020-01-01T00:00:00Z"},
    ):
        src_st = _base_extracted_source()
        src_st["fields"][0] = _mk_field(**mod)
        assert tse.evaluate_tiny_specialist_extractor(**src_st)["verdict"] == tse.VERDICT_BLOCKED, mod

    # Contradictory classifications for the same cell coordinate -> BLOCKED
    src_cc = _base_extracted_source()
    src_cc["cells"].append(_mk_cell("cell-d1-dup", "tbl-1", 1, 1, span_start=50, span_end=60, raw_value="999", role="total"))
    _re_inv(src_cc)
    rep_cc = tse.evaluate_tiny_specialist_extractor(**src_cc)
    assert rep_cc["verdict"] == tse.VERDICT_BLOCKED
    assert any("contradictory_cell_classifications" in r for r in rep_cc["contradictions"])

    # Forged / re-sealed verdict flip & missing seal rejected on every surface
    src_mp = _base_extracted_source()
    src_mp["declared_label"] = None
    src_mp["fields"][0] = _mk_field(pid=None)
    src_mp["provenance"] = []
    _re_inv(src_mp)
    rep_mp = tse.evaluate_tiny_specialist_extractor(**src_mp)
    forged = copy.deepcopy(rep_mp)
    forged["verdict"] = tse.VERDICT_EXTRACTED
    forged["extraction_phase"] = "reconciled"
    forged["reasons"] = []
    forged["report_seal"] = tse.compute_report_seal(forged)
    for fn in (tse.export_tse_kg_triples, tse.project_to_portal_hub, tse.project_to_model_gateway, tse.project_to_policy_compile):
        with pytest.raises(tse.TinySpecialistExtractorFailure):
            fn(forged)
        noseal = dict(rep_mp)
        noseal.pop("report_seal")
        with pytest.raises(tse.TinySpecialistExtractorFailure):
            fn(noseal)

    # absence_claimable tampering rejected on verify/export
    tampered_abs = copy.deepcopy(rep_mp)
    tampered_abs["absence_claimable"] = True
    tampered_abs["report_seal"] = tse.compute_report_seal(tampered_abs)
    with pytest.raises(tse.TinySpecialistExtractorFailure):
        tse.export_tse_kg_triples(tampered_abs)


def test_alias_headers_boundary_at_floor_cross_surface_and_label_trust() -> None:
    # Header key alias variants bound to same column and col_idx dedupe cleanly (or stay consistent)
    src_alias = _base_extracted_source()
    src_alias["cells"].append(
        _mk_cell("cell-h2-alias", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Amount", role="header", hkey="Amt", ccol_id="col-amt")
    )
    src_alias["tables"][0] = _mk_table(
        ecids=["cell-h1", "cell-h2", "cell-h2-alias", "cell-d1", "cell-t1"],
        decl_cell_cnt=5,
    )
    _re_inv(src_alias)
    rep_alias = tse.evaluate_tiny_specialist_extractor(**src_alias)
    assert rep_alias["verdict"] == tse.VERDICT_EXTRACTED

    # Contradictory header alias duplicate across different columns without disambiguation -> BLOCKED
    src_bad_alias = _base_extracted_source()
    src_bad_alias["cells"][0] = _mk_cell("cell-h1", "tbl-1", 0, 0, span_start=10, span_end=20, coord_text="R0C0", raw_value="Item", role="header", hkey="Item", ccol_id="col-amt")
    rep_ba = tse.evaluate_tiny_specialist_extractor(**src_bad_alias)
    assert rep_ba["verdict"] == tse.VERDICT_BLOCKED
    assert any("contradictory_header_alias_duplicate" in r for r in rep_ba["role_violations"])

    # Boundary-at-floor benchmark (lower bound exactly 8/10) still EXTRACTED
    src_bnd = _base_extracted_source()
    src_bnd["benchmarks"] = [
        _mk_bm("bm-all", role="all", corr=85, tot=100, il_num=8, il_den=10, iu_num=9, iu_den=10, ca_num=85, ca_den=100),
    ]
    _re_inv(src_bnd)
    assert tse.evaluate_tiny_specialist_extractor(**src_bnd)["verdict"] == tse.VERDICT_EXTRACTED

    # Cross-surface replay (portal_hub run receiving model_gateway field) -> BLOCKED
    src_cs = _base_extracted_source()
    src_cs["surface"] = "portal_hub"
    src_cs["fields"][0] = _mk_field(surface="model_gateway")
    assert tse.evaluate_tiny_specialist_extractor(**src_cs)["verdict"] == tse.VERDICT_BLOCKED

    # Unclassified cell -> never EXTRACTED (UNKNOWN)
    src_unc = _base_extracted_source()
    src_unc["declared_label"] = None
    src_unc["cells"][2] = _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="125", role="data", hkey="Amount", ccol_id="col-amt", classified=False)
    rep_unc = tse.evaluate_tiny_specialist_extractor(**src_unc)
    assert rep_unc["verdict"] == tse.VERDICT_UNKNOWN
    assert rep_unc["counts"]["cells_unclassified"] == 1

    # Label trust: favourable label / claimed_whole_document_extracted=True against incomplete shape -> BLOCKED
    src_lie = _base_extracted_source()
    src_lie["fields"][0] = _mk_field(pid=None)
    src_lie["provenance"] = []
    _re_inv(src_lie, scope="whole_document", claimed_whole=True)
    assert tse.evaluate_tiny_specialist_extractor(**src_lie)["verdict"] == tse.VERDICT_BLOCKED

    # Completely empty / no-arg call -> UNKNOWN (never crash, never clean)
    rep_empty = tse.evaluate_tiny_specialist_extractor()
    assert rep_empty["verdict"] == tse.VERDICT_UNKNOWN
    assert rep_empty["absence_claimable"] is False


def test_completion_residuals_1_to_8() -> None:
    # 1) Total-cell sum unbound: mismatch, unparseable, missing denominator, grand total vs subset, credits
    src_tbad = _base_extracted_source()
    src_tbad["cells"][3] = _mk_cell("cell-t1", "tbl-1", 2, 0, span_start=80, span_end=95, coord_text="R2C0", raw_value="Total 999", role="total", is_sum=True)
    rep_tbad = tse.evaluate_tiny_specialist_extractor(**src_tbad)
    assert rep_tbad["verdict"] == tse.VERDICT_BLOCKED
    assert any("total_cell_sum_mismatch" in r for r in rep_tbad["role_violations"])

    src_tunp = _base_extracted_source()
    src_tunp["cells"][3] = _mk_cell("cell-t1", "tbl-1", 2, 0, span_start=80, span_end=95, coord_text="R2C0", raw_value="Total N/A", role="total", is_sum=True)
    assert tse.evaluate_tiny_specialist_extractor(**src_tunp)["verdict"] == tse.VERDICT_BLOCKED

    src_tnod = _base_extracted_source()
    src_tnod["declared_label"] = None
    src_tnod["cells"][3] = _mk_cell("cell-t1", "tbl-1", 2, 0, span_start=80, span_end=95, coord_text="R2C0", raw_value="Total 125", role="total", ccol_id="col-missing", is_sum=True)
    assert tse.evaluate_tiny_specialist_extractor(**src_tnod)["verdict"] != tse.VERDICT_EXTRACTED

    # Benign negative/credit row total reconciles cleanly
    src_cred = _base_extracted_source()
    src_cred["tables"][0] = _mk_table(row_cnt=4, col_cnt=2, ecids=["cell-h1", "cell-h2", "cell-d1", "cell-d2", "cell-t1"], efids=["fld-1", "fld-2"], decl_cell_cnt=5)
    src_cred["cells"] = [
        _mk_cell("cell-h1", "tbl-1", 0, 0, span_start=10, span_end=20, coord_text="R0C0", raw_value="Item", role="header", hkey="Item", ccol_id="col-item"),
        _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Amount", role="header", hkey="Amount", ccol_id="col-amt"),
        _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="125", role="data", hkey="Amount", ccol_id="col-amt"),
        _mk_cell("cell-d2", "tbl-1", 2, 1, span_start=61, span_end=70, coord_text="R2C1", raw_value="(25)", role="data", hkey="Amount", ccol_id="col-amt"),
        _mk_cell("cell-t1", "tbl-1", 3, 0, span_start=80, span_end=95, coord_text="R3C0", raw_value="Total 100", role="total", is_sum=True),
    ]
    src_cred["fields"].append(_mk_field("fld-2", rec_idx=1, eval_val="(25)", pid="prv-2", scid="cell-d2"))
    src_cred["provenance"].append(_mk_prov("prv-2", "fld-2", "tbl-1", "cell-d2", row_idx=2, col_idx=1, span_start=61, span_end=70, coord_text="R2C1", bval="(25)"))
    _re_inv(src_cred)
    assert tse.evaluate_tiny_specialist_extractor(**src_cred)["verdict"] == tse.VERDICT_EXTRACTED

    # 2) Specialist model size unbound: 10GB, just over ceiling, missing size, widened policy ceiling
    for bad_sz in (10_000_000_000, 1_048_577, None):
        src_sz = _base_extracted_source()
        src_sz["accounting"][0] = _mk_acc(msz=bad_sz)
        assert tse.evaluate_tiny_specialist_extractor(**src_sz)["verdict"] == tse.VERDICT_BLOCKED, bad_sz
    src_wpol = _base_extracted_source()
    src_wpol["policy"] = {"schema": tse.POLICY_SCHEMA, "max_specialist_model_size_bytes": 10_000_000_000}
    with pytest.raises(tse.TinySpecialistExtractorFailure):
        tse.evaluate_tiny_specialist_extractor(**src_wpol)
    # Boundary at ceiling still passes
    src_oksz = _base_extracted_source()
    src_oksz["accounting"][0] = _mk_acc(msz=1_048_576)
    assert tse.evaluate_tiny_specialist_extractor(**src_oksz)["verdict"] == tse.VERDICT_EXTRACTED

    # 3) Field header key vs canonical column mismatch
    src_hk = _base_extracted_source()
    src_hk["fields"][0] = _mk_field(hkey="Item", ccol_id="col-amt")
    rep_hk = tse.evaluate_tiny_specialist_extractor(**src_hk)
    assert rep_hk["verdict"] == tse.VERDICT_BLOCKED
    assert any("field_header_key_contradicts_canonical_column" in r or "field_header_alias_resolves_different_column" in r for r in rep_hk["role_violations"])

    # 4) Table geometry unreconciled: 99x99 sparse/dense, un-declared sparse interior gap
    src_g99 = _base_extracted_source()
    src_g99["tables"][0] = _mk_table(row_cnt=99, col_cnt=99, declared_sparse=True)
    assert tse.evaluate_tiny_specialist_extractor(**src_g99)["verdict"] == tse.VERDICT_BLOCKED
    src_gnos = _base_extracted_source()
    src_gnos["tables"][0] = _mk_table(row_cnt=3, col_cnt=2, declared_sparse=False)
    assert tse.evaluate_tiny_specialist_extractor(**src_gnos)["verdict"] == tse.VERDICT_BLOCKED

    # 5) Field record_idx unbound & duplicate record slot
    src_ri = _base_extracted_source()
    src_ri["fields"][0] = _mk_field(rec_idx=99)
    rep_ri = tse.evaluate_tiny_specialist_extractor(**src_ri)
    assert rep_ri["verdict"] == tse.VERDICT_BLOCKED
    assert any("field_record_idx_unbound" in r for r in rep_ri["provenance_violations"])
    src_rc = _base_extracted_source()
    src_rc["tables"][0] = _mk_table(decl_rec_cnt=5)
    assert tse.evaluate_tiny_specialist_extractor(**src_rc)["verdict"] == tse.VERDICT_BLOCKED

    # 6) Cell normalized_value mismatch / undeclared normalization
    src_cn = _base_extracted_source()
    src_cn["cells"][2] = _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="125", norm_value="999", nrule="none", role="data", hkey="Amount", ccol_id="col-amt")
    rep_cn = tse.evaluate_tiny_specialist_extractor(**src_cn)
    assert rep_cn["verdict"] == tse.VERDICT_BLOCKED
    assert any("cell_undeclared_normalization" in r for r in rep_cn["provenance_violations"])

    src_cnd = _base_extracted_source()
    src_cnd["cells"][2] = _mk_cell("cell-d1", "tbl-1", 1, 1, span_start=50, span_end=60, coord_text="R1C1", raw_value="$125", norm_value="999", nrule="currency_strip", role="data", hkey="Amount", ccol_id="col-amt")
    src_cnd["fields"][0] = _mk_field(eval_val="125", nrule="currency_strip")
    src_cnd["provenance"][0] = _mk_prov(bval="$125")
    assert tse.evaluate_tiny_specialist_extractor(**src_cnd)["verdict"] == tse.VERDICT_BLOCKED

    # 7) Accounting model_id mismatch (even with same digest!)
    src_mid = _base_extracted_source()
    src_mid["accounting"][0] = _mk_acc(model_id="other-model-99", model_dig=DIG_SPEC)
    rep_mid = tse.evaluate_tiny_specialist_extractor(**src_mid)
    assert rep_mid["verdict"] == tse.VERDICT_BLOCKED
    assert any("specialist_model_id_mismatch" in r for r in rep_mid["accounting_violations"])

    # 8) Cost ceiling: absent ceiling, cost over ceiling, ceiling declared after extraction, widened policy ceiling
    src_nc = _base_extracted_source()
    src_nc["declared_label"] = None
    src_nc["accounting"][0] = _mk_acc(cost=5, cost_ceil=None)
    assert tse.evaluate_tiny_specialist_extractor(**src_nc)["verdict"] != tse.VERDICT_EXTRACTED

    src_oc = _base_extracted_source()
    src_oc["accounting"][0] = _mk_acc(cost=51, cost_ceil=50)
    assert tse.evaluate_tiny_specialist_extractor(**src_oc)["verdict"] == tse.VERDICT_BLOCKED

    src_lc = _base_extracted_source()
    src_lc["accounting"][0] = _mk_acc(cost=5, cost_ceil=50, cost_ceil_at="2026-12-31T11:30:00Z")
    assert tse.evaluate_tiny_specialist_extractor(**src_lc)["verdict"] == tse.VERDICT_BLOCKED

    src_wc = _base_extracted_source()
    src_wc["policy"] = {"schema": tse.POLICY_SCHEMA, "max_specialist_cost_microunits": 99999}
    with pytest.raises(tse.TinySpecialistExtractorFailure):
        tse.evaluate_tiny_specialist_extractor(**src_wc)


def test_fold2_header_raw_value_and_cost_ceiling_declared_at() -> None:
    # 1) Header-cell raw_value unbound (third leg of three-way binding)
    # 1a. Mismatched raw_value ('Quantity') with key='Amount', col='col-amt' -> BLOCKED
    src_hrv = _base_extracted_source()
    src_hrv["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Quantity", role="header", hkey="Amount", ccol_id="col-amt")
    rep_hrv = tse.evaluate_tiny_specialist_extractor(**src_hrv)
    assert rep_hrv["verdict"] == tse.VERDICT_BLOCKED
    assert any("header_cell_raw_value_mismatch_key" in r for r in rep_hrv["role_violations"])

    # 1b. Empty / whitespace-only raw_value -> BLOCKED
    for empty_rv in ("", "   "):
        src_emp = _base_extracted_source()
        src_emp["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value=empty_rv, role="header", hkey="Amount", ccol_id="col-amt")
        rep_emp = tse.evaluate_tiny_specialist_extractor(**src_emp)
        assert rep_emp["verdict"] == tse.VERDICT_BLOCKED
        assert any("header_cell_empty_raw_value" in r for r in rep_emp["role_violations"])

    # 1c. Encoded raw_value (base64 / URL / letter-spaced) -> BLOCKED
    for enc_rv in ("UXVhbnRpdHk=", "Quantity%20", "A m o u n t"):
        src_enc = _base_extracted_source()
        src_enc["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value=enc_rv, role="header", hkey="Amount", ccol_id="col-amt")
        rep_enc = tse.evaluate_tiny_specialist_extractor(**src_enc)
        assert rep_enc["verdict"] == tse.VERDICT_BLOCKED, enc_rv

    # 1d. Case/padding mismatch without declared normalization -> BLOCKED; with declared casefold_ws -> EXTRACTED
    src_pad = _base_extracted_source()
    src_pad["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value=" amount ", role="header", hkey="Amount", ccol_id="col-amt", nrule="none")
    assert tse.evaluate_tiny_specialist_extractor(**src_pad)["verdict"] == tse.VERDICT_BLOCKED

    src_pad_ok = _base_extracted_source()
    src_pad_ok["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value=" amount ", role="header", hkey="Amount", ccol_id="col-amt", nrule="casefold_ws")
    assert tse.evaluate_tiny_specialist_extractor(**src_pad_ok)["verdict"] == tse.VERDICT_EXTRACTED

    # 1e. Missing header cell / section cell presented as column header -> BLOCKED
    src_sec = _base_extracted_source()
    src_sec["cells"][1] = _mk_cell("cell-h2", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Amount", role="section", hkey="Amount", ccol_id="col-amt")
    rep_sec = tse.evaluate_tiny_specialist_extractor(**src_sec)
    assert rep_sec["verdict"] == tse.VERDICT_BLOCKED
    assert any("field_missing_bound_header_cell" in r for r in rep_sec["role_violations"])

    # 1f. Duplicate header cells for one column with contradictory raw values -> BLOCKED
    src_dupr = _base_extracted_source()
    src_dupr["cells"].append(_mk_cell("cell-h2-bad", "tbl-1", 0, 1, span_start=21, span_end=30, coord_text="R0C1", raw_value="Quantity", role="header", hkey="Amount", ccol_id="col-amt"))
    src_dupr["tables"][0] = _mk_table(ecids=["cell-h1", "cell-h2", "cell-h2-bad", "cell-d1", "cell-t1"], decl_cell_cnt=5)
    _re_inv(src_dupr)
    rep_dupr = tse.evaluate_tiny_specialist_extractor(**src_dupr)
    assert rep_dupr["verdict"] == tse.VERDICT_BLOCKED
    assert any("contradictory_header_raw_values" in r for r in rep_dupr["role_violations"])

    # 2) Cost-ceiling declaration time absent / ambiguous / post-hoc / widened / wrong-type
    # 2a. Absent timestamp beside specialist-cost claim -> UNKNOWN (never extracted_verified)
    src_nt = _base_extracted_source()
    src_nt["declared_label"] = None
    src_nt["declared_mode"] = None
    src_nt["accounting"][0] = _mk_acc(cost=5, cost_ceil=50, cost_ceil_at=None)
    rep_nt = tse.evaluate_tiny_specialist_extractor(**src_nt)
    assert rep_nt["verdict"] == tse.VERDICT_UNKNOWN
    assert any("specialist_missing_cost_ceiling_declared_at" in r for r in rep_nt["reasons"])

    # 2b. Declaration time equal to extraction end -> UNKNOWN (never assumed pre-declared)
    src_eq = _base_extracted_source()
    src_eq["declared_label"] = None
    src_eq["declared_mode"] = None
    src_eq["accounting"][0] = _mk_acc(cost=5, cost_ceil=50, cost_ceil_at=T_REC)
    rep_eq = tse.evaluate_tiny_specialist_extractor(**src_eq)
    assert rep_eq["verdict"] == tse.VERDICT_UNKNOWN
    assert any("specialist_cost_ceiling_declared_at_extraction_end" in r for r in rep_eq["reasons"])

    # 2c. Declaration time after extraction end / after table -> BLOCKED
    src_after = _base_extracted_source()
    src_after["accounting"][0] = _mk_acc(cost=5, cost_ceil=50, cost_ceil_at="2026-12-31T11:30:00Z")
    assert tse.evaluate_tiny_specialist_extractor(**src_after)["verdict"] == tse.VERDICT_BLOCKED

    # 2d. Wrong-type / epoch / non-UTC offset timestamp -> raises TinySpecialistExtractorFailure
    for bad_ts in (1735639200, "2026-12-31T10:00:00+05:00", "not-a-timestamp", True):
        src_bt = _base_extracted_source()
        src_bt["accounting"][0] = _mk_acc(cost=5, cost_ceil=50, cost_ceil_at=bad_ts)  # type: ignore[arg-type]
        with pytest.raises(tse.TinySpecialistExtractorFailure):
            tse.evaluate_tiny_specialist_extractor(**src_bt)

    # 2e. Equivalent UTC encoding (+00:00 vs Z) preserves verdict & count
    src_eq_fmt = _base_extracted_source()
    src_eq_fmt["accounting"][0] = _mk_acc(cost=5, cost_ceil=50, cost_ceil_at="2026-12-31T10:00:00+00:00")
    assert tse.evaluate_tiny_specialist_extractor(**src_eq_fmt)["verdict"] == tse.VERDICT_EXTRACTED

    # 2f. Duplicate accounting ceiling records with pre- and post-declaration widened ceiling -> BLOCKED
    src_wdup = _base_extracted_source()
    src_wdup["accounting"].append(_mk_acc("acc-1-wide", "tbl-1", cost=5, cost_ceil=90, cost_ceil_at="2026-12-31T10:30:00Z"))
    _re_inv(src_wdup)
    rep_wdup = tse.evaluate_tiny_specialist_extractor(**src_wdup)
    assert rep_wdup["verdict"] == tse.VERDICT_BLOCKED
    assert any("cost_ceiling_widened_post_hoc" in r for r in rep_wdup["accounting_violations"])
    assert any("contradictory_cost_ceiling_records" in r for r in rep_wdup["contradictions"])

    # 2g. Honest non-specialist/mixed extraction without ceiling still passes as mixed_extraction
    src_mix = _base_extracted_source()
    src_mix["declared_label"] = None
    src_mix["declared_mode"] = "mixed"
    src_mix["tables"].append(_mk_table("tbl-2", row_cnt=2, col_cnt=1, declared_sparse=False, ecids=["cell-t2-h", "cell-t2-d"], efids=[], eaid="acc-2", decl_cell_cnt=2))
    src_mix["cells"].extend([
        _mk_cell("cell-t2-h", "tbl-2", 0, 0, span_start=100, span_end=110, raw_value="Note", role="header", hkey="Note", model_dig=DIG_OTHER),
        _mk_cell("cell-t2-d", "tbl-2", 1, 0, span_start=111, span_end=120, raw_value="ok", role="data", model_dig=DIG_OTHER),
    ])
    src_mix["accounting"].append(_mk_acc("acc-2", "tbl-2", ekind="llm_fallback", cekind="llm_fallback", model_id="llm-fb-1", model_dig=DIG_OTHER, llm_fb=True, toks=50, cost_ceil=None, cost_ceil_at=None))
    _re_inv(src_mix)
    rep_mix = tse.evaluate_tiny_specialist_extractor(**src_mix)
    assert rep_mix["verdict"] == tse.VERDICT_MIXED
    assert rep_mix["derived_mode"] == "mixed"


# ---------------------------------------------------------------------------
# Item 0.1: comma grouping + Subtotal label binding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_raw",
    [
        "Total 12,5",
        "Total 1,2,5",
        "Total 125,",
        "Total,125",
        "Total 12\u200b,5",
        "Total 12\uff0c5",
        "Total\uff0c125",
        "Total\u00a012,5",
        "12,5",
        "1,2,5",
        "125,",
        ",125",
        "1,,250",
        "1250,00",
        "Subtotal 125",
        "Sub\u200btotal 125",
        "SUB\u00a0TOTAL: 125",
        "Ｓｕｂｔｏｔａｌ 125",
    ],
)
def test_parse_decimal_rejects_bad_comma_grouping_and_subtotal(bad_raw: str) -> None:
    assert tse._parse_decimal_value(bad_raw, strip_summary_prefix=True) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,250", "1250"),
        ("$1,250.50", "1250.50"),
        ("(1,250)", "-1250"),
        ("125", "125"),
        ("Total: $1,250.50", "1250.50"),
        ("Grand Total 1,250", "1250"),
    ],
)
def test_parse_decimal_accepts_benign_grouped_and_plain(raw: str, expected: str) -> None:
    from decimal import Decimal

    assert tse._parse_decimal_value(raw, strip_summary_prefix=True) == Decimal(expected)


def test_total_role_bad_grouping_and_subtotal_never_verified() -> None:
    # Bad grouping on total cell -> role_contradicted, never extracted_verified
    for bad_total in ("Total 12,5", "Total 1,2,5", "Total 125,", "Total,125"):
        src = _base_extracted_source()
        for c in src["cells"]:
            if c["cell_id"] == "cell-t1":
                c["raw_value"] = bad_total
                c["cell_seal"] = tse.compute_cell_seal(c)
        _re_inv(src)
        rep = tse.evaluate_tiny_specialist_extractor(**src)
        assert rep["verdict"] != tse.VERDICT_EXTRACTED, (bad_total, rep["verdict"])
        assert rep["cell_denominator"]["role_contradicted"] >= 1, bad_total

    # Bad grouping on data cell with currency_strip -> must NOT strip commas before validation
    src_d = _base_extracted_source()
    for c in src_d["cells"]:
        if c["cell_id"] == "cell-d1":
            c["raw_value"] = "12,5"
            c["normalization_rule"] = "currency_strip"
            c["cell_seal"] = tse.compute_cell_seal(c)
    _re_inv(src_d)
    rep_d = tse.evaluate_tiny_specialist_extractor(**src_d)
    assert rep_d["verdict"] != tse.VERDICT_EXTRACTED
    assert any("total_cell_unparseable_data_cell" in v for v in rep_d["role_violations"])

    # Subtotal label on total-role cell -> unknown, never reconciled against data sum
    src_sub = _base_extracted_source()
    for c in src_sub["cells"]:
        if c["cell_id"] == "cell-t1":
            c["raw_value"] = "Subtotal 125"
            c["cell_seal"] = tse.compute_cell_seal(c)
    _re_inv(src_sub)
    rep_sub = tse.evaluate_tiny_specialist_extractor(**src_sub)
    assert rep_sub["verdict"] != tse.VERDICT_EXTRACTED
    assert rep_sub["cell_denominator"]["unknown"] >= 1
    assert any("total_cell_non_final_label" in r for r in rep_sub["reasons"])


# ---------------------------------------------------------------------------
# Kilo #2 Item 0.2: invisible/zero-width/fullwidth inside numbers fail closed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_num",
    [
        "1\u200b,250",
        "1\u200c250",
        "1\u200d250",
        "\ufeff125",
        "125\ufeff",
        "\u200b125",
        "125\u200b",
        "1\u00a0250",
        "1\u202f250",
        "1\u00ad250",
        "１２５",
        "１,２５０",
        "1\uff0c250",
        "1２5",
        "Total 1\u200b,250",
        "Total \uff11\uff12\uff15",
        "Total \u200b125",
    ],
)
def test_parse_decimal_rejects_invisible_and_fullwidth_inside_numbers(bad_num: str) -> None:
    assert tse._parse_decimal_value(bad_num, strip_summary_prefix=True) is None
    assert tse._parse_decimal_value(bad_num, strip_summary_prefix=False) is None
