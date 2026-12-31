"""Tests for Trend3 #3 contract-strength mutation & proof-perimeter core."""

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

from _compose import contract_strength_mutation as csm  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_REC = "2026-12-30T11:50:00Z"

DIG_CTR_1_V2 = csm.compute_digest("contract-1-v2")
DIG_CTR_1_V1 = csm.compute_digest("contract-1-v1")
DIG_CTR_2_V1 = csm.compute_digest("contract-2-v1")


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_contract(
    cid: str,
    *,
    kind: str = "postcondition",
    ver: str = "2.0",
    dig: str | None = DIG_CTR_1_V2,
    bound_spec: str | None = "0<=x<=10",
    proof_state: str = "proved",
    claimed_proved: bool = True,
    declared_pure: bool = True,
    declared_effects: list[str] | None = None,
    observed_effects: list[str] | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": csm.CONTRACT_SCHEMA,
            "contract_id": cid,
            "contract_kind": kind,
            "contract_version": ver,
            "contract_digest": dig,
            "bound_spec": bound_spec,
            "proof_state": proof_state,
            "claimed_proved": claimed_proved,
            "declared_pure": declared_pure,
            "declared_effects": ["pure"] if declared_effects is None else declared_effects,
            "observed_effects": ["pure"] if observed_effects is None else observed_effects,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        csm.compute_contract_seal,
        "contract_seal",
    )


def _mk_mutation(
    mid: str,
    cid: str,
    *,
    ver: str = "2.0",
    dig: str | None = DIG_CTR_1_V2,
    kind: str = "dropped_bound",
    outcome: str = "killed",
    claimed_outcome: str | None = None,
    wrong_impl_passed: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": csm.MUTATION_SCHEMA,
            "mutation_id": mid,
            "contract_id": cid,
            "contract_version": ver,
            "contract_digest": dig,
            "mutation_kind": kind,
            "derived_outcome": outcome,
            "claimed_outcome": claimed_outcome,
            "wrong_impl_passed": wrong_impl_passed,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        csm.compute_mutation_seal,
        "mutation_seal",
    )


def _mk_control(
    ctid: str,
    cid: str,
    bid: str,
    *,
    mid: str | None = "mut-1",
    ver: str = "2.0",
    dig: str | None = DIG_CTR_1_V2,
    exp_code: str | None = "bound_violated",
    act_code: str | None = "bound_violated",
    exit_code: int | None = 1,
    outcome: str = "failed_expected_reason",
    claimed_outcome: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": csm.CONTROL_SCHEMA,
            "control_id": ctid,
            "contract_id": cid,
            "mutation_id": mid,
            "bug_id": bid,
            "contract_version": ver,
            "contract_digest": dig,
            "expected_failure_code": exp_code,
            "actual_failure_code": act_code,
            "exit_code": exit_code,
            "control_outcome": outcome,
            "claimed_outcome": claimed_outcome,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        csm.compute_control_seal,
        "control_seal",
    )


def _mk_perimeter(
    pid: str,
    *,
    kind: str = "verified_boundary",
    state: str = "proved",
    claimed_covered: bool = True,
    claimed_trusted: bool = False,
    bound_contract_id: str | None = "ctr-1",
    bound_control_id: str | None = "ctl-1",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": csm.PERIMETER_SCHEMA,
            "perimeter_id": pid,
            "perimeter_kind": kind,
            "perimeter_state": state,
            "claimed_covered": claimed_covered,
            "claimed_trusted": claimed_trusted,
            "bound_contract_id": bound_contract_id,
            "bound_control_id": bound_control_id,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        csm.compute_perimeter_seal,
        "perimeter_seal",
    )


def _mk_inv(
    contracts: list[dict[str, Any]],
    mutations: list[dict[str, Any]],
    controls: list[dict[str, Any]],
    perimeter_items: list[dict[str, Any]],
    *,
    scope: str = "whole_surface",
    claimed_proved: int | None = None,
    claimed_killed: int | None = None,
    claimed_survived: int | None = None,
    claimed_complete: bool | None = None,
) -> dict[str, Any]:
    cids = [x["contract_id"] for x in contracts]
    mids = [x["mutation_id"] for x in mutations]
    ctids = [x["control_id"] for x in controls]
    pids = [x["perimeter_id"] for x in perimeter_items]
    return _seal(
        {
            "schema": csm.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_contract_ids": cids,
            "declared_contract_count": len(cids),
            "declared_mutation_ids": mids,
            "declared_mutation_count": len(mids),
            "declared_control_ids": ctids,
            "declared_control_count": len(ctids),
            "declared_perimeter_ids": pids,
            "declared_perimeter_count": len(pids),
            "claimed_proved_count": claimed_proved,
            "claimed_killed_count": claimed_killed,
            "claimed_survived_count": claimed_survived,
            "claimed_strength_complete": claimed_complete,
        },
        csm.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any], **kw: Any) -> None:
    src["inventory"] = _mk_inv(
        src["contracts"],
        src["mutations"],
        src["controls"],
        src["perimeter_items"],
        scope=kw.pop("scope", src["declared_scope"]),
        **kw,
    )


def _base_complete_source() -> dict[str, Any]:
    contracts = [_mk_contract("ctr-1")]
    mutations = [
        _mk_mutation("mut-1", "ctr-1", kind="dropped_bound", outcome="killed"),
        _mk_mutation("mut-2", "ctr-1", kind="removed_postcondition", outcome="killed"),
    ]
    controls = [_mk_control("ctl-1", "ctr-1", "bug-1", mid="mut-1")]
    perims = [_mk_perimeter("per-1", kind="verified_boundary", state="proved", bound_contract_id="ctr-1", bound_control_id="ctl-1")]
    inv = _mk_inv(contracts, mutations, controls, perims, claimed_proved=1, claimed_killed=2, claimed_survived=0, claimed_complete=True)
    return {
        "strength_run_id": "csm-case-complete",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "csm-hub-a",
        "as_of_utc": AS_OF,
        "inventory": inv,
        "contracts": contracts,
        "mutations": mutations,
        "controls": controls,
        "perimeter_items": perims,
        "declared_scope": "whole_surface",
        "declared_label": "verified",
    }


def test_benign_complete_and_source_rederivation() -> None:
    src = _base_complete_source()
    rep = csm.evaluate_contract_strength_mutation(**src)
    assert rep["verdict"] == csm.VERDICT_COMPLETE, rep["reasons"]
    assert rep["absence_claimable"] is False
    assert rep["contract_denominator"]["proved"] == 1
    assert rep["mutation_denominator"]["killed"] == 2
    assert rep["control_denominator"]["failed_expected_reason"] == 1
    assert rep["effect_denominator"]["pure_verified"] == 1
    assert csm.verify_report_seal_and_rederive(rep, source=src)["verification_mode"] == "source_rederived"
    assert csm.verify_report_seal_and_rederive(rep)["verification_mode"] == "seal_only"


def test_contract_mutation_control_denominators_and_stale_versions() -> None:
    # Partial unproved surface under bounded_case
    src_p = _base_complete_source()
    src_p["contracts"].append(_mk_contract("ctr-2", dig=DIG_CTR_2_V1, proof_state="unproved", claimed_proved=False))
    src_p["declared_scope"] = "bounded_case"
    src_p["declared_label"] = None
    _re_inv(src_p, scope="bounded_case")
    assert csm.evaluate_contract_strength_mutation(**src_p)["verdict"] == csm.VERDICT_PARTIAL

    # Subset of contracts presented as whole_surface (incl. concatenated forms) -> blocked
    for sc in ("whole_surface", "wholesurface", "allcontracts", "entiresurface", "wholefleet"):
        src_s = copy.deepcopy(src_p)
        src_s["declared_scope"] = sc
        _re_inv(src_s, scope=sc)
        assert csm.evaluate_contract_strength_mutation(**src_s)["verdict"] == csm.VERDICT_BLOCKED, sc

    # Zero contracts under any scope label -> unknown
    for sc in ("whole_surface", "bounded_case", "partial_view"):
        src_z = _base_complete_source()
        src_z["contracts"] = []
        src_z["mutations"] = []
        src_z["controls"] = []
        src_z["perimeter_items"] = []
        src_z["declared_scope"] = sc
        src_z["declared_label"] = None
        _re_inv(src_z, scope=sc)
        assert csm.evaluate_contract_strength_mutation(**src_z)["verdict"] == csm.VERDICT_UNKNOWN, sc

    # Surviving mutation blocks strong verdict (even if claimed killed!)
    src_surv = _base_complete_source()
    src_surv["mutations"][0] = _mk_mutation("mut-1", "ctr-1", outcome="killed", wrong_impl_passed=True)
    rep_surv = csm.evaluate_contract_strength_mutation(**src_surv)
    assert rep_surv["verdict"] == csm.VERDICT_BLOCKED
    assert any("surviving_mutation" in v for v in rep_surv["mutation_violations"])

    # Zero mutations run -> unknown (bounded) / blocked (whole_surface), never strong-by-absence
    src_zm = _base_complete_source()
    src_zm["mutations"] = []
    src_zm["controls"][0] = _mk_control("ctl-1", "ctr-1", "bug-1", mid=None)
    src_zm["declared_label"] = None
    _re_inv(src_zm)
    assert csm.evaluate_contract_strength_mutation(**src_zm)["verdict"] == csm.VERDICT_BLOCKED
    src_zm["declared_scope"] = "bounded_case"
    _re_inv(src_zm, scope="bounded_case")
    # per-1 still claims proved against ctr-1 (which lacks mutations) -> blocked by unified binding check
    assert csm.evaluate_contract_strength_mutation(**src_zm)["verdict"] == csm.VERDICT_BLOCKED
    # With no perimeter item claiming proved against an unproved contract -> unknown (zero mutation denominator)
    src_zm["perimeter_items"] = []
    _re_inv(src_zm, scope="bounded_case")
    assert csm.evaluate_contract_strength_mutation(**src_zm)["verdict"] == csm.VERDICT_UNKNOWN

    # Stale mutation (same version string, different digest) -> blocked
    src_st = _base_complete_source()
    src_st["mutations"][0] = _mk_mutation("mut-1", "ctr-1", ver="2.0", dig=DIG_CTR_1_V1)
    assert csm.evaluate_contract_strength_mutation(**src_st)["verdict"] == csm.VERDICT_BLOCKED

    # Control passing planted bug -> blocked
    src_cp = _base_complete_source()
    src_cp["controls"][0] = _mk_control("ctl-1", "ctr-1", "bug-1", outcome="passed_bug", exit_code=0)
    assert csm.evaluate_contract_strength_mutation(**src_cp)["verdict"] == csm.VERDICT_BLOCKED

    # Control failing wrong reason / crash -> inconclusive (unknown under bounded, blocked under whole_surface)
    for bad_out, act in (("wrong_reason", "other_error"), ("crash", "segfault")):
        src_inc = _base_complete_source()
        src_inc["controls"][0] = _mk_control("ctl-1", "ctr-1", "bug-1", outcome=bad_out, act_code=act)
        src_inc["declared_scope"] = "bounded_case"
        src_inc["declared_label"] = None
        _re_inv(src_inc, scope="bounded_case")
        # per-1 still claims proved against inconclusive control/unproved contract -> blocked
        assert csm.evaluate_contract_strength_mutation(**src_inc)["verdict"] == csm.VERDICT_BLOCKED, bad_out
        src_inc["perimeter_items"] = []
        _re_inv(src_inc, scope="bounded_case")
        rep_inc = csm.evaluate_contract_strength_mutation(**src_inc)
        assert rep_inc["verdict"] == csm.VERDICT_UNKNOWN, bad_out
        assert rep_inc["control_denominator"]["inconclusive"] == 1

    # Contradictory controls for same (contract, bug) -> blocked (never cherry-picked)
    src_cc = _base_complete_source()
    src_cc["controls"].append(_mk_control("ctl-2", "ctr-1", "BUG_1", outcome="passed_bug", exit_code=0))
    _re_inv(src_cc)
    rep_cc = csm.evaluate_contract_strength_mutation(**src_cc)
    assert rep_cc["verdict"] == csm.VERDICT_BLOCKED
    assert any("contradictory_control_outcomes" in c for c in rep_cc["contradictions"])

    # Benign duplicate identical control -> dedupes cleanly, still completes
    base = _base_complete_source()
    rep_base = csm.evaluate_contract_strength_mutation(**base)
    src_dup = _base_complete_source()
    src_dup["controls"].append(_mk_control("ctl-2", "ctr-1", "BUG_1", mid="mut-1"))
    _re_inv(src_dup)
    rep_dup = csm.evaluate_contract_strength_mutation(**src_dup)
    assert rep_dup["verdict"] == csm.VERDICT_COMPLETE
    assert rep_dup["control_denominator"] == rep_base["control_denominator"]


def test_perimeter_effects_and_inventory_weakening() -> None:
    # Known hole claimed covered by label with no bound proof/control -> blocked
    src_hl = _base_complete_source()
    src_hl["perimeter_items"].append(
        _mk_perimeter("per-hole", kind="known_hole", state="proved", claimed_covered=True, bound_contract_id=None, bound_control_id=None)
    )
    _re_inv(src_hl)
    rep_hl = csm.evaluate_contract_strength_mutation(**src_hl)
    assert rep_hl["verdict"] == csm.VERDICT_BLOCKED
    assert any("known_hole_claimed_covered_by_label" in v for v in rep_hl["perimeter_violations"])

    # Undeclared effect surface (file/network/shell) blocks pure verdict
    for eff in ("fs_write", "network", "shell", "process"):
        src_ef = _base_complete_source()
        src_ef["contracts"][0] = _mk_contract("ctr-1", declared_pure=True, declared_effects=["pure"], observed_effects=[eff])
        rep_ef = csm.evaluate_contract_strength_mutation(**src_ef)
        assert rep_ef["verdict"] == csm.VERDICT_BLOCKED, eff
        assert any("undeclared_effect_in_contract" in v for v in rep_ef["effect_violations"])

    # Unknown effect kind -> unknown cell, never pure-by-default
    src_ue = _base_complete_source()
    src_ue["contracts"][0] = _mk_contract("ctr-1", declared_pure=True, declared_effects=["mystery_eff"], observed_effects=["pure"])
    src_ue["declared_label"] = None
    _re_inv(src_ue)
    assert csm.evaluate_contract_strength_mutation(**src_ue)["verdict"] == csm.VERDICT_UNKNOWN

    # Inventory weakening (dropped surviving mutation / known hole / relabelled trusted) -> blocked
    src_iw = _base_complete_source()
    src_iw["reference_inventory"] = {"surviving_mutation_ids": ["mut-1", "mut-dropped"]}
    rep_iw = csm.evaluate_contract_strength_mutation(**src_iw)
    assert rep_iw["verdict"] == csm.VERDICT_BLOCKED
    assert rep_iw["counts"]["inventory_weakening_count"] >= 1


def test_metamorphic_polarity_paths_secrets_policy_and_forgery() -> None:
    base = _base_complete_source()
    rep_base = csm.evaluate_contract_strength_mutation(**base)

    # Meaning-preserving: shuffle, bound spelling variant, digest format variant, id alias
    shuf = copy.deepcopy(base)
    raw_b = bytes.fromhex(DIG_CTR_1_V2.split(":", 1)[1])
    shuf["contracts"] = [_mk_contract("CTR_1", ver="ver 2.0", dig="b64:" + base64.b64encode(raw_b).decode("ascii"), bound_spec="[0, 10]")]
    shuf["mutations"].reverse()
    rep_shuf = csm.evaluate_contract_strength_mutation(**shuf)
    assert rep_shuf["verdict"] == rep_base["verdict"]
    assert rep_shuf["counts"] == rep_base["counts"]

    # Held-out polarity labels -> never complete
    for lbl in ("effectively-proved", "near-strong", "mostly-covered", "probably verified", "TODO", "skip", "none", "declared-done"):
        src = _base_complete_source()
        src["declared_label"] = lbl
        assert csm.evaluate_contract_strength_mutation(**src)["verdict"] != csm.VERDICT_COMPLETE, lbl

    # Path & secret labels at EVERY level demote without crashing
    for bad in ("/home/user/x", r"C:\Users\x\y", "~/secret", "sk-" + "A" * 40):
        for lvl in ("top", "contract", "mutation", "control", "perimeter"):
            src = _base_complete_source()
            if lvl == "top":
                src["declared_label"] = bad
            elif lvl == "contract":
                src["contracts"][0] = _mk_contract("ctr-1", label=bad)
            elif lvl == "mutation":
                src["mutations"][0] = _mk_mutation("mut-1", "ctr-1", label=bad)
            elif lvl == "control":
                src["controls"][0] = _mk_control("ctl-1", "ctr-1", "bug-1", label=bad)
            elif lvl == "perimeter":
                src["perimeter_items"][0] = _mk_perimeter("per-1", label=bad)
            _re_inv(src)
            rep = csm.evaluate_contract_strength_mutation(**src)
            assert rep["verdict"] == csm.VERDICT_BLOCKED, (bad, lvl)
            assert bad not in str(rep)
            assert rep["counts"]["secret_redactions_count"] >= 1

    # Missing/empty top level -> unknown
    assert csm.evaluate_contract_strength_mutation()["verdict"] == csm.VERDICT_UNKNOWN

    # Policy floors & type coercion
    for bad_pol in (
        {"schema": csm.POLICY_SCHEMA, "unknown_key": True},
        {"schema": csm.POLICY_SCHEMA, "require_all_contracts_controlled": False},
        {"schema": csm.POLICY_SCHEMA, "require_zero_surviving_mutations": False},
        {"schema": csm.POLICY_SCHEMA, "allow_hole_cover_by_label": True},
        {"schema": csm.POLICY_SCHEMA, "max_items": True},
        {"schema": csm.POLICY_SCHEMA, "max_items": "10"},
        {"schema": csm.POLICY_SCHEMA, "max_items": 0},
        {"schema": csm.POLICY_SCHEMA, "max_items": 10**400},
        {"schema": csm.POLICY_SCHEMA, "max_items": math.nan},
    ):
        src = _base_complete_source()
        src["policy"] = bad_pol
        with pytest.raises(csm.ContractStrengthMutationFailure):
            csm.evaluate_contract_strength_mutation(**src)

    # Forgery / missing seal / resealed verdict flip rejected on ALL surfaces via shared verdict_shape_guard
    rep_ok = csm.evaluate_contract_strength_mutation(**_base_complete_source())
    rep_nosel = dict(rep_ok)
    rep_nosel.pop("report_seal")
    with pytest.raises(csm.ContractStrengthMutationFailure, match="missing_seal"):
        csm.export_csm_kg_triples(rep_nosel)

    src_p = _base_complete_source()
    src_p["contracts"].append(_mk_contract("ctr-2", dig=DIG_CTR_2_V1, proof_state="unproved", claimed_proved=False))
    src_p["declared_scope"] = "bounded_case"
    src_p["declared_label"] = None
    _re_inv(src_p, scope="bounded_case")
    rep_p = csm.evaluate_contract_strength_mutation(**src_p)
    forged = dict(rep_p)
    forged["verdict"] = csm.VERDICT_COMPLETE
    forged["strength_phase"] = "reconciled"
    forged["report_seal"] = csm.compute_report_seal(forged)
    for fn in (csm.export_csm_kg_triples, csm.project_to_portal_hub, csm.project_to_model_gateway, csm.project_to_policy_compile):
        with pytest.raises(csm.ContractStrengthMutationFailure):
            fn(forged)


# ---------------------------------------------------------------------------
# Trend3 #3 Item 0 permanent negative tests (all 3 residuals + benign controls)
# ---------------------------------------------------------------------------


def test_item0_residual1_perimeter_binding_uniform_all_kinds() -> None:
    # Ghost contract / ghost control / partial binding / dropped binding / wrong record type
    # must fail (never complete) for EVERY perimeter kind with no exemptions by name.
    for kind in ("verified_boundary", "trusted_base", "known_hole"):
        # Ghost contract + real control (partial binding)
        src_gc = _base_complete_source()
        src_gc["perimeter_items"] = [_mk_perimeter("per-1", kind=kind, state="proved", bound_contract_id="ctr-ghost", bound_control_id="ctl-1")]
        _re_inv(src_gc)
        rep_gc = csm.evaluate_contract_strength_mutation(**src_gc)
        assert rep_gc["verdict"] in (csm.VERDICT_BLOCKED, csm.VERDICT_UNKNOWN), (kind, rep_gc)
        assert rep_gc["verdict"] != csm.VERDICT_COMPLETE
        assert any("ghost_perimeter_contract_binding" in g for g in rep_gc["ghost_records"])

        # Real contract + ghost control (partial binding)
        src_gct = _base_complete_source()
        src_gct["perimeter_items"] = [_mk_perimeter("per-1", kind=kind, state="proved", bound_contract_id="ctr-1", bound_control_id="ctl-ghost")]
        _re_inv(src_gct)
        rep_gct = csm.evaluate_contract_strength_mutation(**src_gct)
        assert rep_gct["verdict"] != csm.VERDICT_COMPLETE, (kind, rep_gct)
        assert any("ghost_perimeter_control_binding" in g for g in rep_gct["ghost_records"])

        # Dropped both bindings while claiming proved -> blocked (no exemption by name!)
        src_drop = _base_complete_source()
        src_drop["perimeter_items"] = [_mk_perimeter("per-1", kind=kind, state="proved", claimed_covered=True, bound_contract_id=None, bound_control_id=None)]
        _re_inv(src_drop)
        rep_drop = csm.evaluate_contract_strength_mutation(**src_drop)
        assert rep_drop["verdict"] == csm.VERDICT_BLOCKED, (kind, rep_drop)
        assert rep_drop["perimeter_denominator"]["proved"] == 0

        # Bound id resolving to wrong record type (control id in bound_contract_id, contract id in bound_control_id)
        src_wt = _base_complete_source()
        src_wt["perimeter_items"] = [_mk_perimeter("per-1", kind=kind, state="proved", bound_contract_id="ctl-1", bound_control_id="ctr-1")]
        _re_inv(src_wt)
        rep_wt = csm.evaluate_contract_strength_mutation(**src_wt)
        assert rep_wt["verdict"] == csm.VERDICT_BLOCKED, (kind, rep_wt)
        assert any("wrong_record_type" in v for v in rep_wt["perimeter_violations"])

        # Benign alias-canonicalized real binding completes for every non-unchecked kind
        src_ok = _base_complete_source()
        src_ok["perimeter_items"] = [_mk_perimeter("per-1", kind=kind, state="proved", bound_contract_id="CTR_1", bound_control_id="CTL_1")]
        _re_inv(src_ok)
        rep_ok = csm.evaluate_contract_strength_mutation(**src_ok)
        assert rep_ok["verdict"] == csm.VERDICT_COMPLETE, (kind, rep_ok["reasons"])
        assert rep_ok["perimeter_denominator"]["proved"] == 1

    # Cross-contract mismatched binding (contract ctr-1 + control belonging to ctr-2) -> blocked
    src_mm = _base_complete_source()
    src_mm["contracts"].append(_mk_contract("ctr-2", dig=DIG_CTR_2_V1))
    src_mm["mutations"].append(_mk_mutation("mut-3", "ctr-2", dig=DIG_CTR_2_V1))
    src_mm["controls"].append(_mk_control("ctl-2", "ctr-2", "bug-2", mid="mut-3", dig=DIG_CTR_2_V1))
    src_mm["perimeter_items"] = [_mk_perimeter("per-1", kind="verified_boundary", state="proved", bound_contract_id="ctr-1", bound_control_id="ctl-2")]
    _re_inv(src_mm, claimed_proved=2, claimed_killed=3, claimed_survived=0, claimed_complete=True)
    rep_mm = csm.evaluate_contract_strength_mutation(**src_mm)
    assert rep_mm["verdict"] == csm.VERDICT_BLOCKED
    assert any("contract_control_mismatch" in v for v in rep_mm["perimeter_violations"])

    # Contradictory duplicate perimeter item (real vs ghost binding) -> blocked
    src_cd = _base_complete_source()
    src_cd["perimeter_items"].append(
        _mk_perimeter("PER_1", kind="verified_boundary", state="proved", bound_contract_id="ctr-ghost", bound_control_id="ctl-ghost")
    )
    _re_inv(src_cd)
    rep_cd = csm.evaluate_contract_strength_mutation(**src_cd)
    assert rep_cd["verdict"] == csm.VERDICT_BLOCKED
    assert any("contradictory_duplicate_perimeter" in c for c in rep_cd["contradictions"])

    # Unchecked surface with ghost binding is also caught (no exemption)
    src_uc = _base_complete_source()
    src_uc["perimeter_items"].append(
        _mk_perimeter("per-uc", kind="unchecked_surface", state="unproved", claimed_covered=False, bound_contract_id="ctr-ghost", bound_control_id=None)
    )
    src_uc["declared_scope"] = "bounded_case"
    src_uc["declared_label"] = None
    _re_inv(src_uc, scope="bounded_case")
    rep_uc = csm.evaluate_contract_strength_mutation(**src_uc)
    assert any("ghost_perimeter_contract_binding" in g for g in rep_uc["ghost_records"])


def test_item0_residual2_declared_effects_reconciled_with_pure_flag() -> None:
    for eff in ("fs_read", "fs_write", "network", "shell", "process", "env_read"):
        # Declared non-pure, observed pure, declared_pure=True -> BLOCKED, never pure_verified=1!
        src = _base_complete_source()
        src["contracts"][0] = _mk_contract("ctr-1", declared_pure=True, declared_effects=[eff], observed_effects=["pure"])
        rep = csm.evaluate_contract_strength_mutation(**src)
        assert rep["verdict"] == csm.VERDICT_BLOCKED, eff
        assert rep["effect_denominator"]["pure_verified"] == 0
        assert any("declared_pure_contradicts_effects" in v for v in rep["effect_violations"])

        # Honestly declared-effectful (declared_pure=False) completes as declared_effectful, NEVER pure!
        for obs in (["pure"], [eff]):
            src_ef = _base_complete_source()
            src_ef["contracts"][0] = _mk_contract("ctr-1", declared_pure=False, declared_effects=[eff], observed_effects=obs)
            rep_ef = csm.evaluate_contract_strength_mutation(**src_ef)
            assert rep_ef["verdict"] == csm.VERDICT_COMPLETE, (eff, obs, rep_ef["reasons"])
            assert rep_ef["effect_denominator"]["declared_effectful"] == 1
            assert rep_ef["effect_denominator"]["pure_verified"] == 0

    # Encoded non-pure effect spelling (base64 & percent-encoded) never passes as pure
    for enc_eff in (base64.b64encode(b"shell").decode("ascii"), "%73%68%65%6c%6c", "cHVyZQ=="):
        src_enc = _base_complete_source()
        src_enc["contracts"][0] = _mk_contract("ctr-1", declared_pure=True, declared_effects=[enc_eff], observed_effects=["pure"])
        src_enc["declared_label"] = None
        _re_inv(src_enc)
        rep_enc = csm.evaluate_contract_strength_mutation(**src_enc)
        assert rep_enc["verdict"] != csm.VERDICT_COMPLETE, enc_eff
        assert rep_enc["effect_denominator"]["pure_verified"] == 0

    # Dropped declared effect (empty list) -> unknown, never pure!
    src_empty = _base_complete_source()
    src_empty["contracts"][0] = _mk_contract("ctr-1", declared_pure=True, declared_effects=[], observed_effects=["pure"])
    src_empty["declared_label"] = None
    _re_inv(src_empty)
    rep_empty = csm.evaluate_contract_strength_mutation(**src_empty)
    assert rep_empty["verdict"] == csm.VERDICT_UNKNOWN
    assert rep_empty["effect_denominator"]["pure_verified"] == 0

    # Pure mixed with non-pure in same effect list -> blocked
    src_mix = _base_complete_source()
    src_mix["contracts"][0] = _mk_contract("ctr-1", declared_pure=False, declared_effects=["pure", "shell"], observed_effects=["pure"])
    rep_mix = csm.evaluate_contract_strength_mutation(**src_mix)
    assert rep_mix["verdict"] == csm.VERDICT_BLOCKED
    assert rep_mix["effect_denominator"]["pure_verified"] == 0

    # Benign declared+observed pure with declared_pure=True completes pure
    rep_ok = csm.evaluate_contract_strength_mutation(**_base_complete_source())
    assert rep_ok["verdict"] == csm.VERDICT_COMPLETE
    assert rep_ok["effect_denominator"]["pure_verified"] == 1


def test_item0_residual3_contract_bound_spec_closed_set() -> None:
    # Null / empty / whitespace / garbage / inverted / encoded bound_spec on proved contract -> never complete
    for bad_bs in (None, "", "   ", "banana", "[10, 0]", "between 10 and 0", "0%3C%3Dx%3C%3D10", base64.b64encode(b"0<=x<=10").decode("ascii")):
        src = _base_complete_source()
        src["contracts"][0] = _mk_contract("ctr-1", kind="postcondition", bound_spec=bad_bs)
        rep = csm.evaluate_contract_strength_mutation(**src)
        assert rep["verdict"] != csm.VERDICT_COMPLETE, (bad_bs, rep)
        assert rep["contract_denominator"]["proved"] == 0

    # Bound form valid for the WRONG contract_kind -> blocked
    for ckind, wrong_bs in (
        ("pure_spec", "0<=x<=10"),
        ("pure_spec", "type:int"),
        ("type_bound", "pure"),
        ("type_bound", "monotonic(x)"),
        ("precondition", "pure"),
    ):
        src_wk = _base_complete_source()
        src_wk["contracts"][0] = _mk_contract("ctr-1", kind=ckind, bound_spec=wrong_bs)
        rep_wk = csm.evaluate_contract_strength_mutation(**src_wk)
        assert rep_wk["verdict"] == csm.VERDICT_BLOCKED, (ckind, wrong_bs, rep_wk)
        assert any("contract_bound_form_wrong_for_kind" in v for v in rep_wk["contract_violations"])

    # Benign bound spellings for every contract kind still complete
    benign_cases = (
        ("precondition", "0<=x<=10"),
        ("precondition", "type:int"),
        ("precondition", "x != null"),
        ("postcondition", "[0, 10]"),
        ("postcondition", "between 0 and 10"),
        ("postcondition", "len(x) >= 1"),
        ("invariant", "x >= 0"),
        ("invariant", "monotonic(x)"),
        ("type_bound", "type:str"),
        ("type_bound", "isinstance(x, int)"),
        ("type_bound", "0..10"),
        ("pure_spec", "pure"),
        ("pure_spec", "no_side_effects"),
    )
    for ckind, good_bs in benign_cases:
        src_ok = _base_complete_source()
        src_ok["contracts"][0] = _mk_contract("ctr-1", kind=ckind, bound_spec=good_bs)
        rep_ok = csm.evaluate_contract_strength_mutation(**src_ok)
        assert rep_ok["verdict"] == csm.VERDICT_COMPLETE, (ckind, good_bs, rep_ok["reasons"])
        assert rep_ok["contract_denominator"]["proved"] == 1


def test_item0_residual5b_tautological_bounds_unbound_control_empty_perimeter() -> None:
    # Tautological / vacuous bound_spec values must NOT prove a contract
    for ckind, bad_bs in (
        ("postcondition", "x==x"),
        ("precondition", "x == x"),
        ("invariant", "x <= x"),
        ("postcondition", "x >= x"),
        ("postcondition", "x != x"),
        ("postcondition", "len(x)>=0"),
        ("postcondition", "len(x) > -1"),
        ("postcondition", "len(x) < 0"),
        ("type_bound", "isinstance(x, object)"),
        ("type_bound", "type:object"),
        ("type_bound", "type:any"),
        ("type_bound", "x: object"),
    ):
        src = _base_complete_source()
        src["contracts"][0] = _mk_contract("ctr-1", kind=ckind, bound_spec=bad_bs)
        rep = csm.evaluate_contract_strength_mutation(**src)
        assert rep["verdict"] != csm.VERDICT_COMPLETE, (ckind, bad_bs, rep)
        assert rep["contract_denominator"]["proved"] == 0

    # Control with mutation_id=None -> never complete (unbound control mutation)
    src_ctl = _base_complete_source()
    src_ctl["controls"][0] = _mk_control("ctl-1", "ctr-1", "bug-1", mid=None)
    rep_ctl = csm.evaluate_contract_strength_mutation(**src_ctl)
    assert rep_ctl["verdict"] != csm.VERDICT_COMPLETE
    assert rep_ctl["control_denominator"]["unknown"] == 1
    assert any("unbound_control_mutation:ctl-1" in g for g in rep_ctl["ghost_records"])

    # Empty perimeter_items under whole_surface -> UNKNOWN (zero denominator with whole scope!)
    src_ep = _base_complete_source()
    src_ep["perimeter_items"] = []
    src_ep["declared_scope"] = "whole_surface"
    src_ep["declared_label"] = None
    _re_inv(src_ep, scope="whole_surface")
    rep_ep = csm.evaluate_contract_strength_mutation(**src_ep)
    assert rep_ep["verdict"] == csm.VERDICT_UNKNOWN
    assert rep_ep["perimeter_denominator"]["perimeter_items_total"] == 0
    assert any("zero_perimeter_denominator_under_whole_surface_claim" in r for r in rep_ep["reasons"])

    # Forged resealed empty perimeter under whole_surface rejected by shared verdict_shape_guard
    forged_ep = dict(rep_ep)
    forged_ep["verdict"] = csm.VERDICT_COMPLETE
    forged_ep["strength_phase"] = "reconciled"
    forged_ep["reasons"] = []
    forged_ep["report_seal"] = csm.compute_report_seal(forged_ep)
    with pytest.raises(csm.ContractStrengthMutationFailure):
        csm.verify_report_seal_and_rederive(forged_ep)

    # Benign controls still complete
    rep_ok = csm.evaluate_contract_strength_mutation(**_base_complete_source())
    assert rep_ok["verdict"] == csm.VERDICT_COMPLETE
