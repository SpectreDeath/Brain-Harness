"""Synthetic generic-label fixture generator for Skills2 #1 anti-rationalization ledger surface."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import anti_rationalization_ledger as arl

AS_OF_UTC = "2026-12-28T15:00:00Z"
T_REC = "2026-12-28T14:30:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"arl:{tag}".encode("utf-8")).hexdigest()


def _make_registry(recorded_at: str = T_REC) -> list[dict[str, Any]]:
    return [
        arl.build_excuse_registry_entry(
            entry_id="reg-1",
            skill_id="skill-alpha",
            step_id="step-verify",
            excuse_class="excuse_environment_unavailable",
            rebuttal_requirement="Provide offline fixture digest proving fallback verification plus explicit residual risk.",
            required_evidence_kinds=["artifact_digest"],
            requires_evidence_digest=True,
            red_flag_patterns=["no need to check"],
            recorded_at_utc=recorded_at,
        )
    ]


def _make_case(
    *,
    run_id: str,
    surface: str,
    pol: dict[str, Any],
    step2_status: str = "completed",
    declared_total_required_steps: int | None = 2,
    declared_scope: str | None = "all_steps",
    claim_kwargs: dict[str, Any] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    steps = [
        arl.build_required_step_record(
            step_record_id=f"sr-1-{run_id}",
            run_id=run_id,
            skill_id="skill-alpha",
            step_id="step-spec",
            required=True,
            status="completed",
            evidence_digest=_dig(f"{run_id}:spec"),
            recorded_at_utc=T_REC,
        ),
        arl.build_required_step_record(
            step_record_id=f"sr-2-{run_id}",
            run_id=run_id,
            skill_id="skill-alpha",
            step_id="step-verify",
            required=True,
            status=step2_status,
            evidence_digest=_dig(f"{run_id}:verify") if step2_status == "completed" else None,
            recorded_at_utc=T_REC,
        ),
    ]
    claims: list[dict[str, Any]] = []
    if claim_kwargs is not None:
        claims.append(
            arl.build_skip_claim_record(
                claim_id=f"sc-1-{run_id}",
                run_id=run_id,
                skill_id="skill-alpha",
                step_id="step-verify",
                recorded_at_utc=T_REC,
                **claim_kwargs,
            )
        )
    return {
        "run_id": run_id,
        "surface": surface,
        "excuse_registry": _make_registry(),
        "required_steps": steps,
        "skip_claims": claims,
        "declared_total_required_steps": declared_total_required_steps,
        "declared_scope": declared_scope,
        "declared_label": declared_label,
        "policy": pol,
    }


def make_anti_rationalization_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete_verified, partial_declared_skips, unknown_incomplete, and blocked_rationalization."""
    pol = arl.validate_policy(None)
    return {
        "schema": "portal_core.anti_rationalization_ledger_manifest/1",
        "case_id": "Case-AntiRationalizationLedger-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #1 anti-rationalization ledger across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            _make_case(
                run_id="run-a-complete-verified",
                surface="portal_hub",
                pol=pol,
            ),
            _make_case(
                run_id="run-b-partial-declared-skip",
                surface="model_gateway",
                pol=pol,
                step2_status="skipped",
                claim_kwargs={
                    "excuse_class": "excuse_environment_unavailable",
                    "excuse_text": "Target sandbox runtime offline during batch verification window.",
                    "rebuttal_evidence": "Executed offline fixture replay matching schema contract digest.",
                    "rebuttal_evidence_digest": _dig("run-b:fallback"),
                    "evidence_kind": "artifact_digest",
                    "residual_risk": "Live endpoint timeout behavior remains unverified until staged run.",
                    "waiver_claimed": False,
                },
            ),
            _make_case(
                run_id="run-c-partial-declared-skip-with-waiver",
                surface="portal_hub",
                pol=pol,
                step2_status="skipped",
                declared_label="waived",
                claim_kwargs={
                    "excuse_class": "excuse_environment_unavailable",
                    "excuse_text": "Target sandbox runtime offline while host restarts during batch window.",
                    "rebuttal_evidence": "Executed offline fixture replay matching schema contract digest.",
                    "rebuttal_evidence_digest": _dig("run-c:fallback"),
                    "evidence_kind": "artifact_digest",
                    "residual_risk": "Live endpoint timeout behavior remains unverified until staged run.",
                    "waiver_claimed": True,
                    "waiver_ref": "waiver-ref-c1",
                },
            ),
            _make_case(
                run_id="run-d-unknown-unlisted-excuse",
                surface="model_gateway",
                pol=pol,
                step2_status="skipped",
                claim_kwargs={
                    "excuse_class": "excuse_unlisted_magic",
                    "excuse_text": "Claimed an excuse class absent from the skill registry.",
                    "rebuttal_evidence": "Executed offline fixture replay matching schema contract digest.",
                    "rebuttal_evidence_digest": _dig("run-d:fallback"),
                    "evidence_kind": "artifact_digest",
                    "residual_risk": "Live endpoint timeout behavior remains unverified until staged run.",
                    "waiver_claimed": False,
                },
            ),
            _make_case(
                run_id="run-e-blocked-excuse-only-skip",
                surface="policy_compile",
                pol=pol,
                step2_status="skipped",
                claim_kwargs={
                    "excuse_class": "excuse_environment_unavailable",
                    "excuse_text": "Target sandbox runtime offline during batch verification window.",
                    "rebuttal_evidence": "TODO",
                    "rebuttal_evidence_digest": _dig("run-e:fallback"),
                    "evidence_kind": "artifact_digest",
                    "residual_risk": "Live endpoint timeout behavior remains unverified until staged run.",
                    "waiver_claimed": False,
                },
            ),
            _make_case(
                run_id="run-f-blocked-red-flag-in-rebuttal",
                surface="policy_compile",
                pol=pol,
                step2_status="skipped",
                claim_kwargs={
                    "excuse_class": "excuse_environment_unavailable",
                    "excuse_text": "Target sandbox runtime offline during batch verification window.",
                    "rebuttal_evidence": "This path is already covered elsewhere so it is probably fine.",
                    "rebuttal_evidence_digest": _dig("run-f:fallback"),
                    "evidence_kind": "artifact_digest",
                    "residual_risk": "Live endpoint timeout behavior remains unverified until staged run.",
                    "waiver_claimed": False,
                },
            ),
            _make_case(
                run_id="run-g-blocked-unknown-excuse-waiver",
                surface="policy_compile",
                pol=pol,
                step2_status="skipped",
                claim_kwargs={
                    "excuse_class": "excuse_unlisted_magic",
                    "excuse_text": "Claimed waiver over an unlisted excuse class.",
                    "rebuttal_evidence": "Executed offline fixture replay matching schema contract digest.",
                    "rebuttal_evidence_digest": _dig("run-g:fallback"),
                    "evidence_kind": "artifact_digest",
                    "residual_risk": "Live endpoint timeout behavior remains unverified until staged run.",
                    "waiver_claimed": True,
                    "waiver_ref": "waiver-ref-g1",
                },
            ),
            _make_case(
                run_id="run-h-blocked-subset-presented-whole",
                surface="policy_compile",
                pol=pol,
                declared_total_required_steps=3,
                declared_scope="fleetwide",
            ),
            _make_case(
                run_id="run-i-blocked-red-flag-in-excuse",
                surface="policy_compile",
                pol=pol,
                step2_status="skipped",
                claim_kwargs={
                    "excuse_class": "excuse_environment_unavailable",
                    "excuse_text": "Wanted to skipfornow as a followup while host restarts.",
                    "rebuttal_evidence": "Executed offline fixture replay matching schema contract digest.",
                    "rebuttal_evidence_digest": _dig("run-i:fallback"),
                    "evidence_kind": "artifact_digest",
                    "residual_risk": "Live endpoint timeout behavior remains unverified until staged run.",
                    "waiver_claimed": False,
                },
            ),
        ],
    }
