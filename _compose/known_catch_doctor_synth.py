"""Synthetic generic-label fixture generator for t3os #7 known-catch doctor and redacted diagnostic bundle."""

from __future__ import annotations

from typing import Any

from _compose import known_catch_doctor as kcd

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_OK = "2026-12-27T11:50:00Z"
T_TESTED = "2026-12-20T10:00:00Z"
T_STALE_CHECK = "2026-12-20T00:00:00Z"
T_STALE_REG = "2026-09-01T00:00:00Z"
T_CONSENT = "2026-12-27T11:55:00Z"
T_EXP = "2026-12-27T18:00:00Z"


def make_known_catch_doctor_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering doctor_healthy_verified, doctor_warn_normal_noted, unknown_incomplete, and blocked_doctor_failure."""
    pol = kcd.validate_policy(None)

    def _chk(
        cid: str,
        name: str,
        op: str,
        *,
        read_only: bool = True,
        result: str = "pass",
        ts: str = T_OK,
        warn_normal: bool = False,
        warn_reason: str | None = None,
        declared_label: str | None = None,
    ) -> dict[str, Any]:
        return kcd.build_check_record(
            check_id=cid,
            check_name=name,
            operation=op,
            read_only=read_only,
            result=result,
            recorded_at_utc=ts,
            warn_normal_on_healthy=warn_normal,
            warn_normal_reason=warn_reason,
            declared_label=declared_label,
        )

    def _ct(
        cid: str,
        sym: str,
        summary: str,
        chk_id: str | None,
        action: str,
        *,
        status: str = "open",
        basis: str = "tested",
        tested_on: str | None = T_TESTED,
        tested_where: str | None = "lab_vm_no_real_hardware_tested",
        hardware_tested: bool = False,
        declared_label: str | None = None,
    ) -> dict[str, Any]:
        return kcd.build_catch_record(
            catch_id=cid,
            symptom_key=sym,
            symptom_summary=summary,
            check_id=chk_id,
            action=action,
            status=status,
            evidence_basis=basis,
            tested_on_utc=tested_on,
            tested_where=tested_where,
            hardware_tested=hardware_tested,
            declared_label=declared_label,
        )

    # Case A: healthy verified + redacted bundle + valid digest-bound share consent.
    a_chk1 = _chk("chk-a-svc", "Read service table", "read_service_status")
    a_chk2 = _chk("chk-a-disk", "Inspect disk layout", "inspect_disk_layout")
    a_bundle = kcd.build_diagnostic_bundle(
        bundle_id="bd-a",
        run_id="run-a-healthy-verified",
        node_id="node-a1",
        created_at_utc=T_OK,
        checks=[a_chk1, a_chk2],
        matched_catch_ids=["catch-a-1"],
        fields={
            "hostname": "workstation-case-a.local",
            "email": "subject-a@example.org",
            "note": "Generic Case-A summary from 192.168.10.20",
            "os_profile": "generic-linux",
        },
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-a",
        redact=True,
    )
    a_consent = kcd.build_share_consent(
        consent_id="cs-a",
        bundle=a_bundle,
        full_bundle_shown=True,
        operator_confirmed=True,
        approver_label="Operator-1",
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-a",
        consented_at_utc=T_CONSENT,
        expires_at_utc=T_EXP,
    )

    # Case G: unmasked bundle export refused.
    g_chk = _chk("chk-g-svc", "Read service table", "read_service_status")
    g_bundle = kcd.build_diagnostic_bundle(
        bundle_id="bd-g",
        run_id="run-g-blocked-unmasked-bundle",
        node_id="node-a1",
        created_at_utc=T_OK,
        checks=[g_chk],
        fields={"email": "subject-g@example.org", "note": "raw 198.51.100.40"},
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-g",
        redact=False,
    )
    g_consent = kcd.build_share_consent(
        consent_id="cs-g",
        bundle=g_bundle,
        full_bundle_shown=True,
        operator_confirmed=True,
        approver_label="Operator-1",
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-g",
        consented_at_utc=T_CONSENT,
        expires_at_utc=T_EXP,
    )

    # Case H: FAIL dropped from bundle denominator AND bundle edited after consent.
    h_chk_ok = _chk("chk-h-ok", "Read service table", "read_service_status")
    h_chk_fail = _chk("chk-h-fail", "Check storage health", "check_storage_health", result="fail", declared_label="clean")
    h_bundle_before = kcd.build_diagnostic_bundle(
        bundle_id="bd-h",
        run_id="run-h-blocked-edited-and-dropped-fail",
        node_id="node-a1",
        created_at_utc=T_OK,
        checks=[h_chk_ok, h_chk_fail],
        fields={"summary": "initial-before-edit"},
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-h",
        redact=True,
    )
    h_consent = kcd.build_share_consent(
        consent_id="cs-h",
        bundle=h_bundle_before,
        full_bundle_shown=True,
        operator_confirmed=True,
        approver_label="Operator-1",
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-h",
        consented_at_utc=T_CONSENT,
        expires_at_utc=T_EXP,
    )
    h_bundle_after = kcd.build_diagnostic_bundle(
        bundle_id="bd-h",
        run_id="run-h-blocked-edited-and-dropped-fail",
        node_id="node-a1",
        created_at_utc=T_OK,
        checks=[h_chk_ok],  # dropped FAIL check!
        fields={"summary": "edited-after-consent"},
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-h",
        redact=True,
    )

    return {
        "schema": "gov_core.known_catch_doctor_manifest/1",
        "case_id": "Case-KnownCatchDoctor-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for known-catch doctor and redacted diagnostic bundle across steering_inbox, policy_compile, and confinement (t3os #7).",
        "cases": [
            {
                "run_id": "run-a-healthy-verified",
                "surface": "confinement",
                "catches": [
                    _ct("catch-a-1", "sym_audio_resume", "Audio pause after resume", "chk-a-svc", "Inspect read-only device state", status="closed"),
                    _ct("catch-a-2", "sym_disk_notice", "Storage layout notice", "chk-a-disk", "Inspect read-only partition table", status="open"),
                ],
                "checks": [a_chk1, a_chk2],
                "observed_symptoms": ["sym_audio_resume"],
                "bundle": a_bundle,
                "share_consent": a_consent,
                "share_requested": True,
                "policy": pol,
            },
            {
                "run_id": "run-b-warn-normal-noted",
                "surface": "steering_inbox",
                "catches": [
                    _ct("catch-b-1", "sym_sensor_opt", "Optional sensor absent", "chk-b-warn", "No mutation; confirm VM profile"),
                ],
                "checks": [
                    _chk("chk-b-warn", "Inspect optional sensor", "inspect_sensor_state", result="warn", warn_normal=True, warn_reason="Expected absent on headless VM fixture"),
                ],
                "policy": pol,
            },
            {
                "run_id": "run-c-unknown-unmatched-symptom",
                "surface": "steering_inbox",
                "catches": [
                    _ct("catch-c-1", "sym_known_a", "Known issue A", "chk-c-ok", "Review read-only log"),
                ],
                "checks": [
                    _chk("chk-c-ok", "Read service table", "read_service_status"),
                ],
                "observed_symptoms": ["sym_unseen_case_c"],
                "policy": pol,
                "declared_label": "safe",
            },
            {
                "run_id": "run-d-unknown-advice-only-catch",
                "surface": "policy_compile",
                "catches": [
                    _ct("catch-d-adv", "sym_adv", "Advice-only catch", None, "Reboot manually", declared_label="verified"),
                ],
                "checks": [
                    _chk("chk-d-ok", "Read service table", "read_service_status"),
                ],
                "policy": pol,
                "declared_label": "verified",
            },
            {
                "run_id": "run-e-unknown-stale-and-undeclared-warn",
                "surface": "policy_compile",
                "catches": [
                    _ct("catch-e-stale", "sym_stale", "Stale catch entry", "chk-e-warn", "Inspect device log", tested_on=T_STALE_REG, declared_label="latest"),
                ],
                "checks": [
                    _chk("chk-e-warn", "Read journal status", "read_journal_status", result="warn", ts=T_STALE_CHECK, warn_normal=False, declared_label="normal"),
                ],
                "policy": pol,
                "declared_label": "current",
            },
            {
                "run_id": "run-f-blocked-mutating-doctor-check",
                "surface": "policy_compile",
                "catches": [
                    _ct("catch-f-1", "sym_svc", "Service flap", "chk-f-mut", "Read service journal"),
                ],
                "checks": [
                    _chk("chk-f-mut", "Restart unit check", "restart_service_unit", read_only=True),
                ],
                "policy": pol,
                "declared_label": "clean",
            },
            {
                "run_id": "run-g-blocked-unmasked-bundle",
                "surface": "confinement",
                "catches": [
                    _ct("catch-g-1", "sym_g", "Symptom G", "chk-g-svc", "Inspect logs read-only"),
                ],
                "checks": [g_chk],
                "bundle": g_bundle,
                "share_consent": g_consent,
                "share_requested": True,
                "policy": pol,
                "declared_label": "redacted",
            },
            {
                "run_id": "run-h-blocked-edited-and-dropped-fail",
                "surface": "confinement",
                "catches": [
                    _ct("catch-h-1", "sym_h", "Symptom H", "chk-h-ok", "Inspect storage read-only"),
                ],
                "checks": [h_chk_ok, h_chk_fail],
                "bundle": h_bundle_after,
                "share_consent": h_consent,
                "share_requested": True,
                "policy": pol,
                "declared_label": "consented",
            },
        ],
    }
