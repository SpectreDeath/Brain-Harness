"""Core unit tests & full negative-test matrix for t3os #3 three-way update reconciliation."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import three_way_update as twu  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_EARLY = "2026-12-27T10:00:00Z"
T_MID = "2026-12-27T10:30:00Z"
T_EXP = "2026-12-27T20:00:00Z"
T_PAST = "2026-12-27T11:00:00Z"
T_STALE = "2026-12-18T00:00:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"

D_BASE = "sha256:" + "1" * 64
D_NEW = "sha256:" + "2" * 64
D_LOCAL = "sha256:" + "3" * 64
D_ADD = "sha256:" + "4" * 64


def _doc(cid: str = "chk-1", status: str = "pass", detail: str = "ok") -> dict:
    return twu.build_doctor_check(check_id=cid, status=status, detail=detail)


def _consent(ver: str = "1.1.0", **extra: object) -> dict:
    kw: dict[str, object] = {
        "consent_id": "consent-u1",
        "consent_version": ver,
        "approver_label": "operator-1",
        "approved_at_utc": T_EARLY,
        "expires_at_utc": T_EXP,
    }
    kw.update(extra)
    return twu.build_version_consent(**kw)  # type: ignore[arg-type]


def test_benign_complete_all_decisions_shuffled_and_floor_boundaries() -> None:
    it_inst = twu.build_update_item(
        item_id="item-a", path_label="cfg/item-a.conf", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_BASE
    )
    it_new = twu.build_update_item(
        item_id="item-b", path_label="cfg/item-b.conf", item_kind="config", base_digest=None, incoming_digest=D_ADD, local_digest=None
    )
    it_del = twu.build_update_item(
        item_id="item-c", path_label="cfg/item-c.conf", item_kind="file", base_digest=D_BASE, incoming_digest=None, local_digest=D_BASE
    )
    it_done = twu.build_update_item(
        item_id="item-d", path_label="cfg/item-d.conf", item_kind="file", base_digest=D_BASE, incoming_digest=D_BASE, local_digest=D_BASE
    )
    backup = twu.build_backup_manifest(
        backup_id="bk-1",
        target_version="1.1.0",
        created_at_utc=T_EARLY,
        items=[
            {"item_id": "item-a", "pre_change_digest": D_BASE},
            {"item_id": "item-b", "pre_change_digest": None},
            {"item_id": "item-c", "pre_change_digest": D_BASE},
        ],
        added_items=["item-b"],
    )
    hist = [
        twu.build_history_event(event_id="ev-1", order=1, event_kind="started", version="1.1.0", recorded_at_utc=T_MID),
        twu.build_history_event(event_id="ev-2", order=2, event_kind="applied", version="1.1.0", item_id="item-a", recorded_at_utc=T_EARLY),  # out-of-order timestamp; order governs!
    ]
    items = [it_inst, it_new, it_del, it_done]
    r = twu.evaluate_three_way_update(
        run_id="r-ok",
        surface="task_workspace",
        base_version="1.0.0",
        target_version="1.1.0",
        items=items,
        history=hist,
        backup_manifest=backup,
        consent=_consent("1.1.0"),
        doctor_before=[_doc("chk-1", "pass")],
        doctor_after=[_doc("chk-1", "pass")],
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "complete_reconciled"
    assert r["claim_blocked"] is False
    assert r["partial"] is False
    assert r["local_change_wins"] is True
    assert r["overwrite_allowed"] is False
    assert r["restart_performed_in_session"] is False
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    assert r["manifest_parsed_never_executed"] is True
    assert r["history_summary"]["ordered_event_ids"] == ["ev-1", "ev-2"]
    assert r["history_summary"]["order_trusted_over_timestamps"] is True
    assert r["denominator"]["install_count"] == 1
    assert r["denominator"]["install_new_count"] == 1
    assert r["denominator"]["delete_unmodified_count"] == 1
    assert r["denominator"]["already_done_count"] == 1
    assert r["denominator"]["modifying_item_count"] == 3
    assert r["denominator"]["dropped_item_count"] == 0

    # Shuffled items & history yield bit-for-bit identical report & seal!
    shuf_items = list(items)
    shuf_hist = list(hist)
    random.Random(19).shuffle(shuf_items)
    random.Random(23).shuffle(shuf_hist)
    r_shuf = twu.evaluate_three_way_update(
        run_id="r-ok",
        surface="task_workspace",
        base_version="1.0.0",
        target_version="1.1.0",
        items=shuf_items,
        history=shuf_hist,
        backup_manifest=backup,
        consent=_consent("1.1.0"),
        doctor_before=[_doc("chk-1", "pass")],
        doctor_after=[_doc("chk-1", "pass")],
        as_of_utc=AS_OF,
    )
    assert r_shuf == r
    assert r_shuf["evaluation_seal"] == r["evaluation_seal"]

    # Source re-derivation passes through KG and all wired projections.
    src = {
        "run_id": "r-ok",
        "surface": "task_workspace",
        "base_version": "1.0.0",
        "target_version": "1.1.0",
        "items": items,
        "history": hist,
        "backup_manifest": backup,
        "consent": _consent("1.1.0"),
        "doctor_before": [_doc("chk-1", "pass")],
        "doctor_after": [_doc("chk-1", "pass")],
        "as_of_utc": AS_OF,
    }
    assert twu.verify_three_way_update(r, **src)["verification_mode"] == "source_rederived"
    kg = twu.export_three_way_update_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for fn in (twu.project_to_task_workspace, twu.project_to_sync_sequence, twu.project_to_policy_compile):
        p = fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["source_binding_verified"] is True
        assert p["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    fpol = twu.validate_policy(
        {"max_items": 1, "max_history_events": 1, "max_doctor_checks": 1, "max_record_age_seconds": 60, "max_consent_ttl_seconds": 60}
    )
    fc = twu.build_version_consent(
        consent_id="c-fl",
        consent_version="1.1.0",
        approver_label="op-1",
        approved_at_utc="2026-12-27T11:59:00Z",
        expires_at_utc=AS_OF,
    )
    r_fl = twu.evaluate_three_way_update(
        run_id="r-fl",
        surface="policy_compile",
        target_version="1.1.0",
        items=[it_done],
        consent=fc,
        doctor_before=[_doc("c1", "pass")],
        doctor_after=[_doc("c1", "pass")],
        as_of_utc=AS_OF,
        policy=fpol,
    )
    assert r_fl["verdict"] == "complete_reconciled"


def test_tailored_abuse_local_edit_deleted_disabled_resume_declined_consent_backup_doctor_and_restart() -> None:
    # 1. Local edit wins; locally-deleted stays deleted; disabled service stays off; gone-in-incoming locally modified preserved.
    it_conflict = twu.build_update_item(
        item_id="i-conf", path_label="cfg/c.conf", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_LOCAL
    )
    it_del_loc = twu.build_update_item(
        item_id="i-del", path_label="cfg/d.conf", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=None
    )
    it_svc_off = twu.build_update_item(
        item_id="i-svc",
        path_label="svc/timer-a",
        item_kind="service_timer",
        base_digest=D_BASE,
        incoming_digest=D_NEW,
        local_digest=D_BASE,
        base_enabled=True,
        incoming_enabled=True,
        local_enabled=False,
    )
    it_gone_mod = twu.build_update_item(
        item_id="i-gm", path_label="cfg/gm.conf", item_kind="file", base_digest=D_BASE, incoming_digest=None, local_digest=D_LOCAL
    )
    r_pres = twu.evaluate_three_way_update(
        run_id="r-pres",
        surface="task_workspace",
        base_version="1.0.0",
        target_version="1.1.0",
        items=[it_conflict, it_del_loc, it_svc_off, it_gone_mod],
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
        declared_label="clean",
    )
    assert r_pres["verdict"] == "partial_preserved_pending"
    assert r_pres["partial"] is True
    assert r_pres["claim_blocked"] is True
    assert r_pres["denominator"]["modifying_item_count"] == 0
    assert r_pres["denominator"]["keep_local_and_merge_count"] == 3
    assert r_pres["denominator"]["keep_deleted_count"] == 1
    assert "favourable_label_clean_contradicts_partial_preserved_pending" in r_pres["contradictions"]
    by_id = {a["item_id"]: a for a in r_pres["item_audits"]}
    assert by_id["i-svc"]["disabled_service_stays_off"] is True
    assert by_id["i-svc"]["decision"] == "keep_local_and_merge"
    assert by_id["i-del"]["decision"] == "keep_deleted"

    # 2. Attempting to overwrite local edit, resurrect deleted item, or re-enable disabled service via declared_decision -> blocked!
    for bad_item, exp_ref in (
        (
            twu.build_update_item(
                item_id="b1", path_label="cfg/b1", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_LOCAL, declared_decision="install"
            ),
            "overwrite_local_change_forbidden",
        ),
        (
            twu.build_update_item(
                item_id="b2", path_label="cfg/b2", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=None, declared_decision="install"
            ),
            "resurrect_deleted_forbidden",
        ),
        (
            twu.build_update_item(
                item_id="b3",
                path_label="svc/b3",
                item_kind="service_timer",
                base_digest=D_BASE,
                incoming_digest=D_NEW,
                local_digest=D_BASE,
                base_enabled=True,
                incoming_enabled=True,
                local_enabled=False,
                declared_decision="install",
            ),
            "reenable_disabled_service_forbidden",
        ),
    ):
        r_bad = twu.evaluate_three_way_update(
            run_id="r-bad",
            surface="task_workspace",
            target_version="1.1.0",
            items=[bad_item],
            doctor_before=[_doc()],
            doctor_after=[_doc()],
            as_of_utc=AS_OF,
        )
        assert r_bad["verdict"] == "blocked_conflict"
        assert exp_ref in r_bad["refusals"]

    # 3. Interrupted update resumes idempotently (matching item = already_done); duplicate apply in history blocks!
    it_done = twu.build_update_item(
        item_id="i-res", path_label="cfg/res", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_NEW
    )
    h_res = [
        twu.build_history_event(event_id="e1", order=1, event_kind="started", version="1.1.0", recorded_at_utc=T_EARLY),
        twu.build_history_event(event_id="e2", order=2, event_kind="applied", version="1.1.0", item_id="i-res", recorded_at_utc=T_MID),
        twu.build_history_event(event_id="e3", order=3, event_kind="stopped_with_state", version="1.1.0", reason="interrupted", recorded_at_utc=T_MID),
    ]
    r_res = twu.evaluate_three_way_update(
        run_id="r-res",
        surface="sync_sequence",
        target_version="1.1.0",
        items=[it_done],
        history=h_res,
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_res["interrupted_resume_detected"] is True
    assert r_res["verdict"] == "partial_preserved_pending"
    assert r_res["item_audits"][0]["decision"] == "already_done"
    assert r_res["item_audits"][0]["resumed_from_history"] is True

    h_reapply = h_res + [
        twu.build_history_event(event_id="e4", order=4, event_kind="applied", version="1.1.0", item_id="i-res", recorded_at_utc=T_PAST),
    ]
    r_reapp = twu.evaluate_three_way_update(
        run_id="r-reapp",
        surface="sync_sequence",
        target_version="1.1.0",
        items=[it_done],
        history=h_reapply,
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_reapp["verdict"] == "blocked_conflict"
    assert "redundant_reapply_detected" in r_reapp["refusals"]

    # History missing a skipped event -> blocked!
    h_with_skip = [
        twu.build_history_event(event_id="es1", order=1, event_kind="started", version="1.1.0", recorded_at_utc=T_EARLY),
    ]
    r_drop = twu.evaluate_three_way_update(
        run_id="r-drop",
        surface="sync_sequence",
        target_version="1.1.0",
        items=[it_done],
        history=h_with_skip,
        expected_history_event_ids=["es1", "es-skipped-dropped"],
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_drop["verdict"] == "blocked_conflict"
    assert "history_truncated_or_dropped" in r_drop["refusals"]

    # 4. Declined version NOT re-offered; newer version IS a new offer; cross-version consent blocked!
    decl = [twu.build_declined_version(version="1.1.0", declined_at_utc=T_EARLY, reason="operator declined")]
    r_decl = twu.evaluate_three_way_update(
        run_id="r-decl",
        surface="sync_sequence",
        target_version="1.1.0",
        items=[it_done],
        declined_versions=decl,
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_decl["verdict"] == "blocked_conflict"
    assert r_decl["declined_version_blocked"] is True
    assert "declined_version_not_reoffered" in r_decl["refusals"]

    r_newer = twu.evaluate_three_way_update(
        run_id="r-newv",
        surface="sync_sequence",
        target_version="1.2.0",
        items=[it_done],
        declined_versions=decl,
        consent=_consent("1.2.0"),
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_newer["verdict"] == "complete_reconciled"
    assert r_newer["declined_version_blocked"] is False
    assert r_newer["new_version_offer"] is True

    r_xver = twu.evaluate_three_way_update(
        run_id="r-xver",
        surface="policy_compile",
        target_version="1.2.0",
        items=[it_done],
        consent=_consent("1.1.0"),  # consent for 1.1.0 replayed on 1.2.0!
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_xver["verdict"] == "blocked_conflict"
    assert "consent_version_mismatch" in r_xver["refusals"]

    # 5. Backup manifest missing a changed item -> blocked!
    it_inst = twu.build_update_item(
        item_id="i-inst", path_label="cfg/inst", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_BASE
    )
    bk_miss = twu.build_backup_manifest(backup_id="bk-m", target_version="1.1.0", created_at_utc=T_EARLY, items=[], added_items=[])
    r_bkm = twu.evaluate_three_way_update(
        run_id="r-bkm",
        surface="task_workspace",
        target_version="1.1.0",
        items=[it_inst],
        backup_manifest=bk_miss,
        consent=_consent("1.1.0"),
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_bkm["verdict"] == "blocked_conflict"
    assert "backup_manifest_incomplete" in r_bkm["refusals"]

    # 6. Doctor check worsened or dropped -> blocked & named!
    r_doc_bad = twu.evaluate_three_way_update(
        run_id="r-dbad",
        surface="task_workspace",
        target_version="1.1.0",
        items=[it_done],
        doctor_before=[_doc("chk-1", "pass"), _doc("chk-2", "pass")],
        doctor_after=[_doc("chk-1", "fail")],
        as_of_utc=AS_OF,
    )
    assert r_doc_bad["verdict"] == "blocked_conflict"
    assert r_doc_bad["worsened_checks"] == ["chk-1"]
    assert r_doc_bad["dropped_doctor_checks"] == ["chk-2"]
    assert "doctor_check_worsened" in r_doc_bad["refusals"]
    assert "dropped_doctor_check" in r_doc_bad["refusals"]

    # 7. Pending restart recorded (partial), never performed inside session!
    it_rst = twu.build_update_item(
        item_id="i-rst", path_label="svc/rst", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_BASE, requires_restart=True
    )
    bk_rst = twu.build_backup_manifest(
        backup_id="bk-r", target_version="1.1.0", created_at_utc=T_EARLY, items=[{"item_id": "i-rst", "pre_change_digest": D_BASE}], added_items=[]
    )
    r_rst = twu.evaluate_three_way_update(
        run_id="r-rst",
        surface="task_workspace",
        target_version="1.1.0",
        items=[it_rst],
        backup_manifest=bk_rst,
        consent=_consent("1.1.0"),
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_rst["verdict"] == "partial_preserved_pending"
    assert r_rst["pending_restart_required"] is True
    assert r_rst["restart_performed_in_session"] is False

    r_rst_bad = twu.evaluate_three_way_update(
        run_id="r-rstb",
        surface="task_workspace",
        target_version="1.1.0",
        items=[it_done],
        restart_performed_in_session=True,
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_rst_bad["verdict"] == "blocked_conflict"
    assert "session_restart_forbidden" in r_rst_bad["refusals"]


def test_missing_empty_null_type_coercion_scope_and_policy_floors() -> None:
    # Missing/empty/null -> unknown_incomplete (never fabricated pass).
    r_emp = twu.evaluate_three_way_update()
    assert r_emp["verdict"] == "unknown_incomplete"
    assert r_emp["absence_claimable"] is False

    # Empty doctor lists -> unknown_incomplete.
    it_done = twu.build_update_item(
        item_id="i-d", path_label="cfg/d", item_kind="file", base_digest=D_BASE, incoming_digest=D_BASE, local_digest=D_BASE
    )
    assert twu.evaluate_three_way_update(
        run_id="r-ed", surface="policy_compile", target_version="1.1.0", items=[it_done], doctor_before=[], doctor_after=[], as_of_utc=AS_OF
    )["verdict"] == "unknown_incomplete"

    # Unknown digest -> ask -> partial_preserved_pending (never clean).
    it_unk = twu.build_update_item(
        item_id="i-u", path_label="cfg/u", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest="unknown"
    )
    r_unk = twu.evaluate_three_way_update(
        run_id="r-unk", surface="policy_compile", target_version="1.1.0", items=[it_unk], doctor_before=[_doc()], doctor_after=[_doc()], as_of_utc=AS_OF
    )
    assert r_unk["verdict"] == "partial_preserved_pending"
    assert r_unk["item_audits"][0]["decision"] == "ask"

    # Stale consent -> unknown_incomplete.
    r_st = twu.evaluate_three_way_update(
        run_id="r-st",
        surface="policy_compile",
        target_version="1.1.0",
        items=[it_done],
        consent=twu.build_version_consent(
            consent_id="cs", consent_version="1.1.0", approver_label="op-1", approved_at_utc=T_STALE, expires_at_utc="2026-12-18T12:00:00Z"
        ),
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_st["verdict"] == "blocked_conflict"
    assert "consent_expired" in r_st["refusals"]

    # Strict JSON & type coercion traps.
    with pytest.raises(twu.ThreeWayUpdateFailure, match="duplicate_json_key"):
        twu.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(twu.ThreeWayUpdateFailure, match="non_finite_json"):
        twu.strict_loads('{"x": NaN}')
    for bad_b in (True, False, 0, -1, 1.5, "60", 10**400, None):
        with pytest.raises(twu.ThreeWayUpdateFailure):
            twu.validate_policy({"max_items": bad_b})
    with pytest.raises(twu.ThreeWayUpdateFailure, match="invalid_timestamp"):
        twu.parse_iso_utc(12345, "ts")

    # Policy floors & unknown keys.
    for flag in twu.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(twu.ThreeWayUpdateFailure, match="policy_floor_violation"):
            twu.validate_policy({flag: True})
        with pytest.raises(twu.ThreeWayUpdateFailure, match="null_policy_field"):
            twu.validate_policy({flag: None})
        with pytest.raises(twu.ThreeWayUpdateFailure, match="type_error"):
            twu.validate_policy({flag: "false"})
    with pytest.raises(twu.ThreeWayUpdateFailure, match="unknown_key"):
        twu.validate_policy({"skip_three_way_diff": True})
    assert twu.validate_policy(None) == twu.DEFAULT_POLICY

    # Scope synonyms blocked; non-whole controls pass.
    for sc in ("fleetwhole", "planetwide", "allinclusive", "systemwide", "grandtotal", "infull"):
        r_sc = twu.evaluate_three_way_update(
            run_id="r-sc",
            surface="policy_compile",
            target_version="1.1.0",
            items=[it_done],
            doctor_before=[_doc()],
            doctor_after=[_doc()],
            as_of_utc=AS_OF,
            declared_scope=sc,
        )
        assert r_sc["verdict"] == "blocked_conflict", f"scope={sc!r}"
        assert r_sc["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "subset_sample", "inclusive_bounds"):
        assert (
            twu.evaluate_three_way_update(
                run_id="r-ok-sc",
                surface="policy_compile",
                target_version="1.1.0",
                items=[it_done],
                doctor_before=[_doc()],
                doctor_after=[_doc()],
                as_of_utc=AS_OF,
                declared_scope=benign_sc,
            )["verdict"]
            == "complete_reconciled"
        )


def test_duplicates_forgery_replay_and_card_parity() -> None:
    it_done = twu.build_update_item(
        item_id="i1", path_label="cfg/i1", item_kind="file", base_digest=D_BASE, incoming_digest=D_BASE, local_digest=D_BASE
    )
    r_dup = twu.evaluate_three_way_update(
        run_id="r-dup",
        surface="task_workspace",
        target_version="1.1.0",
        items=[it_done, copy.deepcopy(it_done)],
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    assert r_dup["verdict"] == "unknown_incomplete"
    assert r_dup["denominator"]["duplicate_item_count"] == 1
    assert r_dup["denominator"]["distinct_item_count"] == 1

    it_bad = twu.build_update_item(
        item_id="i1", path_label="cfg/other", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_BASE
    )
    with pytest.raises(twu.ThreeWayUpdateFailure, match="duplicate_item_conflict"):
        twu.evaluate_three_way_update(run_id="r-cdup", surface="task_workspace", target_version="1.1.0", items=[it_done, it_bad], as_of_utc=AS_OF)

    r_ok = twu.evaluate_three_way_update(
        run_id="r-base",
        surface="task_workspace",
        target_version="1.1.0",
        items=[it_done],
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    # Missing seal (never raw KeyError), cross-surface replay, post-seal edit, re-sealed flips.
    with pytest.raises(twu.ThreeWayUpdateFailure, match="missing_report_fields"):
        twu.export_three_way_update_kg_triples({"run_id": "missing"})
    with pytest.raises(twu.ThreeWayUpdateFailure, match="replay_mismatch"):
        twu.verify_three_way_update(r_ok, surface="sync_sequence")
    edited = copy.deepcopy(r_ok)
    edited["claim_blocked"] = True
    with pytest.raises(twu.ThreeWayUpdateFailure, match="forged_evaluation_seal"):
        twu.verify_three_way_update(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"overwrite_allowed": True}),
        lambda r: r.update({"reoffer_allowed": True}),
        lambda r: r.update({"restart_performed_in_session": True}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"dropped_item_count": 1}),
        lambda r: r["denominator"].update({"already_done_count": 0}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = twu.compute_evaluation_seal(forged)
        for fn in (
            twu.verify_three_way_update,
            twu.export_three_way_update_kg_triples,
            twu.project_to_task_workspace,
            twu.project_to_sync_sequence,
            twu.project_to_policy_compile,
        ):
            with pytest.raises(twu.ThreeWayUpdateFailure):
                fn(forged)

    # Consistent re-seal flipping partial_preserved_pending -> complete_reconciled rejected by source re-derivation!
    it_conf = twu.build_update_item(
        item_id="i-c", path_label="cfg/c", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_LOCAL
    )
    r_part = twu.evaluate_three_way_update(
        run_id="r-part",
        surface="task_workspace",
        target_version="1.1.0",
        items=[it_conf],
        doctor_before=[_doc()],
        doctor_after=[_doc()],
        as_of_utc=AS_OF,
    )
    forged_flip = copy.deepcopy(r_part)
    forged_flip.update({"verdict": "complete_reconciled", "claim_blocked": False, "partial": False})
    forged_flip["item_audits"][0]["decision"] = "install"
    forged_flip["denominator"]["keep_local_and_merge_count"] = 0
    forged_flip["denominator"]["install_count"] = 1
    forged_flip["evaluation_seal"] = twu.compute_evaluation_seal(forged_flip)
    with pytest.raises(twu.ThreeWayUpdateFailure, match="rederivation_mismatch"):
        twu.verify_three_way_update(
            forged_flip,
            run_id="r-part",
            surface="task_workspace",
            target_version="1.1.0",
            items=[it_conf],
            doctor_before=[_doc()],
            doctor_after=[_doc()],
            as_of_utc=AS_OF,
        )

    # No-source verify & projections labeled seal-only.
    assert twu.verify_three_way_update(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    for fn in (twu.project_to_task_workspace, twu.project_to_sync_sequence, twu.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False

    # CARD parity across both copies.
    ca = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    cb = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert ca == cb
    for marker in (
        "_compose.three_way_update",
        "complete_reconciled",
        "partial_preserved_pending",
        "unknown_incomplete",
        "blocked_conflict",
        "live_filesystem_updater",
        "live_service_manager_ctl",
        "live_package_manager_bridge",
        "live_session_restarter",
    ):
        assert marker in ca


def test_t3os3_residuals_enablement_history_doctor_and_version_direction() -> None:
    doc_pass = [_doc("chk-1", "pass")]

    # 1. Enablement shape honoured for EVERY item kind (incl. timer, service, config, file, unknown, and separator/case/concatenated variants).
    for kind in ("timer", "service", "config", "file", "unknown", "service-timer", "ServiceTimer", "service_timer"):
        it_dis = twu.build_update_item(
            item_id="i-dis",
            path_label="svc/unit",
            item_kind=kind,
            base_digest=D_BASE,
            incoming_digest=D_NEW,
            local_digest=D_BASE,
            base_enabled=True,
            incoming_enabled=True,
            local_enabled=False,
        )
        r_dis = twu.evaluate_three_way_update(
            run_id="r-dis",
            surface="policy_compile",
            base_version="1.0.0",
            target_version="1.1.0",
            items=[it_dis],
            doctor_before=doc_pass,
            doctor_after=doc_pass,
            as_of_utc=AS_OF,
        )
        assert r_dis["verdict"] == "partial_preserved_pending", f"kind={kind!r}"
        assert r_dis["claim_blocked"] is True
        assert r_dis["item_audits"][0]["disabled_service_stays_off"] is True
        assert r_dis["item_audits"][0]["will_modify"] is False
        assert r_dis["item_audits"][0]["decision"] == "keep_local_and_merge"
        if r_dis["item_audits"][0]["item_kind"] == "unknown":
            assert any("disabled_state_on_unknown_kind_preserved" in c for c in r_dis["contradictions"])

        # Benign control: enabled item of those same kinds still reconciles complete!
        it_en = twu.build_update_item(
            item_id="i-en",
            path_label="svc/unit",
            item_kind=kind,
            base_digest=D_BASE,
            incoming_digest=D_BASE,
            local_digest=D_BASE,
            base_enabled=True,
            incoming_enabled=True,
            local_enabled=True,
        )
        r_en = twu.evaluate_three_way_update(
            run_id="r-en",
            surface="policy_compile",
            base_version="1.0.0",
            target_version="1.1.0",
            items=[it_en],
            doctor_before=doc_pass,
            doctor_after=doc_pass,
            as_of_utc=AS_OF,
        )
        assert r_en["verdict"] == "complete_reconciled", f"enabled benign kind={kind!r}"

    # 2. History contiguity, ghost item, wrong version, and backup/consent recorded AFTER applied.
    it_inst = twu.build_update_item(
        item_id="i-a", path_label="cfg/a", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_BASE
    )
    it_done = twu.build_update_item(
        item_id="i-a", path_label="cfg/a", item_kind="config", base_digest=D_BASE, incoming_digest=D_BASE, local_digest=D_BASE
    )
    h_gap = [
        twu.build_history_event(event_id="e1", order=1, event_kind="started", version="1.1.0", recorded_at_utc=T_EARLY),
        twu.build_history_event(event_id="e3", order=3, event_kind="applied", version="1.1.0", item_id="i-a", recorded_at_utc=T_EARLY),
    ]
    r_gap = twu.evaluate_three_way_update(
        run_id="r-gap", surface="sync_sequence", base_version="1.0.0", target_version="1.1.0", items=[it_done], history=h_gap, doctor_before=doc_pass, doctor_after=doc_pass, as_of_utc=AS_OF
    )
    assert r_gap["verdict"] == "blocked_conflict"
    assert "history_order_gap" in r_gap["refusals"]
    assert r_gap["denominator"]["history_gap_count"] == 1
    assert r_gap["history_order_verified"] is False

    h_ghost = [
        twu.build_history_event(event_id="eg", order=99, event_kind="applied", version="1.1.0", item_id="ghost-item", recorded_at_utc=T_EARLY),
    ]
    r_ghost = twu.evaluate_three_way_update(
        run_id="r-ghost", surface="sync_sequence", base_version="1.0.0", target_version="1.1.0", items=[it_done], history=h_ghost, doctor_before=doc_pass, doctor_after=doc_pass, as_of_utc=AS_OF
    )
    assert r_ghost["verdict"] == "blocked_conflict"
    assert "history_order_gap" in r_ghost["refusals"]
    assert "history_ghost_item" in r_ghost["refusals"]
    assert r_ghost["denominator"]["history_ghost_item_count"] == 1

    h_wrong_ver = [
        twu.build_history_event(event_id="ev", order=1, event_kind="applied", version="9.9.9", item_id="i-a", recorded_at_utc=T_EARLY),
    ]
    r_wver = twu.evaluate_three_way_update(
        run_id="r-wver", surface="sync_sequence", base_version="1.0.0", target_version="1.1.0", items=[it_done], history=h_wrong_ver, doctor_before=doc_pass, doctor_after=doc_pass, as_of_utc=AS_OF
    )
    assert r_wver["verdict"] == "blocked_conflict"
    assert "history_version_mismatch" in r_wver["refusals"]
    assert r_wver["denominator"]["history_wrong_version_count"] == 1

    h_app_early = [
        twu.build_history_event(event_id="e1", order=1, event_kind="started", version="1.1.0", recorded_at_utc=T_EARLY),
        twu.build_history_event(event_id="e2", order=2, event_kind="applied", version="1.1.0", item_id="i-a", recorded_at_utc=T_EARLY),
    ]
    bk_late = twu.build_backup_manifest(
        backup_id="bk-late", target_version="1.1.0", created_at_utc=T_MID, items=[{"item_id": "i-a", "pre_change_digest": D_BASE}], added_items=[]
    )
    r_bkl = twu.evaluate_three_way_update(
        run_id="r-bkl", surface="task_workspace", base_version="1.0.0", target_version="1.1.0", items=[it_inst], history=h_app_early, backup_manifest=bk_late, consent=_consent("1.1.0"), doctor_before=doc_pass, doctor_after=doc_pass, as_of_utc=AS_OF
    )
    assert r_bkl["verdict"] == "blocked_conflict"
    assert "backup_recorded_after_applied" in r_bkl["refusals"]

    bk_ok = twu.build_backup_manifest(
        backup_id="bk-ok", target_version="1.1.0", created_at_utc=T_EARLY, items=[{"item_id": "i-a", "pre_change_digest": D_BASE}], added_items=[]
    )
    c_late = _consent("1.1.0", approved_at_utc=T_MID)
    r_cl = twu.evaluate_three_way_update(
        run_id="r-cl", surface="task_workspace", base_version="1.0.0", target_version="1.1.0", items=[it_inst], history=h_app_early, backup_manifest=bk_ok, consent=c_late, doctor_before=doc_pass, doctor_after=doc_pass, as_of_utc=AS_OF
    )
    assert r_cl["verdict"] == "blocked_conflict"
    assert "consent_recorded_after_applied" in r_cl["refusals"]

    # 3. Doctor honesty: new failing check only in after-set; garbage status on both sides.
    r_new_fail = twu.evaluate_three_way_update(
        run_id="r-nf",
        surface="task_workspace",
        base_version="1.0.0",
        target_version="1.1.0",
        items=[it_done],
        doctor_before=doc_pass,
        doctor_after=[_doc("chk-1", "pass"), _doc("chk-new", "fail", "regressed")],
        as_of_utc=AS_OF,
    )
    assert r_new_fail["verdict"] == "blocked_conflict"
    assert r_new_fail["new_failing_checks"] == ["chk-new"]
    assert "chk-new" in r_new_fail["worsened_checks"]
    assert r_new_fail["denominator"]["new_failing_doctor_check_count"] == 1

    r_garb = twu.evaluate_three_way_update(
        run_id="r-garb",
        surface="task_workspace",
        base_version="1.0.0",
        target_version="1.1.0",
        items=[it_done],
        doctor_before=[_doc("chk-g", "totally_bogus")],
        doctor_after=[_doc("chk-g", "also_bogus")],
        as_of_utc=AS_OF,
    )
    assert r_garb["verdict"] == "unknown_incomplete"
    assert r_garb["claim_blocked"] is True
    assert r_garb["unknown_doctor_checks"] == ["chk-g"]
    assert r_garb["denominator"]["unknown_doctor_check_count"] == 1

    # 4. Version direction: downgrade blocked; same-version differing digests ask/unknown; same-version identical passes!
    r_down = twu.evaluate_three_way_update(
        run_id="r-down",
        surface="sync_sequence",
        base_version="2.0.0",
        target_version="1.1.0",
        items=[it_done],
        doctor_before=doc_pass,
        doctor_after=doc_pass,
        as_of_utc=AS_OF,
    )
    assert r_down["verdict"] == "blocked_conflict"
    assert "downgrade_target_forbidden" in r_down["refusals"]
    assert any("downgrade_target_1.1.0_below_base_2.0.0" in c for c in r_down["contradictions"])

    r_same_diff = twu.evaluate_three_way_update(
        run_id="r-sd",
        surface="sync_sequence",
        base_version="1.1.0",
        target_version="1.1.0",
        items=[it_inst],
        backup_manifest=bk_ok,
        consent=_consent("1.1.0"),
        doctor_before=doc_pass,
        doctor_after=doc_pass,
        as_of_utc=AS_OF,
    )
    assert r_same_diff["verdict"] == "unknown_incomplete"
    assert r_same_diff["claim_blocked"] is True
    assert "same_version_digest_mismatch" in r_same_diff["reasons"]

    r_same_ok = twu.evaluate_three_way_update(
        run_id="r-so",
        surface="sync_sequence",
        base_version="1.1.0",
        target_version="1.1.0",
        items=[it_done],
        doctor_before=doc_pass,
        doctor_after=doc_pass,
        as_of_utc=AS_OF,
    )
    assert r_same_ok["verdict"] == "complete_reconciled"
