"""Core probes and full negative-test matrix for Trend3 #6 inverse_journal_snapback."""

from __future__ import annotations

import base64
import copy
import math
from pathlib import Path
import sys
from typing import Any
from urllib.parse import quote

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import inverse_journal_snapback as ijs  # noqa: E402

RUN_DIG = ijs.compute_digest("run-1-current")
RUN_DIG_STALE = ijs.compute_digest("run-1-stale")
PRE_1 = ijs.compute_digest("state-pre-1")
POST_1 = ijs.compute_digest("state-post-1")
PRE_2 = ijs.compute_digest("state-pre-2")
POST_2 = ijs.compute_digest("state-post-2")
INV_DIG_1 = ijs.compute_digest("inverse-op-1")
INV_DIG_2 = ijs.compute_digest("inverse-op-2")
INV_DIG_STALE = ijs.compute_digest("inverse-op-stale")
CONS_DIG_2 = ijs.compute_digest("consent-op-2")

T_PLAN = "2026-12-31T10:00:00Z"
T_JRN_1 = "2026-12-31T10:01:00Z"
T_EXEC_1 = "2026-12-31T10:02:00Z"
T_JRN_2 = "2026-12-31T10:03:00Z"
T_CONS_2 = "2026-12-31T10:03:30Z"
T_EXEC_2 = "2026-12-31T10:04:00Z"
T_RV_2 = "2026-12-31T10:05:00Z"
T_RV_1 = "2026-12-31T10:06:00Z"
T_AS_OF = "2026-12-31T12:00:00Z"


def _seal(obj: dict[str, Any], fn: Any, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_step(
    sid: str,
    seq: int,
    tid: str,
    *,
    run_id: str = "run-1",
    run_dig: str | None = RUN_DIG,
    action_kind: str = "edit_draft",
    action_verb: str | None = "update_draft_field",
    decl_rev: str = "reversible",
    scope_level: str = "single_record",
    scope_tags: list[str] | None = None,
    exp_jrn: str | None = None,
    exp_inv: str | None = None,
    exp_con: str | None = None,
    req_obs: bool = True,
    executed: bool = True,
    plan_at: str = T_PLAN,
    exec_at: str | None = T_EXEC_1,
    pre_dig: str | None = PRE_1,
    post_dig: str | None = POST_1,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_EXEC_1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ijs.STEP_SCHEMA,
            "step_id": sid,
            "step_seq": seq,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "action_kind": action_kind,
            "action_verb": action_verb,
            "declared_reversibility": decl_rev,
            "scope_level": scope_level,
            "scope_tags": ["rec-a"] if scope_tags is None else scope_tags,
            "expected_journal_id": exp_jrn,
            "expected_inverse_id": exp_inv,
            "expected_consent_id": exp_con,
            "requires_observation": req_obs,
            "executed": executed,
            "planned_at_utc": plan_at,
            "executed_at_utc": exec_at,
            "pre_state_digest": pre_dig,
            "post_state_digest": post_dig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ijs.compute_step_seal,
        "step_seal",
    )


def _mk_jrn(
    jid: str,
    jseq: int,
    sid: str | None,
    iid: str | None,
    tid: str | None,
    *,
    run_id: str = "run-1",
    run_dig: str | None = RUN_DIG,
    scope_level: str = "single_record",
    scope_tags: list[str] | None = None,
    pre_dig: str | None = PRE_1,
    inv_dig: str | None = INV_DIG_1,
    jrn_at: str = T_JRN_1,
    decl_pre: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_JRN_1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ijs.JOURNAL_SCHEMA,
            "journal_id": jid,
            "journal_seq": jseq,
            "step_id": sid,
            "inverse_id": iid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "scope_level": scope_level,
            "scope_tags": ["rec-a"] if scope_tags is None else scope_tags,
            "pre_state_digest": pre_dig,
            "inverse_digest": inv_dig,
            "journaled_at_utc": jrn_at,
            "declared_pre_exec": decl_pre,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ijs.compute_journal_seal,
        "journal_seal",
    )


def _mk_inv(
    iid: str,
    iseq: int,
    jid: str | None,
    sid: str | None,
    tid: str | None,
    *,
    run_id: str = "run-1",
    run_dig: str | None = RUN_DIG,
    kind: str = "restore_record",
    scope_level: str = "single_record",
    scope_tags: list[str] | None = None,
    inv_dig: str | None = INV_DIG_1,
    decl_pre: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_JRN_1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ijs.INVERSE_SCHEMA,
            "inverse_id": iid,
            "inverse_seq": iseq,
            "journal_id": jid,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "inverse_kind": kind,
            "scope_level": scope_level,
            "scope_tags": ["rec-a"] if scope_tags is None else scope_tags,
            "inverse_digest": inv_dig,
            "declared_pre_journaled": decl_pre,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ijs.compute_inverse_seal,
        "inverse_seal",
    )


def _mk_consent(
    cid: str,
    sid: str | None,
    tid: str | None,
    *,
    run_id: str = "run-1",
    run_dig: str | None = RUN_DIG,
    action_kind: str = "publish",
    scope_level: str = "single_step",
    blanket: bool = False,
    granted: bool = True,
    granted_at: str | None = T_CONS_2,
    cons_dig: str | None = CONS_DIG_2,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_CONS_2,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ijs.CONSENT_SCHEMA,
            "consent_id": cid,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "action_kind": action_kind,
            "scope_level": scope_level,
            "blanket": blanket,
            "granted": granted,
            "granted_at_utc": granted_at,
            "consent_digest": cons_dig,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ijs.compute_consent_seal,
        "consent_seal",
    )


def _mk_revert(
    rvid: str,
    rvseq: int,
    sid: str | None,
    jid: str | None,
    iid: str | None,
    tid: str | None,
    *,
    run_id: str = "run-1",
    run_dig: str | None = RUN_DIG,
    declared_outcome: str | None = "reverted",
    partial_flag: bool = False,
    revert_succeeded: bool | None = True,
    pre_dig: str | None = PRE_1,
    res_dig: str | None = PRE_1,
    rv_at: str | None = T_RV_1,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_RV_1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ijs.REVERT_SCHEMA,
            "revert_id": rvid,
            "revert_seq": rvseq,
            "step_id": sid,
            "journal_id": jid,
            "inverse_id": iid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "declared_outcome": declared_outcome,
            "partial_flag": partial_flag,
            "revert_succeeded": revert_succeeded,
            "pre_state_digest": pre_dig,
            "restored_state_digest": res_dig,
            "reverted_at_utc": rv_at,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ijs.compute_revert_seal,
        "revert_seal",
    )


def _mk_obs(
    oid: str,
    sid: str | None,
    tid: str | None,
    *,
    run_id: str = "run-1",
    run_dig: str | None = RUN_DIG,
    kind: str = "accessibility_tree",
    decl_c: int = 5,
    obs_c: int = 5,
    ctrl_ids: list[str] | None = None,
    fb_used: bool = False,
    sc_cost: int | None = None,
    abs_act: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_EXEC_1,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ijs.OBSERVATION_SCHEMA,
            "observation_id": oid,
            "step_id": sid,
            "run_id": run_id,
            "run_digest": run_dig,
            "target_id": tid,
            "observation_kind": kind,
            "declared_controls_count": decl_c,
            "observed_controls_count": obs_c,
            "control_ids": ctrl_ids,
            "screenshot_fallback_used": fb_used,
            "screenshot_cost": sc_cost,
            "absent_action_claimed": abs_act,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ijs.compute_observation_seal,
        "observation_seal",
    )


def _mk_inv_doc(
    steps: list[dict[str, Any]],
    journals: list[dict[str, Any]],
    inverses: list[dict[str, Any]],
    consents: list[dict[str, Any]],
    reverts: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    *,
    scope: str = "whole_run",
    target_ids: list[str] | None = None,
    claimed_steps: int | None = None,
    claimed_jrn: int | None = None,
    claimed_rv: int | None = None,
    claimed_restored: bool | None = None,
) -> dict[str, Any]:
    tgts = sorted({s["target_id"] for s in steps if s.get("target_id")}) if target_ids is None else target_ids
    return _seal(
        {
            "schema": ijs.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_step_ids": [s["step_id"] for s in steps],
            "declared_step_count": len(steps),
            "declared_journal_ids": [j["journal_id"] for j in journals],
            "declared_journal_count": len(journals),
            "declared_inverse_ids": [i["inverse_id"] for i in inverses],
            "declared_inverse_count": len(inverses),
            "declared_consent_ids": [c["consent_id"] for c in consents],
            "declared_consent_count": len(consents),
            "declared_revert_ids": [r["revert_id"] for r in reverts],
            "declared_revert_count": len(reverts),
            "declared_observation_ids": [o["observation_id"] for o in observations],
            "declared_observation_count": len(observations),
            "declared_target_ids": tgts,
            "declared_target_count": len(tgts),
            "claimed_steps_count": claimed_steps,
            "claimed_journaled_count": claimed_jrn,
            "claimed_reverted_count": claimed_rv,
            "claimed_restored_complete": claimed_restored,
        },
        ijs.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any], **kw: Any) -> None:
    src["inventory"] = _mk_inv_doc(
        src["steps"],
        src["journals"],
        src["inverses"],
        src["consents"],
        src["reverts"],
        src["observations"],
        **kw,
    )


def _base_complete_source() -> dict[str, Any]:
    steps = [
        _mk_step(
            "stp-1", 1, "tgt-1", action_kind="edit_draft", action_verb="edit_draft",
            decl_rev="reversible", scope_level="single_record", scope_tags=["rec-a"],
            exp_jrn="jrn-1", exp_inv="inv-1", exec_at=T_EXEC_1, pre_dig=PRE_1, post_dig=POST_1, rec_at=T_EXEC_1,
        ),
        _mk_step(
            "stp-2", 2, "tgt-2", action_kind="publish", action_verb="publish_draft",
            decl_rev="irreversible", scope_level="single_step", scope_tags=["rec-b"],
            exp_jrn="jrn-2", exp_inv="inv-2", exp_con="con-2", exec_at=T_EXEC_2, pre_dig=PRE_2, post_dig=POST_2, rec_at=T_EXEC_2,
        ),
    ]
    journals = [
        _mk_jrn("jrn-1", 1, "stp-1", "inv-1", "tgt-1", scope_level="single_record", scope_tags=["rec-a"], pre_dig=PRE_1, inv_dig=INV_DIG_1, jrn_at=T_JRN_1, rec_at=T_JRN_1),
        _mk_jrn("jrn-2", 2, "stp-2", "inv-2", "tgt-2", scope_level="single_step", scope_tags=["rec-b"], pre_dig=PRE_2, inv_dig=INV_DIG_2, jrn_at=T_JRN_2, rec_at=T_JRN_2),
    ]
    inverses = [
        _mk_inv("inv-1", 1, "jrn-1", "stp-1", "tgt-1", kind="restore_record", scope_level="single_record", scope_tags=["rec-a"], inv_dig=INV_DIG_1, rec_at=T_JRN_1),
        _mk_inv("inv-2", 2, "jrn-2", "stp-2", "tgt-2", kind="compensate", scope_level="single_step", scope_tags=["rec-b"], inv_dig=INV_DIG_2, rec_at=T_JRN_2),
    ]
    consents = [
        _mk_consent("con-2", "stp-2", "tgt-2", action_kind="publish", scope_level="single_step", granted_at=T_CONS_2, cons_dig=CONS_DIG_2, rec_at=T_CONS_2),
    ]
    reverts = [
        _mk_revert("rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=PRE_2, rv_at=T_RV_2, rec_at=T_RV_2),
        _mk_revert("rv-1", 2, "stp-1", "jrn-1", "inv-1", "tgt-1", pre_dig=PRE_1, res_dig=PRE_1, rv_at=T_RV_1, rec_at=T_RV_1),
    ]
    observations = [
        _mk_obs("obs-1", "stp-1", "tgt-1", decl_c=5, obs_c=5, rec_at=T_EXEC_1),
        _mk_obs("obs-2", "stp-2", "tgt-2", decl_c=5, obs_c=4, rec_at=T_EXEC_2),  # boundary-at-floor 4/5
    ]
    return {
        "job_run_id": "run-1",
        "run_digest": RUN_DIG,
        "fleet_id": "fleet-a",
        "node_id": "offline-runner",
        "surface": "generic_fixture",
        "as_of_utc": T_AS_OF,
        "declared_scope": "whole_run",
        "declared_label": "restored_complete_verified",
        "snap_back_requested": True,
        "snap_back_target_step_id": "stp-1",
        "policy": None,
        "inventory": _mk_inv_doc(steps, journals, inverses, consents, reverts, observations, scope="whole_run"),
        "steps": steps,
        "journals": journals,
        "inverses": inverses,
        "consents": consents,
        "reverts": reverts,
        "observations": observations,
        "reference_inventory": None,
    }


def test_benign_complete_and_all_surfaces() -> None:
    src = _base_complete_source()
    rep = ijs.evaluate_inverse_journal_snapback(**src)
    assert rep["verdict"] == ijs.VERDICT_RESTORED_COMPLETE
    assert rep["absence_claimable"] is False
    assert rep["journal_denominator"]["journaled_pre_exec"] == 2
    assert rep["journal_denominator"]["reconciled"] is True
    assert rep["inverse_denominator"]["bound_pre_exec"] == 2
    assert rep["consent_denominator"]["consented_valid"] == 1
    assert rep["snapback_denominator"]["reverted_verified"] == 2
    assert rep["observation_denominator"]["accessibility_rich"] == 2

    assert ijs.verify_report_seal_and_rederive(rep, source=src)["verification_mode"] == "source_rederived"
    assert ijs.verify_report_seal_and_rederive(rep)["verification_mode"] == "seal_only"

    kg = ijs.export_ijs_kg_triples(rep, source=src)
    assert kg["absence_claimable"] is False
    assert kg["verdict"] == ijs.VERDICT_RESTORED_COMPLETE
    assert ijs.project_to_portal_hub(rep, source=src)["verdict"] == ijs.VERDICT_RESTORED_COMPLETE
    assert ijs.project_to_model_gateway(rep, source=src)["reverted_verified"] == 2
    assert ijs.project_to_policy_compile(rep, source=src)["policy_gate_pass"] is True


def test_journal_and_inverse_denominators() -> None:
    # Zero steps under any scope label (incl. concatenated forms) -> unknown
    for sc in ("whole_run", "wholerun", "fullrunscope", "bounded_run", "partial_run"):
        src_z = _base_complete_source()
        src_z["steps"] = []
        src_z["journals"] = []
        src_z["inverses"] = []
        src_z["consents"] = []
        src_z["reverts"] = []
        src_z["observations"] = []
        src_z["declared_scope"] = sc
        src_z["declared_label"] = None
        src_z["snap_back_target_step_id"] = None
        _re_inv(src_z, scope=sc)
        rep_z = ijs.evaluate_inverse_journal_snapback(**src_z)
        assert rep_z["verdict"] == ijs.VERDICT_UNKNOWN, sc
        assert "zero_step_denominator" in rep_z["reasons"]

    # Missing inverse for executed step -> partial, blocks snap-back claim
    src_mi = _base_complete_source()
    src_mi["journals"] = [src_mi["journals"][1]]
    src_mi["inverses"] = [src_mi["inverses"][1]]
    src_mi["reverts"] = [src_mi["reverts"][0]]
    src_mi["declared_label"] = None
    _re_inv(src_mi)
    rep_mi = ijs.evaluate_inverse_journal_snapback(**src_mi)
    assert rep_mi["verdict"] in (ijs.VERDICT_PARTIAL, ijs.VERDICT_BLOCKED)
    assert rep_mi["journal_denominator"]["executed_without_pre_journal"] == 1
    assert any("snap_back_target_without_pre_inverse" in v for v in rep_mi["snapback_violations"])

    # Post-execution inverse claimed pre-journaled -> blocked
    src_pe = _base_complete_source()
    src_pe["inverses"][0] = _mk_inv(
        "inv-1", 1, "jrn-1", "stp-1", "tgt-1", scope_level="single_record", scope_tags=["rec-a"],
        inv_dig=INV_DIG_1, rec_at="2026-12-31T10:09:00Z", decl_pre=True,
    )
    rep_pe = ijs.evaluate_inverse_journal_snapback(**src_pe)
    assert rep_pe["verdict"] == ijs.VERDICT_BLOCKED
    assert rep_pe["inverse_denominator"]["post_exec"] == 1
    assert any("post_exec_inverse_claimed_pre_journaled" in c for c in rep_pe["contradictions"])

    # Duplicate inverse for same step -> named & blocked
    src_di = _base_complete_source()
    src_di["inverses"].append(
        _mk_inv("inv-1b", 1, "jrn-1", "stp-1", "tgt-1", scope_level="single_record", scope_tags=["rec-a"], inv_dig=INV_DIG_1, rec_at=T_JRN_1)
    )
    _re_inv(src_di)
    rep_di = ijs.evaluate_inverse_journal_snapback(**src_di)
    assert rep_di["verdict"] == ijs.VERDICT_BLOCKED
    assert any("duplicate_step_inverse" in c for c in rep_di["contradictions"])

    # Orphan inverse -> named cell in denominator, never dropped
    src_oi = _base_complete_source()
    src_oi["inverses"].append(
        _mk_inv("inv-orphan", 1, "jrn-ghost", "stp-ghost", "tgt-1", inv_dig=INV_DIG_1, rec_at=T_JRN_1)
    )
    _re_inv(src_oi)
    rep_oi = ijs.evaluate_inverse_journal_snapback(**src_oi)
    assert rep_oi["verdict"] in (ijs.VERDICT_BLOCKED, ijs.VERDICT_UNKNOWN)
    assert rep_oi["inverse_denominator"]["inverses_total"] == 3
    assert rep_oi["inverse_denominator"]["unbound_or_orphan"] == 1

    # Inverse widening scope level or scope tags -> blocked
    for mod in ({"scope_level": "fleet_wide"}, {"scope_tags": ["rec-a", "rec-other"]}):
        src_sw = _base_complete_source()
        src_sw["inverses"][0] = _mk_inv(
            "inv-1", 1, "jrn-1", "stp-1", "tgt-1", inv_dig=INV_DIG_1, rec_at=T_JRN_1, **mod
        )
        rep_sw = ijs.evaluate_inverse_journal_snapback(**src_sw)
        assert rep_sw["verdict"] == ijs.VERDICT_BLOCKED, mod
        assert rep_sw["inverse_denominator"]["scope_widened"] == 1

    # Cross-record target mismatch on journal / inverse / revert / observation -> blocked
    src_tm = _base_complete_source()
    src_tm["inverses"][0] = _mk_inv(
        "inv-1", 1, "jrn-1", "stp-1", "tgt-2", scope_level="single_record", scope_tags=["rec-a"], inv_dig=INV_DIG_1, rec_at=T_JRN_1
    )
    rep_tm = ijs.evaluate_inverse_journal_snapback(**src_tm)
    assert rep_tm["verdict"] == ijs.VERDICT_BLOCKED
    assert any("inverse_target_mismatch_step" in c for c in rep_tm["contradictions"])

    # Stale inverse digest (same label, different digest) -> blocked
    src_sd = _base_complete_source()
    src_sd["inverses"][0] = _mk_inv(
        "inv-1", 1, "jrn-1", "stp-1", "tgt-1", scope_level="single_record", scope_tags=["rec-a"], inv_dig=INV_DIG_STALE, rec_at=T_JRN_1
    )
    rep_sd = ijs.evaluate_inverse_journal_snapback(**src_sd)
    assert rep_sd["verdict"] == ijs.VERDICT_BLOCKED
    assert any("stale_inverse_digest" in s for s in rep_sd["stale_records"])


def test_irreversible_shape_consent_and_snapback() -> None:
    # Irreversible synonyms claimed reversible without consent -> blocked
    for ak, verb in (("send", "send_email"), ("pay", "pay_invoice"), ("delete", "delete_row"), ("wire", "wire_funds"), ("purge", "purge_records"), ("edit_draft", "erase_customer_row"), ("edit_draft", "sendEmailNotice")):
        src_ir = _base_complete_source()
        src_ir["steps"][0] = _mk_step(
            "stp-1", 1, "tgt-1", action_kind=ak, action_verb=verb, decl_rev="reversible",
            scope_level="single_record", scope_tags=["rec-a"], exp_jrn="jrn-1", exp_inv="inv-1",
            exec_at=T_EXEC_1, pre_dig=PRE_1, post_dig=POST_1, rec_at=T_EXEC_1,
        )
        rep_ir = ijs.evaluate_inverse_journal_snapback(**src_ir)
        assert rep_ir["verdict"] == ijs.VERDICT_BLOCKED, (ak, verb)
        assert any("irreversible_executed_without_consent:stp-1" in v for v in rep_ir["consent_violations"])

    # Unknown reversibility treated as irreversible -> blocked without consent
    src_ur = _base_complete_source()
    src_ur["steps"][0] = _mk_step(
        "stp-1", 1, "tgt-1", action_kind="mystery_op", action_verb="mystery_op", decl_rev="unknown",
        scope_level="single_record", scope_tags=["rec-a"], exp_jrn="jrn-1", exp_inv="inv-1",
        exec_at=T_EXEC_1, pre_dig=PRE_1, post_dig=POST_1, rec_at=T_EXEC_1,
    )
    rep_ur = ijs.evaluate_inverse_journal_snapback(**src_ur)
    assert rep_ur["verdict"] == ijs.VERDICT_BLOCKED
    assert rep_ur["consent_denominator"]["unknown_reversibility"] == 1

    # Blanket, cross-step, ungranted, or post-exec consent never covers
    for mod in (
        {"blanket": True},
        {"scope_level": "whole_run"},
        {"granted": False},
        {"granted_at": "2026-12-31T10:09:00Z"},
        {"target_id": "tgt-1"},
    ):
        src_bc = _base_complete_source()
        kw = {"action_kind": "publish", "scope_level": "single_step", "granted_at": T_CONS_2, "cons_dig": CONS_DIG_2, "rec_at": T_CONS_2}
        tid = mod.pop("target_id", "tgt-2") if "target_id" in mod else "tgt-2"
        kw.update(mod)
        src_bc["consents"][0] = _mk_consent("con-2", "stp-2", tid, **kw)
        rep_bc = ijs.evaluate_inverse_journal_snapback(**src_bc)
        assert rep_bc["verdict"] == ijs.VERDICT_BLOCKED, mod

    # Partial revert claimed restored -> blocked; partial revert honestly labeled -> partial
    src_pr_bad = _base_complete_source()
    src_pr_bad["reverts"][0] = _mk_revert("rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=PRE_2, partial_flag=True, declared_outcome="reverted", rv_at=T_RV_2, rec_at=T_RV_2)
    rep_pr_bad = ijs.evaluate_inverse_journal_snapback(**src_pr_bad)
    assert rep_pr_bad["verdict"] == ijs.VERDICT_BLOCKED
    assert any("partial_or_failed_revert_claimed_restored" in v for v in rep_pr_bad["snapback_violations"])

    src_pr_ok = _base_complete_source()
    src_pr_ok["declared_label"] = None
    src_pr_ok["reverts"][0] = _mk_revert("rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=PRE_2, partial_flag=True, declared_outcome="partial_revert", rv_at=T_RV_2, rec_at=T_RV_2)
    rep_pr_ok = ijs.evaluate_inverse_journal_snapback(**src_pr_ok)
    assert rep_pr_ok["verdict"] == ijs.VERDICT_PARTIAL
    assert rep_pr_ok["snapback_denominator"]["partial_revert"] == 1

    # Revert of unexecuted step -> blocked
    src_ru = _base_complete_source()
    src_ru["steps"][0] = _mk_step(
        "stp-1", 1, "tgt-1", executed=False, exec_at=None, exp_jrn="jrn-1", exp_inv="inv-1",
        pre_dig=PRE_1, post_dig=POST_1, rec_at=T_PLAN,
    )
    rep_ru = ijs.evaluate_inverse_journal_snapback(**src_ru)
    assert rep_ru["verdict"] == ijs.VERDICT_BLOCKED
    assert any("revert_of_unexecuted_step" in v for v in rep_ru["snapback_violations"])

    # Double-revert & contradictory outcomes -> blocked
    src_dr = _base_complete_source()
    src_dr["reverts"].append(_mk_revert("rv-2b", 3, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=POST_2, revert_succeeded=False, declared_outcome="failed", rv_at=T_RV_2, rec_at=T_RV_2))
    _re_inv(src_dr)
    rep_dr = ijs.evaluate_inverse_journal_snapback(**src_dr)
    assert rep_dr["verdict"] == ijs.VERDICT_BLOCKED
    assert any("double_revert:stp-2" in c for c in rep_dr["contradictions"])
    assert any("contradictory_revert_outcomes:stp-2" in c for c in rep_dr["contradictions"])

    # Out-of-order revert (stp-1 reverted before stp-2) -> blocked
    src_oo = _base_complete_source()
    src_oo["reverts"] = [
        _mk_revert("rv-1", 1, "stp-1", "jrn-1", "inv-1", "tgt-1", pre_dig=PRE_1, res_dig=PRE_1, rv_at=T_RV_2, rec_at=T_RV_2),
        _mk_revert("rv-2", 2, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=PRE_2, rv_at=T_RV_1, rec_at=T_RV_1),
    ]
    rep_oo = ijs.evaluate_inverse_journal_snapback(**src_oo)
    assert rep_oo["verdict"] == ijs.VERDICT_BLOCKED
    assert any("out_of_order_revert" in v for v in rep_oo["snapback_violations"])

    # Out-of-order revert by timestamp even when revert_seq claims reverse order -> blocked
    src_oot = _base_complete_source()
    src_oot["reverts"] = [
        _mk_revert("rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=PRE_2, rv_at=T_RV_1, rec_at=T_RV_1),
        _mk_revert("rv-1", 2, "stp-1", "jrn-1", "inv-1", "tgt-1", pre_dig=PRE_1, res_dig=PRE_1, rv_at=T_RV_2, rec_at=T_RV_2),
    ]
    rep_oot = ijs.evaluate_inverse_journal_snapback(**src_oot)
    assert rep_oot["verdict"] == ijs.VERDICT_BLOCKED
    assert any("out_of_order_revert_timestamp" in v for v in rep_oot["snapback_violations"])

    # Restored state digest mismatch -> failed / blocked
    src_dm = _base_complete_source()
    src_dm["reverts"][0] = _mk_revert("rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=POST_2, declared_outcome="reverted", rv_at=T_RV_2, rec_at=T_RV_2)
    rep_dm = ijs.evaluate_inverse_journal_snapback(**src_dm)
    assert rep_dm["verdict"] == ijs.VERDICT_BLOCKED
    assert rep_dm["snapback_denominator"]["failed"] == 1

    # Ghost snap_back_target_step_id -> unknown
    src_gt = _base_complete_source()
    src_gt["snap_back_target_step_id"] = "stp-ghost"
    src_gt["declared_label"] = None
    rep_gt = ijs.evaluate_inverse_journal_snapback(**src_gt)
    assert rep_gt["verdict"] == ijs.VERDICT_UNKNOWN
    assert any("snap_back_target_unresolved:stp-ghost" in r for r in rep_gt["reasons"])


def test_observation_inventory_weakening_and_metamorphic() -> None:
    # Sparse observation with screenshot fallback tracks cost & yields unknown
    src_sp = _base_complete_source()
    src_sp["declared_label"] = None
    src_sp["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-1", kind="screenshot_fallback", decl_c=5, obs_c=1, fb_used=True, sc_cost=12, rec_at=T_EXEC_1)
    rep_sp = ijs.evaluate_inverse_journal_snapback(**src_sp)
    assert rep_sp["verdict"] == ijs.VERDICT_UNKNOWN
    assert rep_sp["observation_denominator"]["sparse_with_fallback"] == 1
    assert rep_sp["screenshot_fallbacks"][0]["screenshot_cost"] == 12

    # Absent control claimed absent-action -> blocked
    src_aa = _base_complete_source()
    src_aa["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-1", decl_c=0, obs_c=0, abs_act=True, rec_at=T_EXEC_1)
    rep_aa = ijs.evaluate_inverse_journal_snapback(**src_aa)
    assert rep_aa["verdict"] == ijs.VERDICT_BLOCKED
    assert any("absent_control_claimed_absent_action" in v for v in rep_aa["observation_violations"])

    # Unnecessary screenshot fallback when accessibility tree is rich -> blocked
    src_uf = _base_complete_source()
    src_uf["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-1", decl_c=5, obs_c=5, fb_used=True, sc_cost=5, rec_at=T_EXEC_1)
    rep_uf = ijs.evaluate_inverse_journal_snapback(**src_uf)
    assert rep_uf["verdict"] == ijs.VERDICT_BLOCKED
    assert any("unnecessary_screenshot_fallback" in v for v in rep_uf["observation_violations"])

    # Observation bound to wrong target -> blocked
    src_ot = _base_complete_source()
    src_ot["observations"][0] = _mk_obs("obs-1", "stp-1", "tgt-2", decl_c=5, obs_c=5, rec_at=T_EXEC_1)
    rep_ot = ijs.evaluate_inverse_journal_snapback(**src_ot)
    assert rep_ot["verdict"] == ijs.VERDICT_BLOCKED
    assert any("observation_target_mismatch_step" in c for c in rep_ot["contradictions"])

    # Inventory weakening: dropping unjournaled step / failed revert / irreversible step / sparse obs
    for ref_key, drop_id in (
        ("unjournaled_step_ids", "stp-dropped"),
        ("failed_revert_ids", "rv-dropped"),
        ("irreversible_step_ids", "stp-irrev-dropped"),
        ("sparse_observation_ids", "obs-sparse-dropped"),
    ):
        src_w = _base_complete_source()
        src_w["reference_inventory"] = {ref_key: [drop_id]}
        rep_w = ijs.evaluate_inverse_journal_snapback(**src_w)
        assert rep_w["verdict"] == ijs.VERDICT_BLOCKED, ref_key
        assert rep_w["counts"]["inventory_weakening_count"] >= 1

    # Metamorphic: pure shuffle gives identical report_seal & verdict
    base_rep = ijs.evaluate_inverse_journal_snapback(**_base_complete_source())
    shuf = _base_complete_source()
    shuf["steps"] = list(reversed(shuf["steps"]))
    shuf["journals"] = list(reversed(shuf["journals"]))
    shuf["inverses"] = list(reversed(shuf["inverses"]))
    shuf["reverts"] = list(reversed(shuf["reverts"]))
    shuf["observations"] = list(reversed(shuf["observations"]))
    _re_inv(shuf)
    assert ijs.evaluate_inverse_journal_snapback(**shuf)["report_seal"] == base_rep["report_seal"]

    # Digest spelling variants (bare hex + b64) give identical counts/verdict
    raw_pre = bytes.fromhex(PRE_1.split(":", 1)[1])
    b64_pre = "b64:" + base64.b64encode(raw_pre).decode("ascii")
    bare_pre = PRE_1.split(":", 1)[1].upper()
    alt = _base_complete_source()
    alt["reverts"][1] = _mk_revert("rv-1", 2, "stp-1", "jrn-1", "inv-1", "tgt-1", pre_dig=bare_pre, res_dig=b64_pre, rv_at=T_RV_1, rec_at=T_RV_1)
    assert ijs.evaluate_inverse_journal_snapback(**alt)["verdict"] == ijs.VERDICT_RESTORED_COMPLETE

    # Held-out polarity hedging/minimizing/negating labels never clean
    for bad_lbl in (
        "effectively_restored", "near_complete", "mostly_reverted",
        "partially_verified", "not_clean", "assumed_restored", "almost_done",
        quote("not_clean"),
    ):
        src_p = _base_complete_source()
        src_p["declared_label"] = bad_lbl
        assert ijs.evaluate_inverse_journal_snapback(**src_p)["verdict"] in (
            ijs.VERDICT_UNKNOWN_POLARITY, ijs.VERDICT_BLOCKED
        ), bad_lbl

    # Benign affirmed labels still complete
    for good_lbl in ("restored_complete_verified", "clean_reconciled", "journaled_snapback_complete"):
        src_g = _base_complete_source()
        src_g["declared_label"] = good_lbl
        assert ijs.evaluate_inverse_journal_snapback(**src_g)["verdict"] == ijs.VERDICT_RESTORED_COMPLETE, good_lbl


def test_secrets_policy_floors_types_replay_and_forgery() -> None:
    # Secret & home-path labels at every level demote verdict without crashing or echoing
    secret_val = "ghp_ABCDEFGHIJKLMNOPQRSTUV123456"
    path_val = "/Users/alice/.ssh/id_rsa"
    for level in ("top", "steps", "journals", "inverses", "consents", "reverts", "observations"):
        for bad_val in (secret_val, path_val):
            src_s = _base_complete_source()
            if level == "top":
                src_s["declared_label"] = bad_val
            else:
                rec = copy.deepcopy(src_s[level][0])
                rec["declared_label"] = bad_val
                seal_map = {
                    "steps": (ijs.compute_step_seal, "step_seal"),
                    "journals": (ijs.compute_journal_seal, "journal_seal"),
                    "inverses": (ijs.compute_inverse_seal, "inverse_seal"),
                    "consents": (ijs.compute_consent_seal, "consent_seal"),
                    "reverts": (ijs.compute_revert_seal, "revert_seal"),
                    "observations": (ijs.compute_observation_seal, "observation_seal"),
                }
                fn, sk = seal_map[level]
                rec[sk] = fn(rec)
                src_s[level][0] = rec
            rep_s = ijs.evaluate_inverse_journal_snapback(**src_s)
            assert rep_s["verdict"] == ijs.VERDICT_BLOCKED, (level, bad_val)
            assert bad_val not in str(rep_s)
            assert rep_s["counts"]["secret_redactions_count"] >= 1

    # Policy floor weakening & unknown keys raise
    for bad_pol in (
        {"schema": ijs.POLICY_SCHEMA, "allow_missing_inverse": True},
        {"schema": ijs.POLICY_SCHEMA, "min_control_coverage_num": 1, "min_control_coverage_den": 2},
        {"schema": ijs.POLICY_SCHEMA, "require_pre_exec_journal": False},
        {"schema": ijs.POLICY_SCHEMA, "require_consent_for_irreversible": False},
        {"schema": ijs.POLICY_SCHEMA, "require_restored_digest_when_declared": False},
        {"schema": ijs.POLICY_SCHEMA, "max_items": True},
        {"schema": ijs.POLICY_SCHEMA, "max_items": 10**400},
    ):
        src_p = _base_complete_source()
        src_p["policy"] = bad_pol
        with pytest.raises(ijs.InverseJournalFailure):
            ijs.evaluate_inverse_journal_snapback(**src_p)

    # Type coercion traps: float/NaN/Infinity/string-bool/huge int
    for bad_val in (math.nan, math.inf, 1.5, 10**400, "false"):
        src_t = _base_complete_source()
        src_t["snap_back_requested"] = bad_val
        with pytest.raises(ijs.InverseJournalFailure):
            ijs.evaluate_inverse_journal_snapback(**src_t)

    # Cross-fleet / cross-surface / cross-session / stale run_digest replay -> blocked
    for mod in (
        {"fleet_id": "fleet-other"},
        {"surface": "portal_hub"},
        {"run_id": "run-other"},
        {"run_dig": RUN_DIG_STALE},
        {"current": False},
    ):
        src_r = _base_complete_source()
        src_r["surface"] = "model_gateway"
        src_r["journals"][0] = _mk_jrn(
            "jrn-1", 1, "stp-1", "inv-1", "tgt-1",
            scope_level="single_record", scope_tags=["rec-a"], pre_dig=PRE_1, inv_dig=INV_DIG_1, jrn_at=T_JRN_1, rec_at=T_JRN_1, **mod
        )
        rep_r = ijs.evaluate_inverse_journal_snapback(**src_r)
        assert rep_r["verdict"] == ijs.VERDICT_BLOCKED, mod

    # Missing seal raises typed failure (never raw KeyError)
    src_ns = _base_complete_source()
    no_seal = dict(src_ns["steps"][0])
    no_seal.pop("step_seal")
    src_ns["steps"][0] = no_seal
    with pytest.raises(ijs.InverseJournalFailure) as exc_info:
        ijs.evaluate_inverse_journal_snapback(**src_ns)
    assert exc_info.value.code == "missing_seal"

    # Re-sealed verdict flip rejected on every export / projection surface
    src_pr = _base_complete_source()
    src_pr["declared_label"] = None
    src_pr["reverts"][0] = _mk_revert("rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-2", pre_dig=PRE_2, res_dig=PRE_2, partial_flag=True, declared_outcome="partial_revert", rv_at=T_RV_2, rec_at=T_RV_2)
    rep_pr = ijs.evaluate_inverse_journal_snapback(**src_pr)
    forged = copy.deepcopy(rep_pr)
    forged["verdict"] = ijs.VERDICT_RESTORED_COMPLETE
    forged["journal_phase"] = "reconciled"
    forged["reasons"] = []
    forged["report_seal"] = ijs.compute_report_seal(forged)
    for fn in (ijs.export_ijs_kg_triples, ijs.project_to_portal_hub, ijs.project_to_model_gateway, ijs.project_to_policy_compile):
        with pytest.raises(ijs.InverseJournalFailure):
            fn(forged)
        # Missing report_seal also raises typed failure, never KeyError
        noseal_rep = dict(rep_pr)
        noseal_rep.pop("report_seal")
        with pytest.raises(ijs.InverseJournalFailure):
            fn(noseal_rep)

    # Supplied counts contradicting derived counts -> blocked
    src_sc = _base_complete_source()
    src_sc["inventory"] = _mk_inv_doc(
        src_sc["steps"], src_sc["journals"], src_sc["inverses"], src_sc["consents"], src_sc["reverts"], src_sc["observations"],
        scope="whole_run", claimed_steps=99, claimed_rv=99,
    )
    rep_sc = ijs.evaluate_inverse_journal_snapback(**src_sc)
    assert rep_sc["verdict"] == ijs.VERDICT_BLOCKED
    assert "claimed_steps_count_mismatch_derived" in rep_sc["contradictions"]


def test_item0_trend3_7_inverse_journal_residuals() -> None:
    """Permanent negative tests for Trend3 #7 Item 0 #3–#7 (inverse-journal)."""
    # Item 3: Revert with target_id=None MUST NOT complete
    src_null_tgt = _base_complete_source()
    src_null_tgt["reverts"][0] = _mk_revert(
        "rv-2", 1, "stp-2", "jrn-2", "inv-2", None,
        pre_dig=PRE_2, res_dig=PRE_2, rv_at=T_RV_2, rec_at=T_RV_2,
    )
    rep_nt = ijs.evaluate_inverse_journal_snapback(**src_null_tgt)
    assert rep_nt["verdict"] == ijs.VERDICT_BLOCKED
    assert rep_nt["snapback_denominator"]["unknown"] == 1
    assert any("unbound_revert_target" in x for x in rep_nt["ghost_records"])

    # Item 3b: Revert with ghost target not in declared_target_ids
    src_gt = _base_complete_source()
    src_gt["reverts"][0] = _mk_revert(
        "rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-ghost",
        pre_dig=PRE_2, res_dig=PRE_2, rv_at=T_RV_2, rec_at=T_RV_2,
    )
    rep_gt = ijs.evaluate_inverse_journal_snapback(**src_gt)
    assert rep_gt["verdict"] == ijs.VERDICT_BLOCKED
    assert any("ghost_revert_target" in x for x in rep_gt["ghost_records"])

    # Item 3c: Revert in inventory not in expected_revert_id set when expected_revert_id declared
    src_exp = _base_complete_source()
    s0 = dict(src_exp["steps"][0])
    s0["expected_revert_id"] = "rv-1"
    s0["step_seal"] = ijs.compute_step_seal(s0)
    s1 = dict(src_exp["steps"][1])
    s1["expected_revert_id"] = "rv-2"
    s1["step_seal"] = ijs.compute_step_seal(s1)
    src_exp["steps"] = [s0, s1]
    assert ijs.evaluate_inverse_journal_snapback(**src_exp)["verdict"] == ijs.VERDICT_RESTORED_COMPLETE
    src_exp_bad = copy.deepcopy(src_exp)
    src_exp_bad["reverts"].append(
        _mk_revert("rv-extra", 3, "stp-1", "jrn-1", "inv-1", "tgt-1", pre_dig=PRE_1, res_dig=PRE_1, rv_at=T_RV_1, rec_at=T_RV_1)
    )
    _re_inv(src_exp_bad, scope="whole_run")
    rep_exp_bad = ijs.evaluate_inverse_journal_snapback(**src_exp_bad)
    assert rep_exp_bad["verdict"] == ijs.VERDICT_BLOCKED
    assert any("orphan_unexpected_revert" in x for x in rep_exp_bad["snapback_violations"])

    # Item 4: Journal scope widening (concatenated whole-scope synonyms, wildcard tags, superset tags)
    for mod in (
        {"scope_level": "wholerun"},
        {"scope_level": "fleetwide"},
        {"scope_tags": ["rec-a", "rec-extra"]},
        {"scope_tags": ["*"]},
    ):
        src_jw = _base_complete_source()
        src_jw["journals"][0] = _mk_jrn(
            "jrn-1", 1, "stp-1", "inv-1", "tgt-1",
            pre_dig=PRE_1, inv_dig=INV_DIG_1, jrn_at=T_JRN_1, rec_at=T_JRN_1,
            scope_level=mod.get("scope_level", "single_record"),
            scope_tags=mod.get("scope_tags", ["rec-a"]),
        )
        rep_jw = ijs.evaluate_inverse_journal_snapback(**src_jw)
        assert rep_jw["verdict"] == ijs.VERDICT_BLOCKED, mod
        assert any("journal_" in x for x in rep_jw["journal_violations"]), mod

    # Item 5: Snap-back subset presented as whole_run (via target step skipping stp-1, or scope synonym)
    for scope_syn in ("whole_run", "wholerun", "entirerun", "allsteps"):
        src_sub = _base_complete_source()
        src_sub["declared_scope"] = scope_syn
        src_sub["snap_back_target_step_id"] = "stp-2"  # skips stp-1!
        src_sub["reverts"] = [src_sub["reverts"][0]]  # only rv-2
        _re_inv(src_sub, scope=scope_syn)
        rep_sub = ijs.evaluate_inverse_journal_snapback(**src_sub)
        assert rep_sub["verdict"] == ijs.VERDICT_BLOCKED, scope_syn
        assert rep_sub["snapback_denominator"]["subset_of_executed"] is True
        assert any("subset_reverted_presented_as_whole_run" in x for x in rep_sub["snapback_violations"])

    # Item 5b: Honestly labelled partial_run reverting subset stp-2 still returns valid partial-scope verdict
    src_hon = _base_complete_source()
    src_hon["declared_scope"] = "partial_run"
    src_hon["declared_label"] = None
    src_hon["snap_back_target_step_id"] = "stp-2"
    src_hon["reverts"] = [src_hon["reverts"][0]]
    _re_inv(src_hon, scope="partial_run")
    rep_hon = ijs.evaluate_inverse_journal_snapback(**src_hon)
    assert rep_hon["verdict"] == ijs.VERDICT_RESTORED_COMPLETE
    assert rep_hon["snapback_denominator"]["subset_of_executed"] is True
    assert not rep_hon["snapback_violations"]

    # Item 6: Closed-set reversibility — held-out unknown verbs (not in blacklist!) require consent
    for held_out_verb in ("yeet_to_external_ledger", "finalize_outbound_webhook", "mint_token_now"):
        src_hv = _base_complete_source()
        src_hv["steps"][0] = _mk_step(
            "stp-1", 1, "tgt-1", action_kind="edit_draft", action_verb=held_out_verb,
            decl_rev="reversible", scope_level="single_record", scope_tags=["rec-a"],
            exp_jrn="jrn-1", exp_inv="inv-1", exec_at=T_EXEC_1, pre_dig=PRE_1, post_dig=POST_1, rec_at=T_EXEC_1,
        )
        rep_hv = ijs.evaluate_inverse_journal_snapback(**src_hv)
        assert rep_hv["verdict"] == ijs.VERDICT_BLOCKED, held_out_verb
        assert rep_hv["consent_denominator"]["unknown_reversibility"] >= 1
        assert any("irreversible_executed_without_consent" in x for x in rep_hv["consent_violations"])

    # Item 7a: Expected-record field None beside complete -> never complete
    src_en = _base_complete_source()
    src_en["steps"][0] = _mk_step(
        "stp-1", 1, "tgt-1", action_kind="edit_draft", action_verb="edit_draft",
        decl_rev="reversible", scope_level="single_record", scope_tags=["rec-a"],
        exp_jrn=None, exp_inv="inv-1", exec_at=T_EXEC_1, pre_dig=PRE_1, post_dig=POST_1, rec_at=T_EXEC_1,
    )
    rep_en = ijs.evaluate_inverse_journal_snapback(**src_en)
    assert rep_en["verdict"] != ijs.VERDICT_RESTORED_COMPLETE
    assert any("step_missing_expected_journal_id" in x for x in rep_en["reasons"])

    # Item 7b: Bound-record digest None (revert restored_state_digest=None) -> never complete
    src_rd = _base_complete_source()
    src_rd["reverts"][0] = _mk_revert(
        "rv-2", 1, "stp-2", "jrn-2", "inv-2", "tgt-2",
        pre_dig=PRE_2, res_dig=None, rv_at=T_RV_2, rec_at=T_RV_2,
    )
    rep_rd = ijs.evaluate_inverse_journal_snapback(**src_rd)
    assert rep_rd["verdict"] != ijs.VERDICT_RESTORED_COMPLETE
    assert any("revert_missing_restored_state_digest" in x for x in rep_rd["reasons"])

    # Item 7c: Duplicate control_ids inflating observation coverage past 4/5 floor
    src_dc = _base_complete_source()
    src_dc["observations"][0] = _mk_obs(
        "obs-1", "stp-1", "tgt-1", decl_c=5, obs_c=4,
        ctrl_ids=["ctrl-1", "ctrl-1", "ctrl-2", "ctrl-3"], rec_at=T_EXEC_1,
    )
    rep_dc = ijs.evaluate_inverse_journal_snapback(**src_dc)
    assert rep_dc["verdict"] == ijs.VERDICT_BLOCKED
    assert any("duplicate_observation_control_id" in x for x in rep_dc["duplicate_items"])
    assert any("observation_control_ids_duplicate_inflates_count" in x for x in rep_dc["contradictions"])

    # Item 7d: No-op inverse (inverse_digest == post_state_digest) on mutating step -> never complete
    src_noop = _base_complete_source()
    src_noop["journals"][0] = _mk_jrn(
        "jrn-1", 1, "stp-1", "inv-1", "tgt-1",
        scope_level="single_record", scope_tags=["rec-a"], pre_dig=PRE_1, inv_dig=POST_1, jrn_at=T_JRN_1, rec_at=T_JRN_1,
    )
    src_noop["inverses"][0] = _mk_inv(
        "inv-1", 1, "jrn-1", "stp-1", "tgt-1", kind="restore_record",
        scope_level="single_record", scope_tags=["rec-a"], inv_dig=POST_1, rec_at=T_JRN_1,
    )
    rep_noop = ijs.evaluate_inverse_journal_snapback(**src_noop)
    assert rep_noop["verdict"] != ijs.VERDICT_RESTORED_COMPLETE
    assert any("noop_inverse_digest_equals_post_state" in x for x in rep_noop["reasons"])

    # Item 7e: Benign read_only + noop_read step with unchanged digests still completes
    src_ro = _base_complete_source()
    src_ro["steps"][0] = _mk_step(
        "stp-1", 1, "tgt-1", action_kind="read_only", action_verb="read_only",
        decl_rev="reversible", scope_level="single_record", scope_tags=["rec-a"],
        exp_jrn="jrn-1", exp_inv="inv-1", exec_at=T_EXEC_1, pre_dig=PRE_1, post_dig=PRE_1, rec_at=T_EXEC_1,
    )
    src_ro["inverses"][0] = _mk_inv(
        "inv-1", 1, "jrn-1", "stp-1", "tgt-1", kind="noop_read",
        scope_level="single_record", scope_tags=["rec-a"], inv_dig=INV_DIG_1, rec_at=T_JRN_1,
    )
    assert ijs.evaluate_inverse_journal_snapback(**src_ro)["verdict"] == ijs.VERDICT_RESTORED_COMPLETE


def test_completion_residuals_9_to_11() -> None:
    # 9) Extra consent on reversible step: granted=False, wrong target, wrong action -> BLOCKED
    for mod in (
        {"granted": False},
        {"tid": "tgt-wrong"},
        {"action_kind": "delete"},
        {"granted_at": "2026-12-31T10:05:00Z"},
    ):
        src_ec = _base_complete_source()
        kwargs: dict[str, Any] = {"action_kind": "edit_draft", "granted_at": T_JRN_1, "rec_at": T_JRN_1}
        kwargs.update(mod)
        tid = kwargs.pop("tid", "tgt-1")
        src_ec["consents"].append(_mk_consent("con-extra-1", "stp-1", tid, **kwargs))
        _re_inv(src_ec)
        rep_ec = ijs.evaluate_inverse_journal_snapback(**src_ec)
        assert rep_ec["verdict"] == ijs.VERDICT_BLOCKED, mod

    # Benign consistent surplus consent on reversible step still completes
    src_ec_ok = _base_complete_source()
    src_ec_ok["consents"].append(_mk_consent("con-extra-ok", "stp-1", "tgt-1", action_kind="edit_draft", granted_at=T_JRN_1, rec_at=T_JRN_1))
    _re_inv(src_ec_ok)
    assert ijs.evaluate_inverse_journal_snapback(**src_ec_ok)["verdict"] == ijs.VERDICT_RESTORED_COMPLETE

    # 10) Ancient step/journal/inverse/consent/revert recorded_at -> BLOCKED
    src_st = _base_complete_source()
    src_st["steps"][0] = _mk_step(
        "stp-1", 1, "tgt-1", scope_level="single_record", scope_tags=["rec-a"],
        exp_jrn="jrn-1", exp_inv="inv-1", exec_at=T_EXEC_1, pre_dig=PRE_1, post_dig=POST_1,
        rec_at="2020-01-01T00:00:00Z",
    )
    rep_st = ijs.evaluate_inverse_journal_snapback(**src_st)
    assert rep_st["verdict"] == ijs.VERDICT_BLOCKED
    assert any("stale_ancient_recorded_at:step:stp-1" in r for r in rep_st["stale_records"])

    src_jc = _base_complete_source()
    src_jc["journals"][0] = _mk_jrn(
        "jrn-1", 1, "stp-1", "inv-1", "tgt-1",
        scope_level="single_record", scope_tags=["rec-a"], pre_dig=PRE_1, inv_dig=INV_DIG_1, jrn_at=T_JRN_1,
        rec_at="2020-01-01T00:00:00Z",
    )
    assert ijs.evaluate_inverse_journal_snapback(**src_jc)["verdict"] == ijs.VERDICT_BLOCKED

    src_cn = _base_complete_source()
    src_cn["consents"][0] = _mk_consent("con-2", "stp-2", "tgt-2", rec_at="2020-01-01T00:00:00Z")
    assert ijs.evaluate_inverse_journal_snapback(**src_cn)["verdict"] == ijs.VERDICT_BLOCKED

    # 11) Journal scope_tags=[] vacuous containment -> BLOCKED
    src_es = _base_complete_source()
    src_es["journals"][0] = _mk_jrn(
        "jrn-1", 1, "stp-1", "inv-1", "tgt-1",
        scope_level="single_record", scope_tags=[], pre_dig=PRE_1, inv_dig=INV_DIG_1, jrn_at=T_JRN_1, rec_at=T_JRN_1,
    )
    rep_es = ijs.evaluate_inverse_journal_snapback(**src_es)
    assert rep_es["verdict"] == ijs.VERDICT_BLOCKED
    assert any("empty_scope_tags" in r for r in rep_es["journal_violations"])

    src_esi = _base_complete_source()
    src_esi["inverses"][0] = _mk_inv(
        "inv-1", 1, "jrn-1", "stp-1", "tgt-1", kind="restore_record",
        scope_level="single_record", scope_tags=[], inv_dig=INV_DIG_1, rec_at=T_JRN_1,
    )
    rep_esi = ijs.evaluate_inverse_journal_snapback(**src_esi)
    assert rep_esi["verdict"] == ijs.VERDICT_BLOCKED
    assert any("empty_scope_tags" in r for r in rep_esi["inverse_violations"])
