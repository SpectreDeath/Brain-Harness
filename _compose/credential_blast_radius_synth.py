"""Synthetic generic-label fixture generator for t3os #2 credential blast-radius and revocation ledger."""

from __future__ import annotations

from typing import Any

from _compose import credential_blast_radius as cbr

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_CREATED = "2026-12-27T10:00:00Z"
T_EXP_OK = "2027-01-10T12:00:00Z"
T_EXP_PAST = "2026-12-26T12:00:00Z"


def make_credential_blast_radius_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering bounded_revocable, elevated_blast_radius, incomplete_revocation, unknown_empty_inventory, empty_probed_claim, and blocked_secret_leak."""
    pol = cbr.validate_policy(None)
    c_ok = cbr.build_credential(
        cred_id="cred-a1",
        label="Cred-Service-A",
        kind="api_token",
        source_ref="vault:slot-a",
        scope_class="narrow",
        sharing_mode="per_agent",
        shared_with_agents=["agent-1"],
        ownership_class="dedicated",
        status="active",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXP_OK,
        rotated_at_utc=T_CREATED,
        reachable_surfaces=["repo_reader"],
        revocation_step="Revoke token in console slot-a",
        revocation_owner="operator-1",
    )
    c_pers = cbr.build_credential(
        cred_id="cred-b1",
        label="Personal-Email-Login",
        kind="personal_email",
        source_ref="vault:slot-personal",
        scope_class="high",
        sharing_mode="per_agent",
        shared_with_agents=["agent-1"],
        ownership_class="dedicated",  # contradicted by shape!
        status="active",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXP_OK,
        rotated_at_utc=T_CREATED,
        reachable_surfaces=["mail_reader", "account_recovery"],
        revocation_step="Revoke app session in mail provider",
        revocation_owner="operator-1",
    )
    c_shared = cbr.build_credential(
        cred_id="cred-c1",
        label="Shared-Deploy-Token",
        kind="api_token",
        source_ref="vault:slot-shared",
        scope_class="moderate",
        sharing_mode="per_agent",  # contradicted by 2 agents!
        shared_with_agents=["agent-1", "agent-2"],
        ownership_class="dedicated",
        status="active",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXP_OK,
        rotated_at_utc=T_CREATED,
        reachable_surfaces=["ci_runner"],
        revocation_step="Rotate deploy token in ci vault",
        revocation_owner="operator-1",
    )
    c_norev = cbr.build_credential(
        cred_id="cred-d1",
        label="Missing-Revocation-Cred",
        kind="service_account",
        source_ref="vault:slot-d",
        scope_class="narrow",
        sharing_mode="per_agent",
        shared_with_agents=["agent-1"],
        ownership_class="dedicated",
        status="active",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXP_OK,
        rotated_at_utc=T_CREATED,
        reachable_surfaces=["metrics_reader"],
        revocation_step=None,
        revocation_owner=None,
    )
    c_exp = cbr.build_credential(
        cred_id="cred-e1",
        label="Expired-Active-Token",
        kind="oauth_session",
        source_ref="vault:slot-e",
        scope_class="moderate",
        sharing_mode="per_agent",
        shared_with_agents=["agent-1"],
        ownership_class="dedicated",
        status="active",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXP_PAST,
        rotated_at_utc=T_CREATED,
        reachable_surfaces=["api_reader"],
        revocation_step="Revoke oauth session in provider",
        revocation_owner="operator-1",
    )
    probe_empty = cbr.build_absence_probe(
        probe_id="probe-empty-1",
        env_id="env-case-g-empty-probed",
        probe_mode="offline_fixture",
        probed_at_utc=T_CREATED,
        item_count_observed=0,
    )

    return {
        "schema": "gov_core.credential_blast_radius_manifest/1",
        "case_id": "Case-CredentialBlastRadius-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for credential blast-radius and revocation ledger across confinement, injection_shield, and policy_compile (t3os #2).",
        "cases": [
            {
                "run_id": "run-a-bounded-revocable",
                "surface": "confinement",
                "env_id": "env-case-a",
                "env_posture": "isolated_user",
                "credentials": [c_ok],
                "policy": pol,
            },
            {
                "run_id": "run-b-elevated-personal-labelled-dedicated",
                "surface": "injection_shield",
                "env_id": "env-case-b",
                "env_posture": "isolated_user",
                "credentials": [c_pers],
                "policy": pol,
                "declared_label": "sandboxed",
            },
            {
                "run_id": "run-c-elevated-shared-labelled-per-agent",
                "surface": "confinement",
                "env_id": "env-case-c",
                "env_posture": "isolated_user",
                "credentials": [c_shared],
                "policy": pol,
                "declared_label": "isolated",
            },
            {
                "run_id": "run-d-incomplete-missing-revocation",
                "surface": "policy_compile",
                "env_id": "env-case-d",
                "env_posture": "isolated_user",
                "credentials": [c_norev],
                "policy": pol,
            },
            {
                "run_id": "run-e-elevated-expired-listed-active",
                "surface": "policy_compile",
                "env_id": "env-case-e",
                "env_posture": "isolated_user",
                "credentials": [c_exp],
                "policy": pol,
            },
            {
                "run_id": "run-f-unknown-empty-inventory",
                "surface": "confinement",
                "env_id": "env-case-f",
                "env_posture": "isolated_user",
                "credentials": [],
                "policy": pol,
            },
            {
                "run_id": "run-g-empty-probed-claim",
                "surface": "injection_shield",
                "env_id": "env-case-g-empty-probed",
                "env_posture": "isolated_user",
                "credentials": [],
                "absence_probe": probe_empty,
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-passwordless-sudo",
                "surface": "confinement",
                "env_id": "env-case-h",
                "env_posture": "shared_user_passwordless_sudo",
                "credentials": [c_ok],
                "policy": pol,
                "declared_label": "sandboxed",
            },
        ],
    }
