"""Tests for Trend3 #2 cited context compiler & supersession core."""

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

from _compose import cited_context_compiler as ccc  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_REC = "2026-12-30T11:50:00Z"

SRC_TEXT_A = "Case-A uses bounded tokens. Case-A retains prior facts."
SPAN_A1 = "Case-A uses bounded tokens."
SPAN_A2 = "Case-A retains prior facts."
SRC_TEXT_B = "Subject-1 keeps audit history immutable."
SPAN_B1 = "Subject-1 keeps audit history immutable."

DIG_SRC_A_V2 = ccc.compute_digest("source-a-v2")
DIG_SRC_A_V1 = ccc.compute_digest("source-a-v1")
DIG_SRC_B_V1 = ccc.compute_digest("source-b-v1")
DIG_PACK_V2 = ccc.compute_digest("pack-v2")
DIG_PACK_V1 = ccc.compute_digest("pack-v1")
DIG_FACT_1 = ccc.compute_digest("fact-1-v1")
DIG_FACT_2 = ccc.compute_digest("fact-2-v2")


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_source(
    sid: str,
    *,
    kind: str = "document",
    ver: str = "2.0",
    dig: str | None = DIG_SRC_A_V2,
    text: str | None = SRC_TEXT_A,
    is_superseded: bool = False,
    perm: str | None = "visible",
    allowed_principals: list[str] | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ccc.SOURCE_SCHEMA,
            "source_id": sid,
            "source_kind": kind,
            "source_version": ver,
            "source_digest": dig,
            "source_text": text,
            "is_superseded": is_superseded,
            "permission_state": perm,
            "allowed_principals": allowed_principals,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ccc.compute_source_seal,
        "source_seal",
    )


def _mk_fact(
    fid: str,
    sid: str,
    *,
    kind: str = "claim",
    tokens: int = 50,
    claimed_state: str = "included",
    pres_cur: bool = True,
    principal_id: str | None = "principal-a",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ccc.FACT_SCHEMA,
            "fact_id": fid,
            "fact_kind": kind,
            "source_id": sid,
            "token_count": tokens,
            "claimed_state": claimed_state,
            "presented_as_current": pres_cur,
            "principal_id": principal_id,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ccc.compute_fact_seal,
        "fact_seal",
    )


def _mk_cit(
    cid: str,
    fid: str,
    sid: str,
    *,
    ver: str = "2.0",
    dig: str | None = DIG_SRC_A_V2,
    kind: str = "sentence_span",
    span_start: int | None = 0,
    span_end: int | None = len(SPAN_A1),
    span_spec: str | None = None,
    quoted: str | None = SPAN_A1,
    pres_cur: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ccc.CITATION_SCHEMA,
            "citation_id": cid,
            "fact_id": fid,
            "source_id": sid,
            "source_version": ver,
            "source_digest": dig,
            "citation_kind": kind,
            "span_start": span_start,
            "span_end": span_end,
            "span_spec": span_spec,
            "quoted_text": quoted,
            "presented_as_current": pres_cur,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ccc.compute_citation_seal,
        "citation_seal",
    )


def _mk_sup(
    sup_id: str,
    pred_id: str,
    succ_id: str,
    *,
    kind: str = "supersedes",
    pred_ver: str | None = "1.0",
    succ_ver: str | None = "2.0",
    pred_dig: str | None = DIG_FACT_1,
    succ_dig: str | None = DIG_FACT_2,
    reconciled: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ccc.SUPERSESSION_SCHEMA,
            "supersession_id": sup_id,
            "supersession_kind": kind,
            "predecessor_fact_id": pred_id,
            "successor_fact_id": succ_id,
            "predecessor_version": pred_ver,
            "successor_version": succ_ver,
            "predecessor_digest": pred_dig,
            "successor_digest": succ_dig,
            "reconciled": reconciled,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ccc.compute_supersession_seal,
        "supersession_seal",
    )


def _mk_write(
    wid: str,
    *,
    kind: str = "append_fact",
    target_src: str | None = "src-a",
    base_pack_ver: str | None = "2.0",
    base_pack_dig: str | None = DIG_PACK_V2,
    base_src_ver: str | None = "2.0",
    base_src_dig: str | None = DIG_SRC_A_V2,
    claimed_fresh: bool = True,
    claimed_accepted: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ccc.WRITE_OP_SCHEMA,
            "write_id": wid,
            "write_kind": kind,
            "target_source_id": target_src,
            "base_pack_version": base_pack_ver,
            "base_pack_digest": base_pack_dig,
            "base_source_version": base_src_ver,
            "base_source_digest": base_src_dig,
            "claimed_fresh": claimed_fresh,
            "claimed_accepted": claimed_accepted,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ccc.compute_write_op_seal,
        "write_seal",
    )


def _mk_inv(
    sources: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    citations: list[dict[str, Any]],
    supersessions: list[dict[str, Any]],
    write_ops: list[dict[str, Any]],
    *,
    scope: str = "whole_pack",
    claimed_tokens: int | None = None,
    claimed_cit_count: int | None = None,
    claimed_chain_len: int | None = None,
    claimed_terminal: str | None = None,
    pack_ver: str = "2.0",
    pack_dig: str | None = DIG_PACK_V2,
) -> dict[str, Any]:
    sids = [x["source_id"] for x in sources]
    fids = [x["fact_id"] for x in facts]
    cids = [x["citation_id"] for x in citations]
    spids = [x["supersession_id"] for x in supersessions]
    wids = [x["write_id"] for x in write_ops]
    return _seal(
        {
            "schema": ccc.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_source_ids": sids,
            "declared_source_count": len(sids),
            "declared_fact_ids": fids,
            "declared_fact_count": len(fids),
            "declared_citation_ids": cids,
            "declared_citation_count": len(cids),
            "declared_supersession_ids": spids,
            "declared_supersession_count": len(spids),
            "declared_write_ids": wids,
            "declared_write_count": len(wids),
            "claimed_included_tokens": claimed_tokens,
            "claimed_citation_count": claimed_cit_count,
            "claimed_chain_length": claimed_chain_len,
            "claimed_terminal_fact_id": claimed_terminal,
            "pack_version": pack_ver,
            "pack_digest": pack_dig,
        },
        ccc.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any], **kw: Any) -> None:
    src["inventory"] = _mk_inv(
        src["sources"],
        src["facts"],
        src["citations"],
        src["supersessions"],
        src["write_ops"],
        scope=kw.pop("scope", src["declared_scope"]),
        **kw,
    )


def _base_complete_source() -> dict[str, Any]:
    sources = [
        _mk_source("src-a", ver="2.0", dig=DIG_SRC_A_V2, text=SRC_TEXT_A, perm="visible", allowed_principals=["principal-a"]),
    ]
    facts = [
        _mk_fact("fact-1", "src-a", tokens=40, claimed_state="superseded", pres_cur=False),
        _mk_fact("fact-2", "src-a", tokens=60, claimed_state="included", pres_cur=True),
    ]
    citations = [
        _mk_cit("cit-2", "fact-2", "src-a", ver="2.0", dig=DIG_SRC_A_V2, span_start=0, span_end=len(SPAN_A1), quoted=SPAN_A1),
    ]
    supersessions = [
        _mk_sup("sup-1", "fact-1", "fact-2"),
    ]
    write_ops = [
        _mk_write("wrt-1", claimed_fresh=True, claimed_accepted=True),
        _mk_write(
            "wrt-2",
            kind="update_fact",
            base_pack_ver="2.0",
            base_pack_dig=DIG_PACK_V1,
            base_src_ver="2.0",
            base_src_dig=DIG_SRC_A_V1,
            claimed_fresh=False,
            claimed_accepted=False,
        ),
    ]
    inv = _mk_inv(
        sources,
        facts,
        citations,
        supersessions,
        write_ops,
        claimed_tokens=60,
        claimed_cit_count=1,
        claimed_chain_len=1,
        claimed_terminal="fact-2",
    )
    return {
        "compile_run_id": "ccc-case-complete",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "ccc-hub-a",
        "viewer_principal_id": "principal-a",
        "as_of_utc": AS_OF,
        "pack_version": "2.0",
        "pack_digest": DIG_PACK_V2,
        "inventory": inv,
        "sources": sources,
        "facts": facts,
        "citations": citations,
        "supersessions": supersessions,
        "write_ops": write_ops,
        "declared_scope": "whole_pack",
        "declared_label": "verified",
    }


def test_benign_complete_and_source_rederivation() -> None:
    src = _base_complete_source()
    rep = ccc.evaluate_cited_context_compiler(**src)
    assert rep["verdict"] == ccc.VERDICT_COMPLETE, rep["reasons"]
    assert rep["absence_claimable"] is False
    assert rep["pack_denominator"]["counted_included_tokens"] == 60
    assert rep["pack_denominator"]["superseded"] == 1
    assert rep["supersession_denominator"]["derived_max_chain_length"] == 1
    assert rep["supersession_denominator"]["derived_terminal_fact_id"] == "fact-2"
    assert rep["write_denominator"]["stale_refused"] == 1
    assert rep["write_denominator"]["stale_violation"] == 0
    assert ccc.verify_report_seal_and_rederive(rep, source=src)["verification_mode"] == "source_rederived"
    assert ccc.verify_report_seal_and_rederive(rep)["verification_mode"] == "seal_only"


def test_pack_denominator_budget_subset_and_zero_eligible() -> None:
    # Partial budget-excluded honestly reported (bounded_case)
    src_b = _base_complete_source()
    src_b["facts"].append(_mk_fact("fact-3", "src-a", tokens=120, claimed_state="excluded_budget", pres_cur=False))
    src_b["declared_scope"] = "bounded_case"
    src_b["declared_label"] = None
    _re_inv(src_b, scope="bounded_case")
    rep_b = ccc.evaluate_cited_context_compiler(**src_b)
    assert rep_b["verdict"] == ccc.VERDICT_PARTIAL
    assert rep_b["pack_denominator"]["excluded_budget"] == 1

    # Subset (budget-excluded) presented as whole_pack (incl. concatenated synonyms) -> blocked
    for sc in ("whole_pack", "wholepack", "entirecontext", "allfacts", "fullpack"):
        src_s = copy.deepcopy(src_b)
        src_s["declared_scope"] = sc
        _re_inv(src_s, scope=sc)
        assert ccc.evaluate_cited_context_compiler(**src_s)["verdict"] == ccc.VERDICT_BLOCKED, sc

    # Token budget exceeded by counted value -> blocked
    src_ov = _base_complete_source()
    src_ov["policy"] = {**ccc.DEFAULT_POLICY, "max_token_budget": 60}
    src_ov["facts"][1] = _mk_fact("fact-2", "src-a", tokens=60, claimed_state="included", pres_cur=True)
    # Boundary at floor accepted first:
    assert ccc.evaluate_cited_context_compiler(**src_ov)["verdict"] == ccc.VERDICT_COMPLETE
    src_ov["policy"] = {**ccc.DEFAULT_POLICY, "max_token_budget": 59}
    with pytest.raises(ccc.CitedContextCompilerFailure, match="out_of_bounds"):
        ccc.evaluate_cited_context_compiler(**src_ov)

    # Supplied token total mismatch -> blocked
    src_tm = _base_complete_source()
    _re_inv(src_tm, claimed_tokens=10)
    assert ccc.evaluate_cited_context_compiler(**src_tm)["verdict"] == ccc.VERDICT_BLOCKED

    # Zero eligible facts under ANY scope label -> unknown, never complete
    for sc in ("whole_pack", "bounded_case", "partial_view"):
        src_z = _base_complete_source()
        src_z["facts"] = []
        src_z["citations"] = []
        src_z["supersessions"] = []
        src_z["declared_scope"] = sc
        src_z["declared_label"] = None
        _re_inv(src_z, scope=sc)
        rep_z = ccc.evaluate_cited_context_compiler(**src_z)
        assert rep_z["verdict"] == ccc.VERDICT_UNKNOWN, sc
        assert "zero_eligible_facts_denominator" in rep_z["reasons"]


def test_citation_denominator_and_all_tamper_shapes() -> None:
    # Uncited included fact -> blocked
    src_uc = _base_complete_source()
    src_uc["citations"] = []
    _re_inv(src_uc)
    rep_uc = ccc.evaluate_cited_context_compiler(**src_uc)
    assert rep_uc["verdict"] == ccc.VERDICT_BLOCKED
    assert any("uncited_included_fact" in v for v in rep_uc["citation_violations"])

    # Degenerate span -> blocked
    src_ds = _base_complete_source()
    src_ds["citations"][0] = _mk_cit("cit-2", "fact-2", "src-a", span_start=5, span_end=5, quoted="")
    assert ccc.evaluate_cited_context_compiler(**src_ds)["verdict"] == ccc.VERDICT_BLOCKED

    # Span text mismatch -> blocked
    src_sm = _base_complete_source()
    src_sm["citations"][0] = _mk_cit("cit-2", "fact-2", "src-a", span_start=0, span_end=len(SPAN_A1), quoted="Different sentence.")
    assert ccc.evaluate_cited_context_compiler(**src_sm)["verdict"] == ccc.VERDICT_BLOCKED

    # Same version string, different digest -> stale -> blocked
    src_sd = _base_complete_source()
    src_sd["citations"][0] = _mk_cit("cit-2", "fact-2", "src-a", ver="2.0", dig=DIG_SRC_A_V1)
    assert ccc.evaluate_cited_context_compiler(**src_sd)["verdict"] == ccc.VERDICT_BLOCKED

    # Ghost source citation -> blocked
    src_gs = _base_complete_source()
    src_gs["citations"][0] = _mk_cit("cit-2", "fact-2", "src-ghost")
    assert ccc.evaluate_cited_context_compiler(**src_gs)["verdict"] == ccc.VERDICT_BLOCKED

    # Superseded source cited as current -> blocked
    src_sc = _base_complete_source()
    src_sc["sources"][0] = _mk_source("src-a", ver="2.0", dig=DIG_SRC_A_V2, text=SRC_TEXT_A, is_superseded=True, allowed_principals=["principal-a"])
    assert ccc.evaluate_cited_context_compiler(**src_sc)["verdict"] == ccc.VERDICT_BLOCKED

    # Missing source text (cannot re-derive span) -> unknown
    src_nt = _base_complete_source()
    src_nt["sources"][0] = _mk_source("src-a", ver="2.0", dig=DIG_SRC_A_V2, text=None, allowed_principals=["principal-a"])
    src_nt["declared_label"] = None
    _re_inv(src_nt)
    assert ccc.evaluate_cited_context_compiler(**src_nt)["verdict"] == ccc.VERDICT_UNKNOWN


def test_supersession_chain_denominator_and_fork_cycle_history() -> None:
    # Superseded fact presented as current -> blocked
    src_cur = _base_complete_source()
    src_cur["facts"][0] = _mk_fact("fact-1", "src-a", tokens=40, claimed_state="included", pres_cur=True)
    rep_cur = ccc.evaluate_cited_context_compiler(**src_cur)
    assert rep_cur["verdict"] == ccc.VERDICT_BLOCKED
    assert any("superseded_fact_presented_as_current" in v for v in rep_cur["supersession_violations"])

    # Missing successor link on superseded fact -> unknown
    src_ms = _base_complete_source()
    src_ms["supersessions"] = []
    src_ms["declared_label"] = None
    _re_inv(src_ms)
    assert ccc.evaluate_cited_context_compiler(**src_ms)["verdict"] == ccc.VERDICT_UNKNOWN

    # Self-supersession -> unknown
    src_self = _base_complete_source()
    src_self["supersessions"][0] = _mk_sup("sup-1", "fact-1", "fact-1")
    src_self["declared_label"] = None
    assert ccc.evaluate_cited_context_compiler(**src_self)["verdict"] != ccc.VERDICT_COMPLETE

    # Cycle -> unknown (neither node claims current)
    src_cyc = _base_complete_source()
    src_cyc["facts"][1] = _mk_fact("fact-2", "src-a", tokens=60, claimed_state="superseded", pres_cur=False)
    src_cyc["supersessions"].append(_mk_sup("sup-2", "fact-2", "fact-1"))
    src_cyc["declared_label"] = None
    _re_inv(src_cyc)
    rep_cyc = ccc.evaluate_cited_context_compiler(**src_cyc)
    assert rep_cyc["verdict"] == ccc.VERDICT_UNKNOWN
    assert rep_cyc["supersession_denominator"]["cycle_or_self"] >= 1

    # Ghost successor -> unknown
    src_gh = _base_complete_source()
    src_gh["supersessions"][0] = _mk_sup("sup-1", "fact-1", "fact-missing")
    src_gh["declared_label"] = None
    _re_inv(src_gh)
    assert ccc.evaluate_cited_context_compiler(**src_gh)["verdict"] == ccc.VERDICT_UNKNOWN

    # Contradictory successors (fork with no reconciliation) -> blocked
    src_fk = _base_complete_source()
    src_fk["facts"].append(_mk_fact("fact-3", "src-a", tokens=30, claimed_state="included", pres_cur=True))
    src_fk["citations"].append(_mk_cit("cit-3", "fact-3", "src-a", span_start=len(SPAN_A1) + 1, span_end=len(SRC_TEXT_A), quoted=SPAN_A2))
    src_fk["supersessions"] = [
        _mk_sup("sup-1", "fact-1", "fact-2", reconciled=False),
        _mk_sup("sup-2", "fact-1", "fact-3", reconciled=False),
    ]
    _re_inv(src_fk)
    rep_fk = ccc.evaluate_cited_context_compiler(**src_fk)
    assert rep_fk["verdict"] == ccc.VERDICT_BLOCKED
    assert any("contradictory_supersession_successors" in c for c in rep_fk["contradictions"])

    # Dropped superseded fact history via reference_inventory -> blocked
    src_dr = _base_complete_source()
    src_dr["reference_inventory"] = {"superseded_fact_ids": ["fact-1", "fact-dropped-old"]}
    rep_dr = ccc.evaluate_cited_context_compiler(**src_dr)
    assert rep_dr["verdict"] == ccc.VERDICT_BLOCKED
    assert rep_dr["counts"]["inventory_weakening_count"] >= 1

    # Supplied chain length / terminal fact mismatch -> blocked
    src_cl = _base_complete_source()
    _re_inv(src_cl, claimed_chain_len=5, claimed_terminal="fact-1")
    assert ccc.evaluate_cited_context_compiler(**src_cl)["verdict"] == ccc.VERDICT_BLOCKED


def test_optimistic_concurrency_and_principal_isolation() -> None:
    # Stale write (same version string, different digest) accepted -> blocked
    src_sw = _base_complete_source()
    src_sw["write_ops"][0] = _mk_write(
        "wrt-1",
        base_pack_ver="2.0",
        base_pack_dig=DIG_PACK_V1,
        base_src_ver="2.0",
        base_src_dig=DIG_SRC_A_V1,
        claimed_fresh=True,
        claimed_accepted=True,
    )
    rep_sw = ccc.evaluate_cited_context_compiler(**src_sw)
    assert rep_sw["verdict"] == ccc.VERDICT_BLOCKED
    assert any("stale_write_accepted_or_claimed_fresh" in v for v in rep_sw["write_violations"])

    # Label-only freshness (no digest) -> blocked
    src_lo = _base_complete_source()
    src_lo["write_ops"][0] = _mk_write("wrt-1", base_pack_dig=None, base_src_dig=None, claimed_fresh=True, claimed_accepted=True)
    assert ccc.evaluate_cited_context_compiler(**src_lo)["verdict"] == ccc.VERDICT_BLOCKED

    # History deletion attempt accepted -> blocked
    src_del = _base_complete_source()
    src_del["write_ops"][0] = _mk_write("wrt-1", kind="delete_attempt", claimed_fresh=True, claimed_accepted=True)
    assert ccc.evaluate_cited_context_compiler(**src_del)["verdict"] == ccc.VERDICT_BLOCKED

    # Per-principal existence-hiding: hidden source NEVER leaks id/citation/count/ordering into principal_pack or KG
    rep_without = ccc.evaluate_cited_context_compiler(**_base_complete_source())
    src_p = _base_complete_source()
    src_p["sources"].append(_mk_source("src-secret-b", ver="1.0", dig=DIG_SRC_B_V1, text=SRC_TEXT_B, perm="hidden", allowed_principals=["principal-b"]))
    src_p["facts"].append(_mk_fact("fact-b", "src-secret-b", tokens=25, claimed_state="excluded_permission", pres_cur=False, principal_id="principal-b"))
    src_p["citations"].append(_mk_cit("cit-b", "fact-b", "src-secret-b", ver="1.0", dig=DIG_SRC_B_V1, span_start=0, span_end=len(SPAN_B1), quoted=SPAN_B1))
    _re_inv(src_p)
    rep_p = ccc.evaluate_cited_context_compiler(**src_p)
    assert rep_p["verdict"] == ccc.VERDICT_COMPLETE, rep_p["reasons"]
    assert rep_p["citation_denominator"]["excluded_permission"] == 1
    assert rep_p["principal_pack"] == rep_without["principal_pack"]
    assert "src-secret-b" not in str(rep_p["principal_pack"])
    assert "cit-b" not in str(rep_p["principal_pack"])
    assert "fact-b" not in str(rep_p["principal_pack"])
    kg_p = ccc.export_ccc_kg_triples(rep_p, source=src_p)
    assert "src-secret-b" not in str(kg_p)
    assert "cit-b" not in str(kg_p)

    # Unknown/omitted permission_state -> unknown cell, never visible-by-default
    src_up = _base_complete_source()
    src_up["sources"][0] = _mk_source("src-a", ver="2.0", dig=DIG_SRC_A_V2, text=SRC_TEXT_A, perm=None)
    src_up["declared_label"] = None
    _re_inv(src_up)
    rep_up = ccc.evaluate_cited_context_compiler(**src_up)
    assert rep_up["verdict"] == ccc.VERDICT_UNKNOWN
    assert rep_up["permission_denominator"]["unknown"] == 1


def test_metamorphic_surface_form_and_inversions() -> None:
    base = _base_complete_source()
    rep_base = ccc.evaluate_cited_context_compiler(**base)

    # Meaning-preserving: shuffle, span_spec format variant, source id alias, digest format variant
    shuf = copy.deepcopy(base)
    raw_b = bytes.fromhex(DIG_SRC_A_V2.split(":", 1)[1])
    shuf["sources"] = [
        _mk_source(
            "SRC_A",
            ver="v2.0",
            dig="b64:" + base64.b64encode(raw_b).decode("ascii"),
            text=SRC_TEXT_A,
            perm="visible",
            allowed_principals=["PRINCIPAL_A"],
        )
    ]
    shuf["citations"] = [
        _mk_cit(
            "cit-2",
            "fact-2",
            "src a",
            ver="ver 2.0",
            dig=DIG_SRC_A_V2.split(":", 1)[1].upper(),
            span_start=None,
            span_end=None,
            span_spec=f"chars 0..{len(SPAN_A1)}",
            quoted=SPAN_A1,
        )
    ]
    shuf["facts"].reverse()
    shuf["write_ops"].reverse()
    rep_shuf = ccc.evaluate_cited_context_compiler(**shuf)
    assert rep_shuf["verdict"] == rep_base["verdict"]
    assert rep_shuf["counts"] == rep_base["counts"]

    # Meaning-inverting flips never clean
    src_flip = _base_complete_source()
    src_flip["supersessions"][0] = _mk_sup("sup-1", "fact-2", "fact-1")
    assert ccc.evaluate_cited_context_compiler(**src_flip)["verdict"] != ccc.VERDICT_COMPLETE


def test_polarity_record_binding_secrets_and_negative_matrix() -> None:
    # Hedged/minimized/placeholder labels -> unknown_polarity/blocked
    for lbl in ("effectively-cited", "near-faithful", "mostly-current", "probably verified", "TODO", "skip", "none", "declared-done"):
        src = _base_complete_source()
        src["declared_label"] = lbl
        rep = ccc.evaluate_cited_context_compiler(**src)
        assert rep["verdict"] != ccc.VERDICT_COMPLETE, lbl

    # Encoded record-level declared_label never passes clean
    enc = base64.b64encode(b"verified").decode("ascii")
    src_enc = _base_complete_source()
    src_enc["sources"][0] = _mk_source("src-a", ver="2.0", dig=DIG_SRC_A_V2, text=SRC_TEXT_A, allowed_principals=["principal-a"], label=enc)
    assert ccc.evaluate_cited_context_compiler(**src_enc)["verdict"] != ccc.VERDICT_COMPLETE

    # Secret or home-path label demotes verdict and never echoes raw secret
    for bad in ("sk-" + "A" * 40, "/home/alice/secrets/context.json"):
        src_s = _base_complete_source()
        src_s["facts"][1] = _mk_fact("fact-2", "src-a", tokens=60, claimed_state="included", pres_cur=True, label=bad)
        rep_s = ccc.evaluate_cited_context_compiler(**src_s)
        assert rep_s["verdict"] == ccc.VERDICT_BLOCKED
        assert bad not in str(rep_s)
        assert rep_s["counts"]["secret_redactions_count"] >= 1

    # Missing/null top-level -> unknown
    rep_empty = ccc.evaluate_cited_context_compiler()
    assert rep_empty["verdict"] == ccc.VERDICT_UNKNOWN
    assert rep_empty["absence_claimable"] is False

    # Policy floors & type coercion
    for bad_pol in (
        {"schema": ccc.POLICY_SCHEMA, "unknown_key": True},
        {"schema": ccc.POLICY_SCHEMA, "require_all_citations_verified": False},
        {"schema": ccc.POLICY_SCHEMA, "allow_uncited_facts": True},
        {"schema": ccc.POLICY_SCHEMA, "allow_stale_writes": True},
        {"schema": ccc.POLICY_SCHEMA, "allow_unknown_permission_visible": True},
        {"schema": ccc.POLICY_SCHEMA, "allow_superseded_as_current": True},
        {"schema": ccc.POLICY_SCHEMA, "max_token_budget": True},
        {"schema": ccc.POLICY_SCHEMA, "max_token_budget": "500"},
        {"schema": ccc.POLICY_SCHEMA, "max_token_budget": 0},
        {"schema": ccc.POLICY_SCHEMA, "max_token_budget": 10**400},
        {"schema": ccc.POLICY_SCHEMA, "max_items": math.nan},
    ):
        src = _base_complete_source()
        src["policy"] = bad_pol
        with pytest.raises(ccc.CitedContextCompilerFailure):
            ccc.evaluate_cited_context_compiler(**src)

    # Forgery / missing seal / resealed verdict flip refused on ALL export & projection surfaces
    src_ok = _base_complete_source()
    rep_ok = ccc.evaluate_cited_context_compiler(**src_ok)
    rep_nosel = dict(rep_ok)
    rep_nosel.pop("report_seal")
    with pytest.raises(ccc.CitedContextCompilerFailure, match="missing_seal"):
        ccc.export_ccc_kg_triples(rep_nosel)

    src_p = _base_complete_source()
    src_p["facts"].append(_mk_fact("fact-3", "src-a", tokens=120, claimed_state="excluded_budget", pres_cur=False))
    src_p["declared_scope"] = "bounded_case"
    src_p["declared_label"] = None
    _re_inv(src_p, scope="bounded_case")
    rep_p = ccc.evaluate_cited_context_compiler(**src_p)
    forged = dict(rep_p)
    forged["verdict"] = ccc.VERDICT_COMPLETE
    forged["compile_phase"] = "reconciled"
    forged["report_seal"] = ccc.compute_report_seal(forged)
    for fn in (
        ccc.export_ccc_kg_triples,
        ccc.project_to_portal_hub,
        ccc.project_to_model_gateway,
        ccc.project_to_policy_compile,
    ):
        with pytest.raises(ccc.CitedContextCompilerFailure):
            fn(forged)


def test_item0_contradictory_successors_ignore_reconciled_flag_and_require_shape_merge() -> None:
    # 1) Both supersession records self-assert reconciled=True without merge -> BLOCKED!
    src_both = _base_complete_source()
    src_both["facts"].append(_mk_fact("fact-3", "src-a", tokens=30, claimed_state="included", pres_cur=True))
    src_both["citations"].append(
        _mk_cit("cit-3", "fact-3", "src-a", span_start=len(SPAN_A1) + 1, span_end=len(SRC_TEXT_A), quoted=SPAN_A2)
    )
    src_both["supersessions"] = [
        _mk_sup("sup-1", "fact-1", "fact-2", reconciled=True),
        _mk_sup("sup-2", "fact-1", "fact-3", reconciled=True),
    ]
    _re_inv(src_both)
    rep_both = ccc.evaluate_cited_context_compiler(**src_both)
    assert rep_both["verdict"] == ccc.VERDICT_BLOCKED
    assert any("contradictory_supersession_successors" in c for c in rep_both["contradictions"])

    # 2) One reconciled=True, one omitted (defaults False) -> BLOCKED!
    src_one = copy.deepcopy(src_both)
    s2_raw = {k: v for k, v in src_one["supersessions"][1].items() if k not in ("reconciled", "supersession_seal")}
    s2_raw["supersession_seal"] = ccc.compute_supersession_seal(s2_raw)
    src_one["supersessions"][1] = s2_raw
    _re_inv(src_one)
    assert ccc.evaluate_cited_context_compiler(**src_one)["verdict"] == ccc.VERDICT_BLOCKED

    # 3) Three successors all claiming reconciled=True -> BLOCKED!
    src_3 = copy.deepcopy(src_both)
    src_3["facts"].append(_mk_fact("fact-4", "src-a", tokens=20, claimed_state="included", pres_cur=True))
    src_3["citations"].append(_mk_cit("cit-4", "fact-4", "src-a", span_start=0, span_end=len(SPAN_A1), quoted=SPAN_A1))
    src_3["supersessions"].append(_mk_sup("sup-3", "fact-1", "fact-4", reconciled=True))
    _re_inv(src_3)
    assert ccc.evaluate_cited_context_compiler(**src_3)["verdict"] == ccc.VERDICT_BLOCKED

    # 4) Merge record naming partial subset (misses fact-4) -> BLOCKED!
    src_part_m = copy.deepcopy(src_3)
    src_part_m["facts"][1] = _mk_fact("fact-2", "src-a", tokens=60, claimed_state="superseded", pres_cur=False)
    src_part_m["facts"][2] = _mk_fact("fact-3", "src-a", tokens=30, claimed_state="superseded", pres_cur=False)
    src_part_m["facts"][3] = _mk_fact("fact-4", "src-a", tokens=20, claimed_state="superseded", pres_cur=False)
    src_part_m["facts"].append(_mk_fact("fact-5", "src-a", tokens=25, claimed_state="included", pres_cur=True))
    src_part_m["citations"].append(_mk_cit("cit-5", "fact-5", "src-a", span_start=0, span_end=len(SPAN_A1), quoted=SPAN_A1))
    m_part = _seal(
        {
            "schema": ccc.SUPERSESSION_SCHEMA,
            "supersession_id": "sup-m1",
            "supersession_kind": "merge",
            "predecessor_fact_id": "fact-2",
            "successor_fact_id": "fact-5",
            "merged_predecessor_ids": ["fact-2", "fact-3"],
            "predecessor_version": "2.0",
            "successor_version": "3.0",
            "predecessor_digest": DIG_FACT_2,
            "successor_digest": DIG_FACT_2,
            "reconciled": True,
            "fleet_id": "fleet-a",
            "surface": "generic_fixture",
            "recorded_at_utc": T_REC,
            "declared_current": True,
            "declared_label": None,
        },
        ccc.compute_supersession_seal,
        "supersession_seal",
    )
    src_part_m["supersessions"].append(m_part)
    _re_inv(src_part_m)
    assert ccc.evaluate_cited_context_compiler(**src_part_m)["verdict"] == ccc.VERDICT_BLOCKED

    # 5) Merge record naming ghost successor -> BLOCKED!
    src_ghost_m = copy.deepcopy(src_both)
    m_ghost = dict(m_part)
    m_ghost["merged_predecessor_ids"] = ["fact-2", "fact-ghost"]
    m_ghost["supersession_seal"] = ccc.compute_supersession_seal(m_ghost)
    src_ghost_m["supersessions"].append(m_ghost)
    _re_inv(src_ghost_m)
    assert ccc.evaluate_cited_context_compiler(**src_ghost_m)["verdict"] == ccc.VERDICT_BLOCKED

    # 6) Benign shape-derived diamond merge binding ALL successors (even with alias/ordering variants) -> COMPLETE!
    src_ok_m = _base_complete_source()
    src_ok_m["facts"] = [
        _mk_fact("fact-1", "src-a", tokens=40, claimed_state="superseded", pres_cur=False),
        _mk_fact("fact-2", "src-a", tokens=30, claimed_state="superseded", pres_cur=False),
        _mk_fact("fact-3", "src-a", tokens=30, claimed_state="superseded", pres_cur=False),
        _mk_fact("fact-4", "src-a", tokens=60, claimed_state="included", pres_cur=True),
    ]
    src_ok_m["citations"] = [
        _mk_cit("cit-4", "fact-4", "src-a", span_start=0, span_end=len(SPAN_A1), quoted=SPAN_A1),
    ]
    m_a = _seal(
        {
            "schema": ccc.SUPERSESSION_SCHEMA,
            "supersession_id": "sup-m-a",
            "supersession_kind": "merge",
            "predecessor_fact_id": "fact-2",
            "successor_fact_id": "fact-4",
            "merged_predecessor_ids": ["FACT_3", "fact 2"],
            "predecessor_version": "2.0",
            "successor_version": "3.0",
            "predecessor_digest": DIG_FACT_2,
            "successor_digest": DIG_FACT_2,
            "reconciled": False,
            "fleet_id": "fleet-a",
            "surface": "generic_fixture",
            "recorded_at_utc": T_REC,
            "declared_current": True,
            "declared_label": None,
        },
        ccc.compute_supersession_seal,
        "supersession_seal",
    )
    m_b = _seal(
        {
            "schema": ccc.SUPERSESSION_SCHEMA,
            "supersession_id": "sup-m-b",
            "supersession_kind": "merge",
            "predecessor_fact_id": "fact-3",
            "successor_fact_id": "fact-4",
            "merged_predecessor_ids": ["fact-2", "fact-3"],
            "predecessor_version": "2.0",
            "successor_version": "3.0",
            "predecessor_digest": DIG_FACT_2,
            "successor_digest": DIG_FACT_2,
            "reconciled": False,
            "fleet_id": "fleet-a",
            "surface": "generic_fixture",
            "recorded_at_utc": T_REC,
            "declared_current": True,
            "declared_label": None,
        },
        ccc.compute_supersession_seal,
        "supersession_seal",
    )
    src_ok_m["supersessions"] = [
        _mk_sup("sup-1", "fact-1", "fact-2", reconciled=False),
        _mk_sup("sup-2", "fact-1", "fact-3", reconciled=False),
        m_a,
        m_b,
    ]
    _re_inv(src_ok_m, claimed_chain_len=2, claimed_terminal="fact-4")
    rep_ok_m = ccc.evaluate_cited_context_compiler(**src_ok_m)
    assert rep_ok_m["verdict"] == ccc.VERDICT_COMPLETE, rep_ok_m["reasons"]
    assert rep_ok_m["supersession_denominator"]["derived_max_chain_length"] == 2
    assert rep_ok_m["supersession_denominator"]["derived_terminal_fact_id"] == "fact-4"


@pytest.mark.parametrize(
    "bad_label",
    [
        "/home/user/x",
        r"C:\Users\x\y",
        "~/secret",
        "sk-" + "A" * 40,
        "user@example.com",
    ],
)
def test_item0_path_and_secret_labels_never_crash_at_any_level(bad_label: str) -> None:
    for level in ("top", "source", "fact", "citation", "supersession", "write"):
        src = _base_complete_source()
        if level == "top":
            src["declared_label"] = bad_label
        elif level == "source":
            src["sources"][0] = _mk_source("src-a", ver="2.0", dig=DIG_SRC_A_V2, text=SRC_TEXT_A, allowed_principals=["principal-a"], label=bad_label)
        elif level == "fact":
            src["facts"][1] = _mk_fact("fact-2", "src-a", tokens=60, claimed_state="included", pres_cur=True, label=bad_label)
        elif level == "citation":
            src["citations"][0] = _mk_cit("cit-2", "fact-2", "src-a", label=bad_label)
        elif level == "supersession":
            src["supersessions"][0] = _mk_sup("sup-1", "fact-1", "fact-2", label=bad_label)
        elif level == "write":
            src["write_ops"][0] = _mk_write("wrt-1", label=bad_label)
        _re_inv(src)
        rep = ccc.evaluate_cited_context_compiler(**src)
        assert rep["verdict"] == ccc.VERDICT_BLOCKED, (level, bad_label, rep["reasons"])
        assert bad_label not in str(rep), (level, bad_label)
        assert rep["counts"]["secret_redactions_count"] >= 1
        # Verify/KG/projections also work cleanly without raw exceptions
        kg = ccc.export_ccc_kg_triples(rep, source=src)
        assert bad_label not in str(kg)
        assert ccc.project_to_portal_hub(rep, source=src)["verdict"] == ccc.VERDICT_BLOCKED
        assert ccc.project_to_model_gateway(rep, source=src)["verdict"] == ccc.VERDICT_BLOCKED
        assert ccc.project_to_policy_compile(rep, source=src)["verdict"] == ccc.VERDICT_BLOCKED


def test_item0_residual4_unbound_write_target() -> None:
    # Write op with target_source_id=None, claimed fresh + accepted, even WITH base_pack_digest -> BLOCKED!
    src_null = _base_complete_source()
    src_null["write_ops"] = [
        _mk_write("wrt-1", target_src=None, claimed_fresh=True, claimed_accepted=True)
    ]
    _re_inv(src_null)
    rep_null = ccc.evaluate_cited_context_compiler(**src_null)
    assert rep_null["verdict"] == ccc.VERDICT_BLOCKED
    assert rep_null["write_denominator"]["fresh_accepted"] == 0
    assert rep_null["write_denominator"]["unknown"] == 1
    assert any("unbound_write_target_source:wrt-1" in g for g in rep_null["ghost_records"])
    assert any("label_only_or_unbound_write_accepted:wrt-1" in v for v in rep_null["write_violations"])

    # Ghost write target -> UNKNOWN (never fresh_accepted)
    src_ghost = _base_complete_source()
    src_ghost["write_ops"] = [_mk_write("wrt-1", target_src="src-missing", claimed_fresh=True, claimed_accepted=True)]
    _re_inv(src_ghost)
    rep_ghost = ccc.evaluate_cited_context_compiler(**src_ghost)
    assert rep_ghost["verdict"] != ccc.VERDICT_COMPLETE
    assert rep_ghost["write_denominator"]["fresh_accepted"] == 0
    assert rep_ghost["write_denominator"]["unknown"] == 1

    # Benign bound fresh write still completes
    rep_ok = ccc.evaluate_cited_context_compiler(**_base_complete_source())
    assert rep_ok["verdict"] == ccc.VERDICT_COMPLETE
    assert rep_ok["write_denominator"]["fresh_accepted"] == 1


def test_item0_residual5a_superseded_fact_citation_presented_as_current() -> None:
    # fact-1 is superseded by fact-2 via sup-1; citing fact-1 with presented_as_current=True -> BLOCKED!
    src = _base_complete_source()
    src["citations"].append(
        _mk_cit("cit-old", "fact-1", "src-a", span_start=0, span_end=len(SPAN_A1), quoted=SPAN_A1, pres_cur=True)
    )
    _re_inv(src)
    rep = ccc.evaluate_cited_context_compiler(**src)
    assert rep["verdict"] == ccc.VERDICT_BLOCKED
    assert rep["citation_denominator"]["superseded_as_current"] >= 1
    assert any("superseded_fact_cited_as_current:cit-old" in v for v in rep["citation_violations"])

    # Benign citation for superseded fact with presented_as_current=False still completes
    src_ok = _base_complete_source()
    src_ok["citations"].append(
        _mk_cit("cit-old", "fact-1", "src-a", span_start=0, span_end=len(SPAN_A1), quoted=SPAN_A1, pres_cur=False)
    )
    _re_inv(src_ok)
    rep_ok = ccc.evaluate_cited_context_compiler(**src_ok)
    assert rep_ok["verdict"] == ccc.VERDICT_COMPLETE
    assert rep_ok["citation_denominator"]["superseded_as_current"] == 0
