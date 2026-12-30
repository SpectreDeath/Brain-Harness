"""Comprehensive core, probe, and negative-test suite for PiRoam #3 object-contract parity."""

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

from _compose import object_contract_parity as ocp  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_REC = "2026-12-30T11:30:00Z"
T_OLD = "2026-12-30T10:00:00Z"
D_STATE_A = "sha256:" + "1" * 64
D_STATE_B = "sha256:" + "2" * 64


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out.pop(key, None)
    out[key] = fn(out)
    return out


def _mk_contract(
    contract_id: str = "ct-a",
    type_name: str = "doc_object",
    version: str = "1.2.0",
    *,
    prev_version: str | None = None,
    host_facet: str = "facet-alpha",
    params: dict[str, str] | None = None,
    fields: dict[str, str] | None = None,
    methods: dict[str, str] | None = None,
    shape_digest: str | None = None,
    ds_exp: str | None = D_STATE_A,
    ds_obs: str | None = D_STATE_A,
    parity_target: str | None = None,
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    p = params if params is not None else {"mode": "str"}
    f = fields if fields is not None else {"doc_id": "str", "rev": "int"}
    m = methods if methods is not None else {"read": "void->str", "write": "str->void"}
    dig = shape_digest or ocp.compute_contract_shape_digest(
        type_name=type_name,
        schema_version=version,
        host_facet=host_facet,
        params=p,
        fields=f,
        methods=m,
    )
    return _seal(
        {
            "schema": ocp.CONTRACT_SCHEMA,
            "contract_id": contract_id,
            "type_name": type_name,
            "schema_version": version,
            "previous_version": prev_version,
            "host_facet": host_facet,
            "params": p,
            "fields": f,
            "methods": m,
            "shape_digest": dig,
            "derived_state_expected_digest": ds_exp,
            "derived_state_observed_digest": ds_obs,
            "declared_parity_target_id": parity_target,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ocp.compute_contract_seal,
        "contract_seal",
    )


def _mk_fobs(
    obs_id: str,
    member_kind: str,
    member_name: str,
    dtype: str | None,
    otype: str | None,
    *,
    contract_id: str = "ct-a",
    transport: str = "in_memory",
    status: str = "matched",
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ocp.FIELD_OBS_SCHEMA,
            "obs_id": obs_id,
            "contract_id": contract_id,
            "transport": transport,
            "member_kind": member_kind,
            "member_name": member_name,
            "declared_type": dtype,
            "observed_type": otype,
            "status": status,
            "recorded_at_utc": T_REC,
            "declared_current": True,
            "declared_label": label,
        },
        ocp.compute_field_obs_seal,
        "field_obs_seal",
    )


def _mk_call(
    call_id: str,
    transport: str,
    op: str,
    target_state: str,
    *,
    contract_id: str = "ct-a",
    caller_version: str = "1.2.0",
    actor_id: str | None = "subject-1",
    principal_stamp: str | None = "subject-1",
    principal_forged: bool = False,
    target_id: str = "item-1",
    outcome: str | None = None,
    error_class: str | None = None,
    error_message: str | None = None,
    timing_bucket: str = ocp.UNIFORM_TIMING_BUCKET,
    label: str | None = None,
) -> dict[str, Any]:
    is_hidden = target_state in ocp.HIDDEN_TARGET_STATES
    eff_outcome = outcome or ("unavailable" if is_hidden else "accessible")
    eff_ec = error_class if error_class is not None else (ocp.UNIFORM_DENIED_ERROR_CLASS if is_hidden else None)
    eff_em = error_message if error_message is not None else (ocp.UNIFORM_DENIED_ERROR_MSG if is_hidden else None)
    return _seal(
        {
            "schema": ocp.CALL_SCHEMA,
            "call_id": call_id,
            "contract_id": contract_id,
            "transport": transport,
            "operation": op,
            "caller_version": caller_version,
            "actor_id": actor_id,
            "principal_stamp": principal_stamp,
            "principal_forged": principal_forged,
            "target_id": target_id,
            "target_state": target_state,
            "outcome": eff_outcome,
            "error_class": eff_ec,
            "error_message": eff_em,
            "timing_bucket": timing_bucket,
            "recorded_at_utc": T_REC,
            "declared_current": True,
            "declared_label": label,
        },
        ocp.compute_call_seal,
        "call_seal",
    )


def _mk_handle(
    handle_id: str,
    transport: str,
    state: str = "released",
    *,
    contract_id: str = "ct-a",
    version: str = "1.2.0",
    release_count: int = 1,
    used_after_release: bool = False,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ocp.HANDLE_SCHEMA,
            "handle_id": handle_id,
            "contract_id": contract_id,
            "contract_version": version,
            "transport": transport,
            "state": state,
            "release_count": release_count,
            "used_after_release": used_after_release,
            "recorded_at_utc": T_REC,
            "declared_current": True,
            "declared_label": label,
        },
        ocp.compute_handle_seal,
        "handle_seal",
    )


def _mk_tr(
    transport: str,
    *,
    probe_status: str = "probed",
    verdict: str = "parity_ok",
    version: str = "1.2.0",
    surface: str = "generic_fixture",
    fleet: str | None = "fleet-a",
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ocp.TRANSPORT_OBS_SCHEMA,
            "transport": transport,
            "probe_status": probe_status,
            "declared_verdict": verdict,
            "contract_version": version,
            "surface": surface,
            "fleet_id": fleet,
            "recorded_at_utc": T_REC,
            "declared_current": True,
            "declared_label": label,
        },
        ocp.compute_transport_obs_seal,
        "transport_obs_seal",
    )


def _re_inv(case: dict[str, Any]) -> None:
    contracts = case.get("contracts") or []
    calls = case.get("calls") or []
    handles = case.get("handles") or []
    trans = case.get("transport_observations") or []
    vers = sorted({ocp._parse_semver(c["schema_version"], "v")[0] for c in contracts})
    fnames = sorted({fn for c in contracts for fn in c.get("fields", {})})
    mnames = sorted({mn for c in contracts for mn in c.get("methods", {})})
    tr_names = sorted(
        {
            ocp._normalize_enum_closed(t["transport"], "t", ocp.CANONICAL_TRANSPORTS, ocp._TRANSPORT_ALIASES)[0]
            for t in trans
        }
        - {"unknown"}
    )
    hids = sorted({h["handle_id"] for h in handles})
    cids = sorted({c["call_id"] for c in calls})
    case["inventory"] = _seal(
        {
            "schema": ocp.INVENTORY_SCHEMA,
            "inventory_id": "inv-1",
            "declared_contract_version_count": len(vers),
            "declared_contract_versions": vers,
            "declared_field_count": len(fnames),
            "declared_field_names": fnames,
            "declared_method_count": len(mnames),
            "declared_method_names": mnames,
            "declared_transport_count": len(tr_names),
            "declared_transports": tr_names,
            "declared_handle_count": len(hids),
            "declared_handle_ids": hids,
            "declared_call_count": len(cids),
            "declared_call_ids": cids,
            "declared_scope": case.get("declared_scope"),
            "fleet_id": case.get("fleet_id"),
            "surface": case.get("surface", "generic_fixture"),
            "declared_label": None,
        },
        ocp.compute_inventory_seal,
        "inventory_seal",
    )


def _clean_case() -> dict[str, Any]:
    calls = []
    idx = 0
    for tr in ("in_memory", "ipc", "websocket"):
        for op, st in (
            ("read", "accessible"),
            ("write", "accessible"),
            ("use", "accessible"),
            ("denied", "forbidden"),
            ("missing", "missing"),
        ):
            idx += 1
            calls.append(_mk_call(f"call-{idx}", tr, op, st, target_id=f"obj-{op}"))
        idx += 1
        calls.append(_mk_call(f"call-{idx}", tr, "denied", "private", target_id="obj-private"))
    case: dict[str, Any] = {
        "parity_run_id": "run-ocp-a",
        "surface": "generic_fixture",
        "node_id": "ocp-unit-1",
        "fleet_id": "fleet-a",
        "as_of_utc": AS_OF,
        "contracts": [_mk_contract("ct-a", prev_version="1.1.0")],
        "field_observations": [
            _mk_fobs("fo-1", "field", "doc_id", "str", "str"),
            _mk_fobs("fo-2", "field", "rev", "int", "int"),
            _mk_fobs("fo-3", "method", "read", "void->str", "void->str"),
            _mk_fobs("fo-4", "method", "write", "str->void", "str->void"),
        ],
        "calls": calls,
        "handles": [
            _mk_handle("hd-1", "in_memory", "released", release_count=1),
            _mk_handle("hd-2", "ipc", "live_declared", release_count=0),
            _mk_handle("hd-3", "websocket", "released", release_count=1),
        ],
        "transport_observations": [
            _mk_tr("in_memory"),
            _mk_tr("ipc"),
            _mk_tr("websocket"),
        ],
        "policy": None,
        "declared_label": None,
        "declared_scope": "bounded_contract",
    }
    _re_inv(case)
    return case


def test_clean_parity_and_shuffled_determinism() -> None:
    c1 = _clean_case()
    r1 = ocp.evaluate_object_contract_parity(**c1)
    assert r1["verdict"] == ocp.VERDICT_PARITY_COMPLETE
    assert r1["parity_phase"] == "reconciled"
    assert r1["absence_claimable"] is False
    assert r1["version_denominator"] == {"total": 1, "probed": 1, "unprobed_unknown": 0, "reconciled": True}
    assert r1["field_denominator"] == {"total": 4, "matched": 4, "drifted": 0, "unknown": 0, "reconciled": True}
    assert r1["transport_denominator"] == {"total": 3, "probed": 3, "unprobed_unknown": 0, "reconciled": True}
    assert r1["handle_denominator"] == {"opened": 3, "released": 2, "live_declared": 1, "leaked": 0, "invalid_or_unknown": 0, "reconciled": True}
    assert r1["handles_by_transport"] == {"in_memory": 1, "ipc": 1, "websocket": 1}
    assert r1["handles_by_version"] == {"1.2.0": 3}
    assert r1["version_directions"] == [{"contract_id": "ct-a", "from_version": "1.1.0", "to_version": "1.2.0", "direction": "upgrade"}]

    # Shuffled input produces identical verdict & seal
    c2 = _clean_case()
    c2["field_observations"] = list(reversed(c2["field_observations"]))
    c2["calls"] = list(reversed(c2["calls"]))
    c2["handles"] = list(reversed(c2["handles"]))
    c2["transport_observations"] = list(reversed(c2["transport_observations"]))
    r2 = ocp.evaluate_object_contract_parity(**c2)
    assert r2["verdict"] == r1["verdict"]
    assert r2["report_seal"] == r1["report_seal"]

    # Boundary version at floor (1.0.0) accepted; below floor (0.9.9) blocked
    c_floor = _clean_case()
    c_floor["contracts"] = [_mk_contract("ct-a", version="1.0.0")]
    c_floor["calls"] = [
        _seal({**c, "caller_version": "1.0.0"}, ocp.compute_call_seal, "call_seal")
        for c in c_floor["calls"]
    ]
    c_floor["handles"] = [
        _seal({**h, "contract_version": "1.0.0"}, ocp.compute_handle_seal, "handle_seal")
        for h in c_floor["handles"]
    ]
    c_floor["transport_observations"] = [
        _seal({**t, "contract_version": "1.0.0"}, ocp.compute_transport_obs_seal, "transport_obs_seal")
        for t in c_floor["transport_observations"]
    ]
    _re_inv(c_floor)
    assert ocp.evaluate_object_contract_parity(**c_floor)["verdict"] == ocp.VERDICT_PARITY_COMPLETE

    c_below = copy.deepcopy(c_floor)
    c_below["contracts"] = [_mk_contract("ct-a", version="0.9.9")]
    c_below["calls"] = [
        _seal({**c, "caller_version": "0.9.9"}, ocp.compute_call_seal, "call_seal")
        for c in c_below["calls"]
    ]
    c_below["handles"] = [
        _seal({**h, "contract_version": "0.9.9"}, ocp.compute_handle_seal, "handle_seal")
        for h in c_below["handles"]
    ]
    c_below["transport_observations"] = [
        _seal({**t, "contract_version": "0.9.9"}, ocp.compute_transport_obs_seal, "transport_obs_seal")
        for t in c_below["transport_observations"]
    ]
    _re_inv(c_below)
    r_below = ocp.evaluate_object_contract_parity(**c_below)
    assert r_below["verdict"] == ocp.VERDICT_BLOCKED
    assert any("version_below_floor" in x for x in r_below["reasons"])


def test_version_digest_field_and_derived_state_invariants() -> None:
    # Same version different digest -> blocked & named
    c_svd = _clean_case()
    c_svd["contracts"].append(
        _mk_contract("ct-b", type_name="doc_object", version="1.2.0", fields={"doc_id": "str", "rev": "str"})
    )
    _re_inv(c_svd)
    r_svd = ocp.evaluate_object_contract_parity(**c_svd)
    assert r_svd["verdict"] == ocp.VERDICT_BLOCKED
    assert r_svd["same_version_digest_conflicts"]

    # Same name different digest with parity claimed -> contradiction
    c_snd = _clean_case()
    c_snd["contracts"] = [
        _mk_contract("ct-a", type_name="doc_object", version="1.2.0", parity_target="ct-b", current=True),
        _mk_contract("ct-b", type_name="doc_object", version="1.3.0", fields={"doc_id": "str", "rev": "str"}, current=True),
    ]
    _re_inv(c_snd)
    r_snd = ocp.evaluate_object_contract_parity(**c_snd)
    assert r_snd["verdict"] == ocp.VERDICT_BLOCKED
    assert r_snd["same_name_digest_conflicts"]
    assert any("stale_version_presented_current" in x for x in r_snd["reasons"])

    # Downgrade never counted as parity
    c_down = _clean_case()
    c_down["contracts"] = [_mk_contract("ct-a", version="1.2.0", prev_version="2.0.0")]
    _re_inv(c_down)
    r_down = ocp.evaluate_object_contract_parity(**c_down)
    assert r_down["verdict"] == ocp.VERDICT_BLOCKED
    assert r_down["version_directions"][0]["direction"] == "downgrade"

    # Subset version parity refused (1.2.0 probed, 1.3.0 unprobed)
    c_vsub = _clean_case()
    c_vsub["contracts"].append(_mk_contract("ct-b", type_name="other_obj", version="1.3.0"))
    _re_inv(c_vsub)
    r_vsub = ocp.evaluate_object_contract_parity(**c_vsub)
    assert r_vsub["verdict"] != ocp.VERDICT_PARITY_COMPLETE
    assert r_vsub["version_denominator"]["unprobed_unknown"] == 1

    # Retyped/extra/missing field & derived state disagreement
    for status in ("extra", "missing", "retyped"):
        c_fd = _clean_case()
        c_fd["field_observations"][0] = _mk_fobs("fo-1", "field", "doc_id", "str", "int", status=status)
        r_fd = ocp.evaluate_object_contract_parity(**c_fd)
        assert r_fd["verdict"] == ocp.VERDICT_PARTIAL
        assert r_fd["field_denominator"]["drifted"] == 1

    c_extra = _clean_case()
    c_extra["field_observations"].append(_mk_fobs("fo-extra", "field", "ghost_field", "str", "str", status="matched"))
    r_extra = ocp.evaluate_object_contract_parity(**c_extra)
    assert r_extra["verdict"] == ocp.VERDICT_PARTIAL

    c_ds = _clean_case()
    c_ds["contracts"] = [_mk_contract("ct-a", ds_exp=D_STATE_A, ds_obs=D_STATE_B)]
    r_ds = ocp.evaluate_object_contract_parity(**c_ds)
    assert r_ds["verdict"] == ocp.VERDICT_PARTIAL
    assert r_ds["derived_state_disagreements"] == ["ct-a"]

    # Caller on mismatched version -> blocked
    c_cv = _clean_case()
    c_cv["calls"][0] = _mk_call("call-1", "in_memory", "read", "accessible", caller_version="1.1.0")
    r_cv = ocp.evaluate_object_contract_parity(**c_cv)
    assert r_cv["verdict"] == ocp.VERDICT_BLOCKED
    assert r_cv["caller_version_mismatches"]


def test_transports_principal_existence_hiding_and_handles() -> None:
    # Unprobed transport -> never parity from subset
    c_ut = _clean_case()
    c_ut["transport_observations"][2] = _mk_tr("websocket", probe_status="unprobed")
    r_ut = ocp.evaluate_object_contract_parity(**c_ut)
    assert r_ut["verdict"] != ocp.VERDICT_PARITY_COMPLETE
    assert r_ut["transport_denominator"]["unprobed_unknown"] == 1

    # Per-transport verdict disagreement -> partial
    c_dis = _clean_case()
    c_dis["transport_observations"][1] = _mk_tr("ipc", verdict="partial")
    r_dis = ocp.evaluate_object_contract_parity(**c_dis)
    assert r_dis["verdict"] == ocp.VERDICT_PARTIAL
    assert "transport_verdict_disagreement" in r_dis["reasons"]

    # Transport call matrix mismatch -> partial
    c_mat = _clean_case()
    c_mat["calls"] = [c for c in c_mat["calls"] if not (c["transport"] == "ipc" and c["operation"] == "use")]
    _re_inv(c_mat)
    r_mat = ocp.evaluate_object_contract_parity(**c_mat)
    assert r_mat["verdict"] == ocp.VERDICT_PARTIAL
    assert "transport_call_matrix_mismatch" in r_mat["reasons"]

    # Principal stamp missing / forged / mismatch -> blocked
    for kw in (
        {"principal_stamp": None},
        {"principal_stamp": "todo"},
        {"principal_forged": True},
        {"principal_stamp": "subject-2", "actor_id": "subject-1"},
    ):
        c_p = _clean_case()
        c_p["calls"][0] = _mk_call("call-1", "in_memory", "read", "accessible", **kw)
        r_p = ocp.evaluate_object_contract_parity(**c_p)
        assert r_p["verdict"] == ocp.VERDICT_BLOCKED
        assert r_p["principal_violations"]

    # Existence-hiding oracle leak (missing vs forbidden vs private differ)
    c_eh = _clean_case()
    c_eh["calls"][3] = _mk_call(
        "call-4", "in_memory", "denied", "forbidden",
        error_class="permission_denied", error_message="forbidden_for_role",
    )
    r_eh = ocp.evaluate_object_contract_parity(**c_eh)
    assert r_eh["verdict"] == ocp.VERDICT_BLOCKED
    assert r_eh["existence_hiding_leaks"]

    # Handle leak -> partial; double-release & use-after-release -> blocked
    c_lk = _clean_case()
    c_lk["handles"][0] = _mk_handle("hd-1", "in_memory", "leaked", release_count=0)
    r_lk = ocp.evaluate_object_contract_parity(**c_lk)
    assert r_lk["verdict"] == ocp.VERDICT_PARTIAL
    assert r_lk["handle_denominator"]["leaked"] == 1

    c_dr = _clean_case()
    c_dr["handles"][0] = _mk_handle("hd-1", "in_memory", "released", release_count=2)
    assert ocp.evaluate_object_contract_parity(**c_dr)["verdict"] == ocp.VERDICT_BLOCKED

    c_uar = _clean_case()
    c_uar["handles"][0] = _mk_handle("hd-1", "in_memory", "released", release_count=1, used_after_release=True)
    assert ocp.evaluate_object_contract_parity(**c_uar)["verdict"] == ocp.VERDICT_BLOCKED


def test_inventory_metamorphic_polarity_and_record_binding() -> None:
    # Meaning-preserving transforms: version spelling, transport alias, field ordering
    c_mp = _clean_case()
    c_mp["contracts"] = [_mk_contract("ct-a", version="v1.2", fields={"rev": "int", "doc_id": "str"}, methods={"write": "str->void", "read": "void->str"})]
    c_mp["transport_observations"] = [_mk_tr("mem", version="v1.2"), _mk_tr("local_ipc", version="1.2"), _mk_tr("ws", version="1.2.0")]
    c_mp["handles"] = [
        _mk_handle("hd-1", "in-memory", "released", version="v1.2"),
        _mk_handle("hd-2", "unix_ipc", "live_declared", release_count=0, version="1.2"),
        _mk_handle("hd-3", "wss", "released", version="1.2.0"),
    ]
    _re_inv(c_mp)
    assert ocp.evaluate_object_contract_parity(**c_mp)["verdict"] == ocp.VERDICT_PARITY_COMPLETE

    # Absent/empty/null -> unknown_incomplete
    assert ocp.evaluate_object_contract_parity(parity_run_id="run-empty")["verdict"] == ocp.VERDICT_UNKNOWN

    # Absent/zero denominator + whole-scope label -> unknown
    c_ws = _clean_case()
    c_ws["inventory"] = None
    c_ws["transport_observations"] = []
    c_ws["declared_scope"] = "whole_contract"
    r_ws = ocp.evaluate_object_contract_parity(**c_ws)
    assert r_ws["verdict"] == ocp.VERDICT_UNKNOWN
    assert "whole_scope_label_with_zero_denominator" in r_ws["reasons"]

    # Inventory weakening (dropping a transport) blocked + subset-as-whole blocked
    c_wk = _clean_case()
    c_wk["transport_observations"] = c_wk["transport_observations"][:2]
    c_wk["calls"] = [c for c in c_wk["calls"] if c["transport"] != "websocket"]
    c_wk["handles"] = [h for h in c_wk["handles"] if h["transport"] != "websocket"]
    c_wk["declared_scope"] = "fleetwide"
    c_wk["reference_inventory"] = {"transports": ["in_memory", "ipc", "websocket"]}
    _re_inv(c_wk)
    r_wk = ocp.evaluate_object_contract_parity(**c_wk)
    assert r_wk["verdict"] == ocp.VERDICT_BLOCKED
    assert any("inventory_weakened_refused" in x for x in r_wk["reasons"])

    # Held-out hedging/minimizing/evidence-by-label variants refused
    for bad_lbl in (
        "mostly-compatible",
        "effectively-identical",
        "parity-ish",
        "almost_complete",
        "declared_done",
        "evidence_by_label",
        "verified_by_proxy",
        "Quantum Banana",
        base64.b64encode(b"Quantum Banana").decode("ascii"),
        "=63=6c=65=61=6e",
        "&#99;lean",
        "\uff43\uff4c\uff45\uff41\uff4e",
        "cl\u200bean",
        "c l e a n",
        "%63%6c%65%61%6e",
    ):
        c_bl = _clean_case()
        c_bl["calls"][0] = _seal({**c_bl["calls"][0], "declared_label": bad_lbl}, ocp.compute_call_seal, "call_seal")
        assert ocp.evaluate_object_contract_parity(**c_bl)["verdict"] != ocp.VERDICT_PARITY_COMPLETE, repr(bad_lbl)

    # Benign bound label passes
    c_good_lbl = _clean_case()
    c_good_lbl["contracts"][0] = _seal({**c_good_lbl["contracts"][0], "declared_label": "contract_parity_complete_verified"}, ocp.compute_contract_seal, "contract_seal")
    assert ocp.evaluate_object_contract_parity(**c_good_lbl)["verdict"] == ocp.VERDICT_PARITY_COMPLETE

    # Duplicate items deduped and block completion
    c_dup = _clean_case()
    c_dup["handles"].append(_mk_handle("HD-1", "in_memory", "released"))
    _re_inv(c_dup)
    r_dup = ocp.evaluate_object_contract_parity(**c_dup)
    assert "handle:HD-1" in r_dup["duplicate_items"]
    assert r_dup["verdict"] != ocp.VERDICT_PARITY_COMPLETE


def test_policy_floors_seals_resealed_flips_and_projections() -> None:
    for bad_pol in (
        {"skip_parity": True},
        {"trust_label": True},
        {"allow_unknown_keys": True},
        {"require_principal_stamp": False},
        {"require_existence_hiding": False},
        {"block_version_downgrade": False},
        {"min_version_floor": "0.1.0"},
        {"max_contracts": True},
        {"max_contracts": 0},
        {"max_contracts": -1},
        {"max_contracts": 10**400},
        {"max_contracts": math.nan},
        {"max_contracts": math.inf},
        {"require_valid_seals": "false"},
    ):
        with pytest.raises(ocp.ObjectContractParityFailure):
            ocp.evaluate_object_contract_parity(**{**_clean_case(), "policy": bad_pol})

    # De-scoped live surfaces refused
    for bad_surf in ocp.DE_SCOPED_SURFACES:
        with pytest.raises(ocp.ObjectContractParityFailure, match="invalid_surface"):
            ocp.evaluate_object_contract_parity(parity_run_id="run-ds", surface=bad_surf)

    rep = ocp.evaluate_object_contract_parity(**_clean_case())
    assert rep["effective_policy"] == ocp.DEFAULT_POLICY

    # Missing seal raises typed error (never raw KeyError)
    no_seal = dict(rep)
    no_seal.pop("report_seal")
    with pytest.raises(ocp.ObjectContractParityFailure, match="missing_seal"):
        ocp.export_ocp_kg_triples(no_seal)

    # Resealed verdict flip on partial report rejected on KG, all 3 projections, and unnamed surface
    c_part = _clean_case()
    c_part["transport_observations"][1] = _mk_tr("ipc", verdict="partial")
    r_part = ocp.evaluate_object_contract_parity(**c_part)
    assert r_part["verdict"] == ocp.VERDICT_PARTIAL
    flipped = copy.deepcopy(r_part)
    flipped["verdict"] = ocp.VERDICT_PARITY_COMPLETE
    flipped["report_seal"] = ocp.compute_report_seal(flipped)

    def _unnamed(r: dict) -> dict:
        v = ocp.verify_report_seal_and_rederive(r)
        return {"surface": "unnamed_sink", "verdict": r["verdict"], "verification_mode": v["verification_mode"]}

    for fn in (
        ocp.export_ocp_kg_triples,
        ocp.project_to_portal_hub,
        ocp.project_to_model_gateway,
        ocp.project_to_policy_compile,
        _unnamed,
    ):
        with pytest.raises(ocp.ObjectContractParityFailure, match="verdict_contradiction"):
            fn(flipped)

    # Resealed benign identical report still exports as seal_and_shape_only
    rep_resealed = copy.deepcopy(rep)
    rep_resealed["report_seal"] = ocp.compute_report_seal(rep_resealed)
    for fn in (
        ocp.export_ocp_kg_triples,
        ocp.project_to_portal_hub,
        ocp.project_to_model_gateway,
        ocp.project_to_policy_compile,
        _unnamed,
    ):
        out = fn(rep_resealed)
        assert out["verdict"] == ocp.VERDICT_PARITY_COMPLETE
        assert out["verification_mode"] == "seal_and_shape_only_not_source_rederived"

    # Re-sealed inflated counts & bool-as-int rejected
    inflated = copy.deepcopy(rep)
    inflated["counts"]["transports_total"] = 99
    inflated["report_seal"] = ocp.compute_report_seal(inflated)
    with pytest.raises(ocp.ObjectContractParityFailure, match="summary_mismatch"):
        ocp.export_ocp_kg_triples(inflated)

    bool_c = copy.deepcopy(rep)
    bool_c["counts"]["handles_leaked"] = False
    bool_c["report_seal"] = ocp.compute_report_seal(bool_c)
    with pytest.raises(ocp.ObjectContractParityFailure, match="malformed_report"):
        ocp.export_ocp_kg_triples(bool_c)

    # Source-rederived KG export and projections
    kg = ocp.export_ocp_kg_triples(rep, source=_clean_case())
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    assert all(t["absence_claimable"] is False for t in kg["triples"])

    # Secret & PII shapes redacted without leaking
    fake_secret = "ghp_" + "X" * 36
    r_sec = ocp.evaluate_object_contract_parity(**{**_clean_case(), "declared_label": fake_secret})
    assert r_sec["verdict"] == ocp.VERDICT_BLOCKED
    assert fake_secret not in str(r_sec)
    assert r_sec["secret_redactions"]
    r_pii = ocp.evaluate_object_contract_parity(**{**_clean_case(), "declared_label": "/home/alice/secret.json"})
    assert r_pii["verdict"] == ocp.VERDICT_BLOCKED
    assert "/home/alice" not in str(r_pii)

    # Cross-surface / cross-fleet replay blocked
    c_xs = _clean_case()
    c_xs["transport_observations"][0] = _mk_tr("in_memory", surface="portal_hub")
    assert ocp.evaluate_object_contract_parity(**c_xs)["verdict"] == ocp.VERDICT_BLOCKED

    c_xf = _clean_case()
    c_xf["transport_observations"][0] = _mk_tr("in_memory", fleet="fleet-other")
    assert ocp.evaluate_object_contract_parity(**c_xf)["verdict"] == ocp.VERDICT_BLOCKED

    # Boundary-at-floor policy accepted
    floor_pol = {**ocp.DEFAULT_POLICY, "max_contracts": 1, "max_transports": 3, "max_handles": 3, "min_version_floor": "1.2.0"}
    assert ocp.evaluate_object_contract_parity(**{**_clean_case(), "policy": floor_pol})["verdict"] == ocp.VERDICT_PARITY_COMPLETE


def test_item0_call_matrix_denominator_enforced() -> None:
    # 1a. Zero calls -> unknown, 0/3 probed (never parity)
    c_zero = _clean_case()
    c_zero["calls"] = []
    _re_inv(c_zero)
    r_zero = ocp.evaluate_object_contract_parity(**c_zero)
    assert r_zero["verdict"] == ocp.VERDICT_UNKNOWN
    assert r_zero["transport_denominator"] == {"total": 3, "probed": 0, "unprobed_unknown": 3, "reconciled": True}
    assert r_zero["call_matrix_denominator"] == {"total": 18, "present": 0, "missing_or_unknown": 18, "reconciled": True}
    assert "empty_call_matrix" in r_zero["reasons"]

    # 1b. Only 3 calls on a single transport -> unknown, 0/3 probed
    c_one = _clean_case()
    c_one["calls"] = [
        _mk_call("call-1", "in_memory", "read", "accessible"),
        _mk_call("call-2", "in_memory", "write", "accessible"),
        _mk_call("call-3", "in_memory", "use", "accessible"),
    ]
    _re_inv(c_one)
    r_one = ocp.evaluate_object_contract_parity(**c_one)
    assert r_one["verdict"] == ocp.VERDICT_UNKNOWN
    assert r_one["transport_denominator"]["probed"] == 0
    assert r_one["transport_denominator"]["unprobed_unknown"] == 3
    assert r_one["call_matrix_denominator"]["present"] == 3
    assert r_one["call_matrix_denominator"]["missing_or_unknown"] == 15

    # 1c. Full matrix on 1 transport only, 0 on other 2 -> unknown, 1/3 probed
    c_sub = _clean_case()
    c_sub["calls"] = [c for c in c_sub["calls"] if c["transport"] == "in_memory"]
    _re_inv(c_sub)
    r_sub = ocp.evaluate_object_contract_parity(**c_sub)
    assert r_sub["verdict"] == ocp.VERDICT_UNKNOWN
    assert r_sub["transport_denominator"] == {"total": 3, "probed": 1, "unprobed_unknown": 2, "reconciled": True}

    # 1d. Drop held-out cell combinations across all transports (no write; no private; no denied+missing)
    for drop_desc, pred in (
        ("no_write", lambda c: c["operation"] == "write"),
        ("no_private", lambda c: c["target_state"] == "private"),
        ("no_denied_or_missing", lambda c: c["operation"] in ("denied", "missing") and c["target_state"] != "private"),
        ("no_read_or_use", lambda c: c["operation"] in ("read", "use")),
    ):
        c_drop = _clean_case()
        c_drop["calls"] = [c for c in c_drop["calls"] if not pred(c)]
        _re_inv(c_drop)
        r_drop = ocp.evaluate_object_contract_parity(**c_drop)
        assert r_drop["verdict"] == ocp.VERDICT_UNKNOWN, drop_desc
        assert r_drop["transport_denominator"]["probed"] == 0, drop_desc
        assert r_drop["call_matrix_denominator"]["missing_or_unknown"] > 0, drop_desc
        assert r_drop["call_matrix_denominator"]["reconciled"] is True, drop_desc

    # 1e. Asymmetric drop (missing write on ipc only) -> partial, ipc NOT probed (2/3)
    c_asym = _clean_case()
    c_asym["calls"] = [c for c in c_asym["calls"] if not (c["transport"] == "ipc" and c["operation"] == "write")]
    _re_inv(c_asym)
    r_asym = ocp.evaluate_object_contract_parity(**c_asym)
    assert r_asym["verdict"] == ocp.VERDICT_PARTIAL
    assert r_asym["transport_denominator"] == {"total": 3, "probed": 2, "unprobed_unknown": 1, "reconciled": True}
    assert r_asym["per_transport_verdicts"]["ipc"] == "unknown"
    assert r_asym["call_matrix_by_transport"]["ipc"]["missing_cells"] == ["write"]

    # 1f. Resealed report claiming parity with missing call_matrix_by_transport cell rejected
    r_ok = ocp.evaluate_object_contract_parity(**_clean_case())
    bad_cm = copy.deepcopy(r_ok)
    bad_cm["call_matrix_by_transport"]["ipc"]["present"] = 5
    bad_cm["call_matrix_by_transport"]["ipc"]["missing_or_unknown"] = 1
    bad_cm["call_matrix_by_transport"]["ipc"]["missing_cells"] = ["write"]
    bad_cm["report_seal"] = ocp.compute_report_seal(bad_cm)
    with pytest.raises(ocp.ObjectContractParityFailure, match="verdict_contradiction"):
        ocp.export_ocp_kg_triples(bad_cm)


def test_item0_unknown_transport_never_dropped_and_handles_bound() -> None:
    # 2a. carrier_pigeon observation with inventory shrunk to 2 known transports -> NEVER dropped, denom >= 3
    c_cp = _clean_case()
    c_cp["transport_observations"] = [
        _mk_tr("in_memory"),
        _mk_tr("ipc"),
        _mk_tr("carrier_pigeon"),
    ]
    c_cp["calls"] = [c for c in c_cp["calls"] if c["transport"] != "websocket"]
    c_cp["handles"] = [h for h in c_cp["handles"] if h["transport"] != "websocket"]
    _re_inv(c_cp)
    # _re_inv shrinks declared_transports to 2 known transports ("in_memory", "ipc")
    assert c_cp["inventory"]["declared_transport_count"] == 2
    r_cp = ocp.evaluate_object_contract_parity(**c_cp)
    assert r_cp["verdict"] != ocp.VERDICT_PARITY_COMPLETE
    assert r_cp["verdict"] == ocp.VERDICT_BLOCKED
    assert r_cp["transport_denominator"]["total"] == 3
    assert r_cp["transport_denominator"]["probed"] == 2
    assert r_cp["transport_denominator"]["unprobed_unknown"] == 1
    assert r_cp["per_transport_verdicts"]["unknown:carrier_pigeon"] == "unknown"
    assert any("unknown_transport_observation" in x for x in r_cp["reasons"])
    assert any("out_of_inventory_items" in x for x in r_cp["reasons"])

    # 2b. carrier_pigeon also declared in inventory -> still unknown cell, never parity
    c_cp2 = copy.deepcopy(c_cp)
    inv_body = {k: v for k, v in c_cp2["inventory"].items() if k != "inventory_seal"}
    inv_body["declared_transport_count"] = 3
    inv_body["declared_transports"] = ["in_memory", "ipc", "carrier_pigeon"]
    c_cp2["inventory"] = _seal(inv_body, ocp.compute_inventory_seal, "inventory_seal")
    r_cp2 = ocp.evaluate_object_contract_parity(**c_cp2)
    assert r_cp2["verdict"] == ocp.VERDICT_UNKNOWN
    assert r_cp2["transport_denominator"]["total"] == 3
    assert r_cp2["transport_denominator"]["unprobed_unknown"] == 1

    # 3a. Handle with ghost contract_id -> unknown, never counted live_declared
    c_hg = _clean_case()
    c_hg["handles"][1] = _mk_handle("hd-2", "ipc", "live_declared", contract_id="ct-ghost", release_count=0)
    _re_inv(c_hg)
    r_hg = ocp.evaluate_object_contract_parity(**c_hg)
    assert r_hg["verdict"] == ocp.VERDICT_UNKNOWN
    assert r_hg["handle_denominator"]["live_declared"] == 0
    assert r_hg["handle_denominator"]["invalid_or_unknown"] == 1
    assert any("handle_unknown_contract" in x for x in r_hg["reasons"])

    # 3b. Handle with undeclared contract_version 9.9.9 -> blocked, never counted live_declared
    c_hv = _clean_case()
    c_hv["handles"][1] = _mk_handle("hd-2", "ipc", "live_declared", contract_id="ct-a", version="9.9.9", release_count=0)
    _re_inv(c_hv)
    r_hv = ocp.evaluate_object_contract_parity(**c_hv)
    assert r_hv["verdict"] == ocp.VERDICT_BLOCKED
    assert r_hv["handle_denominator"]["live_declared"] == 0
    assert r_hv["handle_denominator"]["invalid_or_unknown"] == 1
    assert any("handle_contract_version_mismatch" in x for x in r_hv["reasons"])

    # 3c. Handle with contract_version below floor (0.9.0) -> blocked, never counted live_declared
    c_hf = _clean_case()
    c_hf["handles"][1] = _mk_handle("hd-2", "ipc", "live_declared", contract_id="ct-a", version="0.9.0", release_count=0)
    _re_inv(c_hf)
    r_hf = ocp.evaluate_object_contract_parity(**c_hf)
    assert r_hf["verdict"] == ocp.VERDICT_BLOCKED
    assert r_hf["handle_denominator"]["live_declared"] == 0
    assert r_hf["handle_denominator"]["invalid_or_unknown"] == 1


def test_item0_completeness_shape_probes() -> None:
    # Zero denominator + whole-scope label -> unknown
    c_zd = _clean_case()
    c_zd["transport_observations"] = []
    c_zd["calls"] = []
    c_zd["declared_scope"] = "entire_fleet"
    _re_inv(c_zd)
    r_zd = ocp.evaluate_object_contract_parity(**c_zd)
    assert r_zd["verdict"] == ocp.VERDICT_UNKNOWN
    assert "whole_scope_label_with_zero_denominator" in r_zd["reasons"]

    # Declared-vs-present mismatch both directions (decl > actual AND decl < actual)
    c_hi = _clean_case()
    inv_hi = {k: v for k, v in c_hi["inventory"].items() if k != "inventory_seal"}
    inv_hi["declared_transport_count"] = 5
    c_hi["inventory"] = _seal(inv_hi, ocp.compute_inventory_seal, "inventory_seal")
    r_hi = ocp.evaluate_object_contract_parity(**c_hi)
    assert r_hi["verdict"] != ocp.VERDICT_PARITY_COMPLETE
    assert any("inventory_count_mismatch:declared_transport_count:declared=5:present=3" in x for x in r_hi["contradictions"])

    c_lo = _clean_case()
    inv_lo = {k: v for k, v in c_lo["inventory"].items() if k != "inventory_seal"}
    inv_lo["declared_transport_count"] = 1
    c_lo["inventory"] = _seal(inv_lo, ocp.compute_inventory_seal, "inventory_seal")
    r_lo = ocp.evaluate_object_contract_parity(**c_lo)
    assert r_lo["verdict"] == ocp.VERDICT_BLOCKED
    assert any("inventory_count_mismatch:declared_transport_count:declared=1:present=3" in x for x in r_lo["contradictions"])

    # Evidence-by-label and alias variants
    for lbl in ("none", "skip", "todo", "looks_good", "lgtm", "assumed_parity", "rubber_stamped", "declared_done", "same_as_last_time"):
        c_lbl = _clean_case()
        c_lbl["declared_label"] = lbl
        assert ocp.evaluate_object_contract_parity(**c_lbl)["verdict"] != ocp.VERDICT_PARITY_COMPLETE, lbl

    # Absent/degenerate supporting counts on sealed export surface
    rep = ocp.evaluate_object_contract_parity(**_clean_case())
    for _mut_desc, mutate in (
        ("missing_call_matrix_total", lambda r: r["counts"].pop("call_matrix_total")),
        ("none_transports_probed", lambda r: r["counts"].__setitem__("transports_probed", None)),
        ("bool_fields_matched", lambda r: r["counts"].__setitem__("fields_matched", True)),
        ("neg_handles_leaked", lambda r: r["counts"].__setitem__("handles_leaked", -1)),
    ):
        bad = copy.deepcopy(rep)
        mutate(bad)
        bad["report_seal"] = ocp.compute_report_seal(bad)
        with pytest.raises(ocp.ObjectContractParityFailure):
            ocp.export_ocp_kg_triples(bad)

    # Absent supporting count in inventory -> unknown
    c_abs = _clean_case()
    inv_abs = {k: v for k, v in c_abs["inventory"].items() if k != "inventory_seal"}
    inv_abs["declared_call_count"] = None
    c_abs["inventory"] = _seal(inv_abs, ocp.compute_inventory_seal, "inventory_seal")
    r_abs = ocp.evaluate_object_contract_parity(**c_abs)
    assert r_abs["verdict"] == ocp.VERDICT_UNKNOWN
    assert "absent_declared_call_count" in r_abs["reasons"]
