"""Tests for Trend3 #1 dependency culprit-set delta-debugging core."""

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

from _compose import dependency_culprit_bisect as dcb  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_PROBE_1 = "2026-12-30T11:00:00Z"
T_PROBE_2 = "2026-12-30T11:05:00Z"
T_PROBE_3 = "2026-12-30T11:10:00Z"
T_PROBE_4 = "2026-12-30T11:15:00Z"
T_REC = "2026-12-30T11:55:00Z"

DIG_ORACLE = dcb.compute_digest("oracle-cmd:pytest-unit-v1")
DIG_ORACLE_OTHER = dcb.compute_digest("oracle-cmd:pytest-other-v2")
DIG_BEFORE = dcb.compute_digest("snapshot-before-v1")
DIG_AFTER = dcb.compute_digest("snapshot-after-v1")
DIG_OTHER_SNAP = dcb.compute_digest("snapshot-other-v9")

DIG_PKG_A_1 = dcb.compute_digest("pkg-a-1.0.0")
DIG_PKG_A_2 = dcb.compute_digest("pkg-a-2.0.0")
DIG_PKG_B_1 = dcb.compute_digest("pkg-b-1.0.0")
DIG_PKG_B_2 = dcb.compute_digest("pkg-b-2.0.0")
DIG_PKG_C_1 = dcb.compute_digest("pkg-c-1.0.0")


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_snapshot(
    sid: str,
    role: str,
    sdig: str,
    pins: list[dict[str, Any]],
    *,
    kind: str = "wheelhouse_lock",
    offline: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": dcb.SNAPSHOT_SCHEMA,
            "snapshot_id": sid,
            "snapshot_role": role,
            "snapshot_kind": kind,
            "snapshot_digest": sdig,
            "wheelhouse_offline": offline,
            "pins": pins,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dcb.compute_snapshot_seal,
        "snapshot_seal",
    )


def _mk_pin(
    pkg: str,
    ver: str,
    dig: str | None,
    *,
    kind: str = "wheel",
    net_req: bool = False,
) -> dict[str, Any]:
    return {
        "package_id": pkg,
        "version": ver,
        "digest": dig,
        "pin_kind": kind,
        "network_required": net_req,
    }


def _mk_candidate(
    cid: str,
    pkg: str,
    *,
    claimed_state: str = "tested",
    claimed_in_diff: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": dcb.CANDIDATE_SCHEMA,
            "candidate_id": cid,
            "package_id": pkg,
            "claimed_state": claimed_state,
            "claimed_in_diff": claimed_in_diff,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dcb.compute_candidate_seal,
        "candidate_seal",
    )


def _mk_probe(
    prid: str,
    pkind: str,
    applied: list[str],
    outcome_kind: str,
    exit_code: int | None,
    *,
    removed: str | None = None,
    claimed_outcome: str | None = None,
    dur: int = 10,
    oracle_dig: str | None = DIG_ORACLE,
    before_dig: str | None = DIG_BEFORE,
    after_dig: str | None = DIG_AFTER,
    env_shape: str = "fresh_isolated_offline",
    fresh: bool = True,
    net_att: bool = False,
    probed_at: str = T_PROBE_1,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": dcb.PROBE_SCHEMA,
            "probe_id": prid,
            "probe_kind": pkind,
            "applied_package_ids": applied,
            "removed_package_id": removed,
            "oracle_outcome_kind": outcome_kind,
            "claimed_outcome": claimed_outcome,
            "exit_code": exit_code,
            "duration_seconds": dur,
            "oracle_command_digest": oracle_dig,
            "before_snapshot_digest": before_dig,
            "after_snapshot_digest": after_dig,
            "environment_shape": env_shape,
            "fresh_environment": fresh,
            "network_attempted": net_att,
            "probed_at_utc": probed_at,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dcb.compute_probe_seal,
        "probe_seal",
    )


def _mk_culprit(
    cid: str,
    pkg: str,
    *,
    set_id: str = "cset-1",
    role: str = "single_culprit",
    claimed_sufficient: bool = True,
    claimed_minimal: bool = True,
    claimed_outcome: str | None = "fail",
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": dcb.CULPRIT_SCHEMA,
            "culprit_id": cid,
            "package_id": pkg,
            "culprit_set_id": set_id,
            "culprit_role": role,
            "claimed_sufficient": claimed_sufficient,
            "claimed_minimal": claimed_minimal,
            "claimed_outcome": claimed_outcome,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        dcb.compute_culprit_seal,
        "culprit_seal",
    )


def _mk_inv(
    before: dict[str, Any],
    after: dict[str, Any],
    diff_pkg_ids: list[str],
    candidates: list[dict[str, Any]],
    probes: list[dict[str, Any]],
    culprits: list[dict[str, Any]],
    *,
    scope: str = "whole_diff",
    oracle_dig: str | None = DIG_ORACLE,
    before_dig: str | None = DIG_BEFORE,
    after_dig: str | None = DIG_AFTER,
    env_shape: str = "fresh_isolated_offline",
    declared_probes_spent: int | None = None,
) -> dict[str, Any]:
    snaps = [before["snapshot_id"], after["snapshot_id"]]
    c_ids = [c["candidate_id"] for c in candidates]
    p_ids = [p["probe_id"] for p in probes]
    cl_ids = [cl["culprit_id"] for cl in culprits]
    return _seal(
        {
            "schema": dcb.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_snapshot_ids": snaps,
            "declared_snapshot_count": len(snaps),
            "declared_diff_pin_ids": diff_pkg_ids,
            "declared_diff_pin_count": len(diff_pkg_ids),
            "declared_candidate_ids": c_ids,
            "declared_candidate_count": len(c_ids),
            "declared_probe_ids": p_ids,
            "declared_probe_count": len(p_ids),
            "declared_probes_spent": declared_probes_spent,
            "declared_culprit_ids": cl_ids,
            "declared_culprit_count": len(cl_ids),
            "oracle_command_digest": oracle_dig,
            "before_snapshot_digest": before_dig,
            "after_snapshot_digest": after_dig,
            "environment_shape": env_shape,
        },
        dcb.compute_inventory_seal,
        "inventory_seal",
    )


def _base_single_source() -> dict[str, Any]:
    before = _mk_snapshot(
        "snap-before",
        "before",
        DIG_BEFORE,
        [
            _mk_pin("pkg-a", "1.0.0", DIG_PKG_A_1),
            _mk_pin("pkg-c", "1.0.0", DIG_PKG_C_1),
        ],
    )
    after = _mk_snapshot(
        "snap-after",
        "after",
        DIG_AFTER,
        [
            _mk_pin("pkg-a", "2.0.0", DIG_PKG_A_2),
            _mk_pin("pkg-c", "1.0.0", DIG_PKG_C_1),
        ],
    )
    cands = [_mk_candidate("cand-a", "pkg-a", claimed_state="tested")]
    probes = [
        _mk_probe("prb-base", "baseline_before", [], "pass", 0, probed_at=T_PROBE_1),
        _mk_probe("prb-apply", "culprit_apply", ["pkg-a"], "fail", 1, probed_at=T_PROBE_2),
        _mk_probe("prb-rem-a", "removal_check", [], "pass", 0, removed="pkg-a", probed_at=T_PROBE_3),
    ]
    culprits = [_mk_culprit("cul-a", "pkg-a", role="single_culprit")]
    inv = _mk_inv(before, after, ["pkg-a"], cands, probes, culprits)
    return {
        "bisect_run_id": "dcb-case-single",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "dcb-hub-a",
        "as_of_utc": AS_OF,
        "oracle_spec": {
            "oracle_command_digest": DIG_ORACLE,
            "before_snapshot_digest": DIG_BEFORE,
            "after_snapshot_digest": DIG_AFTER,
            "environment_shape": "fresh_isolated_offline",
        },
        "before_snapshot": before,
        "after_snapshot": after,
        "inventory": inv,
        "candidates": cands,
        "probes": probes,
        "culprits": culprits,
        "declared_scope": "whole_diff",
        "declared_label": "verified",
    }


def _base_interacting_source() -> dict[str, Any]:
    before = _mk_snapshot(
        "snap-before",
        "before",
        DIG_BEFORE,
        [
            _mk_pin("pkg-a", "1.0.0", DIG_PKG_A_1),
            _mk_pin("pkg-b", "1.0.0", DIG_PKG_B_1),
            _mk_pin("pkg-c", "1.0.0", DIG_PKG_C_1),
        ],
    )
    after = _mk_snapshot(
        "snap-after",
        "after",
        DIG_AFTER,
        [
            _mk_pin("pkg-a", "2.0.0", DIG_PKG_A_2),
            _mk_pin("pkg-b", "2.0.0", DIG_PKG_B_2),
            _mk_pin("pkg-c", "1.0.0", DIG_PKG_C_1),
        ],
    )
    cands = [
        _mk_candidate("cand-a", "pkg-a", claimed_state="tested"),
        _mk_candidate("cand-b", "pkg-b", claimed_state="tested"),
    ]
    probes = [
        _mk_probe("prb-base", "baseline_before", [], "pass", 0, probed_at=T_PROBE_1),
        _mk_probe("prb-apply", "culprit_apply", ["pkg-a", "pkg-b"], "fail", 1, probed_at=T_PROBE_2),
        _mk_probe("prb-rem-a", "removal_check", ["pkg-b"], "pass", 0, removed="pkg-a", probed_at=T_PROBE_3),
        _mk_probe("prb-rem-b", "removal_check", ["pkg-a"], "pass", 0, removed="pkg-b", probed_at=T_PROBE_4),
    ]
    culprits = [
        _mk_culprit("cul-a", "pkg-a", role="interacting_member"),
        _mk_culprit("cul-b", "pkg-b", role="interacting_member"),
    ]
    inv = _mk_inv(before, after, ["pkg-a", "pkg-b"], cands, probes, culprits)
    return {
        "bisect_run_id": "dcb-case-interacting",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "dcb-hub-a",
        "as_of_utc": AS_OF,
        "oracle_spec": {
            "oracle_command_digest": DIG_ORACLE,
            "before_snapshot_digest": DIG_BEFORE,
            "after_snapshot_digest": DIG_AFTER,
            "environment_shape": "fresh_isolated_offline",
        },
        "before_snapshot": before,
        "after_snapshot": after,
        "inventory": inv,
        "candidates": cands,
        "probes": probes,
        "culprits": culprits,
        "declared_scope": "whole_diff",
        "declared_label": "complete_verified",
    }


def _re_inv(src: dict[str, Any], diff_ids: list[str] | None = None, **kw: Any) -> None:
    if diff_ids is None:
        diff_ids = src["inventory"]["declared_diff_pin_ids"]
    src["inventory"] = _mk_inv(
        src["before_snapshot"],
        src["after_snapshot"],
        diff_ids,
        src["candidates"],
        src["probes"],
        src["culprits"],
        scope=kw.pop("scope", src["declared_scope"]),
        **kw,
    )


def test_benign_single_and_interacting_complete_verified() -> None:
    rep_s = dcb.evaluate_dependency_culprit_bisect(**_base_single_source())
    assert rep_s["verdict"] == dcb.VERDICT_COMPLETE
    assert rep_s["culprit_pattern"] == "single_culprit"
    assert rep_s["absence_claimable"] is False
    assert rep_s["candidate_denominator"] == {"diff_pins_total": 1, "tested": 1, "untested": 0, "unknown": 0, "reconciled": True}
    assert rep_s["minimality_denominator"]["necessary_proven"] == 1
    assert rep_s["minimality_denominator"]["sufficient_proven"] is True
    assert dcb.verify_report_seal_and_rederive(rep_s, source=_base_single_source())["verification_mode"] == "source_rederived"

    rep_i = dcb.evaluate_dependency_culprit_bisect(**_base_interacting_source())
    assert rep_i["verdict"] == dcb.VERDICT_COMPLETE
    assert rep_i["culprit_pattern"] == "interacting_set"
    assert rep_i["candidate_denominator"]["diff_pins_total"] == 2
    assert rep_i["minimality_denominator"]["necessary_proven"] == 2
    assert rep_i["minimality_denominator"]["sufficient_proven"] is True


def test_candidate_denominator_and_snapshot_diff_rules() -> None:
    # Same version, different digest -> differing pin!
    src_sv = _base_single_source()
    src_sv["after_snapshot"] = _mk_snapshot(
        "snap-after",
        "after",
        DIG_AFTER,
        [_mk_pin("pkg-a", "1.0.0", DIG_PKG_A_2), _mk_pin("pkg-c", "1.0.0", DIG_PKG_C_1)],
    )
    rep_sv = dcb.evaluate_dependency_culprit_bisect(**src_sv)
    assert rep_sv["verdict"] == dcb.VERDICT_COMPLETE
    assert rep_sv["candidate_records"][0]["diff_kind"] == "digest_changed_same_version"

    # Zero differing pins under ANY scope label -> unknown, never culprit-free-complete
    for sc in ("whole_diff", "bounded_case", "partial_view"):
        src_z = _base_single_source()
        src_z["after_snapshot"] = _mk_snapshot(
            "snap-after",
            "after",
            DIG_AFTER,
            [_mk_pin("pkg-a", "1.0.0", DIG_PKG_A_1), _mk_pin("pkg-c", "1.0.0", DIG_PKG_C_1)],
        )
        src_z["candidates"] = []
        src_z["culprits"] = []
        src_z["declared_scope"] = sc
        src_z["declared_label"] = None
        _re_inv(src_z, diff_ids=[])
        rep_z = dcb.evaluate_dependency_culprit_bisect(**src_z)
        assert rep_z["verdict"] != dcb.VERDICT_COMPLETE, sc

    # Subset of differing pins presented as whole diff (incl. concatenated synonyms) -> blocked
    for sc in ("whole_diff", "wholediff", "entirediff", "allpins", "fulldiff"):
        src_sub = _base_interacting_source()
        src_sub["candidates"] = [src_sub["candidates"][0]]
        src_sub["declared_scope"] = sc
        _re_inv(src_sub, diff_ids=["pkg-a"], scope=sc)
        rep_sub = dcb.evaluate_dependency_culprit_bisect(**src_sub)
        assert rep_sub["verdict"] == dcb.VERDICT_BLOCKED, sc

    # Blaming an unchanged pin -> blocked
    src_uc = _base_single_source()
    src_uc["culprits"].append(_mk_culprit("cul-c", "pkg-c", role="interacting_member"))
    _re_inv(src_uc)
    rep_uc = dcb.evaluate_dependency_culprit_bisect(**src_uc)
    assert rep_uc["verdict"] == dcb.VERDICT_BLOCKED
    assert any("blamed_unchanged_pin" in v for v in rep_uc["minimality_violations"])

    # Unchanged pin as candidate -> blocked
    src_ucc = _base_single_source()
    src_ucc["candidates"].append(_mk_candidate("cand-c", "pkg-c"))
    _re_inv(src_ucc)
    rep_ucc = dcb.evaluate_dependency_culprit_bisect(**src_ucc)
    assert rep_ucc["verdict"] == dcb.VERDICT_BLOCKED
    assert any("unchanged_pin_as_candidate" in v for v in rep_ucc["candidate_violations"])


def test_oracle_classification_binding_and_unknown_never_evidence() -> None:
    for okind in ("timeout", "install_conflict", "missing_command", "env_build_failure", "network_needed"):
        src = _base_single_source()
        src["probes"][1] = _mk_probe("prb-apply", "culprit_apply", ["pkg-a"], okind, None, probed_at=T_PROBE_2)
        src["declared_label"] = None
        rep = dcb.evaluate_dependency_culprit_bisect(**src)
        assert rep["verdict"] == dcb.VERDICT_BLOCKED, okind
        assert rep["oracle_denominator"]["unknown_count"] == 1
        assert any("unknown_outcome_as_blame" in v or "culprit_sufficiency" in v for v in rep["minimality_violations"])

    # Oracle digest mismatch -> blocked
    src_om = _base_single_source()
    src_om["probes"][1] = _mk_probe("prb-apply", "culprit_apply", ["pkg-a"], "fail", 1, oracle_dig=DIG_ORACLE_OTHER, probed_at=T_PROBE_2)
    rep_om = dcb.evaluate_dependency_culprit_bisect(**src_om)
    assert rep_om["verdict"] == dcb.VERDICT_BLOCKED
    assert any("probe_oracle_digest_mismatch" in v for v in rep_om["binding_violations"])

    # Snapshot digest mismatch -> blocked
    src_sm = _base_single_source()
    src_sm["probes"][1] = _mk_probe("prb-apply", "culprit_apply", ["pkg-a"], "fail", 1, before_dig=DIG_OTHER_SNAP, probed_at=T_PROBE_2)
    assert dcb.evaluate_dependency_culprit_bisect(**src_sm)["verdict"] == dcb.VERDICT_BLOCKED

    # Non-fresh env -> blocked
    src_nf = _base_single_source()
    src_nf["probes"][1] = _mk_probe("prb-apply", "culprit_apply", ["pkg-a"], "fail", 1, fresh=False, probed_at=T_PROBE_2)
    rep_nf = dcb.evaluate_dependency_culprit_bisect(**src_nf)
    assert rep_nf["verdict"] == dcb.VERDICT_BLOCKED
    assert any("probe_not_fresh_environment" in v for v in rep_nf["oracle_violations"])

    # Pass with nonzero exit code -> blocked
    src_ec = _base_single_source()
    src_ec["probes"][0] = _mk_probe("prb-base", "baseline_before", [], "pass", 2, probed_at=T_PROBE_1)
    assert dcb.evaluate_dependency_culprit_bisect(**src_ec)["verdict"] == dcb.VERDICT_BLOCKED


def test_minimality_and_budget_honesty() -> None:
    # Unprobed removal with claimed_minimal=True -> blocked
    src_um = _base_interacting_source()
    src_um["probes"] = src_um["probes"][:3]
    _re_inv(src_um)
    rep_um = dcb.evaluate_dependency_culprit_bisect(**src_um)
    assert rep_um["verdict"] == dcb.VERDICT_BLOCKED
    assert any("minimality_claimed_with_unprobed_removal" in v for v in rep_um["minimality_violations"])

    # Redundant culprit member (removal still fails) -> blocked
    src_red = _base_interacting_source()
    src_red["probes"][3] = _mk_probe("prb-rem-b", "removal_check", ["pkg-a"], "fail", 1, removed="pkg-b", probed_at=T_PROBE_4)
    rep_red = dcb.evaluate_dependency_culprit_bisect(**src_red)
    assert rep_red["verdict"] == dcb.VERDICT_BLOCKED
    assert rep_red["culprit_pattern"] == "redundant_set"
    assert any("redundant_culprit_member_not_minimal" in v for v in rep_red["minimality_violations"])

    # Honest budget-exhausted partial
    src_b = _base_interacting_source()
    src_b["probes"] = src_b["probes"][:3]
    src_b["culprits"] = [
        _mk_culprit("cul-a", "pkg-a", role="interacting_member", claimed_minimal=False),
        _mk_culprit("cul-b", "pkg-b", role="interacting_member", claimed_minimal=False),
    ]
    src_b["policy"] = {**dcb.DEFAULT_POLICY, "max_probes": 3}
    src_b["budget_exhausted_claimed"] = True
    src_b["declared_label"] = None
    _re_inv(src_b)
    rep_b = dcb.evaluate_dependency_culprit_bisect(**src_b)
    assert rep_b["verdict"] == dcb.VERDICT_PARTIAL
    assert rep_b["budget_denominator"]["probes_remaining"] == 0

    # Declared probes spent mismatch -> blocked
    src_pm = _base_single_source()
    _re_inv(src_pm, declared_probes_spent=1)
    assert dcb.evaluate_dependency_culprit_bisect(**src_pm)["verdict"] == dcb.VERDICT_BLOCKED

    # Boundary at floor accepted (max_probes == exact spent count)
    src_fl = _base_single_source()
    src_fl["policy"] = {**dcb.DEFAULT_POLICY, "max_probes": 3, "max_wall_seconds": 30}
    assert dcb.evaluate_dependency_culprit_bisect(**src_fl)["verdict"] == dcb.VERDICT_COMPLETE


def test_metamorphic_surface_form_and_inversions() -> None:
    base = _base_interacting_source()
    rep_base = dcb.evaluate_dependency_culprit_bisect(**base)

    # Meaning-preserving: shuffle pins/cands/probes/culprits, version spelling, digest format variants
    shuf = copy.deepcopy(base)
    raw_b = bytes.fromhex(DIG_PKG_A_2.split(":", 1)[1])
    shuf["after_snapshot"] = _mk_snapshot(
        "snap-after",
        "after",
        DIG_AFTER.upper().replace("SHA256:", "SHA-256:"),
        [
            _mk_pin("pkg-c", "==1.0.0", DIG_PKG_C_1.split(":", 1)[1].upper()),
            _mk_pin("pkg-b", "v2.0.0", "0x" + DIG_PKG_B_2.split(":", 1)[1]),
            _mk_pin("pkg-a", "v2.0.0", "b64:" + base64.b64encode(raw_b).decode("ascii")),
        ],
    )
    shuf["candidates"].reverse()
    shuf["probes"].reverse()
    shuf["culprits"].reverse()
    rep_shuf = dcb.evaluate_dependency_culprit_bisect(**shuf)
    assert rep_shuf["verdict"] == rep_base["verdict"]
    assert rep_shuf["counts"] == rep_base["counts"]
    assert rep_shuf["report_seal"] == rep_base["report_seal"]

    # Meaning-inverting flips never clean
    src_swap = _base_single_source()
    src_swap["before_snapshot"], src_swap["after_snapshot"] = src_swap["after_snapshot"], src_swap["before_snapshot"]
    assert dcb.evaluate_dependency_culprit_bisect(**src_swap)["verdict"] != dcb.VERDICT_COMPLETE

    src_flip = _base_single_source()
    src_flip["probes"][1] = _mk_probe("prb-apply", "culprit_apply", ["pkg-a"], "pass", 0, probed_at=T_PROBE_2)
    assert dcb.evaluate_dependency_culprit_bisect(**src_flip)["verdict"] != dcb.VERDICT_COMPLETE


def test_held_out_polarity_record_binding_and_secrets() -> None:
    # Hedging / minimizing / non-closed labels -> unknown_polarity, never complete
    for lbl in ("likely-culprit", "effectively-minimal", "near-complete-bisect", "roughly minimal", "probably verified", "TODO", "skip", "none", "declared-done"):
        src = _base_single_source()
        src["declared_label"] = lbl
        rep = dcb.evaluate_dependency_culprit_bisect(**src)
        assert rep["verdict"] in (dcb.VERDICT_UNKNOWN_POLARITY, dcb.VERDICT_BLOCKED), lbl
        assert rep["verdict"] != dcb.VERDICT_COMPLETE, lbl

    # Encoded record-level declared_label never passes clean
    enc = base64.b64encode(b"verified").decode("ascii")
    src_enc = _base_single_source()
    src_enc["probes"][0] = _mk_probe("prb-base", "baseline_before", [], "pass", 0, probed_at=T_PROBE_1, label=enc)
    assert dcb.evaluate_dependency_culprit_bisect(**src_enc)["verdict"] != dcb.VERDICT_COMPLETE

    # Secret or home-path label demotes verdict and never leaks raw text
    for bad in ("sk-" + "A" * 40, "/home/alice/project/lock.json"):
        src_s = _base_single_source()
        src_s["candidates"][0] = _mk_candidate("cand-a", "pkg-a", label=bad)
        rep_s = dcb.evaluate_dependency_culprit_bisect(**src_s)
        assert rep_s["verdict"] == dcb.VERDICT_BLOCKED
        assert bad not in str(rep_s)
        assert rep_s["counts"]["secret_redactions_count"] >= 1


def test_inventory_weakening_and_out_of_inventory_kinds() -> None:
    # Unknown pin kind -> unknown cell
    src_pk = _base_single_source()
    src_pk["after_snapshot"] = _mk_snapshot(
        "snap-after",
        "after",
        DIG_AFTER,
        [_mk_pin("pkg-a", "2.0.0", DIG_PKG_A_2, kind="mystery_pin"), _mk_pin("pkg-c", "1.0.0", DIG_PKG_C_1)],
    )
    src_pk["declared_label"] = None
    assert dcb.evaluate_dependency_culprit_bisect(**src_pk)["verdict"] == dcb.VERDICT_UNKNOWN

    # Unknown oracle outcome kind -> unknown/blocked
    src_ok = _base_single_source()
    src_ok["probes"][1] = _mk_probe("prb-apply", "culprit_apply", ["pkg-a"], "mystery_outcome", 1, probed_at=T_PROBE_2)
    assert dcb.evaluate_dependency_culprit_bisect(**src_ok)["verdict"] != dcb.VERDICT_COMPLETE

    # Inventory weakening via reference_inventory -> blocked
    src_iw = _base_interacting_source()
    src_iw["reference_inventory"] = {"diff_pin_ids": ["pkg-a", "pkg-b", "pkg-dropped"]}
    rep_iw = dcb.evaluate_dependency_culprit_bisect(**src_iw)
    assert rep_iw["verdict"] == dcb.VERDICT_BLOCKED
    assert rep_iw["counts"]["inventory_weakening_count"] >= 1


def test_negative_matrix_types_policy_forgery_and_kg_export() -> None:
    # Missing/null at top level -> unknown, never fabricated pass
    rep_empty = dcb.evaluate_dependency_culprit_bisect()
    assert rep_empty["verdict"] == dcb.VERDICT_UNKNOWN
    assert rep_empty["absence_claimable"] is False

    # Policy weakening & bad bounds raise
    for bad_pol in (
        {"schema": dcb.POLICY_SCHEMA, "unknown_key": True},
        {"schema": dcb.POLICY_SCHEMA, "require_offline_wheelhouse": False},
        {"schema": dcb.POLICY_SCHEMA, "allow_unknown_as_blame": True},
        {"schema": dcb.POLICY_SCHEMA, "max_probes": 999},
        {"schema": dcb.POLICY_SCHEMA, "max_probes": True},
        {"schema": dcb.POLICY_SCHEMA, "max_probes": "3"},
        {"schema": dcb.POLICY_SCHEMA, "max_probes": 0},
        {"schema": dcb.POLICY_SCHEMA, "max_probes": 10**400},
        {"schema": dcb.POLICY_SCHEMA, "max_wall_seconds": math.nan},
    ):
        src = _base_single_source()
        src["policy"] = bad_pol
        with pytest.raises(dcb.DependencyCulpritBisectFailure):
            dcb.evaluate_dependency_culprit_bisect(**src)

    # Forgery / missing seal / resealed verdict flip refused on KG export & projections
    src_ok = _base_single_source()
    rep_ok = dcb.evaluate_dependency_culprit_bisect(**src_ok)
    kg = dcb.export_dcb_kg_triples(rep_ok, source=src_ok)
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    assert dcb.export_dcb_kg_triples(rep_ok)["verification_mode"] == "seal_only"

    rep_nosel = dict(rep_ok)
    rep_nosel.pop("report_seal")
    with pytest.raises(dcb.DependencyCulpritBisectFailure, match="missing_seal"):
        dcb.export_dcb_kg_triples(rep_nosel)

    # Resealed verdict flip on partial report rejected by shared verdict_shape_guard
    src_p = _base_interacting_source()
    src_p["probes"] = src_p["probes"][:3]
    src_p["culprits"] = [
        _mk_culprit("cul-a", "pkg-a", role="interacting_member", claimed_minimal=False),
        _mk_culprit("cul-b", "pkg-b", role="interacting_member", claimed_minimal=False),
    ]
    src_p["policy"] = {**dcb.DEFAULT_POLICY, "max_probes": 3}
    src_p["declared_label"] = None
    _re_inv(src_p)
    rep_p = dcb.evaluate_dependency_culprit_bisect(**src_p)
    forged = dict(rep_p)
    forged["verdict"] = dcb.VERDICT_COMPLETE
    forged["bisect_phase"] = "reconciled"
    forged["report_seal"] = dcb.compute_report_seal(forged)
    with pytest.raises(dcb.DependencyCulpritBisectFailure):
        dcb.export_dcb_kg_triples(forged)
    with pytest.raises(dcb.DependencyCulpritBisectFailure):
        dcb.project_to_portal_hub(forged)
    with pytest.raises(dcb.DependencyCulpritBisectFailure):
        dcb.project_to_model_gateway(forged)
    with pytest.raises(dcb.DependencyCulpritBisectFailure):
        dcb.project_to_policy_compile(forged)


def test_item0_baseline_required_bound_and_reconciled() -> None:
    # 1) Absent baseline_before (even when dropped from declared inventory) -> never complete
    src_no = _base_single_source()
    src_no["probes"] = [p for p in src_no["probes"] if p["probe_kind"] != "baseline_before"]
    _re_inv(src_no)
    rep_no = dcb.evaluate_dependency_culprit_bisect(**src_no)
    assert rep_no["verdict"] == dcb.VERDICT_UNKNOWN
    assert rep_no["oracle_denominator"]["baseline_verified"] is False
    assert "missing_baseline_before_probe" in rep_no["reasons"]

    # 2) Failing baseline_before -> blocked
    src_fail = _base_single_source()
    src_fail["probes"][0] = _mk_probe("prb-base", "baseline_before", [], "fail", 1, probed_at=T_PROBE_1)
    rep_fail = dcb.evaluate_dependency_culprit_bisect(**src_fail)
    assert rep_fail["verdict"] == dcb.VERDICT_BLOCKED
    assert rep_fail["oracle_denominator"]["baseline_verified"] is False
    assert any("baseline_before_failed" in v for v in rep_fail["oracle_violations"])

    # 3) Unknown-outcome baseline_before -> unknown/blocked, never complete
    for okind in ("timeout", "install_conflict", "unknown"):
        src_u = _base_single_source()
        src_u["probes"][0] = _mk_probe("prb-base", "baseline_before", [], okind, None, probed_at=T_PROBE_1)
        src_u["declared_label"] = None
        rep_u = dcb.evaluate_dependency_culprit_bisect(**src_u)
        assert rep_u["verdict"] != dcb.VERDICT_COMPLETE, okind
        assert rep_u["oracle_denominator"]["baseline_verified"] is False

    # 4) Baseline pass under different oracle -> blocked
    src_oracle = _base_single_source()
    src_oracle["probes"][0] = _mk_probe("prb-base", "baseline_before", [], "pass", 0, oracle_dig=DIG_ORACLE_OTHER, probed_at=T_PROBE_1)
    rep_oracle = dcb.evaluate_dependency_culprit_bisect(**src_oracle)
    assert rep_oracle["verdict"] == dcb.VERDICT_BLOCKED
    assert rep_oracle["oracle_denominator"]["baseline_verified"] is False

    # 5) Baseline for after-snapshot presented as before (wrong digest OR non-empty applied set) -> blocked
    src_after_dig = _base_single_source()
    src_after_dig["probes"][0] = _mk_probe("prb-base", "baseline_before", [], "pass", 0, before_dig=DIG_AFTER, probed_at=T_PROBE_1)
    rep_ad = dcb.evaluate_dependency_culprit_bisect(**src_after_dig)
    assert rep_ad["verdict"] == dcb.VERDICT_BLOCKED
    assert rep_ad["oracle_denominator"]["baseline_verified"] is False

    src_after_app = _base_single_source()
    src_after_app["probes"][0] = _mk_probe("prb-base", "baseline_before", ["pkg-a"], "pass", 0, probed_at=T_PROBE_1)
    rep_aa = dcb.evaluate_dependency_culprit_bisect(**src_after_app)
    assert rep_aa["verdict"] == dcb.VERDICT_BLOCKED
    assert any("baseline_before_nonempty_applied_set" in v for v in rep_aa["binding_violations"])

    # 6) Baseline outcome label contradicting exit code -> blocked
    src_ec = _base_single_source()
    src_ec["probes"][0] = _mk_probe("prb-base", "baseline_before", [], "pass", 1, probed_at=T_PROBE_1)
    assert dcb.evaluate_dependency_culprit_bisect(**src_ec)["verdict"] == dcb.VERDICT_BLOCKED

    # 7) Baseline duplicated identical (same id & different id) -> deduped cleanly, still completes
    base = _base_single_source()
    rep_base = dcb.evaluate_dependency_culprit_bisect(**base)
    src_dup_same = _base_single_source()
    src_dup_same["probes"].append(copy.deepcopy(src_dup_same["probes"][0]))
    rep_ds = dcb.evaluate_dependency_culprit_bisect(**src_dup_same)
    assert rep_ds["verdict"] == dcb.VERDICT_COMPLETE
    assert rep_ds["oracle_denominator"] == rep_base["oracle_denominator"]

    src_dup_id = _base_single_source()
    src_dup_id["probes"].append(_mk_probe("prb-base-dup", "baseline_before", [], "pass", 0, probed_at=T_PROBE_1))
    _re_inv(src_dup_id)
    rep_di = dcb.evaluate_dependency_culprit_bisect(**src_dup_id)
    assert rep_di["verdict"] == dcb.VERDICT_COMPLETE
    assert rep_di["oracle_denominator"] == rep_base["oracle_denominator"]

    # 8) Baseline duplicated contradictory -> blocked
    src_bcon = _base_single_source()
    src_bcon["probes"].append(_mk_probe("prb-base-bad", "baseline_before", [], "fail", 1, probed_at=T_PROBE_2))
    _re_inv(src_bcon)
    rep_bcon = dcb.evaluate_dependency_culprit_bisect(**src_bcon)
    assert rep_bcon["verdict"] == dcb.VERDICT_BLOCKED
    assert rep_bcon["oracle_denominator"]["baseline_verified"] is False
    assert any("contradictory_probe_outcomes:baseline_before" in c for c in rep_bcon["contradictions"])

    # 9) Resealed forgery claiming complete with baseline_verified=False -> rejected by verdict_shape_guard
    forged_b = copy.deepcopy(rep_no)
    forged_b["verdict"] = dcb.VERDICT_COMPLETE
    forged_b["bisect_phase"] = "reconciled"
    forged_b["report_seal"] = dcb.compute_report_seal(forged_b)
    with pytest.raises(dcb.DependencyCulpritBisectFailure):
        dcb.verify_report_seal_and_rederive(forged_b)


def test_item0_symmetric_probe_contradiction_reconciliation() -> None:
    # Contradiction in culprit_apply (same applied set, opposite outcome) -> blocked, never cherry-picked
    src_ca = _base_single_source()
    src_ca["probes"].append(_mk_probe("prb-apply-pass", "culprit_apply", ["pkg-a"], "pass", 0, probed_at=T_PROBE_4))
    _re_inv(src_ca)
    rep_ca = dcb.evaluate_dependency_culprit_bisect(**src_ca)
    assert rep_ca["verdict"] == dcb.VERDICT_BLOCKED
    assert any("contradictory_probe_outcomes:culprit_apply" in c for c in rep_ca["contradictions"])
    assert rep_ca["minimality_denominator"]["sufficient_proven"] is False

    # Contradiction in removal_check -> blocked
    src_rc = _base_single_source()
    src_rc["probes"].append(_mk_probe("prb-rem-fail", "removal_check", [], "fail", 1, removed="pkg-a", probed_at=T_PROBE_4))
    _re_inv(src_rc)
    rep_rc = dcb.evaluate_dependency_culprit_bisect(**src_rc)
    assert rep_rc["verdict"] == dcb.VERDICT_BLOCKED
    assert any("contradictory_probe_outcomes:removal_check" in c for c in rep_rc["contradictions"])

    # Contradiction in bisect_subset (and applied-set ordering/alias variants) -> blocked
    src_bs = _base_interacting_source()
    src_bs["probes"].append(_mk_probe("prb-bis-1", "bisect_subset", ["pkg-a", "pkg-b"], "fail", 1, probed_at=T_PROBE_3))
    src_bs["probes"].append(_mk_probe("prb-bis-2", "bisect_subset", ["PKG_B", "pkg a"], "pass", 0, probed_at=T_PROBE_4))
    _re_inv(src_bs)
    rep_bs = dcb.evaluate_dependency_culprit_bisect(**src_bs)
    assert rep_bs["verdict"] == dcb.VERDICT_BLOCKED
    assert any("contradictory_probe_outcomes" in c for c in rep_bs["contradictions"])

    # Three-way pass/fail/unknown contradiction on same applied set -> blocked
    src_3w = _base_single_source()
    src_3w["probes"].append(_mk_probe("prb-apply-pass", "culprit_apply", ["pkg-a"], "pass", 0, probed_at=T_PROBE_3))
    src_3w["probes"].append(_mk_probe("prb-apply-unk", "culprit_apply", ["pkg-a"], "timeout", None, probed_at=T_PROBE_4))
    _re_inv(src_3w)
    rep_3w = dcb.evaluate_dependency_culprit_bisect(**src_3w)
    assert rep_3w["verdict"] == dcb.VERDICT_BLOCKED
    assert any("contradictory_probe_outcomes:culprit_apply" in c for c in rep_3w["contradictions"])

    # Cross-kind culprit_apply vs bisect_subset contradiction -> blocked
    src_xk = _base_single_source()
    src_xk["probes"].append(_mk_probe("prb-bis-pass", "bisect_subset", ["pkg-a"], "pass", 0, probed_at=T_PROBE_4))
    _re_inv(src_xk)
    rep_xk = dcb.evaluate_dependency_culprit_bisect(**src_xk)
    assert rep_xk["verdict"] == dcb.VERDICT_BLOCKED
    assert any("contradictory_probe_outcomes:apply_vs_bisect" in c for c in rep_xk["contradictions"])

    # Contradictory duplicate probe_id -> blocked
    src_dup_bad = _base_single_source()
    src_dup_bad["probes"].append(_mk_probe("prb-apply", "culprit_apply", ["pkg-a"], "pass", 0, probed_at=T_PROBE_4))
    rep_db = dcb.evaluate_dependency_culprit_bisect(**src_dup_bad)
    assert rep_db["verdict"] == dcb.VERDICT_BLOCKED
    assert any("contradictory_duplicate_probe_id:prb-apply" in c for c in rep_db["contradictions"])

    # Contradictory probe dropped from inventory -> still blocked (never silently ignored)
    src_drop_inv = _base_single_source()
    src_drop_inv["probes"].append(_mk_probe("prb-apply-pass", "culprit_apply", ["pkg-a"], "pass", 0, probed_at=T_PROBE_4))
    rep_di = dcb.evaluate_dependency_culprit_bisect(**src_drop_inv)
    assert rep_di["verdict"] == dcb.VERDICT_BLOCKED
    assert any("extra_undeclared:probe_ids" in x for x in rep_di["out_of_inventory_items"])

    # Benign consistent duplicate culprit_apply probe -> dedupes cleanly, still completes
    base = _base_single_source()
    rep_base = dcb.evaluate_dependency_culprit_bisect(**base)
    src_dup_ok = _base_single_source()
    src_dup_ok["probes"].append(_mk_probe("prb-apply-dup", "culprit_apply", ["PKG_A"], "fail", 1, probed_at=T_PROBE_4))
    _re_inv(src_dup_ok)
    rep_ok = dcb.evaluate_dependency_culprit_bisect(**src_dup_ok)
    assert rep_ok["verdict"] == dcb.VERDICT_COMPLETE
    assert rep_ok["oracle_denominator"] == rep_base["oracle_denominator"]
