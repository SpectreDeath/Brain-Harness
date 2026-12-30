"""Comprehensive core, probe, and negative-test suite for PiRoam #5 place-inheritance provenance."""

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

from _compose import place_inheritance as pip  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T1 = "2026-12-30T11:00:00Z"
T_FUTURE = "2026-12-31T12:00:00Z"

DIG_A = pip.compute_digest("item-alpha-g")
DIG_B = pip.compute_digest("item-alpha-ws")
DIG_C = pip.compute_digest("item-beta-tool")
DIG_D = pip.compute_digest("item-gamma-skill")
DIG_E = pip.compute_digest("item-gamma-tool")


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out.pop(key, None)
    out[key] = fn(out)
    return out


def _mk_place(
    place_id: str,
    place_kind: str,
    parent_place_id: str | None = None,
    *,
    visibility: str = "shared",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": pip.PLACE_SCHEMA,
            "place_id": place_id,
            "place_kind": place_kind,
            "parent_place_id": parent_place_id,
            "visibility": visibility,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        pip.compute_place_seal,
        "place_seal",
    )


def _mk_item(
    item_id: str,
    place_id: str,
    item_name: str,
    item_kind: str,
    item_digest: str | None = None,
    *,
    declared_order: int | None = 1,
    flows_in: bool = False,
    flows_out: bool = False,
    exposed_to: str | None = None,
    reachable: bool = True,
    status_claim: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": pip.ITEM_SCHEMA,
            "item_id": item_id,
            "place_id": place_id,
            "item_name": item_name,
            "item_kind": item_kind,
            "item_digest": item_digest or pip.compute_digest(item_id),
            "declared_order": declared_order,
            "flows_in_from_ancestor": flows_in,
            "flows_out_to_ancestor": flows_out,
            "exposed_to_place_id": exposed_to,
            "reachable_on_describe": reachable,
            "declared_status_claim": status_claim,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        pip.compute_item_seal,
        "item_seal",
    )


def _mk_override(
    override_id: str,
    place_id: str,
    item_id: str,
    overrides_item_id: str | None,
    overrides_from_place_id: str | None,
    *,
    override_rule: str = "explicit_override",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": pip.OVERRIDE_SCHEMA,
            "override_id": override_id,
            "place_id": place_id,
            "item_id": item_id,
            "overrides_item_id": overrides_item_id,
            "overrides_from_place_id": overrides_from_place_id,
            "override_rule": override_rule,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        pip.compute_override_seal,
        "override_seal",
    )


def _mk_disable(
    disable_id: str,
    place_id: str,
    target_item_id: str,
    *,
    target_item_name: str | None = None,
    target_item_kind: str = "tool",
    target_place_id: str | None = None,
    disable_action: str = "disable",
    reenable_rule: str | None = None,
    lifts_disable_id: str | None = None,
    still_reachable: bool = False,
    in_effective_claim: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": pip.DISABLE_SCHEMA,
            "disable_id": disable_id,
            "place_id": place_id,
            "target_item_id": target_item_id,
            "target_item_name": target_item_name,
            "target_item_kind": target_item_kind,
            "target_place_id": target_place_id,
            "disable_action": disable_action,
            "reenable_rule": reenable_rule,
            "lifts_disable_id": lifts_disable_id,
            "still_reachable_on_describe": still_reachable,
            "in_effective_set_claim": in_effective_claim,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        pip.compute_disable_seal,
        "disable_seal",
    )


def _mk_session(
    session_id: str,
    place_id: str,
    *,
    effective_claims: list[str] | None = None,
    describe_items: list[str] | None = None,
    prompt_items: list[str] | None = None,
    prompt_order_claimed: list[str] | None = None,
    order_rule: str | None = "declared_order_asc",
    inh_from: list[str] | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": pip.SESSION_SCHEMA,
            "session_id": session_id,
            "place_id": place_id,
            "fleet_id": fleet_id,
            "surface": surface,
            "effective_set_claims": effective_claims,
            "describe_surface_items": describe_items,
            "prompt_items": prompt_items,
            "prompt_order_claimed": prompt_order_claimed,
            "declared_order_rule": order_rule,
            "declared_inherited_from_place_ids": inh_from,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        pip.compute_session_seal,
        "session_seal",
    )


def _mk_inv(
    places: list[dict[str, Any]],
    items: list[dict[str, Any]],
    overrides: list[dict[str, Any]],
    disables: list[dict[str, Any]],
    sessions: list[dict[str, Any]],
    *,
    scope: str | None = "bounded_case",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    label: str | None = None,
    inv_id: str = "inv-case-a",
) -> dict[str, Any]:
    p_ids = [p["place_id"] for p in places]
    i_ids = [i["item_id"] for i in items]
    o_ids = [o["override_id"] for o in overrides]
    d_ids = [d["disable_id"] for d in disables]
    s_ids = [s["session_id"] for s in sessions]
    return _seal(
        {
            "schema": pip.INVENTORY_SCHEMA,
            "inventory_id": inv_id,
            "declared_place_count": len(set(p_ids)),
            "declared_place_ids": p_ids,
            "declared_item_count": len(set(i_ids)),
            "declared_item_ids": i_ids,
            "declared_override_count": len(set(o_ids)),
            "declared_override_ids": o_ids,
            "declared_disable_count": len(set(d_ids)),
            "declared_disable_ids": d_ids,
            "declared_session_count": len(set(s_ids)),
            "declared_session_ids": s_ids,
            "declared_scope": scope,
            "fleet_id": fleet_id,
            "surface": surface,
            "declared_label": label,
        },
        pip.compute_inventory_seal,
        "inventory_seal",
    )


def _base_complete_source(*, surface: str = "generic_fixture", fleet_id: str = "fleet-a") -> dict[str, Any]:
    places = [
        _mk_place("place-g1", "global", None, fleet_id=fleet_id, surface=surface, label="complete_verified"),
        _mk_place("place-ws1", "workspace", "place-g1", fleet_id=fleet_id, surface=surface, label="reconciled"),
        _mk_place("place-s1", "session", "place-ws1", fleet_id=fleet_id, surface=surface, label="effective_set_verified"),
    ]
    items = [
        _mk_item("it-g-alpha", "place-g1", "alpha", "instruction", DIG_A, declared_order=1, status_claim="overridden", fleet_id=fleet_id, surface=surface),
        _mk_item("it-ws-alpha", "place-ws1", "alpha", "instruction", DIG_B, declared_order=1, status_claim="effective", fleet_id=fleet_id, surface=surface),
        _mk_item("it-g-beta", "place-g1", "beta", "tool", DIG_C, declared_order=2, reachable=False, status_claim="disabled", fleet_id=fleet_id, surface=surface),
        _mk_item("it-g-gamma-skill", "place-g1", "gamma", "skill", DIG_D, declared_order=3, status_claim="effective", fleet_id=fleet_id, surface=surface),
        _mk_item("it-s-gamma-tool", "place-s1", "gamma", "tool", DIG_E, declared_order=4, status_claim="effective", fleet_id=fleet_id, surface=surface),
    ]
    overrides = [
        _mk_override("ov-1", "place-ws1", "it-ws-alpha", "it-g-alpha", "place-g1", fleet_id=fleet_id, surface=surface, label="override_reconciled"),
    ]
    disables = [
        _mk_disable("dis-1", "place-ws1", "it-g-beta", target_item_name="beta", target_item_kind="tool", target_place_id="place-g1", fleet_id=fleet_id, surface=surface, label="verified"),
    ]
    eff = ["it-ws-alpha", "it-g-gamma-skill", "it-s-gamma-tool"]
    sessions = [
        _mk_session(
            "ses-1",
            "place-s1",
            effective_claims=eff,
            describe_items=eff,
            prompt_items=eff,
            prompt_order_claimed=eff,
            order_rule="declared_order_asc",
            fleet_id=fleet_id,
            surface=surface,
            label="verified",
        )
    ]
    inv = _mk_inv(places, items, overrides, disables, sessions, fleet_id=fleet_id, surface=surface, label="reconciled")
    return {
        "inheritance_run_id": "case-a-complete",
        "surface": surface,
        "fleet_id": fleet_id,
        "inventory": inv,
        "places": places,
        "items": items,
        "overrides": overrides,
        "disables": disables,
        "sessions": sessions,
        "policy": None,
        "declared_label": "effective_set_verified",
        "declared_scope": "bounded_case",
        "as_of_utc": AS_OF,
    }


# ---------------------------------------------------------------------------
# 1. Core benign & lifecycle cases
# ---------------------------------------------------------------------------


def test_complete_case_reconciles_all_denominators_and_keeps_kinds_separate() -> None:
    src = _base_complete_source()
    rep = pip.evaluate_place_inheritance(**src)
    assert rep["verdict"] == pip.VERDICT_COMPLETE
    assert rep["inheritance_phase"] == "reconciled"
    assert rep["absence_claimable"] is False
    assert rep["inheritance_denominator"] == {
        "declared_total": 5,
        "effective": 3,
        "overridden": 1,
        "disabled": 1,
        "shadowed": 0,
        "private_blocked": 0,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["override_chain_denominator"] == {
        "declared_overrides_total": 1,
        "valid_resolved": 1,
        "broken_link": 0,
        "cycle_or_self": 0,
        "nonexistent_target": 0,
        "unknown_override": 0,
        "reconciled": True,
    }
    assert rep["prompt_assembly_denominator"] == {
        "effective_total": 3,
        "prompt_total": 3,
        "in_both": 3,
        "effective_not_in_prompt": 0,
        "prompt_not_in_effective": 0,
        "union_total": 3,
        "reconciled": True,
    }
    # Loser retained in provenance
    alpha_rec = next(r for r in rep["per_session_effective"]["ses-1"] if r["item_id"] == "it-g-alpha")
    assert alpha_rec["outcome"] == "overridden"
    assert alpha_rec["loser_provenance"]["loser_item_id"] == "it-g-alpha"
    assert alpha_rec["loser_provenance"]["loser_digest"] == DIG_A
    # Same-name different-kind gamma skill vs gamma tool both effective
    gammas = [r for r in rep["per_session_effective"]["ses-1"] if r["item_name"] == "gamma"]
    assert {g["item_kind"] for g in gammas} == {"skill", "tool"}
    assert all(g["outcome"] == "effective" for g in gammas)


def test_private_place_blocks_inheritance_and_counts_private_blocked_in_denominator() -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-s1", "session", "place-g1", visibility="private"),
    ]
    items = [
        _mk_item("it-g1", "place-g1", "cfg", "instruction", declared_order=1),
        _mk_item("it-s1", "place-s1", "local-note", "instruction", declared_order=2),
    ]
    sessions = [
        _mk_session("ses-priv", "place-s1", effective_claims=["it-s1"], describe_items=["it-s1"], prompt_items=["it-s1"], prompt_order_claimed=["it-s1"]),
    ]
    inv = _mk_inv(places, items, [], [], sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="priv-clean", inventory=inv, places=places, items=items, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep["verdict"] == pip.VERDICT_COMPLETE
    assert rep["inheritance_denominator"]["private_blocked"] == 1
    assert rep["inheritance_denominator"]["declared_total"] == 2
    assert rep["inheritance_denominator"]["effective"] == 1


def test_private_boundary_leaks_blocked_both_directions() -> None:
    # Ancestor config flowing in
    places = [_mk_place("place-g1", "global", None), _mk_place("place-s1", "session", "place-g1", visibility="private")]
    items = [_mk_item("it-s1", "place-s1", "cfg", "instruction", flows_in=True)]
    sessions = [_mk_session("ses-1", "place-s1", prompt_items=["it-s1"])]
    inv = _mk_inv(places, items, [], [], sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="leak-in", inventory=inv, places=places, items=items, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep["verdict"] == pip.VERDICT_BLOCKED
    assert rep["counts"]["private_boundary_leaks_count"] >= 1

    # Private content flowing out
    items2 = [_mk_item("it-s1", "place-s1", "secret-ctx", "instruction", flows_out=True)]
    inv2 = _mk_inv(places, items2, [], [], sessions)
    rep2 = pip.evaluate_place_inheritance(
        inheritance_run_id="leak-out", inventory=inv2, places=places, items=items2, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep2["verdict"] == pip.VERDICT_BLOCKED
    assert rep2["counts"]["private_boundary_leaks_count"] >= 1


def test_shadow_without_override_and_prompt_mismatch_yield_partial() -> None:
    places = [_mk_place("place-g1", "global", None), _mk_place("place-s1", "session", "place-g1")]
    items = [
        _mk_item("it-g1", "place-g1", "alpha", "instruction", declared_order=1),
        _mk_item("it-s1", "place-s1", "alpha", "instruction", declared_order=1),
        _mk_item("it-s2", "place-s1", "beta", "tool", declared_order=2),
    ]
    sessions = [_mk_session("ses-1", "place-s1", effective_claims=["it-s1", "it-s2"], describe_items=["it-s1", "it-s2"], prompt_items=["it-s1"])]
    inv = _mk_inv(places, items, [], [], sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="partial-case", inventory=inv, places=places, items=items, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep["verdict"] == pip.VERDICT_PARTIAL
    assert rep["inheritance_denominator"]["shadowed"] == 1
    assert rep["prompt_assembly_denominator"]["effective_not_in_prompt"] == 1


def test_disable_still_reachable_and_silent_reenable_blocked() -> None:
    places = [_mk_place("place-g1", "global", None), _mk_place("place-s1", "session", "place-g1")]
    items = [_mk_item("it-g1", "place-g1", "tool-x", "tool", reachable=True)]
    disables = [_mk_disable("dis-1", "place-s1", "it-g1", target_item_name="tool-x", target_item_kind="tool", target_place_id="place-g1", still_reachable=True)]
    sessions = [_mk_session("ses-1", "place-s1", effective_claims=["it-g1"], describe_items=["it-g1"], prompt_items=["it-g1"])]
    inv = _mk_inv(places, items, [], disables, sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="dis-reach", inventory=inv, places=places, items=items, disables=disables, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep["verdict"] == pip.VERDICT_BLOCKED
    assert rep["counts"]["contradictions_count"] >= 1
    assert rep["counts"]["disable_violations_count"] >= 1


def test_explicit_reenable_with_rule_and_provenance_accepted() -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-ws1", "workspace", "place-g1"),
        _mk_place("place-s1", "session", "place-ws1"),
    ]
    items = [_mk_item("it-g1", "place-g1", "tool-x", "tool", reachable=True, declared_order=1)]
    disables = [
        _mk_disable("dis-1", "place-ws1", "it-g1", target_item_name="tool-x", target_item_kind="tool", target_place_id="place-g1", disable_action="disable"),
        _mk_disable("dis-2", "place-s1", "it-g1", target_item_name="tool-x", target_item_kind="tool", target_place_id="place-g1", disable_action="re_enable", reenable_rule="explicit_reenable", lifts_disable_id="dis-1"),
    ]
    sessions = [_mk_session("ses-1", "place-s1", effective_claims=["it-g1"], describe_items=["it-g1"], prompt_items=["it-g1"], prompt_order_claimed=["it-g1"])]
    inv = _mk_inv(places, items, [], disables, sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="reenable-ok", inventory=inv, places=places, items=items, disables=disables, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep["verdict"] == pip.VERDICT_COMPLETE
    assert rep["per_session_effective"]["ses-1"][0]["reenabled_by"] == "dis-2"


def test_override_self_cycle_nonexistent_and_cross_kind_blocked() -> None:
    places = [_mk_place("place-g1", "global", None), _mk_place("place-s1", "session", "place-g1")]
    items = [
        _mk_item("it-g1", "place-g1", "alpha", "instruction"),
        _mk_item("it-s1", "place-s1", "alpha", "instruction"),
        _mk_item("it-s2", "place-s1", "alpha", "tool"),
    ]
    # Self override
    ov_self = [_mk_override("ov-self", "place-s1", "it-s1", "it-s1", "place-s1")]
    s1 = [_mk_session("ses-1", "place-s1", prompt_items=["it-s1", "it-s2"])]
    rep_self = pip.evaluate_place_inheritance(
        inheritance_run_id="ov-self", inventory=_mk_inv(places, items, ov_self, [], s1), places=places, items=items, overrides=ov_self, sessions=s1, as_of_utc=AS_OF
    )
    assert rep_self["verdict"] == pip.VERDICT_BLOCKED
    assert rep_self["override_chain_denominator"]["cycle_or_self"] == 1

    # Cycle
    ov_cyc = [
        _mk_override("ov-a", "place-s1", "it-s1", "it-g1", "place-g1"),
        _mk_override("ov-b", "place-g1", "it-g1", "it-s1", "place-s1"),
    ]
    rep_cyc = pip.evaluate_place_inheritance(
        inheritance_run_id="ov-cyc", inventory=_mk_inv(places, items, ov_cyc, [], s1), places=places, items=items, overrides=ov_cyc, sessions=s1, as_of_utc=AS_OF
    )
    assert rep_cyc["verdict"] == pip.VERDICT_BLOCKED
    assert rep_cyc["override_chain_denominator"]["cycle_or_self"] == 2

    # Nonexistent target
    ov_ne = [_mk_override("ov-ne", "place-s1", "it-s1", "it-missing", "place-g1")]
    rep_ne = pip.evaluate_place_inheritance(
        inheritance_run_id="ov-ne", inventory=_mk_inv(places, items, ov_ne, [], s1), places=places, items=items, overrides=ov_ne, sessions=s1, as_of_utc=AS_OF
    )
    assert rep_ne["verdict"] == pip.VERDICT_BLOCKED
    assert rep_ne["override_chain_denominator"]["nonexistent_target"] == 1

    # Cross-kind
    ov_xk = [_mk_override("ov-xk", "place-s1", "it-s2", "it-g1", "place-g1")]
    rep_xk = pip.evaluate_place_inheritance(
        inheritance_run_id="ov-xk", inventory=_mk_inv(places, items, ov_xk, [], s1), places=places, items=items, overrides=ov_xk, sessions=s1, as_of_utc=AS_OF
    )
    assert rep_xk["verdict"] == pip.VERDICT_BLOCKED
    assert any("cross_kind_override_refused" in v for v in rep_xk["override_violations"])


def test_override_broken_link_skipping_intermediate_level_is_unknown() -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-ws1", "workspace", "place-g1"),
        _mk_place("place-s1", "session", "place-ws1"),
    ]
    items = [
        _mk_item("it-g1", "place-g1", "alpha", "instruction"),
        _mk_item("it-ws1", "place-ws1", "alpha", "instruction"),
        _mk_item("it-s1", "place-s1", "alpha", "instruction"),
    ]
    ov = [_mk_override("ov-skip", "place-s1", "it-s1", "it-g1", "place-g1")]
    sessions = [_mk_session("ses-1", "place-s1", prompt_items=["it-s1"])]
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="ov-skip", inventory=_mk_inv(places, items, ov, [], sessions), places=places, items=items, overrides=ov, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep["verdict"] == pip.VERDICT_UNKNOWN
    assert rep["override_chain_denominator"]["broken_link"] == 1
    assert any("skipped_intermediate_level_in_chain" in x for x in rep["override_chain_broken"])


def test_ambiguous_same_level_duplicate_is_unknown_never_last_wins() -> None:
    places = [_mk_place("place-g1", "global", None), _mk_place("place-s1", "session", "place-g1")]
    items = [
        _mk_item("it-1", "place-s1", "dup-name", "tool"),
        _mk_item("it-2", "place-s1", "dup-name", "tool"),
    ]
    sessions = [_mk_session("ses-1", "place-s1", prompt_items=["it-1"])]
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="ambig-dup", inventory=_mk_inv(places, items, [], [], sessions), places=places, items=items, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep["verdict"] == pip.VERDICT_UNKNOWN
    assert rep["counts"]["ambiguous_duplicates_count"] == 1
    assert rep["inheritance_denominator"]["unknown"] == 2


# ---------------------------------------------------------------------------
# 2. Five tailored probes
# ---------------------------------------------------------------------------


def test_probe_inventory_completeness_unknown_kinds_and_weakening() -> None:
    src = _base_complete_source()
    # Absent inventory -> unknown
    src_no_inv = dict(src, inventory=None)
    assert pip.evaluate_place_inheritance(**src_no_inv)["verdict"] == pip.VERDICT_UNKNOWN

    # Unknown place kind & item kind retained as unknown (never dropped)
    places = [_mk_place("place-g1", "global", None), _mk_place("place-x", "alien_kind", "place-g1")]
    items = [_mk_item("it-1", "place-g1", "alpha", "quantum_kind")]
    sessions = [_mk_session("ses-1", "place-x", prompt_items=[])]
    rep_unk = pip.evaluate_place_inheritance(
        inheritance_run_id="unk-kinds", inventory=_mk_inv(places, items, [], [], sessions), places=places, items=items, sessions=sessions, as_of_utc=AS_OF
    )
    assert rep_unk["verdict"] == pip.VERDICT_UNKNOWN
    assert rep_unk["counts"]["unknown_place_kinds_count"] == 1
    assert rep_unk["counts"]["unknown_item_kinds_count"] == 1

    # Inventory weakening against reference_inventory -> blocked
    ref_inv = {"item_ids": [i["item_id"] for i in src["items"]] + ["it-dropped"]}
    rep_weak = pip.evaluate_place_inheritance(**dict(src, reference_inventory=ref_inv))
    assert rep_weak["verdict"] == pip.VERDICT_BLOCKED
    assert rep_weak["counts"]["inventory_weakening_count"] >= 1

    # Duplicate record ID deduped and flagged unknown
    src_dup = copy.deepcopy(src)
    src_dup["items"].append(copy.deepcopy(src_dup["items"][0]))
    rep_dup = pip.evaluate_place_inheritance(**src_dup)
    assert rep_dup["verdict"] == pip.VERDICT_UNKNOWN
    assert rep_dup["counts"]["duplicate_items_count"] == 1


def test_probe_metamorphic_surface_form_preserving_and_inverting() -> None:
    src = _base_complete_source()
    base = pip.evaluate_place_inheritance(**src)
    assert base["verdict"] == pip.VERDICT_COMPLETE

    # Meaning-preserving: reversed list order, shuffled dict keys, uppercase digest, place-id spelling variant
    src_shuf = copy.deepcopy(src)
    src_shuf["places"] = list(reversed(src_shuf["places"]))
    src_shuf["items"] = [{k: v for k, v in reversed(list(it.items()))} for it in reversed(src_shuf["items"])]
    # Re-seal after changing digest case to uppercase
    it0 = dict(src_shuf["items"][0])
    it0["item_digest"] = it0["item_digest"].replace("sha256:", "SHA256:").upper()
    it0["item_seal"] = pip.compute_item_seal(it0)
    src_shuf["items"][0] = it0
    rep_shuf = pip.evaluate_place_inheritance(**src_shuf)
    assert rep_shuf["verdict"] == base["verdict"]
    assert rep_shuf["inheritance_denominator"] == base["inheritance_denominator"]

    # Place-id spelling variant on reference (hyphen vs underscore, upper vs lower)
    src_spell = copy.deepcopy(src)
    ov0 = dict(src_spell["overrides"][0])
    ov0["overrides_from_place_id"] = "PLACE_G1"
    ov0["override_seal"] = pip.compute_override_seal(ov0)
    src_spell["overrides"][0] = ov0
    assert pip.evaluate_place_inheritance(**src_spell)["verdict"] == pip.VERDICT_COMPLETE

    # Meaning-inverting: inherited <-> shadowed flip (status claim mismatch)
    src_flip = copy.deepcopy(src)
    f_it = dict(src_flip["items"][1])
    f_it["declared_status_claim"] = "shadowed"
    f_it["item_seal"] = pip.compute_item_seal(f_it)
    src_flip["items"][1] = f_it
    assert pip.evaluate_place_inheritance(**src_flip)["verdict"] == pip.VERDICT_BLOCKED

    # Meaning-inverting: private <-> shared flip (making workspace private breaks inheritance)
    src_priv = copy.deepcopy(src)
    ws = dict(src_priv["places"][1])
    ws["visibility"] = "private"
    ws["place_seal"] = pip.compute_place_seal(ws)
    src_priv["places"][1] = ws
    assert pip.evaluate_place_inheritance(**src_priv)["verdict"] != pip.VERDICT_COMPLETE

    # Meaning-inverting: ancestor <-> descendant swap
    src_swap = copy.deepcopy(src)
    g = dict(src_swap["places"][0])
    g["parent_place_id"] = "place-s1"
    g["place_seal"] = pip.compute_place_seal(g)
    src_swap["places"][0] = g
    assert pip.evaluate_place_inheritance(**src_swap)["verdict"] == pip.VERDICT_BLOCKED

    # Meaning-inverting: enable <-> disable flip (disable marked reachable)
    src_en = copy.deepcopy(src)
    d = dict(src_en["disables"][0])
    d["still_reachable_on_describe"] = True
    d["disable_seal"] = pip.compute_disable_seal(d)
    src_en["disables"][0] = d
    assert pip.evaluate_place_inheritance(**src_en)["verdict"] == pip.VERDICT_BLOCKED


@pytest.mark.parametrize(
    "held_out_label",
    [
        "mostly-inherited",
        "effectively-disabled",
        "private-ish",
        "semi-overridden",
        "almost-clean",
        "loosely-verified",
        "roughly reconciled",
        "not_inherited",
        "maybe_complete",
    ],
)
def test_probe_held_out_polarity_never_clean(held_out_label: str) -> None:
    src = _base_complete_source()
    src["declared_label"] = held_out_label
    rep = pip.evaluate_place_inheritance(**src)
    assert rep["verdict"] != pip.VERDICT_COMPLETE


@pytest.mark.parametrize("scope_syn", ["whole_fleet", "entire_inheritance", "wholefleet", "entireinheritance", "sitewide"])
def test_probe_denominators_subset_whole_scope_zero_place_and_depth_floor(scope_syn: str) -> None:
    src = _base_complete_source()
    src["declared_scope"] = scope_syn
    ref_inv = {"place_ids": ["place-g1", "place-ws1", "place-s1", "place-missing"]}
    rep = pip.evaluate_place_inheritance(**dict(src, reference_inventory=ref_inv))
    assert rep["verdict"] == pip.VERDICT_BLOCKED

    # Zero-item place with whole-scope label -> unknown
    places = [_mk_place("place-g1", "global", None), _mk_place("place-s1", "session", "place-g1")]
    sessions = [_mk_session("ses-1", "place-s1", prompt_items=[])]
    rep_z = pip.evaluate_place_inheritance(
        inheritance_run_id="zero-place",
        inventory=_mk_inv(places, [], [], [], sessions, scope=scope_syn),
        places=places,
        items=[],
        sessions=sessions,
        declared_scope=scope_syn,
        as_of_utc=AS_OF,
    )
    assert rep_z["verdict"] == pip.VERDICT_UNKNOWN

    # Boundary chain depth at floor accepted, beyond floor blocked
    src_floor = _base_complete_source()
    src_floor["policy"] = {"schema": pip.POLICY_SCHEMA, "max_chain_depth": 3}
    assert pip.evaluate_place_inheritance(**src_floor)["verdict"] == pip.VERDICT_COMPLETE
    src_over = _base_complete_source()
    src_over["policy"] = {"schema": pip.POLICY_SCHEMA, "max_chain_depth": 2}
    assert pip.evaluate_place_inheritance(**src_over)["verdict"] == pip.VERDICT_BLOCKED


@pytest.mark.parametrize(
    "enc_label",
    [
        base64.b64encode(b"not verified").decode("ascii"),
        "not%20verified",
        "in\u200bherited",
        "\uff4e\uff4f\uff54 verified",
        "not=20verified",
    ],
)
def test_probe_record_binding_declared_labels_encoded_forms(enc_label: str) -> None:
    for section in ("places", "items", "overrides", "disables", "sessions"):
        src = _base_complete_source()
        rec = dict(src[section][0])
        rec["declared_label"] = enc_label
        seal_fn, seal_key = {
            "places": (pip.compute_place_seal, "place_seal"),
            "items": (pip.compute_item_seal, "item_seal"),
            "overrides": (pip.compute_override_seal, "override_seal"),
            "disables": (pip.compute_disable_seal, "disable_seal"),
            "sessions": (pip.compute_session_seal, "session_seal"),
        }[section]
        rec[seal_key] = seal_fn(rec)
        src[section][0] = rec
        rep = pip.evaluate_place_inheritance(**src)
        assert rep["verdict"] != pip.VERDICT_COMPLETE, f"{section} accepted {enc_label!r}"


# ---------------------------------------------------------------------------
# 3. Full negative-test matrix
# ---------------------------------------------------------------------------


def test_matrix_missing_empty_null_never_fabricates_pass() -> None:
    rep = pip.evaluate_place_inheritance(inheritance_run_id="empty-run", as_of_utc=AS_OF)
    assert rep["verdict"] == pip.VERDICT_UNKNOWN
    assert rep["absence_claimable"] is False


def test_matrix_type_coercion_and_policy_flips_raise() -> None:
    src = _base_complete_source()
    for bad_policy in (
        {"schema": pip.POLICY_SCHEMA, "require_valid_seals": "false"},
        {"schema": pip.POLICY_SCHEMA, "enforce_private_boundary": False},
        {"schema": pip.POLICY_SCHEMA, "allow_unknown_keys": True},
        {"schema": pip.POLICY_SCHEMA, "skip_checks": True},
        {"schema": pip.POLICY_SCHEMA, "max_places": True},
        {"schema": pip.POLICY_SCHEMA, "max_places": 0},
        {"schema": pip.POLICY_SCHEMA, "max_places": -5},
        {"schema": pip.POLICY_SCHEMA, "max_places": 10**400},
        {"schema": pip.POLICY_SCHEMA, "max_places": math.nan},
        {"schema": pip.POLICY_SCHEMA, "max_places": math.inf},
        {"schema": pip.POLICY_SCHEMA, "min_chain_depth": 3, "max_chain_depth": 2},
    ):
        with pytest.raises(pip.PlaceInheritanceFailure):
            pip.evaluate_place_inheritance(**dict(src, policy=bad_policy))

    # Bad timestamp & bad ID
    with pytest.raises(pip.PlaceInheritanceFailure):
        pip.evaluate_place_inheritance(**dict(src, as_of_utc="2026-13-40"))
    with pytest.raises(pip.PlaceInheritanceFailure):
        pip.evaluate_place_inheritance(**dict(src, inheritance_run_id=123))  # type: ignore[arg-type]


def test_matrix_forgery_reseal_flip_replay_stale_and_nosource_honesty() -> None:
    src = _base_complete_source()
    rep = pip.evaluate_place_inheritance(**src)

    # Missing seal -> typed failure (never raw KeyError)
    no_seal = copy.deepcopy(rep)
    no_seal.pop("report_seal")
    for fn in (pip.export_pip_kg_triples, pip.project_to_portal_hub, pip.project_to_model_gateway, pip.project_to_policy_compile):
        with pytest.raises(pip.PlaceInheritanceFailure, match="missing_seal"):
            fn(no_seal)

    # Tampered seal
    bad_seal = copy.deepcopy(rep)
    bad_seal["counts"]["inheritance_unknown"] = 99
    with pytest.raises(pip.PlaceInheritanceFailure, match="invalid_seal"):
        pip.export_pip_kg_triples(bad_seal, source=src)

    # Resealed verdict flip on a blocked report -> rejected on ALL 4 surfaces
    blk_src = copy.deepcopy(src)
    blk_item = dict(blk_src["items"][0])
    blk_item["flows_out_to_ancestor"] = True
    blk_src["places"][0] = dict(blk_src["places"][0], visibility="private")
    blk_src["places"][0]["place_seal"] = pip.compute_place_seal(blk_src["places"][0])
    blk_item["item_seal"] = pip.compute_item_seal(blk_item)
    blk_src["items"][0] = blk_item
    blk_rep = pip.evaluate_place_inheritance(**blk_src)
    assert blk_rep["verdict"] == pip.VERDICT_BLOCKED
    forged = copy.deepcopy(blk_rep)
    forged["verdict"] = pip.VERDICT_COMPLETE
    forged["inheritance_phase"] = "reconciled"
    forged["report_seal"] = pip.compute_report_seal(forged)
    for fn in (pip.export_pip_kg_triples, pip.project_to_portal_hub, pip.project_to_model_gateway, pip.project_to_policy_compile):
        with pytest.raises(pip.PlaceInheritanceFailure):
            fn(forged)

    # No-source mode explicitly labels seal_and_shape_only_not_source_rederived
    kg_nosrc = pip.export_pip_kg_triples(rep)
    assert kg_nosrc["verification_mode"] == "seal_and_shape_only_not_source_rederived"
    assert kg_nosrc["absence_claimable"] is False

    # Cross-fleet / cross-surface replay & stale record blocked
    rep_replay = pip.evaluate_place_inheritance(**dict(src, fleet_id="fleet-other"))
    assert rep_replay["verdict"] == pip.VERDICT_BLOCKED
    assert rep_replay["counts"]["binding_violations_count"] >= 1

    src_stale = copy.deepcopy(src)
    p0 = dict(src_stale["places"][0])
    p0["declared_current"] = False
    p0["place_seal"] = pip.compute_place_seal(p0)
    src_stale["places"][0] = p0
    rep_stale = pip.evaluate_place_inheritance(**src_stale)
    assert rep_stale["verdict"] == pip.VERDICT_BLOCKED
    assert rep_stale["counts"]["stale_records_count"] >= 1


def test_matrix_ordering_claim_and_secret_redaction_and_benign_controls() -> None:
    # Prompt order mismatch blocked; missing declared_order_rule blocked
    src = _base_complete_source()
    s0 = dict(src["sessions"][0])
    s0["prompt_order_claimed"] = list(reversed(s0["prompt_order_claimed"]))
    s0["session_seal"] = pip.compute_session_seal(s0)
    src["sessions"][0] = s0
    rep_ord = pip.evaluate_place_inheritance(**src)
    assert rep_ord["verdict"] == pip.VERDICT_BLOCKED
    assert rep_ord["counts"]["ordering_violations_count"] >= 1

    # Secret shape in free-text declared_label redacted & blocked
    src_sec = _base_complete_source()
    src_sec["declared_label"] = "sk-1234567890abcdef123456"
    rep_sec = pip.evaluate_place_inheritance(**src_sec)
    assert rep_sec["verdict"] == pip.VERDICT_BLOCKED
    assert "sk-1234567890" not in str(rep_sec)
    assert rep_sec["counts"]["secret_redactions_count"] >= 1

    # Secret shape in ID rejected
    with pytest.raises(pip.PlaceInheritanceFailure, match="secret_in_identifier"):
        pip.evaluate_place_inheritance(inheritance_run_id="sk-1234567890abcdef123456", as_of_utc=AS_OF)

    # Benign svc-* ID passes
    src_svc = _base_complete_source()
    src_svc["inheritance_run_id"] = "svc-alpha-1"
    rep_svc = pip.evaluate_place_inheritance(**src_svc)
    assert rep_svc["verdict"] == pip.VERDICT_COMPLETE
    assert rep_svc["absence_claimable"] is False

    # Favourable label + evidence-by-label against contradictory shape
    src_ev = _base_complete_source()
    src_ev["declared_label"] = "declared-done"
    assert pip.evaluate_place_inheritance(**src_ev)["verdict"] == pip.VERDICT_BLOCKED


# ---------------------------------------------------------------------------
# Item 0 permanent negative tests (PiRoam #6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("repl_id", "repl_name", "repl_kind", "repl_digest"),
    [
        ("it-s-repl-newid", "tool-x", "tool", DIG_B),
        ("it-s-repl-newdig", "tool-x", "tool", pip.compute_digest("brand-new-digest")),
        ("it-s-repl-alias-sep", "tool.x", "tool", DIG_C),
        ("it-s-repl-alias-v2", "tool-x-v2", "tool", DIG_C),
        ("it-s-repl-alias-word", "tool_x_alias", "tool", DIG_C),
        ("it-s-repl-kind-adj", "tool-x", "skill", DIG_C),
        ("it-s-repl-kind-plural", "tool-x", "tools", DIG_C),
    ],
)
def test_item0_silent_reenable_by_replacement_blocked(
    repl_id: str,
    repl_name: str,
    repl_kind: str,
    repl_digest: str,
) -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-ws1", "workspace", "place-g1"),
        _mk_place("place-s1", "session", "place-ws1"),
    ]
    items = [
        _mk_item("it-ws-tool", "place-ws1", "tool-x", "tool", DIG_A, declared_order=1, reachable=False, status_claim="disabled"),
        _mk_item(repl_id, "place-s1", repl_name, repl_kind, repl_digest, declared_order=2, reachable=True, status_claim="effective"),
    ]
    disables = [
        _mk_disable(
            "dis-ws-1",
            "place-ws1",
            "it-ws-tool",
            target_item_name="tool-x",
            target_item_kind="tool",
            target_place_id="place-ws1",
            disable_action="disable",
        )
    ]
    sessions = [
        _mk_session(
            "ses-1",
            "place-s1",
            effective_claims=[repl_id],
            describe_items=[repl_id],
            prompt_items=[repl_id],
            prompt_order_claimed=[repl_id],
        )
    ]
    inv = _mk_inv(places, items, [], disables, sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="item0-repl-block",
        inventory=inv,
        places=places,
        items=items,
        disables=disables,
        sessions=sessions,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == pip.VERDICT_BLOCKED
    assert rep["counts"]["disable_violations_count"] >= 1
    assert any("silent_reenable_by_replacement" in v for v in rep["disable_violations"])


def test_item0_replacement_with_declared_reenable_rule_completes() -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-ws1", "workspace", "place-g1"),
        _mk_place("place-s1", "session", "place-ws1"),
    ]
    items = [
        _mk_item("it-ws-tool", "place-ws1", "tool-x", "tool", DIG_A, declared_order=1, reachable=False, status_claim="disabled"),
        _mk_item("it-s-repl", "place-s1", "tool-x", "tool", DIG_B, declared_order=2, reachable=True, status_claim="effective"),
    ]
    disables = [
        _mk_disable(
            "dis-ws-1",
            "place-ws1",
            "it-ws-tool",
            target_item_name="tool-x",
            target_item_kind="tool",
            target_place_id="place-ws1",
            disable_action="disable",
        ),
        _mk_disable(
            "dis-s-lift",
            "place-s1",
            "it-s-repl",
            target_item_name="tool-x",
            target_item_kind="tool",
            target_place_id="place-s1",
            disable_action="re_enable",
            reenable_rule="explicit_reenable",
            lifts_disable_id="dis-ws-1",
        ),
    ]
    sessions = [
        _mk_session(
            "ses-1",
            "place-s1",
            effective_claims=["it-s-repl"],
            describe_items=["it-s-repl"],
            prompt_items=["it-s-repl"],
            prompt_order_claimed=["it-s-repl"],
        )
    ]
    inv = _mk_inv(places, items, [], disables, sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="item0-repl-allowed",
        inventory=inv,
        places=places,
        items=items,
        disables=disables,
        sessions=sessions,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == pip.VERDICT_COMPLETE
    ses_by_id = {r["item_id"]: r for r in rep["per_session_effective"]["ses-1"]}
    assert ses_by_id["it-s-repl"]["outcome"] == "effective"
    assert ses_by_id["it-s-repl"]["reenabled_by"] == "dis-s-lift"


@pytest.mark.parametrize(
    "scope_label",
    [
        "bounded_case",
        "bounded-subset",
        "case_a_only",
        "narrow_sample",
        "single_session_view",
        "partial_slice",
        None,
        "whole_fleet",
    ],
)
def test_item0_zero_item_denominator_unknown_under_every_scope(scope_label: str | None) -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-s1", "session", "place-g1"),
    ]
    sessions = [
        _mk_session("ses-1", "place-s1", effective_claims=[], describe_items=[], prompt_items=[], prompt_order_claimed=[])
    ]
    inv = _mk_inv(places, [], [], [], sessions, scope=scope_label)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="item0-zero-items",
        inventory=inv,
        places=places,
        items=[],
        sessions=sessions,
        declared_scope=scope_label,
        as_of_utc=AS_OF,
    )
    assert rep["inheritance_denominator"]["declared_total"] == 0
    assert rep["verdict"] == pip.VERDICT_UNKNOWN
    assert "zero_item_denominator" in rep["reasons"]

    # Resealed zero-item report claiming complete MUST be rejected by shared guard
    forged = copy.deepcopy(rep)
    forged["verdict"] = pip.VERDICT_COMPLETE
    forged["inheritance_phase"] = "reconciled"
    forged["reasons"] = []
    forged["report_seal"] = pip.compute_report_seal(forged)
    with pytest.raises(pip.PlaceInheritanceFailure, match="verdict_contradiction"):
        pip.verify_report_seal_and_rederive(forged)


def test_item0_nonzero_bounded_scope_still_completes() -> None:
    src = _base_complete_source()
    src["declared_scope"] = "bounded_case"
    inv = dict(src["inventory"])
    inv["declared_scope"] = "bounded_case"
    src["inventory"] = _seal(inv, pip.compute_inventory_seal, "inventory_seal")
    rep = pip.evaluate_place_inheritance(**src)
    assert rep["verdict"] == pip.VERDICT_COMPLETE
    assert rep["inheritance_denominator"]["declared_total"] >= 1


# ---------------------------------------------------------------------------
# Item 0 permanent negative tests (PiRoam #7): replacement alias canonicalization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("repl_id", "repl_name", "repl_kind"),
    [
        ("it-s-alias-d2", "tool-x2", "tool"),
        ("it-s-alias-dash2", "tool-x-2", "tool"),
        ("it-s-alias-d09", "tool-x09", "tool"),
        ("it-s-alias-leet", "t00l-x", "tool"),
        ("it-s-alias-leet-d2", "t00l-x2", "tool"),
        ("it-s-alias-leet-up", "T00L_X", "tool"),
        ("it-s-alias-leet-sep", "7001.x", "tool"),
        ("it-s-alias-run", "tooll-x", "tool"),
        ("it-s-alias-homoglyph", "t\u043e\u043el-x", "tool"),
        ("it-s-alias-pref", "new-tool-x", "tool"),
        ("it-s-alias-rev", "tool-x-rev3", "tool"),
        ("it-s-alias-adj-leet", "t00l-x2", "skill"),
    ],
)
def test_item0_piroam7_replacement_alias_forms_blocked(
    repl_id: str,
    repl_name: str,
    repl_kind: str,
) -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-ws1", "workspace", "place-g1"),
        _mk_place("place-s1", "session", "place-ws1"),
    ]
    items = [
        _mk_item("it-ws-tool", "place-ws1", "tool-x", "tool", DIG_A, declared_order=1, reachable=False, status_claim="disabled"),
        _mk_item(repl_id, "place-s1", repl_name, repl_kind, DIG_C, declared_order=2, reachable=True, status_claim="effective"),
    ]
    disables = [
        _mk_disable(
            "dis-ws-1",
            "place-ws1",
            "it-ws-tool",
            target_item_name="tool-x",
            target_item_kind="tool",
            target_place_id="place-ws1",
            disable_action="disable",
        )
    ]
    sessions = [
        _mk_session(
            "ses-1",
            "place-s1",
            effective_claims=[repl_id],
            describe_items=[repl_id],
            prompt_items=[repl_id],
            prompt_order_claimed=[repl_id],
        )
    ]
    inv = _mk_inv(places, items, [], disables, sessions)
    if not repl_name.isascii():
        with pytest.raises(pip.PlaceInheritanceFailure, match="invalid_id"):
            pip.evaluate_place_inheritance(
                inheritance_run_id="item0-piroam7-alias",
                inventory=inv,
                places=places,
                items=items,
                disables=disables,
                sessions=sessions,
                as_of_utc=AS_OF,
            )
        return
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="item0-piroam7-alias",
        inventory=inv,
        places=places,
        items=items,
        disables=disables,
        sessions=sessions,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == pip.VERDICT_BLOCKED
    assert any("silent_reenable_by_replacement" in v for v in rep["disable_violations"])


@pytest.mark.parametrize(
    ("other_name", "other_kind"),
    [
        ("tool-y", "tool"),
        ("search-docs", "tool"),
        ("helper-beta", "skill"),
    ],
)
def test_item0_piroam7_genuinely_different_tool_still_completes(
    other_name: str,
    other_kind: str,
) -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-ws1", "workspace", "place-g1"),
        _mk_place("place-s1", "session", "place-ws1"),
    ]
    items = [
        _mk_item("it-ws-tool", "place-ws1", "tool-x", "tool", DIG_A, declared_order=1, reachable=False, status_claim="disabled"),
        _mk_item("it-s-other", "place-s1", other_name, other_kind, DIG_B, declared_order=2, reachable=True, status_claim="effective"),
    ]
    disables = [
        _mk_disable(
            "dis-ws-1",
            "place-ws1",
            "it-ws-tool",
            target_item_name="tool-x",
            target_item_kind="tool",
            target_place_id="place-ws1",
            disable_action="disable",
        )
    ]
    sessions = [
        _mk_session(
            "ses-1",
            "place-s1",
            effective_claims=["it-s-other"],
            describe_items=["it-s-other"],
            prompt_items=["it-s-other"],
            prompt_order_claimed=["it-s-other"],
        )
    ]
    inv = _mk_inv(places, items, [], disables, sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="item0-piroam7-benign",
        inventory=inv,
        places=places,
        items=items,
        disables=disables,
        sessions=sessions,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == pip.VERDICT_COMPLETE


def test_item0_piroam7_numbered_sibling_tools_not_conflated() -> None:
    places = [
        _mk_place("place-g1", "global", None),
        _mk_place("place-ws1", "workspace", "place-g1"),
        _mk_place("place-s1", "session", "place-ws1"),
    ]
    items = [
        _mk_item("it-ws-t1", "place-ws1", "tool-1", "tool", DIG_A, declared_order=1, reachable=False, status_claim="disabled"),
        _mk_item("it-s-t2", "place-s1", "tool-2", "tool", DIG_B, declared_order=2, reachable=True, status_claim="effective"),
    ]
    disables = [
        _mk_disable(
            "dis-ws-1",
            "place-ws1",
            "it-ws-t1",
            target_item_name="tool-1",
            target_item_kind="tool",
            target_place_id="place-ws1",
            disable_action="disable",
        )
    ]
    sessions = [
        _mk_session(
            "ses-1",
            "place-s1",
            effective_claims=["it-s-t2"],
            describe_items=["it-s-t2"],
            prompt_items=["it-s-t2"],
            prompt_order_claimed=["it-s-t2"],
        )
    ]
    inv = _mk_inv(places, items, [], disables, sessions)
    rep = pip.evaluate_place_inheritance(
        inheritance_run_id="item0-piroam7-sibling",
        inventory=inv,
        places=places,
        items=items,
        disables=disables,
        sessions=sessions,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == pip.VERDICT_COMPLETE
