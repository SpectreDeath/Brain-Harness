"""Comprehensive core, probe, and negative-test suite for PiRoam #2 hot-reload tx."""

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

from _compose import hot_reload_tx as hrtx  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_START = "2026-12-30T11:00:00Z"
T_REC = "2026-12-30T11:30:00Z"
T_OLD = "2026-12-30T10:00:00Z"
T_EXP = "2026-12-31T12:00:00Z"

DIG_OLD = "sha256:" + "a" * 64
DIG_NEW = "sha256:" + "b" * 64
DIG_ALT = "sha256:" + "c" * 64
STATE_OLD = "sha256:" + "1" * 64
STATE_NEW = "sha256:" + "2" * 64
PAY_A = "sha256:" + "d" * 64
PAY_B = "sha256:" + "e" * 64


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out.pop(key, None)
    out[key] = fn(out)
    return out


def _mk_pv(
    plugin_id: str,
    version: str,
    contract_version: str,
    digest: str,
    *,
    state_digest: str | None = None,
    prov: str = "owner",
    alias: str | None = None,
    rnc: bool | None = None,
    ticks: list[str] | None = None,
    tools: list[str] | None = None,
    machines: list[str] | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.PLUGIN_VERSION_SCHEMA,
            "plugin_id": plugin_id,
            "plugin_alias": alias,
            "version": version,
            "contract_version": contract_version,
            "digest": digest,
            "state_digest": state_digest,
            "source_provenance": prov,
            "reserved_name_collision": rnc,
            "ticks": list(ticks or ["tick-base"]),
            "tools": list(tools or ["tool-read"]),
            "machines": list(machines or ["mach-a"]),
            "declared_label": label,
        },
        hrtx.compute_plugin_version_seal,
        "plugin_version_seal",
    )


def _mk_tx(
    tx_id: str = "tx-1",
    *,
    kind: str = "reload",
    phase: str = "committed",
    plugin_id: str = "plugin-alpha",
    old_d: str = DIG_OLD,
    new_d: str = DIG_NEW,
    old_cv: str = "1.0.0",
    new_cv: str = "2.0.0",
    surface: str = "generic_fixture",
    fleet: str | None = "fleet-a",
    prior_tx_id: str | None = None,
    prior_tx_kind: str | None = None,
    prior_applied_d: str | None = None,
    prior_payload_d: str | None = None,
    payload_d: str | None = PAY_A,
    rollback_depth: int = 0,
    rest_cd: str | None = None,
    rest_sd: str | None = None,
    exp_cd: str | None = None,
    exp_sd: str | None = None,
    base_only: bool = False,
    wid_decl: bool | None = None,
    decl_unif: bool | None = None,
    decl_pres: bool | None = None,
    started: str = T_START,
    finished: str | None = T_REC,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.TRANSACTION_SCHEMA,
            "tx_id": tx_id,
            "tx_kind": kind,
            "tx_phase": phase,
            "plugin_id": plugin_id,
            "old_digest": old_d,
            "new_digest": new_d,
            "old_contract_version": old_cv,
            "new_contract_version": new_cv,
            "started_at_utc": started,
            "finished_at_utc": finished,
            "surface": surface,
            "fleet_id": fleet,
            "prior_tx_id": prior_tx_id,
            "prior_tx_kind": prior_tx_kind,
            "prior_applied_digest": prior_applied_d,
            "prior_payload_digest": prior_payload_d,
            "payload_digest": payload_d,
            "rollback_depth": rollback_depth,
            "restored_contract_digest": rest_cd,
            "restored_state_digest": rest_sd,
            "expected_contract_digest": exp_cd,
            "expected_state_digest": exp_sd,
            "base_only_or_disable_all": base_only,
            "widening_declared": wid_decl,
            "declared_uniformly_reloaded": decl_unif,
            "declared_state_preserved": decl_pres,
            "declared_label": label,
        },
        hrtx.compute_transaction_seal,
        "tx_seal",
    )


def _mk_consent(
    *,
    consent_id: str = "cs-1",
    plugin_id: str = "plugin-alpha",
    kind: str = "reload",
    bound_digest: str = DIG_NEW,
    approver_id: str = "subject-1",
    approved_at: str = T_START,
    expires_at: str = T_EXP,
    surface: str = "generic_fixture",
    fleet: str | None = "fleet-a",
    approves_widening: bool = False,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.CONSENT_SCHEMA,
            "consent_id": consent_id,
            "plugin_id": plugin_id,
            "tx_kind": kind,
            "bound_digest": bound_digest,
            "approver_id": approver_id,
            "approved_at_utc": approved_at,
            "expires_at_utc": expires_at,
            "surface": surface,
            "fleet_id": fleet,
            "approves_access_widening": approves_widening,
            "declared_label": label,
        },
        hrtx.compute_consent_seal,
        "consent_seal",
    )


def _mk_surf(
    sid: str,
    ver: str = "new_version",
    digest: str | None = DIG_NEW,
    phase: str = "committed",
    *,
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.SURFACE_STATE_SCHEMA,
            "surface_id": sid,
            "serving_version": ver,
            "serving_digest": digest,
            "applied_phase": phase,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        hrtx.compute_surface_state_seal,
        "surface_state_seal",
    )


def _mk_state(
    oid: str,
    disp: str = "migrated",
    *,
    before: str | None = STATE_OLD,
    after: str | None = STATE_NEW,
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.STATE_OBJECT_SCHEMA,
            "object_id": oid,
            "disposition": disp,
            "state_digest_before": before,
            "state_digest_after": after,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        hrtx.compute_state_object_seal,
        "state_object_seal",
    )


def _mk_call(
    cid: str,
    sid: str = "sess-1",
    disp: str = "completed_on_old",
    *,
    started_v: str = "old_version",
    args_v: str = "old_version",
    finished_v: str = "old_version",
    serving_v: str = "new_version",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.INFLIGHT_CALL_SCHEMA,
            "call_id": cid,
            "session_id": sid,
            "disposition": disp,
            "started_version": started_v,
            "args_version": args_v,
            "finished_version": finished_v,
            "serving_version": serving_v,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        hrtx.compute_inflight_call_seal,
        "inflight_call_seal",
    )


def _mk_sess(
    sid: str,
    ver: str = "new_version",
    digest: str | None = DIG_NEW,
    *,
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.SESSION_STATE_SCHEMA,
            "session_id": sid,
            "serving_version": ver,
            "serving_digest": digest,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        hrtx.compute_session_state_seal,
        "session_state_seal",
    )


def _mk_inv(
    surfaces: list[dict[str, Any]],
    states: list[dict[str, Any]],
    calls: list[dict[str, Any]],
    sessions: list[dict[str, Any]],
    *,
    plugin_ids: list[str] | None = None,
    scope: str = "case_a_reload",
    fleet: str | None = "fleet-a",
    surface: str = "generic_fixture",
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": hrtx.INVENTORY_SCHEMA,
            "inventory_id": "inv-hrtx-a",
            "declared_surface_count": len(surfaces),
            "declared_state_object_count": len(states),
            "declared_inflight_call_count": len(calls),
            "declared_session_count": len(sessions),
            "declared_surface_ids": sorted(s["surface_id"] for s in surfaces),
            "declared_state_object_ids": sorted(st["object_id"] for st in states),
            "declared_inflight_call_ids": sorted(c["call_id"] for c in calls),
            "declared_session_ids": sorted(ss["session_id"] for ss in sessions),
            "declared_plugin_ids": sorted(plugin_ids or ["plugin-alpha"]),
            "declared_scope": scope,
            "fleet_id": fleet,
            "surface": surface,
            "declared_label": label,
        },
        hrtx.compute_inventory_seal,
        "inventory_seal",
    )


def _clean_case() -> dict[str, Any]:
    old_v = _mk_pv("plugin-alpha", "1.0.0", "1.0.0", DIG_OLD, state_digest=STATE_OLD)
    new_v = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_NEW, state_digest=STATE_NEW)
    tx = _mk_tx(decl_unif=True, decl_pres=True)
    cs = _mk_consent()
    surfaces = [
        _mk_surf("s-hub"),
        _mk_surf("s-gw"),
    ]
    states = [
        _mk_state("st-1", "migrated"),
        _mk_state("st-2", "dropped_declared", after=None),
    ]
    calls = [
        _mk_call("c-1", "sess-1", "completed_on_old"),
        _mk_call("c-2", "sess-2", "migrated", started_v="new_version", args_v="new_version", finished_v="new_version"),
    ]
    sessions = [
        _mk_sess("sess-1"),
        _mk_sess("sess-2"),
    ]
    inv = _mk_inv(surfaces, states, calls, sessions)
    return {
        "tx_run_id": "run-hrtx-a",
        "surface": "generic_fixture",
        "node_id": "hrtx-case-a",
        "fleet_id": "fleet-a",
        "inventory": inv,
        "old_version": old_v,
        "new_version": new_v,
        "transaction": tx,
        "consent": cs,
        "surface_states": surfaces,
        "state_objects": states,
        "inflight_calls": calls,
        "sessions": sessions,
        "as_of_utc": AS_OF,
        "policy": None,
    }


def _re_inv(c: dict[str, Any]) -> dict[str, Any]:
    c["inventory"] = _mk_inv(c["surface_states"], c["state_objects"], c["inflight_calls"], c["sessions"])
    return c


def test_clean_reload_noop_rollback_and_shuffled_determinism() -> None:
    case = _clean_case()
    rep = hrtx.evaluate_hot_reload_tx(**case)
    assert rep["verdict"] == hrtx.VERDICT_RELOADED
    assert rep["absence_claimable"] is False
    assert rep["state_denominator"]["reconciled"] is True
    assert rep["inflight_denominator"]["reconciled"] is True
    assert rep["surface_version_summary"]["reconciled"] is True
    assert rep["session_version_summary"]["reconciled"] is True
    assert rep["consent_status"] == "valid_bound"

    # Shuffled determinism
    shuf = copy.deepcopy(case)
    shuf["surface_states"] = list(reversed(shuf["surface_states"]))
    shuf["state_objects"] = list(reversed(shuf["state_objects"]))
    shuf["inflight_calls"] = list(reversed(shuf["inflight_calls"]))
    shuf["sessions"] = list(reversed(shuf["sessions"]))
    rep2 = hrtx.evaluate_hot_reload_tx(**shuf)
    assert rep2["verdict"] == rep["verdict"]
    assert rep2["report_seal"] == rep["report_seal"]

    # Idempotent replay (same digest, no delta) -> reload_noop_verified
    c_noop = _clean_case()
    c_noop["old_version"] = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_NEW, state_digest=STATE_NEW)
    c_noop["transaction"] = _mk_tx(
        old_d=DIG_NEW,
        new_d=DIG_NEW,
        old_cv="2.0.0",
        new_cv="2.0.0",
        prior_applied_d=DIG_NEW,
        prior_payload_d=PAY_A,
        payload_d=PAY_A,
    )
    assert hrtx.evaluate_hot_reload_tx(**c_noop)["verdict"] == hrtx.VERDICT_NOOP

    # Clean rollback -> rollback_complete_verified
    c_rb = _clean_case()
    c_rb["old_version"] = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_NEW, state_digest=STATE_NEW)
    c_rb["new_version"] = _mk_pv("plugin-alpha", "1.0.0", "1.0.0", DIG_OLD, state_digest=STATE_OLD)
    c_rb["transaction"] = _mk_tx(
        kind="rollback",
        phase="rolled_back",
        old_d=DIG_NEW,
        new_d=DIG_OLD,
        old_cv="2.0.0",
        new_cv="1.0.0",
        rest_cd=DIG_OLD,
        rest_sd=STATE_OLD,
        exp_cd=DIG_OLD,
        exp_sd=STATE_OLD,
        rollback_depth=1,
    )
    c_rb["consent"] = _mk_consent(kind="rollback", bound_digest=DIG_OLD)
    c_rb["surface_states"] = [_mk_surf("s-hub", "new_version", DIG_OLD, "rolled_back"), _mk_surf("s-gw", "new_version", DIG_OLD, "rolled_back")]
    c_rb["sessions"] = [_mk_sess("sess-1", "new_version", DIG_OLD), _mk_sess("sess-2", "new_version", DIG_OLD)]
    _re_inv(c_rb)
    r_rb = hrtx.evaluate_hot_reload_tx(**c_rb)
    assert r_rb["verdict"] == hrtx.VERDICT_ROLLBACK_COMPLETE
    assert r_rb["rollback_reconciliation"]["contract_restored"] is True
    assert r_rb["rollback_reconciliation"]["state_restored"] is True


def test_atomicity_crash_phases_failed_and_rollback_partials() -> None:
    # Uncommitted intermediate phases never emit reloaded_complete_verified
    for phase in ("prepared", "applied", "partially_applied"):
        c = _clean_case()
        c["transaction"] = _mk_tx(phase=phase)
        r = hrtx.evaluate_hot_reload_tx(**c)
        assert r["verdict"] == hrtx.VERDICT_PARTIAL, phase

    # Unknown / hedged phase -> unknown_incomplete
    for bad_phase in ("unknown", "almost_committed", "committed-ish"):
        c = _clean_case()
        c["transaction"] = _mk_tx(phase=bad_phase)
        r = hrtx.evaluate_hot_reload_tx(**c)
        assert r["verdict"] == hrtx.VERDICT_UNKNOWN, bad_phase

    # Mixed-version fleet (some new, some old) presented as uniformly reloaded -> blocked
    c_mix = _clean_case()
    c_mix["surface_states"][1] = _mk_surf("s-gw", "old_version", DIG_OLD, "prepared")
    r_mix = hrtx.evaluate_hot_reload_tx(**c_mix, declared_label="reloaded_complete_verified")
    assert r_mix["verdict"] == hrtx.VERDICT_BLOCKED
    assert any("mixed_version_fleet_declared_uniformly_reloaded" in x for x in r_mix["contradictions"])

    # Failed reload keeping all surfaces on old -> blocked, named failed_reload_kept_old_serving
    c_fail = _clean_case()
    c_fail["transaction"] = _mk_tx(phase="failed")
    c_fail["surface_states"] = [_mk_surf("s-hub", "old_version", DIG_OLD, "failed"), _mk_surf("s-gw", "old_version", DIG_OLD, "failed")]
    _re_inv(c_fail)
    r_fail = hrtx.evaluate_hot_reload_tx(**c_fail)
    assert r_fail["verdict"] == hrtx.VERDICT_BLOCKED
    assert "failed_reload_kept_old_serving" in r_fail["reasons"]

    # Failed reload leaking new version on one surface -> named failed_reload_leaked_new_version
    c_leak = _clean_case()
    c_leak["transaction"] = _mk_tx(phase="failed")
    c_leak["surface_states"] = [_mk_surf("s-hub", "new_version", DIG_NEW, "applied"), _mk_surf("s-gw", "old_version", DIG_OLD, "failed")]
    _re_inv(c_leak)
    r_leak = hrtx.evaluate_hot_reload_tx(**c_leak)
    assert r_leak["verdict"] == hrtx.VERDICT_BLOCKED
    assert "failed_reload_leaked_new_version" in r_leak["reasons"]

    # Rollback restoring contract ONLY (state mismatch) -> partial
    def _rb_base(**tx_kw: Any) -> dict[str, Any]:
        c = _clean_case()
        c["old_version"] = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_NEW, state_digest=STATE_NEW)
        c["new_version"] = _mk_pv("plugin-alpha", "1.0.0", "1.0.0", DIG_OLD, state_digest=STATE_OLD)
        c["transaction"] = _mk_tx(kind="rollback", phase="rolled_back", old_d=DIG_NEW, new_d=DIG_OLD, old_cv="2.0.0", new_cv="1.0.0", exp_cd=DIG_OLD, exp_sd=STATE_OLD, **tx_kw)
        c["consent"] = _mk_consent(kind="rollback", bound_digest=DIG_OLD)
        c["surface_states"] = [_mk_surf("s-hub", "new_version", DIG_OLD, "rolled_back"), _mk_surf("s-gw", "new_version", DIG_OLD, "rolled_back")]
        c["sessions"] = [_mk_sess("sess-1", "new_version", DIG_OLD), _mk_sess("sess-2", "new_version", DIG_OLD)]
        return _re_inv(c)

    r_co = hrtx.evaluate_hot_reload_tx(**_rb_base(rest_cd=DIG_OLD, rest_sd=STATE_NEW))
    assert r_co["verdict"] == hrtx.VERDICT_PARTIAL
    assert "partial_rollback_contract_only_state_mismatch" in r_co["reasons"]

    r_so = hrtx.evaluate_hot_reload_tx(**_rb_base(rest_cd=DIG_NEW, rest_sd=STATE_OLD))
    assert r_so["verdict"] == hrtx.VERDICT_PARTIAL
    assert "partial_rollback_state_only_contract_mismatch" in r_so["reasons"]

    # Double-rollback / rollback-of-rollback reconciled
    r_drb = hrtx.evaluate_hot_reload_tx(**_rb_base(rest_cd=DIG_OLD, rest_sd=STATE_OLD, rollback_depth=2, prior_tx_kind="rollback"))
    assert r_drb["rollback_reconciliation"]["double_rollback"] is True
    assert r_drb["rollback_reconciliation"]["rollback_of_rollback"] is True
    assert r_drb["verdict"] == hrtx.VERDICT_ROLLBACK_COMPLETE

    # Rollback-failed phase -> blocked
    r_rbf = hrtx.evaluate_hot_reload_tx(**_rb_base(rest_cd=DIG_OLD, rest_sd=STATE_OLD))
    c_rbf = _rb_base(rest_cd=DIG_NEW, rest_sd=STATE_NEW)
    c_rbf["transaction"] = _mk_tx(kind="rollback", phase="rollback_failed", old_d=DIG_NEW, new_d=DIG_OLD, old_cv="2.0.0", new_cv="1.0.0", exp_cd=DIG_OLD, exp_sd=STATE_OLD, rest_cd=DIG_NEW, rest_sd=STATE_NEW)
    assert hrtx.evaluate_hot_reload_tx(**c_rbf)["verdict"] == hrtx.VERDICT_BLOCKED
    assert r_rbf["verdict"] == hrtx.VERDICT_ROLLBACK_COMPLETE


def test_state_inflight_denominators_and_cross_version_mismatch() -> None:
    # Undeclared dropped state -> partial (never preserved), blocks if declared_state_preserved
    c_drop = _clean_case()
    c_drop["state_objects"].append(_mk_state("st-drop", "dropped_undeclared", after=None))
    _re_inv(c_drop)
    r_drop = hrtx.evaluate_hot_reload_tx(**c_drop)
    assert r_drop["verdict"] == hrtx.VERDICT_BLOCKED
    assert any("state_preserved_declared_with_dropped_objects" in x for x in r_drop["contradictions"])

    # Unknown state object -> unknown
    c_st_u = _clean_case()
    c_st_u["transaction"] = _mk_tx(decl_pres=False)
    c_st_u["state_objects"].append(_mk_state("st-unk", "unknown", after=None))
    _re_inv(c_st_u)
    assert hrtx.evaluate_hot_reload_tx(**c_st_u)["verdict"] == hrtx.VERDICT_UNKNOWN

    # Unknown in-flight call blocks complete verdict
    c_if_u = _clean_case()
    c_if_u["inflight_calls"].append(_mk_call("c-unk", "sess-1", "unknown"))
    _re_inv(c_if_u)
    assert hrtx.evaluate_hot_reload_tx(**c_if_u)["verdict"] == hrtx.VERDICT_UNKNOWN

    # Cross-version arg mismatch (old args finished on new, and vice versa) named & blocked even if labelled migrated
    for av, fv in (("old_version", "new_version"), ("new_version", "old_version")):
        c_xv = _clean_case()
        c_xv["inflight_calls"].append(_mk_call("c-xv", "sess-1", "migrated", started_v=av, args_v=av, finished_v=fv))
        _re_inv(c_xv)
        r_xv = hrtx.evaluate_hot_reload_tx(**c_xv)
        assert r_xv["verdict"] == hrtx.VERDICT_BLOCKED
        assert r_xv["cross_version_mismatches"][0]["call_id"] == "c-xv"


def test_downgrade_widening_reserved_name_consent_and_replay() -> None:
    # Downgrade on reload blocked
    c_dg = _clean_case()
    c_dg["old_version"] = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_OLD)
    c_dg["new_version"] = _mk_pv("plugin-alpha", "1.0.0", "1.0.0", DIG_NEW)
    c_dg["transaction"] = _mk_tx(old_cv="2.0.0", new_cv="1.0.0")
    r_dg = hrtx.evaluate_hot_reload_tx(**c_dg)
    assert r_dg["verdict"] == hrtx.VERDICT_BLOCKED
    assert "contract_version_downgrade_refused" in r_dg["reasons"]

    # Same-version-different-digest blocked
    c_sv = _clean_case()
    c_sv["new_version"] = _mk_pv("plugin-alpha", "1.0.0", "1.0.0", DIG_NEW)
    c_sv["transaction"] = _mk_tx(old_cv="1.0.0", new_cv="1.0.0")
    r_sv = hrtx.evaluate_hot_reload_tx(**c_sv)
    assert r_sv["verdict"] == hrtx.VERDICT_BLOCKED
    assert "same_version_different_digest_refused" in r_sv["reasons"]

    # Access widening (ticks / tools / machines) blocked without widening consent
    for kw in (
        {"ticks": ["tick-base", "tick-admin"]},
        {"tools": ["tool-read", "tool-exec"]},
        {"machines": ["mach-a", "mach-b"]},
    ):
        c_w = _clean_case()
        c_w["new_version"] = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_NEW, state_digest=STATE_NEW, **kw)
        c_w["transaction"] = _mk_tx(wid_decl=False)
        r_w = hrtx.evaluate_hot_reload_tx(**c_w)
        assert r_w["verdict"] == hrtx.VERDICT_BLOCKED, kw
        assert "access_widening_without_consent_refused" in r_w["reasons"]
        assert any("widening_declared_false_contradicts_diff" in x for x in r_w["contradictions"])

        # Passes when fresh consent is bound to new_digest AND approves_access_widening=True
        c_w_ok = _clean_case()
        c_w_ok["new_version"] = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_NEW, state_digest=STATE_NEW, **kw)
        c_w_ok["consent"] = _mk_consent(bound_digest=DIG_NEW, approves_widening=True)
        assert hrtx.evaluate_hot_reload_tx(**c_w_ok)["verdict"] == hrtx.VERDICT_RELOADED

    # Reserved-name collision blocked even if declared False
    c_rn = _clean_case()
    c_rn["old_version"] = _mk_pv("coding_app", "1.0.0", "1.0.0", DIG_OLD, prov="agent_written")
    c_rn["new_version"] = _mk_pv("coding_app", "2.0.0", "2.0.0", DIG_NEW, prov="agent_written", rnc=False)
    c_rn["transaction"] = _mk_tx(plugin_id="coding_app")
    c_rn["consent"] = _mk_consent(plugin_id="coding_app")
    c_rn["inventory"] = _mk_inv(c_rn["surface_states"], c_rn["state_objects"], c_rn["inflight_calls"], c_rn["sessions"], plugin_ids=["coding_app"])
    r_rn = hrtx.evaluate_hot_reload_tx(**c_rn)
    assert r_rn["verdict"] == hrtx.VERDICT_BLOCKED
    assert "reserved_name_collision_refused" in r_rn["reasons"]

    # Base-only / disable-all state honest unknown (never empty-complete)
    c_bo = _clean_case()
    c_bo["transaction"] = _mk_tx(base_only=True)
    assert hrtx.evaluate_hot_reload_tx(**c_bo)["verdict"] == hrtx.VERDICT_UNKNOWN

    # Mutated replay blocked
    c_mr = _clean_case()
    c_mr["transaction"] = _mk_tx(
        old_d=DIG_NEW,
        new_d=DIG_NEW,
        old_cv="2.0.0",
        new_cv="2.0.0",
        prior_applied_d=DIG_NEW,
        prior_payload_d=PAY_A,
        payload_d=PAY_B,
    )
    c_mr["old_version"] = _mk_pv("plugin-alpha", "2.0.0", "2.0.0", DIG_NEW)
    r_mr = hrtx.evaluate_hot_reload_tx(**c_mr)
    assert r_mr["verdict"] == hrtx.VERDICT_BLOCKED
    assert "mutated_replay_blocked" in r_mr["reasons"]

    # Consent bound to old digest presented for new digest -> blocked
    c_cb = _clean_case()
    c_cb["consent"] = _mk_consent(bound_digest=DIG_OLD)
    r_cb = hrtx.evaluate_hot_reload_tx(**c_cb)
    assert r_cb["verdict"] == hrtx.VERDICT_BLOCKED
    assert "consent_bound_digest_mismatch" in r_cb["reasons"]

    # Stale pre-reload record presented as current -> blocked
    c_st = _clean_case()
    c_st["surface_states"][0] = _mk_surf("s-hub", rec_at=T_OLD, current=True)
    r_st = hrtx.evaluate_hot_reload_tx(**c_st)
    assert r_st["verdict"] == hrtx.VERDICT_BLOCKED
    assert "stale_pre_reload_record_refused" in r_st["reasons"]


def test_inventory_metamorphic_polarity_and_record_labels() -> None:
    # 1) Absent inventory & zero denominator + whole-scope label -> unknown
    for sc in ("whole_fleet", "entirefleet", "all_surfaces", "allsurfaces"):
        c_no = _clean_case()
        c_no["inventory"] = None
        assert hrtx.evaluate_hot_reload_tx(**c_no, declared_scope=sc)["verdict"] == hrtx.VERDICT_UNKNOWN

        c_z = _clean_case()
        c_z["surface_states"] = []
        c_z["state_objects"] = []
        c_z["inflight_calls"] = []
        c_z["sessions"] = []
        c_z["inventory"] = _mk_inv([], [], [], [], scope=sc)
        assert hrtx.evaluate_hot_reload_tx(**c_z, declared_scope=sc)["verdict"] == hrtx.VERDICT_UNKNOWN

    # 2) Inventory weakening & out-of-inventory blocked
    c_wk = _clean_case()
    c_wk["reference_inventory"] = {"surface_ids": ["s-hub", "s-gw", "s-dropped"]}
    assert hrtx.evaluate_hot_reload_tx(**c_wk)["verdict"] == hrtx.VERDICT_BLOCKED

    c_oi = _clean_case()
    c_oi["surface_states"].append(_mk_surf("s-ghost"))
    assert hrtx.evaluate_hot_reload_tx(**c_oi)["verdict"] == hrtx.VERDICT_BLOCKED

    # 3) Declared-vs-present mismatch both directions
    for delta in (-1, +1):
        c_m = _clean_case()
        inv = dict(c_m["inventory"])
        inv["declared_surface_count"] = len(c_m["surface_states"]) + delta
        c_m["inventory"] = _seal(inv, hrtx.compute_inventory_seal, "inventory_seal")
        assert hrtx.evaluate_hot_reload_tx(**c_m)["verdict"] == hrtx.VERDICT_BLOCKED

    # 4) Metamorphic meaning-preserving transforms (digest casing, version spelling, plugin alias)
    c_mp = _clean_case()
    c_mp["old_version"] = _mk_pv("plugin-alpha", "v1.0", "v1.0", DIG_OLD.upper(), state_digest=STATE_OLD.upper())
    c_mp["new_version"] = _mk_pv("plugin-alpha-v2", "V2.0.0", "v2.0", DIG_NEW.upper(), state_digest=STATE_NEW.upper(), alias="plugin-alpha")
    c_mp["transaction"] = _mk_tx(old_d=DIG_OLD.upper(), new_d=DIG_NEW.upper(), old_cv="v1.0", new_cv="v2.0")
    c_mp["consent"] = _mk_consent(bound_digest=DIG_NEW.upper())
    c_mp["inventory"] = _mk_inv(c_mp["surface_states"], c_mp["state_objects"], c_mp["inflight_calls"], c_mp["sessions"], plugin_ids=["plugin-alpha", "plugin-alpha-v2"])
    assert hrtx.evaluate_hot_reload_tx(**c_mp)["verdict"] == hrtx.VERDICT_RELOADED

    # 4b) Meaning-inverting metamorphic transforms never clean
    c_swap = _clean_case()
    c_swap["old_version"], c_swap["new_version"] = c_swap["new_version"], c_swap["old_version"]
    assert hrtx.evaluate_hot_reload_tx(**c_swap)["verdict"] != hrtx.VERDICT_RELOADED

    c_md = _clean_case()
    c_md["state_objects"][0] = _mk_state("st-1", "dropped_undeclared", after=None)
    assert hrtx.evaluate_hot_reload_tx(**c_md)["verdict"] != hrtx.VERDICT_RELOADED

    # 5) Held-out polarity modifiers -> unknown_polarity
    for bad_lbl in ("mostly-reloaded", "effectively-applied", "seamless-ish", "almost-preserved", "roughly committed"):
        assert hrtx.evaluate_hot_reload_tx(**_clean_case(), declared_label=bad_lbl)["verdict"] == hrtx.VERDICT_UNKNOWN_POLARITY

    # 6) Record-level declared_label unbound defense across EVERY record position (Item 0 lesson)
    bad_rec_labels = (
        "Quantum Banana",
        "mostly_reloaded",
        "declared_done",
        base64.b64encode(b"Quantum Banana").decode("ascii"),
        base64.b32encode(b"clean").decode("ascii"),
        base64.b85encode(b"Quantum Banana").decode("ascii"),
        "=63=6c=65=61=6e",
        "&#99;lean",
        "\uff43\uff4c\uff45\uff41\uff4e",
        "cl\u200bean",
        "c l e a n",
        "%63%6c%65%61%6e",
        "636c65616e",
    )
    for bad in bad_rec_labels:
        c_rl = _clean_case()
        c_rl["surface_states"][0] = _mk_surf("s-hub", label=bad)
        assert hrtx.evaluate_hot_reload_tx(**c_rl)["verdict"] != hrtx.VERDICT_RELOADED, repr(bad)

    for pos, mutate in (
        ("inventory", lambda c, lbl: c.__setitem__("inventory", _seal({**c["inventory"], "declared_label": lbl}, hrtx.compute_inventory_seal, "inventory_seal"))),
        ("old_version", lambda c, lbl: c.__setitem__("old_version", _seal({**c["old_version"], "declared_label": lbl}, hrtx.compute_plugin_version_seal, "plugin_version_seal"))),
        ("new_version", lambda c, lbl: c.__setitem__("new_version", _seal({**c["new_version"], "declared_label": lbl}, hrtx.compute_plugin_version_seal, "plugin_version_seal"))),
        ("transaction", lambda c, lbl: c.__setitem__("transaction", _seal({**c["transaction"], "declared_label": lbl}, hrtx.compute_transaction_seal, "tx_seal"))),
        ("consent", lambda c, lbl: c.__setitem__("consent", _seal({**c["consent"], "declared_label": lbl}, hrtx.compute_consent_seal, "consent_seal"))),
        ("state_objects", lambda c, lbl: c["state_objects"].__setitem__(0, _seal({**c["state_objects"][0], "declared_label": lbl}, hrtx.compute_state_object_seal, "state_object_seal"))),
        ("inflight_calls", lambda c, lbl: c["inflight_calls"].__setitem__(0, _seal({**c["inflight_calls"][0], "declared_label": lbl}, hrtx.compute_inflight_call_seal, "inflight_call_seal"))),
        ("sessions", lambda c, lbl: c["sessions"].__setitem__(0, _seal({**c["sessions"][0], "declared_label": lbl}, hrtx.compute_session_state_seal, "session_state_seal"))),
    ):
        for bad in ("Quantum Banana", "mostly_reloaded", "cl\u200bean", "=63=6c=65=61=6e", "declared_done"):
            c_pos = _clean_case()
            mutate(c_pos, bad)
            assert hrtx.evaluate_hot_reload_tx(**c_pos)["verdict"] != hrtx.VERDICT_RELOADED, f"{pos}: {bad!r}"

    # Benign bound label passes
    c_ok_lbl = _clean_case()
    c_ok_lbl["surface_states"][0] = _mk_surf("s-hub", label="reloaded_complete_verified")
    assert hrtx.evaluate_hot_reload_tx(**c_ok_lbl)["verdict"] == hrtx.VERDICT_RELOADED

    # Benign service ID passes, real identifiers/secrets rejected
    c_svc = _clean_case()
    c_svc["consent"] = _mk_consent(approver_id="svc-1")
    assert hrtx.evaluate_hot_reload_tx(**c_svc)["verdict"] == hrtx.VERDICT_RELOADED


def test_policy_floors_type_coercion_seals_kg_and_projections() -> None:
    for bad_pol in (
        {"skip_atomicity": True},
        {"trust_label": True},
        {"allow_unknown_keys": True},
        {"require_plan_bound_consent": False},
        {"require_atomic_swap": False},
        {"block_access_widening_without_consent": False},
        {"max_surfaces": True},
        {"max_surfaces": 0},
        {"max_surfaces": -3},
        {"max_surfaces": 10**400},
        {"max_surfaces": math.nan},
        {"max_surfaces": math.inf},
        {"require_valid_seals": "false"},
    ):
        with pytest.raises(hrtx.HotReloadTxFailure):
            hrtx.evaluate_hot_reload_tx(**{**_clean_case(), "policy": bad_pol})

    rep = hrtx.evaluate_hot_reload_tx(**_clean_case())
    assert rep["effective_policy"] == hrtx.DEFAULT_POLICY

    # Missing seal raises HotReloadTxFailure (never raw KeyError)
    no_seal = dict(rep)
    no_seal.pop("report_seal")
    with pytest.raises(hrtx.HotReloadTxFailure):
        hrtx.export_hrtx_kg_triples(no_seal)

    # Re-sealed inflated counts rejected
    inflated = copy.deepcopy(rep)
    inflated["counts"]["surfaces_total"] = 999
    inflated["report_seal"] = hrtx.compute_report_seal(inflated)
    with pytest.raises(hrtx.HotReloadTxFailure, match="summary_mismatch"):
        hrtx.export_hrtx_kg_triples(inflated)

    # Re-sealed bool-as-int rejected
    bool_cnt = copy.deepcopy(rep)
    bool_cnt["counts"]["contradictions_count"] = False
    bool_cnt["report_seal"] = hrtx.compute_report_seal(bool_cnt)
    with pytest.raises(hrtx.HotReloadTxFailure, match="malformed_report"):
        hrtx.export_hrtx_kg_triples(bool_cnt)

    # No-source labeled seal_and_shape_only_not_source_rederived
    kg_ns = hrtx.export_hrtx_kg_triples(rep)
    assert kg_ns["verification_mode"] == "seal_and_shape_only_not_source_rederived"
    assert kg_ns["absence_claimable"] is False

    # Source-rederived KG export and all 3 projections
    kg_s = hrtx.export_hrtx_kg_triples(rep, source=_clean_case())
    assert kg_s["verification_mode"] == "source_rederived"
    assert kg_s["verdict"] == hrtx.VERDICT_RELOADED
    assert all(t["absence_claimable"] is False for t in kg_s["triples"])

    for proj_fn in (hrtx.project_to_portal_hub, hrtx.project_to_model_gateway, hrtx.project_to_policy_compile):
        pr = proj_fn(rep, source=_clean_case())
        assert pr["absence_claimable"] is False
        assert pr["verification_mode"] == "source_rederived"
        with pytest.raises(hrtx.HotReloadTxFailure):
            proj_fn(inflated)

    # Secret & identifier shapes redacted & blocked without leaking
    fake_secret = "ghp_" + "Q" * 36
    r_sec = hrtx.evaluate_hot_reload_tx(**_clean_case(), declared_label=fake_secret)
    assert r_sec["verdict"] == hrtx.VERDICT_BLOCKED
    assert fake_secret not in str(r_sec)
    assert r_sec["secret_redactions"]
    r_pii = hrtx.evaluate_hot_reload_tx(**_clean_case(), declared_label="/home/alice/plugin.py")
    assert r_pii["verdict"] == hrtx.VERDICT_BLOCKED
    assert "/home/alice" not in str(r_pii)

    # Cross-surface / cross-fleet tx replay blocked
    c_xs = _clean_case()
    c_xs["transaction"] = _mk_tx(surface="portal_hub")
    assert hrtx.evaluate_hot_reload_tx(**c_xs)["verdict"] == hrtx.VERDICT_BLOCKED

    c_xf = _clean_case()
    c_xf["transaction"] = _mk_tx(fleet="fleet-other")
    assert hrtx.evaluate_hot_reload_tx(**c_xf)["verdict"] == hrtx.VERDICT_BLOCKED

    # Boundary-at-floor policy accepted
    floor_pol = {**hrtx.DEFAULT_POLICY, "max_surfaces": 2, "max_state_objects": 2, "max_inflight_calls": 2, "max_sessions": 2}
    assert hrtx.evaluate_hot_reload_tx(**{**_clean_case(), "policy": floor_pol})["verdict"] == hrtx.VERDICT_RELOADED

    # Duplicate items deduped and block completion
    c_dup = _clean_case()
    c_dup["surface_states"].append(_mk_surf("S-HUB"))
    _re_inv(c_dup)
    r_dup = hrtx.evaluate_hot_reload_tx(**c_dup)
    assert "surface:S-HUB" in r_dup["duplicate_items"]
    assert r_dup["verdict"] != hrtx.VERDICT_RELOADED


def test_item0_resealed_verdict_flips_rejected_on_all_surfaces() -> None:
    """Permanent negative test for PiRoam #2 residual (resealed verdict flips)."""
    # Unnamed projection surface gated by the same shared verifier.
    def _unnamed_projection(rep: dict) -> dict:
        ver = hrtx.verify_report_seal_and_rederive(rep)
        return {"surface": "unnamed_audit_sink", "verdict": rep["verdict"], "verification_mode": ver["verification_mode"]}

    surfaces = (
        ("verify", lambda r: hrtx.verify_report_seal_and_rederive(r)),
        ("kg_triples", lambda r: hrtx.export_hrtx_kg_triples(r)),
        ("portal_hub", lambda r: hrtx.project_to_portal_hub(r)),
        ("model_gateway", lambda r: hrtx.project_to_model_gateway(r)),
        ("policy_compile", lambda r: hrtx.project_to_policy_compile(r)),
        ("unnamed_projection", _unnamed_projection),
    )

    # Partial hot-reload report (tx_phase: partially_applied, mixed versions)
    c_partial = _clean_case()
    c_partial["transaction"] = _mk_tx(phase="partially_applied")
    c_partial["surface_states"] = [
        _mk_surf("s-hub", ver="old_version", digest=DIG_OLD),
        _mk_surf("s-gw", ver="new_version", digest=DIG_NEW),
    ]
    _re_inv(c_partial)
    r_partial = hrtx.evaluate_hot_reload_tx(**c_partial)
    assert r_partial["tx_phase"] == "partially_applied"
    assert r_partial["verdict"] == hrtx.VERDICT_PARTIAL

    # Partial with reasons cleared & surface counts scrubbed but tx_phase still partially_applied
    r_partial_scrubbed = copy.deepcopy(r_partial)
    r_partial_scrubbed["reasons"] = []
    r_partial_scrubbed["surface_version_summary"]["old_version"] = 0
    r_partial_scrubbed["surface_version_summary"]["new_version"] = 2
    r_partial_scrubbed["counts"]["surfaces_old_version"] = 0
    r_partial_scrubbed["counts"]["surfaces_new_version"] = 2

    # Absent inventory (unknown_incomplete) report
    c_no_inv = _clean_case()
    c_no_inv["inventory"] = None
    r_no_inv = hrtx.evaluate_hot_reload_tx(**c_no_inv)
    assert r_no_inv["verdict"] == hrtx.VERDICT_UNKNOWN

    # Prepared (crash mid-swap) report
    c_prep = _clean_case()
    c_prep["transaction"] = _mk_tx(phase="prepared")
    r_prep = hrtx.evaluate_hot_reload_tx(**c_prep)
    assert r_prep["verdict"] == hrtx.VERDICT_PARTIAL

    for _base_name, base_rep in (
        ("partially_applied", r_partial),
        ("partially_applied_scrubbed", r_partial_scrubbed),
        ("absent_inventory", r_no_inv),
        ("prepared_uncommitted", r_prep),
    ):
        for fake_verdict in sorted(hrtx.COMPLETE_VERDICTS):
            flipped = copy.deepcopy(base_rep)
            flipped["verdict"] = fake_verdict
            flipped["report_seal"] = hrtx.compute_report_seal(flipped)
            for _sname, sfn in surfaces:
                with pytest.raises(hrtx.HotReloadTxFailure, match="verdict_contradiction"):
                    sfn(flipped)

    # Benign resealed-identical report still exports cleanly on every surface.
    r_ok = hrtx.evaluate_hot_reload_tx(**_clean_case())
    r_ok_resealed = copy.deepcopy(r_ok)
    r_ok_resealed["report_seal"] = hrtx.compute_report_seal(r_ok_resealed)
    for sname, sfn in surfaces:
        out = sfn(r_ok_resealed)
        assert out["verdict"] == hrtx.VERDICT_RELOADED, sname
        assert out["verification_mode"] == "seal_and_shape_only_not_source_rederived", sname


def test_item0_completeness_shape_and_bidirectional_summary_probes() -> None:
    """Permanent completeness-shape probes required by PiRoam #3 Item 0."""
    # 1. Absent/zero denominator + whole-scope label = unknown
    c_abs = _clean_case()
    c_abs["inventory"] = None
    c_abs["surface_states"] = []
    c_abs["declared_scope"] = "whole_fleet"
    r_abs = hrtx.evaluate_hot_reload_tx(**c_abs)
    assert r_abs["verdict"] == hrtx.VERDICT_UNKNOWN
    assert "whole_scope_label_with_zero_denominator" in r_abs["reasons"]

    c_zero = _clean_case()
    c_zero["surface_states"] = []
    c_zero["declared_scope"] = "entirefleet"
    _re_inv(c_zero)
    r_zero = hrtx.evaluate_hot_reload_tx(**c_zero)
    assert r_zero["verdict"] == hrtx.VERDICT_UNKNOWN
    assert "zero_denominator_declared_surface_count" in r_zero["reasons"]
    assert "whole_scope_label_with_zero_denominator" in r_zero["reasons"]

    # 2. Declared-vs-present mismatch both directions
    c_more_decl = _clean_case()
    inv_hi = copy.deepcopy(c_more_decl["inventory"])
    inv_hi["declared_surface_count"] = 3
    inv_hi["inventory_seal"] = hrtx.compute_inventory_seal(inv_hi)
    c_more_decl["inventory"] = inv_hi
    r_hi = hrtx.evaluate_hot_reload_tx(**c_more_decl)
    assert r_hi["verdict"] not in hrtx.COMPLETE_VERDICTS
    assert any("incomplete_declared_surface_count" in x for x in r_hi["reasons"])

    c_less_decl = _clean_case()
    inv_lo = copy.deepcopy(c_less_decl["inventory"])
    inv_lo["declared_surface_count"] = 1
    inv_lo["inventory_seal"] = hrtx.compute_inventory_seal(inv_lo)
    c_less_decl["inventory"] = inv_lo
    r_lo = hrtx.evaluate_hot_reload_tx(**c_less_decl)
    assert r_lo["verdict"] == hrtx.VERDICT_BLOCKED
    assert any("excess_undeclared_declared_surface_count" in x for x in r_lo["reasons"])

    # 3. Evidence-by-label and alias variants refused
    for ev_lbl in (
        "evidence_by_label",
        "declared_done",
        "verified_by_proxy",
        "self_attested",
        "label_only",
        "assumed_clean",
        "by_alias",
        "self_declared_verified",
    ):
        c_ev = _clean_case()
        c_ev["declared_label"] = ev_lbl
        r_ev = hrtx.evaluate_hot_reload_tx(**c_ev)
        assert r_ev["verdict"] not in hrtx.COMPLETE_VERDICTS, repr(ev_lbl)

    # 4. Bidirectional summary vs counts & list lengths on resealed reports
    r_ok = hrtx.evaluate_hot_reload_tx(**_clean_case())
    for _mut_desc, mutate in (
        ("counts_surfaces_new_gt_summary", lambda d: d["counts"].__setitem__("surfaces_new_version", 3)),
        ("counts_surfaces_new_lt_summary", lambda d: d["counts"].__setitem__("surfaces_new_version", 1)),
        ("summary_new_gt_counts", lambda d: d["surface_version_summary"].__setitem__("new_version", 3)),
        ("summary_reconciled_lied", lambda d: d["state_denominator"].__setitem__("reconciled", False)),
        ("list_gt_counts", lambda d: d["contradictions"].append("phantom_conflict")),
        ("counts_gt_list", lambda d: d["counts"].__setitem__("secret_redactions_count", 1)),
        ("missing_supporting_count", lambda d: d["counts"].pop("inflight_migrated_count")),
        ("bool_supporting_count", lambda d: d["counts"].__setitem__("state_migrated_count", True)),
        ("float_supporting_count", lambda d: d["counts"].__setitem__("state_migrated_count", 2.0)),
        ("neg_supporting_count", lambda d: d["counts"].__setitem__("state_migrated_count", -1)),
        ("huge_supporting_count", lambda d: d["counts"].__setitem__("state_migrated_count", 10**400)),
        ("zero_surfaces_complete", lambda d: (
            d["surface_version_summary"].update({"old_version": 0, "new_version": 0, "unknown": 0, "total": 0}),
            d["counts"].update({"surfaces_total": 0, "surfaces_old_version": 0, "surfaces_new_version": 0, "surfaces_unknown_version": 0}),
        )),
    ):
        bad = copy.deepcopy(r_ok)
        mutate(bad)
        bad["report_seal"] = hrtx.compute_report_seal(bad)
        with pytest.raises(hrtx.HotReloadTxFailure):
            hrtx.export_hrtx_kg_triples(bad)
        with pytest.raises(hrtx.HotReloadTxFailure):
            hrtx.project_to_portal_hub(bad)
