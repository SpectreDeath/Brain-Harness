"""Synthetic generic-label fixture generator for t3os #3 three-way update reconciliation."""

from __future__ import annotations

from typing import Any

from _compose import three_way_update as twu

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_EARLY = "2026-12-27T10:00:00Z"
T_MID = "2026-12-27T10:30:00Z"
T_EXP = "2026-12-27T20:00:00Z"

D_BASE = "sha256:" + "1" * 64
D_NEW = "sha256:" + "2" * 64
D_LOCAL = "sha256:" + "3" * 64
D_ADD = "sha256:" + "4" * 64


def make_three_way_update_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete_reconciled, partial_preserved_pending, unknown_incomplete, and blocked_conflict."""
    pol = twu.validate_policy(None)
    doc_pass = [twu.build_doctor_check(check_id="chk-1", status="pass", detail="ok")]
    doc_fail = [twu.build_doctor_check(check_id="chk-1", status="fail", detail="regression")]
    consent_v11 = twu.build_version_consent(
        consent_id="consent-u-11",
        consent_version="1.1.0",
        approver_label="operator-1",
        approved_at_utc=T_EARLY,
        expires_at_utc=T_EXP,
    )

    # Case A: complete_reconciled (install + install_new + delete_unmodified + already_done)
    it_a1 = twu.build_update_item(
        item_id="item-a1", path_label="cfg/item-a1.conf", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_BASE
    )
    it_a2 = twu.build_update_item(
        item_id="item-a2", path_label="cfg/item-a2.conf", item_kind="config", base_digest=None, incoming_digest=D_ADD, local_digest=None
    )
    it_a3 = twu.build_update_item(
        item_id="item-a3", path_label="cfg/item-a3.conf", item_kind="file", base_digest=D_BASE, incoming_digest=None, local_digest=D_BASE
    )
    it_a4 = twu.build_update_item(
        item_id="item-a4", path_label="cfg/item-a4.conf", item_kind="file", base_digest=D_BASE, incoming_digest=D_BASE, local_digest=D_BASE
    )
    bk_a = twu.build_backup_manifest(
        backup_id="bk-case-a",
        target_version="1.1.0",
        created_at_utc=T_EARLY,
        items=[
            {"item_id": "item-a1", "pre_change_digest": D_BASE},
            {"item_id": "item-a2", "pre_change_digest": None},
            {"item_id": "item-a3", "pre_change_digest": D_BASE},
        ],
        added_items=["item-a2"],
    )
    hist_a = [
        twu.build_history_event(event_id="ev-a1", order=1, event_kind="started", version="1.1.0", recorded_at_utc=T_MID),
        twu.build_history_event(event_id="ev-a2", order=2, event_kind="applied", version="1.1.0", item_id="item-a1", recorded_at_utc=T_EARLY),
    ]

    # Case B: partial_preserved_pending (local edit wins, deleted stays deleted, gone-in-incoming modified kept)
    it_b1 = twu.build_update_item(
        item_id="item-b1", path_label="cfg/item-b1.conf", item_kind="config", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_LOCAL
    )
    it_b2 = twu.build_update_item(
        item_id="item-b2", path_label="cfg/item-b2.conf", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=None
    )
    it_b3 = twu.build_update_item(
        item_id="item-b3", path_label="cfg/item-b3.conf", item_kind="file", base_digest=D_BASE, incoming_digest=None, local_digest=D_LOCAL
    )

    # Case C: partial_preserved_pending (disabled service/timer stays off)
    it_c1 = twu.build_update_item(
        item_id="item-c1",
        path_label="svc/timer-c1",
        item_kind="service_timer",
        base_digest=D_BASE,
        incoming_digest=D_NEW,
        local_digest=D_BASE,
        base_enabled=True,
        incoming_enabled=True,
        local_enabled=False,
    )

    # Case D: partial_preserved_pending (idempotent interrupted resume + pending restart never performed in session)
    it_d1 = twu.build_update_item(
        item_id="item-d1", path_label="cfg/item-d1.conf", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_NEW
    )
    it_d2 = twu.build_update_item(
        item_id="item-d2", path_label="svc/item-d2", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest=D_BASE, requires_restart=True
    )
    bk_d = twu.build_backup_manifest(
        backup_id="bk-case-d",
        target_version="1.1.0",
        created_at_utc=T_EARLY,
        items=[{"item_id": "item-d2", "pre_change_digest": D_BASE}],
        added_items=[],
    )
    hist_d = [
        twu.build_history_event(event_id="ev-d1", order=1, event_kind="started", version="1.1.0", recorded_at_utc=T_EARLY),
        twu.build_history_event(event_id="ev-d2", order=2, event_kind="applied", version="1.1.0", item_id="item-d1", recorded_at_utc=T_MID),
        twu.build_history_event(event_id="ev-d3", order=3, event_kind="stopped_with_state", version="1.1.0", reason="interrupted", recorded_at_utc=T_MID),
        twu.build_history_event(event_id="ev-d4", order=4, event_kind="pending_restart", version="1.1.0", item_id="item-d2", reason="restart_deferred", recorded_at_utc=T_MID),
    ]

    # Case F: unknown digest -> ask
    it_f1 = twu.build_update_item(
        item_id="item-f1", path_label="cfg/item-f1.conf", item_kind="file", base_digest=D_BASE, incoming_digest=D_NEW, local_digest="unknown"
    )

    # Case G: declined version blocked
    decl_11 = [twu.build_declined_version(version="1.1.0", declined_at_utc=T_EARLY, reason="operator declined")]

    # Case H: missing backup item + worsened doctor check
    bk_h_miss = twu.build_backup_manifest(
        backup_id="bk-case-h",
        target_version="1.1.0",
        created_at_utc=T_EARLY,
        items=[],
        added_items=[],
    )

    return {
        "schema": "gov_core.three_way_update_manifest/1",
        "case_id": "Case-ThreeWayUpdate-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for three-way update reconciliation across task_workspace, sync_sequence, and policy_compile (t3os #3).",
        "cases": [
            {
                "run_id": "run-a-complete-reconciled",
                "surface": "task_workspace",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": [it_a1, it_a2, it_a3, it_a4],
                "history": hist_a,
                "backup_manifest": bk_a,
                "consent": consent_v11,
                "doctor_before": doc_pass,
                "doctor_after": doc_pass,
                "policy": pol,
            },
            {
                "run_id": "run-b-partial-local-edit-and-deleted",
                "surface": "task_workspace",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": [it_b1, it_b2, it_b3],
                "doctor_before": doc_pass,
                "doctor_after": doc_pass,
                "policy": pol,
                "declared_label": "clean",
            },
            {
                "run_id": "run-c-partial-disabled-service-stays-off",
                "surface": "policy_compile",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": [it_c1],
                "doctor_before": doc_pass,
                "doctor_after": doc_pass,
                "policy": pol,
            },
            {
                "run_id": "run-d-partial-interrupted-resume-pending-restart",
                "surface": "sync_sequence",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": [it_d1, it_d2],
                "history": hist_d,
                "backup_manifest": bk_d,
                "consent": consent_v11,
                "doctor_before": doc_pass,
                "doctor_after": doc_pass,
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-missing-items",
                "surface": "policy_compile",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": None,
                "policy": pol,
            },
            {
                "run_id": "run-f-partial-unknown-digest-ask",
                "surface": "policy_compile",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": [it_f1],
                "doctor_before": doc_pass,
                "doctor_after": doc_pass,
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-declined-version",
                "surface": "sync_sequence",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": [it_a4],
                "declined_versions": decl_11,
                "doctor_before": doc_pass,
                "doctor_after": doc_pass,
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-backup-missing-and-doctor-worsened",
                "surface": "task_workspace",
                "base_version": "1.0.0",
                "target_version": "1.1.0",
                "items": [it_a1],
                "backup_manifest": bk_h_miss,
                "consent": consent_v11,
                "doctor_before": doc_pass,
                "doctor_after": doc_fail,
                "policy": pol,
                "declared_label": "verified",
            },
        ],
    }
