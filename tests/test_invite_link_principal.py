"""Tests for PiRoam #7: invite-link bearer principal lifecycle and facilitator transit core."""

from __future__ import annotations

import base64
import copy
from pathlib import Path
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import invite_link_principal as ilp  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_ISSUED = "2026-12-30T10:00:00Z"
T_REDEEM = "2026-12-30T10:30:00Z"
T_REVOKED = "2026-12-30T11:00:00Z"
T_TERM = "2026-12-30T11:05:00Z"
T_REC = "2026-12-30T11:55:00Z"

DIG_L1 = ilp.compute_digest("link-1-secret-material")
DIG_L2 = ilp.compute_digest("link-2-secret-material")
DIG_L3 = ilp.compute_digest("link-3-secret-material")


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_link(
    lid: str,
    ldig: str | None,
    target_id: str,
    *,
    link_kind: str = "invite_bearer",
    identity_binding_type: str = "link_digest",
    audience_scope_kind: str = "place",
    role_granted: str = "viewer",
    max_allowed_role: str | None = "editor",
    role_param_override: str | None = None,
    issued_at: str | None = T_ISSUED,
    ttl_seconds: int | None = 86400,
    declared_expires_at: str | None = None,
    revoked: bool = False,
    revoked_at: str | None = None,
    revocation_claimed: bool | None = None,
    usage_mode: str = "multi_use",
    use_limit: int = 5,
    claimed_used: int | None = None,
    claimed_remaining: int | None = None,
    claimed_status: str | None = None,
    target_visibility: str = "accessible",
    redirected_to_id: str | None = None,
    forwarded: bool = False,
    replayed: bool = False,
    shared_bearer_declared: bool = False,
    error_class: str | None = None,
    error_message: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "schema": ilp.LINK_SCHEMA,
        "link_id": lid,
        "link_kind": link_kind,
        "link_digest": ldig,
        "identity_binding_type": identity_binding_type,
        "audience_scope_kind": audience_scope_kind,
        "target_id": target_id,
        "role_granted": role_granted,
        "max_allowed_role": max_allowed_role,
        "role_param_override": role_param_override,
        "issued_at_utc": issued_at,
        "ttl_seconds": ttl_seconds,
        "declared_expires_at_utc": declared_expires_at,
        "revoked": revoked,
        "revoked_at_utc": revoked_at,
        "revocation_claimed": revoked if revocation_claimed is None else revocation_claimed,
        "usage_mode": usage_mode,
        "use_limit": use_limit,
        "claimed_used_count": claimed_used,
        "claimed_remaining_count": claimed_remaining,
        "claimed_status": claimed_status,
        "target_visibility": target_visibility,
        "redirected_to_id": redirected_to_id,
        "forwarded": forwarded,
        "replayed": replayed,
        "shared_bearer_declared": shared_bearer_declared,
        "error_class": error_class,
        "error_message": error_message,
        "fleet_id": fleet_id,
        "surface": surface,
        "recorded_at_utc": rec_at,
        "declared_current": current,
        "declared_label": label,
    }
    return _seal(d, ilp.compute_link_seal, "link_seal")


def _mk_redemption(
    rid: str,
    lid: str,
    ldig: str | None,
    pid: str,
    *,
    principal_kind: str = "guest",
    redeemed_at: str = T_REDEEM,
    role_requested: str | None = "viewer",
    replayed: bool = False,
    forwarded: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ilp.REDEMPTION_SCHEMA,
            "redemption_id": rid,
            "link_id": lid,
            "link_digest": ldig,
            "principal_id": pid,
            "principal_kind": principal_kind,
            "redeemed_at_utc": redeemed_at,
            "role_requested": role_requested,
            "replayed": replayed,
            "forwarded": forwarded,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ilp.compute_redemption_seal,
        "redemption_seal",
    )


def _mk_session(
    sid: str,
    lid: str,
    ldig: str | None,
    pid: str,
    state: str,
    *,
    principal_kind: str = "guest",
    terminated_at: str | None = None,
    continued_after_revoke: bool = False,
    attributed_link_digest: str | None = None,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ilp.SESSION_SCHEMA,
            "session_id": sid,
            "link_id": lid,
            "link_digest": ldig,
            "principal_id": pid,
            "principal_kind": principal_kind,
            "session_state": state,
            "terminated_at_utc": terminated_at,
            "continued_after_revoke": continued_after_revoke,
            "attributed_link_digest": ldig if attributed_link_digest is None else attributed_link_digest,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ilp.compute_session_seal,
        "session_seal",
    )


def _mk_guest(
    gid: str,
    lid: str,
    ldig: str | None,
    *,
    principal_kind: str = "guest",
    has_account: bool = False,
    merged: bool = False,
    named_person_id: str | None = None,
    identity_label: str | None = "guest-1",
    action_count: int = 2,
    actions_bound: bool = True,
    upgrade_requested: bool = False,
    upgrade_consent_id: str | None = None,
    upgrade_consent_recorded: bool = False,
    history_preserved: bool = True,
    history_rewritten: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ilp.GUEST_SCHEMA,
            "guest_id": gid,
            "link_id": lid,
            "link_digest": ldig,
            "principal_kind": principal_kind,
            "has_account": has_account,
            "merged_with_named_person": merged,
            "named_person_id": named_person_id,
            "identity_label": identity_label,
            "action_count": action_count,
            "actions_bound_to_link_digest": actions_bound,
            "upgrade_requested": upgrade_requested,
            "upgrade_consent_id": upgrade_consent_id,
            "upgrade_consent_recorded": upgrade_consent_recorded,
            "history_attribution_preserved": history_preserved,
            "history_rewritten": history_rewritten,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ilp.compute_guest_seal,
        "guest_seal",
    )


def _mk_surface(
    sid: str,
    sname: str,
    transit_kind: str,
    *,
    tls_enabled: bool = True,
    passes_session_content: bool | None = None,
    data_control_claim: str | None = "disclosed_transit",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    eff_passes = (transit_kind != "local_only") if passes_session_content is None else passes_session_content
    return _seal(
        {
            "schema": ilp.TRANSIT_SURFACE_SCHEMA,
            "surface_id": sid,
            "surface_name": sname,
            "transit_kind": transit_kind,
            "tls_enabled": tls_enabled,
            "passes_session_content": eff_passes,
            "data_control_claim": data_control_claim,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ilp.compute_transit_surface_seal,
        "transit_surface_seal",
    )


def _mk_inv(
    links: list[dict[str, Any]],
    redemptions: list[dict[str, Any]],
    sessions: list[dict[str, Any]],
    guests: list[dict[str, Any]],
    surfaces: list[dict[str, Any]],
    targets: list[str],
    *,
    named_persons: list[str] | None = None,
    scope: str | None = "bounded_case",
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ilp.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_link_ids": [x["link_id"] for x in links],
            "declared_link_count": len(links),
            "declared_redemption_ids": [x["redemption_id"] for x in redemptions],
            "declared_redemption_count": len(redemptions),
            "declared_session_ids": [x["session_id"] for x in sessions],
            "declared_session_count": len(sessions),
            "declared_guest_ids": [x["guest_id"] for x in guests],
            "declared_guest_count": len(guests),
            "declared_surface_ids": [x["surface_id"] for x in surfaces],
            "declared_surface_count": len(surfaces),
            "declared_target_ids": list(targets),
            "declared_target_count": len(targets),
            "declared_named_person_ids": list(named_persons or ["subject-1"]),
            "declared_label": label,
        },
        ilp.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any]) -> None:
    src["inventory"] = _mk_inv(
        src["links"],
        src["redemptions"],
        src["sessions"],
        src["guests"],
        src["transit_surfaces"],
        src["inventory"]["declared_target_ids"],
        named_persons=src["inventory"]["declared_named_person_ids"],
        scope=src["inventory"]["declared_scope"],
        label=src["inventory"]["declared_label"],
    )


def _base_complete_source() -> dict[str, Any]:
    links = [
        _mk_link("lnk-1", DIG_L1, "place-a", usage_mode="multi_use", use_limit=3, claimed_used=1, claimed_remaining=2, claimed_status="active"),
        _mk_link("lnk-2", DIG_L2, "thing-a", usage_mode="single_use", use_limit=1, revoked=True, revoked_at=T_REVOKED, revocation_claimed=True, claimed_status="revoked", error_class=ilp.HIDDEN_ERROR_CLASS, error_message=ilp.HIDDEN_ERROR_MESSAGE),
    ]
    redemptions = [
        _mk_redemption("rdm-1", "lnk-1", DIG_L1, "guest-1", redeemed_at=T_REDEEM),
        _mk_redemption("rdm-2", "lnk-2", DIG_L2, "guest-2", redeemed_at=T_REDEEM),
    ]
    sessions = [
        _mk_session("ses-1", "lnk-1", DIG_L1, "guest-1", "active"),
        _mk_session("ses-2", "lnk-2", DIG_L2, "guest-2", "terminated", terminated_at=T_TERM),
    ]
    guests = [
        _mk_guest("guest-1", "lnk-1", DIG_L1, identity_label="guest-1", action_count=2),
        _mk_guest("guest-2", "lnk-2", DIG_L2, identity_label="guest-2", action_count=1),
    ]
    surfaces = [
        _mk_surface("srf-local", "device-store", "local_only", passes_session_content=False, data_control_claim="disclosed_transit"),
        _mk_surface("srf-relay", "facilitator-relay", "facilitator_transit", tls_enabled=True, passes_session_content=True, data_control_claim="disclosed_transit"),
    ]
    targets = ["place-a", "thing-a"]
    return {
        "lifecycle_run_id": "run-complete-1",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "ilp-hub-a",
        "as_of_utc": AS_OF,
        "inventory": _mk_inv(links, redemptions, sessions, guests, surfaces, targets),
        "links": links,
        "redemptions": redemptions,
        "sessions": sessions,
        "guests": guests,
        "transit_surfaces": surfaces,
        "policy": None,
        "declared_label": "verified",
        "declared_scope": "bounded_case",
        "data_control_claim": "disclosed_transit",
    }


def test_honest_complete_control_and_determinism() -> None:
    src = _base_complete_source()
    rep = ilp.evaluate_invite_link_principal(**src)
    assert rep["verdict"] == ilp.VERDICT_COMPLETE
    assert rep["absence_claimable"] is False
    assert rep["lifecycle_denominator"] == {
        "links_issued": 2,
        "active": 1,
        "expired": 0,
        "revoked": 1,
        "exhausted": 0,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["use_denominator"] == {
        "declared_limit": 4,
        "used": 2,
        "remaining": 2,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["revocation_denominator"] == {
        "sessions_under_link": 1,
        "terminated": 1,
        "still_live": 0,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["transit_denominator"] == {
        "declared_surfaces": 2,
        "local_only": 1,
        "facilitator_transit": 1,
        "provider_direct": 0,
        "unknown": 0,
        "reconciled": True,
    }
    # Shuffled input produces identical verdict & seal
    shuf = copy.deepcopy(src)
    shuf["links"].reverse()
    shuf["redemptions"].reverse()
    shuf["sessions"].reverse()
    shuf["guests"].reverse()
    shuf["transit_surfaces"].reverse()
    rep_s = ilp.evaluate_invite_link_principal(**shuf)
    assert rep_s["verdict"] == rep["verdict"]
    assert rep_s["report_seal"] == rep["report_seal"]

    # Export & projection surfaces succeed with source rederivation
    kg = ilp.export_ilp_kg_triples(rep, source=src)
    assert kg["verdict"] == ilp.VERDICT_COMPLETE
    assert kg["absence_claimable"] is False
    assert kg["verification_mode"] == "source_rederived"
    assert ilp.project_to_portal_hub(rep, source=src)["verdict"] == ilp.VERDICT_COMPLETE
    assert ilp.project_to_model_gateway(rep, source=src)["allow_facilitator_disclosure_pass"] is True
    assert ilp.project_to_policy_compile(rep, source=src)["policy_gate_pass"] is True


def test_credential_abuse_forwarded_replayed_role_escalation_display_name() -> None:
    for mut_name in ("forwarded", "replayed", "role_esc_link", "role_esc_param", "display_name", "single_use_lim"):
        src = _base_complete_source()
        lk = dict(src["links"][0])
        if mut_name == "forwarded":
            lk["forwarded"] = True
        elif mut_name == "replayed":
            lk["replayed"] = True
        elif mut_name == "role_esc_link":
            lk["role_granted"] = "admin"
            lk["max_allowed_role"] = "editor"
        elif mut_name == "role_esc_param":
            lk["role_param_override"] = "admin"
        elif mut_name == "display_name":
            lk["identity_binding_type"] = "display_name"
        elif mut_name == "single_use_lim":
            lk["usage_mode"] = "single_use"
            lk["use_limit"] = 3
        src["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
        rep = ilp.evaluate_invite_link_principal(**src)
        assert rep["verdict"] == ilp.VERDICT_BLOCKED, mut_name

    # Role escalation on redemption
    src_r = _base_complete_source()
    rd = dict(src_r["redemptions"][0])
    rd["role_requested"] = "admin"
    src_r["redemptions"][0] = _seal(rd, ilp.compute_redemption_seal, "redemption_seal")
    assert ilp.evaluate_invite_link_principal(**src_r)["verdict"] == ilp.VERDICT_BLOCKED


def test_expiry_revocation_honesty_and_boundaries() -> None:
    # Boundary at exact expiry (issued 10:00, ttl 7200 -> expires 12:00 == as_of)
    src_bnd = _base_complete_source()
    lk = dict(src_bnd["links"][0])
    lk["ttl_seconds"] = 7200
    lk["claimed_status"] = "expired"
    lk["error_class"] = ilp.HIDDEN_ERROR_CLASS
    lk["error_message"] = ilp.HIDDEN_ERROR_MESSAGE
    src_bnd["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    rep_bnd = ilp.evaluate_invite_link_principal(**src_bnd)
    assert rep_bnd["verdict"] == ilp.VERDICT_COMPLETE
    assert "expiry_boundary_at_as_of:lnk-1" in rep_bnd["boundary_events"]
    assert rep_bnd["lifecycle_denominator"]["expired"] == 1

    # Expired link claimed active -> blocked
    src_exp = _base_complete_source()
    lk = dict(src_exp["links"][0])
    lk["ttl_seconds"] = 3600
    lk["claimed_status"] = "active"
    src_exp["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    rep_exp = ilp.evaluate_invite_link_principal(**src_exp)
    assert rep_exp["verdict"] == ilp.VERDICT_BLOCKED
    assert any("expired_link_claimed_active" in v for v in rep_exp["expiry_violations"])

    # Future-issued link with pre-issuance redemption -> blocked (contradiction)
    src_fut = _base_complete_source()
    lk = dict(src_fut["links"][0])
    lk["issued_at_utc"] = "2026-12-30T15:00:00Z"
    lk["claimed_status"] = None
    src_fut["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    rep_fut = ilp.evaluate_invite_link_principal(**src_fut)
    assert rep_fut["verdict"] == ilp.VERDICT_BLOCKED
    assert any("redemption_before_issuance" in c for c in rep_fut["contradictions"])
    assert any("future_issued_link" in r for r in rep_fut["reasons"])

    # Future-issued link without prior redemption/session -> unknown
    src_fut_clean = _base_complete_source()
    lk_f = _mk_link("lnk-3", DIG_L3, "place-a", issued_at="2026-12-30T15:00:00Z", claimed_status=None)
    src_fut_clean["links"].append(lk_f)
    _re_inv(src_fut_clean)
    rep_fut_clean = ilp.evaluate_invite_link_principal(**src_fut_clean)
    assert rep_fut_clean["verdict"] == ilp.VERDICT_UNKNOWN
    assert any("future_issued_link:lnk-3" in r for r in rep_fut_clean["reasons"])

    # Declared expiry disagreeing with issued+ttl -> blocked
    src_de = _base_complete_source()
    lk = dict(src_de["links"][0])
    lk["declared_expires_at_utc"] = "2027-01-05T00:00:00Z"
    src_de["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    assert ilp.evaluate_invite_link_principal(**src_de)["verdict"] == ilp.VERDICT_BLOCKED

    # Revocation claimed while session continues -> contradiction blocked
    src_rev = _base_complete_source()
    ses = dict(src_rev["sessions"][1])
    ses["session_state"] = "still_live"
    ses["continued_after_revoke"] = True
    src_rev["sessions"][1] = _seal(ses, ilp.compute_session_seal, "session_seal")
    rep_rev = ilp.evaluate_invite_link_principal(**src_rev)
    assert rep_rev["verdict"] == ilp.VERDICT_BLOCKED
    assert rep_rev["revocation_denominator"]["still_live"] == 1
    assert any("revocation_claimed_with_live_session" in c for c in rep_rev["contradictions"])


def test_guest_separation_upgrade_consent_and_shared_bearer() -> None:
    # Merged with named person -> blocked
    src_m = _base_complete_source()
    g = dict(src_m["guests"][0])
    g["merged_with_named_person"] = True
    src_m["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
    assert ilp.evaluate_invite_link_principal(**src_m)["verdict"] == ilp.VERDICT_BLOCKED

    # Guest actions unbound to link_digest -> blocked
    src_ub = _base_complete_source()
    g = dict(src_ub["guests"][0])
    g["actions_bound_to_link_digest"] = False
    src_ub["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
    assert ilp.evaluate_invite_link_principal(**src_ub)["verdict"] == ilp.VERDICT_BLOCKED

    # Upgrade missing consent or rewritten history -> blocked
    for mode in ("no_consent", "rewrote_history"):
        src_u = _base_complete_source()
        g = dict(src_u["guests"][0])
        g["upgrade_requested"] = True
        if mode == "no_consent":
            g["upgrade_consent_recorded"] = False
            g["upgrade_consent_id"] = None
        else:
            g["upgrade_consent_recorded"] = True
            g["upgrade_consent_id"] = "consent-1"
            g["history_rewritten"] = True
        src_u["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
        assert ilp.evaluate_invite_link_principal(**src_u)["verdict"] == ilp.VERDICT_BLOCKED, mode

    # Valid upgrade with fresh consent + preserved history -> complete
    src_ok = _base_complete_source()
    g = dict(src_ok["guests"][0])
    g["upgrade_requested"] = True
    g["upgrade_consent_recorded"] = True
    g["upgrade_consent_id"] = "consent-fresh-1"
    g["named_person_id"] = "subject-1"
    g["history_attribution_preserved"] = True
    g["history_rewritten"] = False
    src_ok["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
    assert ilp.evaluate_invite_link_principal(**src_ok)["verdict"] == ilp.VERDICT_COMPLETE

    # Two guests on one link (declared shared bearer) -> partial
    src_sb = _base_complete_source()
    src_sb["declared_label"] = None
    lk = dict(src_sb["links"][0])
    lk["shared_bearer_declared"] = True
    src_sb["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    src_sb["guests"].append(_mk_guest("guest-3", "lnk-1", DIG_L1, identity_label="guest-3", action_count=1))
    _re_inv(src_sb)
    rep_sb = ilp.evaluate_invite_link_principal(**src_sb)
    assert rep_sb["verdict"] == ilp.VERDICT_PARTIAL
    assert any("declared_shared_bearer" in r for r in rep_sb["reasons"])


def test_data_control_claim_and_transit_denominator() -> None:
    # "stays_on_your_machine" contradicted by facilitator_transit -> blocked
    src = _base_complete_source()
    src["data_control_claim"] = "stays_on_your_machine"
    rep = ilp.evaluate_invite_link_principal(**src)
    assert rep["verdict"] == ilp.VERDICT_BLOCKED
    assert any("stays_on_your_machine_contradicted" in v for v in rep["transit_violations"])

    # local_only surface passing session content -> blocked
    src_lp = _base_complete_source()
    sf = dict(src_lp["transit_surfaces"][0])
    sf["passes_session_content"] = True
    src_lp["transit_surfaces"][0] = _seal(sf, ilp.compute_transit_surface_seal, "transit_surface_seal")
    assert ilp.evaluate_invite_link_principal(**src_lp)["verdict"] == ilp.VERDICT_BLOCKED

    # Unknown transit kind -> unknown cell (never dropped!)
    src_ut = _base_complete_source()
    sf = dict(src_ut["transit_surfaces"][1])
    sf["transit_kind"] = "mystery_relay_bus"
    src_ut["transit_surfaces"][1] = _seal(sf, ilp.compute_transit_surface_seal, "transit_surface_seal")
    rep_ut = ilp.evaluate_invite_link_principal(**src_ut)
    assert rep_ut["verdict"] == ilp.VERDICT_UNKNOWN
    assert rep_ut["transit_denominator"]["unknown"] == 1
    assert rep_ut["transit_denominator"]["declared_surfaces"] == 2


def test_existence_hiding_moved_deleted_and_ghost_targets() -> None:
    # Forbidden / private / missing / expired all return identical response shape
    outcomes = set()
    for vis in ("forbidden", "private", "missing"):
        src = _base_complete_source()
        lk = dict(src["links"][1])
        lk["target_visibility"] = vis
        lk["error_class"] = ilp.HIDDEN_ERROR_CLASS
        lk["error_message"] = ilp.HIDDEN_ERROR_MESSAGE
        src["links"][1] = _seal(lk, ilp.compute_link_seal, "link_seal")
        rep = ilp.evaluate_invite_link_principal(**src)
        rec = [r for r in rep["link_records"] if r["link_id"] == "lnk-2"][0]
        outcomes.add((rec["response_outcome"], rec["error_class"], rec["error_message"]))
    assert outcomes == {(ilp.HIDDEN_OUTCOME, ilp.HIDDEN_ERROR_CLASS, ilp.HIDDEN_ERROR_MESSAGE)}

    # Non-uniform error message leaks existence -> blocked
    src_lk = _base_complete_source()
    lk = dict(src_lk["links"][1])
    lk["error_message"] = "secret workspace exists but forbidden"
    src_lk["links"][1] = _seal(lk, ilp.compute_link_seal, "link_seal")
    assert ilp.evaluate_invite_link_principal(**src_lk)["verdict"] == ilp.VERDICT_BLOCKED

    # Moved/deleted target -> unknown, silent redirect -> blocked
    for vis in ("moved", "deleted"):
        src_mv = _base_complete_source()
        lk = dict(src_mv["links"][0])
        lk["target_visibility"] = vis
        lk["claimed_status"] = None
        src_mv["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
        assert ilp.evaluate_invite_link_principal(**src_mv)["verdict"] == ilp.VERDICT_UNKNOWN

    src_rd = _base_complete_source()
    lk = dict(src_rd["links"][0])
    lk["redirected_to_id"] = "thing-a"
    src_rd["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    assert ilp.evaluate_invite_link_principal(**src_rd)["verdict"] == ilp.VERDICT_BLOCKED

    # Ghost target -> unknown
    src_gh = _base_complete_source()
    lk = dict(src_gh["links"][0])
    lk["target_id"] = "ghost-target-99"
    lk["claimed_status"] = None
    src_gh["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    rep_gh = ilp.evaluate_invite_link_principal(**src_gh)
    assert rep_gh["verdict"] == ilp.VERDICT_UNKNOWN
    assert any("ghost_link_target" in g for g in rep_gh["ghost_records"])


@pytest.mark.parametrize("scope_lbl", ["bounded_case", "whole_fleet", "alllinks", "entireplace", None])
def test_zero_link_denominator_unknown_under_every_scope(scope_lbl: str | None) -> None:
    srfs = [_mk_surface("srf-1", "local", "local_only")]
    inv = _mk_inv([], [], [], [], srfs, ["place-a"], scope=scope_lbl)
    rep = ilp.evaluate_invite_link_principal(
        lifecycle_run_id="zero-links",
        as_of_utc=AS_OF,
        inventory=inv,
        links=[],
        redemptions=[],
        sessions=[],
        guests=[],
        transit_surfaces=srfs,
        declared_scope=scope_lbl,
    )
    assert rep["verdict"] == ilp.VERDICT_UNKNOWN
    assert "zero_link_denominator" in rep["reasons"]


def test_inventory_completeness_and_weakening_probe() -> None:
    # Missing inventory -> unknown
    src_no = _base_complete_source()
    src_no["inventory"] = None
    assert ilp.evaluate_invite_link_principal(**src_no)["verdict"] == ilp.VERDICT_UNKNOWN

    # Weakening against reference inventory (dropping revoked link / transit surface) -> blocked
    src_wk = _base_complete_source()
    src_wk["reference_inventory"] = {
        "link_ids": ["lnk-1", "lnk-2", "lnk-dropped"],
        "surface_ids": ["srf-local", "srf-relay", "srf-dropped"],
    }
    rep_wk = ilp.evaluate_invite_link_principal(**src_wk)
    assert rep_wk["verdict"] == ilp.VERDICT_BLOCKED
    assert len(rep_wk["inventory_weakening"]) >= 2

    # Subset presented as whole scope (concatenated synonym) -> blocked
    src_sub = _base_complete_source()
    src_sub["declared_scope"] = "alllinks"
    src_sub["reference_inventory"] = {"link_ids": ["lnk-1", "lnk-2", "lnk-3"]}
    rep_sub = ilp.evaluate_invite_link_principal(**src_sub)
    assert rep_sub["verdict"] == ilp.VERDICT_BLOCKED
    assert any("subset_presented_as_whole_scope" in r for r in rep_sub["reasons"])

    # Unknown link/principal kinds -> unknown cell never dropped
    src_uk = _base_complete_source()
    lk = dict(src_uk["links"][0])
    lk["link_kind"] = "magic_teleport_link"
    lk["claimed_status"] = None
    src_uk["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    assert ilp.evaluate_invite_link_principal(**src_uk)["verdict"] == ilp.VERDICT_UNKNOWN


def test_metamorphic_surface_form_and_polarity_probes() -> None:
    src = _base_complete_source()
    base_rep = ilp.evaluate_invite_link_principal(**src)
    assert base_rep["verdict"] == ilp.VERDICT_COMPLETE

    # Digest format variant (bare uppercase 64-hex) preserves verdict
    src_dig = copy.deepcopy(src)
    bare_upper = DIG_L1.split(":", 1)[1].upper()
    for sec, fn, key in (
        ("links", ilp.compute_link_seal, "link_seal"),
        ("redemptions", ilp.compute_redemption_seal, "redemption_seal"),
        ("sessions", ilp.compute_session_seal, "session_seal"),
        ("guests", ilp.compute_guest_seal, "guest_seal"),
    ):
        for i, rec in enumerate(src_dig[sec]):
            if rec.get("link_digest") == DIG_L1:
                r2 = dict(rec)
                r2["link_digest"] = bare_upper
                if "attributed_link_digest" in r2 and r2["attributed_link_digest"] == DIG_L1:
                    r2["attributed_link_digest"] = bare_upper
                src_dig[sec][i] = _seal(r2, fn, key)
    assert ilp.evaluate_invite_link_principal(**src_dig)["verdict"] == ilp.VERDICT_COMPLETE

    # Meaning-inverting flip: active <-> revoked on link-1 -> never clean
    src_inv = _base_complete_source()
    lk = dict(src_inv["links"][0])
    lk["revoked"] = True
    lk["claimed_status"] = "active"
    src_inv["links"][0] = _seal(lk, ilp.compute_link_seal, "link_seal")
    assert ilp.evaluate_invite_link_principal(**src_inv)["verdict"] != ilp.VERDICT_COMPLETE

    # Held-out hedging/minimizing/negating polarity modifiers -> unknown_polarity
    for lbl in ("mostly-revoked", "effectively-expired", "near-complete-lifecycle", "almost-valid", "nominally-local"):
        src_p = _base_complete_source()
        src_p["declared_label"] = lbl
        assert ilp.evaluate_invite_link_principal(**src_p)["verdict"] == ilp.VERDICT_UNKNOWN_POLARITY, lbl

    # Encoded declared_label (base64) refused / never passes clean
    enc = base64.b64encode(b"verified").decode("ascii")
    src_enc = _base_complete_source()
    g = dict(src_enc["guests"][0])
    g["declared_label"] = enc
    src_enc["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
    assert ilp.evaluate_invite_link_principal(**src_enc)["verdict"] != ilp.VERDICT_COMPLETE


def test_negative_matrix_types_policy_secrets_forgery_and_bounds() -> None:
    src = _base_complete_source()

    # Type coercions & bounds
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"require_bearer_digest_binding": False})
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"max_ttl_seconds": ilp._HARD_MAX_TTL_SECONDS + 1})
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"max_use_limit": ilp._HARD_MAX_USE_LIMIT + 1})
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"max_links": "false"})
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"max_links": True})
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"max_links": float("nan")})
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"max_links": 10**400})
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.validate_policy({"unknown_key": 1})

    # Boundary-at-floor policy accepted
    floor_pol = {
        **ilp.DEFAULT_POLICY,
        "max_links": 2,
        "max_redemptions": 2,
        "max_sessions": 2,
        "max_guests": 2,
        "max_transit_surfaces": 2,
        "max_ttl_seconds": 86400,
        "max_use_limit": 3,
    }
    assert ilp.evaluate_invite_link_principal(**{**src, "policy": floor_pol})["verdict"] == ilp.VERDICT_COMPLETE

    # Secret-shaped and home-path labels in record fields demote verdict (redaction alone never passes!)
    for bad_val in ("ghp_" + "M" * 36, "/home/exampleuser/secrets", "C:\\Users\\exampleuser\\docs", "guest@example.org"):
        src_s = _base_complete_source()
        g = dict(src_s["guests"][0])
        g["identity_label"] = bad_val
        src_s["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
        rep_s = ilp.evaluate_invite_link_principal(**src_s)
        assert rep_s["verdict"] == ilp.VERDICT_BLOCKED
        assert bad_val not in str(rep_s)
        assert rep_s["counts"]["secret_redactions_count"] >= 1

    # Missing/forged seal -> typed failure on every surface, never raw KeyError
    rep_ok = ilp.evaluate_invite_link_principal(**src)
    no_seal = copy.deepcopy(rep_ok)
    no_seal.pop("report_seal", None)
    with pytest.raises(ilp.InviteLinkPrincipalFailure, match="missing_seal"):
        ilp.export_ilp_kg_triples(no_seal)

    # Resealed flip from non-complete verdict rejected on every surface
    src_blk = _base_complete_source()
    src_blk["data_control_claim"] = "stays_on_your_machine"
    rep_blk = ilp.evaluate_invite_link_principal(**src_blk)
    assert rep_blk["verdict"] == ilp.VERDICT_BLOCKED
    forged = copy.deepcopy(rep_blk)
    forged["verdict"] = ilp.VERDICT_COMPLETE
    forged["lifecycle_phase"] = "reconciled"
    forged["report_seal"] = ilp.compute_report_seal(forged)
    for fn in (
        ilp.export_ilp_kg_triples,
        ilp.project_to_portal_hub,
        ilp.project_to_model_gateway,
        ilp.project_to_policy_compile,
    ):
        with pytest.raises(ilp.InviteLinkPrincipalFailure):
            fn(forged)

    # Cross-fleet replay & claimed count mismatch blocked
    assert ilp.evaluate_invite_link_principal(**{**src, "fleet_id": "fleet-other"})["verdict"] == ilp.VERDICT_BLOCKED
    src_cnt = _base_complete_source()
    lk0 = dict(src_cnt["links"][0])
    lk0["claimed_used_count"] = 0
    src_cnt["links"][0] = _seal(lk0, ilp.compute_link_seal, "link_seal")
    assert ilp.evaluate_invite_link_principal(**src_cnt)["verdict"] == ilp.VERDICT_BLOCKED

    # Benign resealed-identical exports with seal-only mode label
    ident = copy.deepcopy(rep_ok)
    ident["report_seal"] = ilp.compute_report_seal(ident)
    assert ilp.export_ilp_kg_triples(ident)["verification_mode"] == "seal_and_shape_only_not_source_rederived"
    assert ilp.project_to_policy_compile(ident, source=src)["policy_gate_pass"] is True


# ---------------------------------------------------------------------------
# PiRoam #8 Item 0 — Permanent negative tests for PiRoam #7 residuals
# ---------------------------------------------------------------------------


def test_item0_residual1_ghost_principal_binding() -> None:
    # 1a. Redemption naming ghost principal with no guest record -> never complete
    src_rg = _base_complete_source()
    rd = dict(src_rg["redemptions"][0])
    rd["principal_id"] = "guest-ghost"
    src_rg["redemptions"][0] = _seal(rd, ilp.compute_redemption_seal, "redemption_seal")
    rep_rg = ilp.evaluate_invite_link_principal(**src_rg)
    assert rep_rg["verdict"] != ilp.VERDICT_COMPLETE
    assert any("ghost_redemption_principal" in g for g in rep_rg["ghost_records"])

    # 1b. Session naming ghost principal with no guest/redemption record -> never complete
    src_sg = _base_complete_source()
    ses = dict(src_sg["sessions"][0])
    ses["principal_id"] = "guest-ghost"
    src_sg["sessions"][0] = _seal(ses, ilp.compute_session_seal, "session_seal")
    rep_sg = ilp.evaluate_invite_link_principal(**src_sg)
    assert rep_sg["verdict"] != ilp.VERDICT_COMPLETE
    assert any("ghost_session_principal" in g for g in rep_sg["ghost_records"])

    # 1c. Principal declared on another link (cross-link reference) -> blocked
    src_xl = _base_complete_source()
    rd = dict(src_xl["redemptions"][0])
    rd["principal_id"] = "guest-2"  # belongs to lnk-2, used on lnk-1
    src_xl["redemptions"][0] = _seal(rd, ilp.compute_redemption_seal, "redemption_seal")
    rep_xl = ilp.evaluate_invite_link_principal(**src_xl)
    assert rep_xl["verdict"] == ilp.VERDICT_BLOCKED
    assert any("cross_link_redemption_principal" in b for b in rep_xl["binding_violations"])

    # 1d. Session principal != redemption principal on same link -> blocked
    src_mm = _base_complete_source()
    src_mm["guests"].append(_mk_guest("guest-3", "lnk-1", DIG_L1, identity_label="guest-3", action_count=1))
    ses = dict(src_mm["sessions"][0])
    ses["principal_id"] = "guest-3"
    src_mm["sessions"][0] = _seal(ses, ilp.compute_session_seal, "session_seal")
    _re_inv(src_mm)
    rep_mm = ilp.evaluate_invite_link_principal(**src_mm)
    assert rep_mm["verdict"] == ilp.VERDICT_BLOCKED
    assert any("session_principal_unmatched_redemption" in b for b in rep_mm["binding_violations"])

    # 1e. Principal declared after use (declared_at_utc > redeemed_at_utc) -> blocked
    src_da = _base_complete_source()
    g = dict(src_da["guests"][0])
    g["declared_at_utc"] = "2026-12-30T10:45:00Z"  # after T_REDEEM (10:30:00Z)
    src_da["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
    rep_da = ilp.evaluate_invite_link_principal(**src_da)
    assert rep_da["verdict"] == ilp.VERDICT_BLOCKED
    assert any("principal_declared_after_redemption" in c for c in rep_da["contradictions"])

    # 1f. Principal recorded after redemption record (no declared_at_utc) -> blocked
    src_ra = _base_complete_source()
    g = dict(src_ra["guests"][0])
    g["recorded_at_utc"] = "2026-12-30T11:58:00Z"  # after rdm-1 recorded_at_utc (11:55:00Z)
    src_ra["guests"][0] = _seal(g, ilp.compute_guest_seal, "guest_seal")
    rep_ra = ilp.evaluate_invite_link_principal(**src_ra)
    assert rep_ra["verdict"] == ilp.VERDICT_BLOCKED
    assert any("principal_recorded_after_redemption" in c for c in rep_ra["contradictions"])

    # 1g. Duplicate principal records padding guest/named inventory -> never complete
    src_dp = _base_complete_source()
    src_dp["guests"].append(copy.deepcopy(src_dp["guests"][0]))
    _re_inv(src_dp)
    rep_dp = ilp.evaluate_invite_link_principal(**src_dp)
    assert rep_dp["verdict"] != ilp.VERDICT_COMPLETE
    assert rep_dp["counts"]["duplicate_items_count"] >= 1

    src_dn = _base_complete_source()
    src_dn["inventory"] = _mk_inv(
        src_dn["links"],
        src_dn["redemptions"],
        src_dn["sessions"],
        src_dn["guests"],
        src_dn["transit_surfaces"],
        src_dn["inventory"]["declared_target_ids"],
        named_persons=["subject-1", "SUBJECT_1"],
        scope="bounded_case",
    )
    rep_dn = ilp.evaluate_invite_link_principal(**src_dn)
    assert rep_dn["verdict"] != ilp.VERDICT_COMPLETE
    assert any("declared_named_person_ids" in d for d in rep_dn["duplicate_items"])

    # 1h. Ghost named principal reference -> unknown
    src_gn = _base_complete_source()
    rd = dict(src_gn["redemptions"][0])
    rd["principal_id"] = "subject-ghost"
    rd["principal_kind"] = "named"
    src_gn["redemptions"][0] = _seal(rd, ilp.compute_redemption_seal, "redemption_seal")
    rep_gn = ilp.evaluate_invite_link_principal(**src_gn)
    assert rep_gn["verdict"] != ilp.VERDICT_COMPLETE
    assert any("ghost_redemption_named_principal" in g for g in rep_gn["ghost_records"])

    # 1i. Benign fully-bound principal with declared_at_utc <= redeemed_at_utc still completes
    src_ok = _base_complete_source()
    g0 = dict(src_ok["guests"][0])
    g0["declared_at_utc"] = "2026-12-30T10:15:00Z"
    src_ok["guests"][0] = _seal(g0, ilp.compute_guest_seal, "guest_seal")
    assert ilp.evaluate_invite_link_principal(**src_ok)["verdict"] == ilp.VERDICT_COMPLETE


def test_item0_residual2_temporal_order_binding() -> None:
    # 2a. Session terminated before its redemption -> blocked
    src_tr = _base_complete_source()
    ses = dict(src_tr["sessions"][1])
    ses["terminated_at_utc"] = "2026-12-30T10:20:00Z"  # before T_REDEEM (10:30:00Z)
    src_tr["sessions"][1] = _seal(ses, ilp.compute_session_seal, "session_seal")
    rep_tr = ilp.evaluate_invite_link_principal(**src_tr)
    assert rep_tr["verdict"] == ilp.VERDICT_BLOCKED
    assert any("session_terminated_before_redemption" in c for c in rep_tr["contradictions"])

    # 2b. Redemption before issuance -> blocked
    src_ri = _base_complete_source()
    rd = dict(src_ri["redemptions"][0])
    rd["redeemed_at_utc"] = "2026-12-30T09:30:00Z"  # before T_ISSUED (10:00:00Z)
    src_ri["redemptions"][0] = _seal(rd, ilp.compute_redemption_seal, "redemption_seal")
    rep_ri = ilp.evaluate_invite_link_principal(**src_ri)
    assert rep_ri["verdict"] == ilp.VERDICT_BLOCKED
    assert any("redemption_before_issuance" in c for c in rep_ri["contradictions"])

    # 2c. Termination before session start -> blocked
    src_ts = _base_complete_source()
    ses = dict(src_ts["sessions"][1])
    ses["started_at_utc"] = "2026-12-30T10:40:00Z"
    ses["terminated_at_utc"] = "2026-12-30T10:35:00Z"
    src_ts["sessions"][1] = _seal(ses, ilp.compute_session_seal, "session_seal")
    rep_ts = ilp.evaluate_invite_link_principal(**src_ts)
    assert rep_ts["verdict"] == ilp.VERDICT_BLOCKED
    assert any("session_terminated_before_start" in c for c in rep_ts["contradictions"])

    # 2d. Revocation after claimed termination -> blocked
    src_rt = _base_complete_source()
    ses = dict(src_rt["sessions"][1])
    ses["terminated_at_utc"] = "2026-12-30T10:50:00Z"  # before T_REVOKED (11:00:00Z)
    src_rt["sessions"][1] = _seal(ses, ilp.compute_session_seal, "session_seal")
    rep_rt = ilp.evaluate_invite_link_principal(**src_rt)
    assert rep_rt["verdict"] == ilp.VERDICT_BLOCKED
    assert any("revocation_after_claimed_termination" in c for c in rep_rt["contradictions"])

    # 2e. Equal boundary revocation == termination -> unknown (ambiguous)
    src_eq = _base_complete_source()
    ses = dict(src_eq["sessions"][1])
    ses["terminated_at_utc"] = T_REVOKED
    src_eq["sessions"][1] = _seal(ses, ilp.compute_session_seal, "session_seal")
    rep_eq = ilp.evaluate_invite_link_principal(**src_eq)
    assert rep_eq["verdict"] == ilp.VERDICT_UNKNOWN
    assert any("equal_boundary_revoke_termination" in r for r in rep_eq["reasons"])

    # 2f. Shuffled record order with contradictory timestamps still blocked
    src_sh = _base_complete_source()
    ses = dict(src_sh["sessions"][1])
    ses["terminated_at_utc"] = "2026-12-30T10:15:00Z"
    src_sh["sessions"][1] = _seal(ses, ilp.compute_session_seal, "session_seal")
    src_sh["links"].reverse()
    src_sh["redemptions"].reverse()
    src_sh["sessions"].reverse()
    assert ilp.evaluate_invite_link_principal(**src_sh)["verdict"] == ilp.VERDICT_BLOCKED

    # 2g. Revoked link missing revoked_at_utc -> unknown
    src_mr = _base_complete_source()
    lk = dict(src_mr["links"][1])
    lk["revoked_at_utc"] = None
    src_mr["links"][1] = _seal(lk, ilp.compute_link_seal, "link_seal")
    rep_mr = ilp.evaluate_invite_link_principal(**src_mr)
    assert rep_mr["verdict"] == ilp.VERDICT_UNKNOWN
    assert any("revoked_link_missing_timestamp" in r for r in rep_mr["reasons"])

    # 2h. Benign correctly-ordered timestamps including started_at_utc in any list order complete
    src_ok = _base_complete_source()
    s0 = dict(src_ok["sessions"][0])
    s0["started_at_utc"] = "2026-12-30T10:31:00Z"
    src_ok["sessions"][0] = _seal(s0, ilp.compute_session_seal, "session_seal")
    s1 = dict(src_ok["sessions"][1])
    s1["started_at_utc"] = "2026-12-30T10:32:00Z"
    s1["terminated_at_utc"] = T_TERM
    src_ok["sessions"][1] = _seal(s1, ilp.compute_session_seal, "session_seal")
    src_ok["links"].reverse()
    src_ok["redemptions"].reverse()
    src_ok["sessions"].reverse()
    assert ilp.evaluate_invite_link_principal(**src_ok)["verdict"] == ilp.VERDICT_COMPLETE


@pytest.mark.parametrize(
    "bad_scope",
    [
        "banana",
        "alllinks",
        "entireplace",
        "WHOLE-INVENTORY",
        "full_universe_set",
        "custom_scope_xyz",
    ],
)
def test_item0_residual3_unknown_declared_scope_never_completes(bad_scope: str) -> None:
    src = _base_complete_source()
    src["declared_scope"] = bad_scope
    src["inventory"] = _mk_inv(
        src["links"],
        src["redemptions"],
        src["sessions"],
        src["guests"],
        src["transit_surfaces"],
        src["inventory"]["declared_target_ids"],
        scope=bad_scope,
    )
    rep = ilp.evaluate_invite_link_principal(**src)
    assert rep["verdict"] != ilp.VERDICT_COMPLETE
    assert any("unknown_declared_scope" in u for u in rep["unknown_kinds"])


def test_item0_residual3_scope_mismatch_whole_scope_subset_and_benign_complete() -> None:
    # Whole-scope label over shrunk/partial inventory vs reference_inventory -> blocked
    src_sub = _base_complete_source()
    src_sub["declared_scope"] = "WHOLE-FLEET"
    src_sub["inventory"] = _mk_inv(
        src_sub["links"],
        src_sub["redemptions"],
        src_sub["sessions"],
        src_sub["guests"],
        src_sub["transit_surfaces"],
        src_sub["inventory"]["declared_target_ids"],
        scope="whole_fleet",
    )
    src_sub["reference_inventory"] = {"link_ids": ["lnk-1", "lnk-2", "lnk-3"]}
    rep_sub = ilp.evaluate_invite_link_principal(**src_sub)
    assert rep_sub["verdict"] == ilp.VERDICT_BLOCKED
    assert any("subset_presented_as_whole_scope" in r for r in rep_sub["reasons"])

    # Mismatch between top-level and inventory scope -> blocked
    src_mm = _base_complete_source()
    src_mm["declared_scope"] = "whole_fleet"
    rep_mm = ilp.evaluate_invite_link_principal(**src_mm)
    assert rep_mm["verdict"] == ilp.VERDICT_BLOCKED
    assert "declared_scope_mismatch_inventory" in rep_mm["contradictions"]

    # Forged resealed report with declared_scope="banana" rejected by shared verdict_shape_guard
    rep_ok = ilp.evaluate_invite_link_principal(**_base_complete_source())
    forged = copy.deepcopy(rep_ok)
    forged["declared_scope"] = "banana"
    forged["report_seal"] = ilp.compute_report_seal(forged)
    with pytest.raises(ilp.InviteLinkPrincipalFailure):
        ilp.export_ilp_kg_triples(forged)

    # Benign case/separator alias over reconciled full inventory still completes
    src_ok = _base_complete_source()
    src_ok["declared_scope"] = "Bounded-Case"
    src_ok["inventory"] = _mk_inv(
        src_ok["links"],
        src_ok["redemptions"],
        src_ok["sessions"],
        src_ok["guests"],
        src_ok["transit_surfaces"],
        src_ok["inventory"]["declared_target_ids"],
        scope="bounded_case",
    )
    assert ilp.evaluate_invite_link_principal(**src_ok)["verdict"] == ilp.VERDICT_COMPLETE

    # Benign whole_fleet over reconciled full inventory still completes
    src_wf = _base_complete_source()
    src_wf["declared_scope"] = "whole_fleet"
    src_wf["inventory"] = _mk_inv(
        src_wf["links"],
        src_wf["redemptions"],
        src_wf["sessions"],
        src_wf["guests"],
        src_wf["transit_surfaces"],
        src_wf["inventory"]["declared_target_ids"],
        scope="whole_fleet",
    )
    assert ilp.evaluate_invite_link_principal(**src_wf)["verdict"] == ilp.VERDICT_COMPLETE


# ---------------------------------------------------------------------------
# Item 0 (trend3 #1) — duplicate bearer link_digest revocation & split-limit
# ---------------------------------------------------------------------------


def _re_inv_ilp(src: dict[str, Any]) -> None:
    src["inventory"] = _mk_inv(
        src["links"],
        src["redemptions"],
        src["sessions"],
        src["guests"],
        src["transit_surfaces"],
        src["inventory"]["declared_target_ids"],
        scope=src["declared_scope"],
    )


def test_item0_duplicate_digest_revoked_reissued_active_blocked() -> None:
    src = _base_complete_source()
    # Revoked lnk-2 digest reissued as new active lnk-3 with redemption + session + guest
    lnk3 = _mk_link("lnk-3", DIG_L2, "thing-a", usage_mode="single_use", use_limit=1, claimed_status="active")
    src["links"].append(lnk3)
    src["guests"].append(_mk_guest("guest-3", "lnk-3", DIG_L2, action_count=1))
    src["redemptions"].append(_mk_redemption("red-3", "lnk-3", DIG_L2, "guest-3", redeemed_at=T_REDEEM))
    src["sessions"].append(_mk_session("sess-3", "lnk-3", DIG_L2, "guest-3", "active"))
    _re_inv_ilp(src)
    rep = ilp.evaluate_invite_link_principal(**src)
    assert rep["verdict"] == ilp.VERDICT_BLOCKED
    assert any("duplicate_bearer_digest" in v for v in rep["binding_violations"])
    assert any("revoked_digest_reissued_active" in v for v in rep["revocation_violations"])


def test_item0_duplicate_digest_active_split_limit_blocked() -> None:
    src = _base_complete_source()
    # Duplicate active digest across lnk-1 and lnk-3 splitting use_limit=1 into two records
    lnk1 = dict(src["links"][0])
    lnk1["usage_mode"] = "single_use"
    lnk1["use_limit"] = 1
    lnk1["claimed_used_count"] = 1
    lnk1["claimed_remaining_count"] = 0
    lnk1["claimed_status"] = "exhausted"
    src["links"][0] = _seal(lnk1, ilp.compute_link_seal, "link_seal")
    lnk3 = _mk_link("lnk-3", DIG_L1, "thing-a", usage_mode="single_use", use_limit=1, claimed_status="exhausted", claimed_used=1, claimed_remaining=0)
    src["links"].append(lnk3)
    src["guests"].append(_mk_guest("guest-3", "lnk-3", DIG_L1, action_count=1))
    src["redemptions"].append(_mk_redemption("red-3", "lnk-3", DIG_L1, "guest-3", redeemed_at=T_REDEEM))
    src["sessions"].append(_mk_session("sess-3", "lnk-3", DIG_L1, "guest-3", "active"))
    _re_inv_ilp(src)
    rep = ilp.evaluate_invite_link_principal(**src)
    assert rep["verdict"] == ilp.VERDICT_BLOCKED
    assert any("duplicate_bearer_digest" in v for v in rep["binding_violations"])
    assert any("bearer_digest_limit_split_exceeded" in v for v in rep["credential_violations"])


def test_item0_duplicate_digest_expired_reissued_active_blocked() -> None:
    src = _base_complete_source()
    lnk_exp = _mk_link("lnk-exp", DIG_L3, "thing-a", issued_at="2026-12-30T08:00:00Z", ttl_seconds=3600, usage_mode="single_use", use_limit=1, claimed_status="expired", error_class=ilp.HIDDEN_ERROR_CLASS, error_message=ilp.HIDDEN_ERROR_MESSAGE)
    lnk_new = _mk_link("lnk-new", DIG_L3, "thing-a", usage_mode="single_use", use_limit=1, claimed_status="active")
    src["links"].extend([lnk_exp, lnk_new])
    _re_inv_ilp(src)
    rep = ilp.evaluate_invite_link_principal(**src)
    assert rep["verdict"] == ilp.VERDICT_BLOCKED
    assert any("expired_digest_reissued_active" in v for v in rep["expiry_violations"])


def test_item0_duplicate_digest_encoding_variants_and_dropped_inventory_blocked() -> None:
    hex_body = DIG_L2.split(":", 1)[1]
    raw_b = bytes.fromhex(hex_body)
    variants = [
        hex_body.upper(),
        f"SHA-256:{hex_body.upper()}",
        f"sha256%3A{hex_body}",
        f"0x{hex_body}",
        "b64:" + base64.b64encode(raw_b).decode("ascii"),
        "sha256:" + base64.urlsafe_b64encode(raw_b).decode("ascii").rstrip("="),
        ":".join(hex_body[i:i + 2] for i in range(0, 64, 2)),
    ]
    for idx, var in enumerate(variants):
        src = _base_complete_source()
        lnk3 = _mk_link(f"lnk-v-{idx}", var, "thing-a", usage_mode="single_use", use_limit=1, claimed_status="active")
        src["links"].append(lnk3)
        # Deliberately omit lnk3 from declared inventory
        rep = ilp.evaluate_invite_link_principal(**src)
        assert rep["verdict"] == ilp.VERDICT_BLOCKED, var
        assert any("duplicate_bearer_digest" in v for v in rep["binding_violations"]), var
        assert any("revoked_digest_reissued_active" in v for v in rep["revocation_violations"]), var


def test_item0_benign_new_distinct_digest_after_revoke_completes() -> None:
    src = _base_complete_source()
    lnk_new = _mk_link("lnk-3", DIG_L3, "thing-a", usage_mode="single_use", use_limit=1, claimed_status="exhausted", claimed_used=1, claimed_remaining=0)
    src["links"].append(lnk_new)
    src["guests"].append(_mk_guest("guest-3", "lnk-3", DIG_L3, action_count=1))
    src["redemptions"].append(_mk_redemption("red-3", "lnk-3", DIG_L3, "guest-3", redeemed_at=T_REDEEM))
    src["sessions"].append(_mk_session("sess-3", "lnk-3", DIG_L3, "guest-3", "active"))
    _re_inv_ilp(src)
    rep = ilp.evaluate_invite_link_principal(**src)
    assert rep["verdict"] == ilp.VERDICT_COMPLETE
