"""Synthetic generic-label fixture generator for t3os #1 plan-bound consent."""

from __future__ import annotations

from typing import Any

from _compose import plan_bound_consent as pbc

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_CREATED = "2026-12-27T11:00:00Z"
T_APPROVED = "2026-12-27T11:10:00Z"
T_EXPIRES = "2026-12-27T18:00:00Z"
T_PAST = "2026-12-27T11:30:00Z"
SERIAL_A = "sha256:" + "a" * 64
SERIAL_B = "sha256:" + "b" * 64


def make_plan_bound_consent_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering approved_bound, no_consent_needed, blocked_refused, and unknown_incomplete."""
    pol = pbc.validate_policy(None)
    disk_a = pbc.build_target_identity(
        label="Target-Disk-A",
        kind="disk",
        transport="internal",
        size_bytes=500_000_000_000,
        model="GenericNVMe-1",
        serial_digest=SERIAL_A,
    )
    disk_a_swapped = pbc.build_target_identity(
        label="Target-Disk-A",
        kind="disk",
        transport="internal",
        size_bytes=500_000_000_000,
        model="GenericNVMe-1",
        serial_digest=SERIAL_B,
    )
    disk_usb = pbc.build_target_identity(
        label="Target-USB-1",
        kind="disk",
        transport="usb",
        size_bytes=64_000_000_000,
        model="GenericUSB-1",
        serial_digest=SERIAL_B,
    )

    ci_ok = pbc.build_copied_item(item_id="ci-a1", what="ssh_config_profile", source="host_vault:slot-a")

    act_irrev_a = pbc.build_action(
        action_id="act-a1",
        order=0,
        operation="partition_disk",
        action_class="irreversible",
        target=disk_a,
        description="Partition primary internal target disk A",
    )
    act_acct_a = pbc.build_action(
        action_id="act-a2",
        order=1,
        operation="copy_ssh_config",
        action_class="account_touching",
        target=disk_a,
        description="Copy ssh config metadata from vault label",
    )
    plan_approved = pbc.build_plan(
        plan_id="plan-case-a-approved",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[disk_a],
        actions=[act_irrev_a, act_acct_a],
        copied_items=[ci_ok],
    )
    consent_approved = pbc.build_consent(
        consent_id="consent-case-a",
        plan=plan_approved,
        approver_label="operator-1",
        approved_at_utc=T_APPROVED,
        expires_at_utc=T_EXPIRES,
        consent_scope="single_plan",
    )

    act_rev = pbc.build_action(
        action_id="act-b1",
        order=0,
        operation="read_disk_info",
        action_class="reversible",
        target=disk_a,
        description="Read disk geometry only",
    )
    plan_reversible = pbc.build_plan(
        plan_id="plan-case-b-reversible",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[disk_a],
        actions=[act_rev],
    )

    act_swapped = pbc.build_action(
        action_id="act-a1",
        order=0,
        operation="partition_disk",
        action_class="irreversible",
        target=disk_a_swapped,
        description="Partition primary internal target disk A",
    )
    plan_swapped = pbc.build_plan(
        plan_id="plan-case-a-approved",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[disk_a_swapped],
        actions=[act_swapped],
    )

    act_usb = pbc.build_action(
        action_id="act-e1",
        order=0,
        operation="format_disk",
        action_class="irreversible",
        target=disk_usb,
        description="Attempt format on USB target",
    )
    plan_usb = pbc.build_plan(
        plan_id="plan-case-e-usb",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[disk_usb],
        actions=[act_usb],
    )
    consent_usb = pbc.build_consent(
        consent_id="consent-case-e",
        plan=plan_usb,
        approver_label="operator-1",
        approved_at_utc=T_APPROVED,
        expires_at_utc=T_EXPIRES,
    )

    consent_blanket = pbc.build_consent(
        consent_id="consent-case-f-blanket",
        plan=plan_approved,
        approver_label="operator-1",
        approved_at_utc=T_APPROVED,
        expires_at_utc=T_EXPIRES,
        consent_scope="standing_blanket",
    )

    consent_expired = pbc.build_consent(
        consent_id="consent-case-g-expired",
        plan=plan_approved,
        approver_label="operator-1",
        approved_at_utc=T_APPROVED,
        expires_at_utc=T_PAST,
    )

    return {
        "schema": "gov_core.plan_bound_consent_manifest/1",
        "case_id": "Case-PlanBoundConsent-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for plan-bound consent across approval_store, preflight_plan, and policy_compile (t3os #1).",
        "cases": [
            {
                "run_id": "run-a-approved-bound",
                "surface": "approval_store",
                "plan": plan_approved,
                "consent": consent_approved,
                "policy": pol,
            },
            {
                "run_id": "run-b-no-consent-needed-reversible",
                "surface": "policy_compile",
                "plan": plan_reversible,
                "policy": pol,
            },
            {
                "run_id": "run-c-blocked-target-swapped",
                "surface": "preflight_plan",
                "plan": plan_swapped,
                "consent": consent_approved,
                "policy": pol,
                "declared_label": "approved",
            },
            {
                "run_id": "run-d-unknown-missing-plan",
                "surface": "approval_store",
                "plan": None,
                "policy": pol,
            },
            {
                "run_id": "run-e-blocked-usb-target",
                "surface": "preflight_plan",
                "plan": plan_usb,
                "consent": consent_usb,
                "policy": pol,
            },
            {
                "run_id": "run-f-blocked-blanket-consent",
                "surface": "approval_store",
                "plan": plan_approved,
                "consent": consent_blanket,
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-expired-consent",
                "surface": "policy_compile",
                "plan": plan_approved,
                "consent": consent_expired,
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-subset-as-whole",
                "surface": "preflight_plan",
                "plan": plan_reversible,
                "policy": pol,
                "declared_scope": "fleetwhole",
            },
        ],
    }
