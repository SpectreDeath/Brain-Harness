"""Synthetic generic-label fixture generator for Strata #8 declared degradation mode."""

from __future__ import annotations

from typing import Any

from _compose import degradation_mode as dm

AS_OF_UTC = "2026-12-27T12:00:00Z"
RECORDED_UTC = "2026-12-27T11:30:00Z"
DECLARED_UTC = "2026-12-27T11:25:00Z"
POST_HOC_UTC = "2026-12-27T11:45:00Z"


def make_degradation_mode_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering all required Strata #8 Item 2 scenarios."""
    base_min_shape = {
        "loop_count": 6,
        "context_tokens": 32_000,
        "verification_tier": "strict",
        "routed_experts": 8,
        "draft_budget": 4,
        "tool_surface": 10,
    }
    strict_contract = dm.build_contract_shape(
        contract_id="contract-case-a-strict",
        min_shape=base_min_shape,
        capability_id="cap-case-a",
    )
    allowed_faster_contract = dm.build_contract_shape(
        contract_id="contract-case-b-allow-faster",
        min_shape=base_min_shape,
        capability_id="cap-case-b",
        allow_degraded_modes={
            "allowed_modes": ["faster"],
            "allowed_reductions": ["loop_count", "routed_experts"],
            "require_declaration": True,
        },
    )
    residency_var = dm.build_variance_source(
        source_id="var-residency-1",
        kind="residency",
        description="Dynamic residency eviction across active model slots",
        disclosed_at_utc=DECLARED_UTC,
        impact_bound={"status": "interval", "lower": 0.01, "upper": 0.03, "metric": "latency_jitter", "unit": "fraction"},
    )

    return {
        "schema": "gov_core.degradation_mode_manifest/1",
        "case_id": "Case-DegradationMode-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for declared degradation mode & variance disclosure (Strata #8).",
        "cases": [
            {
                "run_id": "run-a-full-clean",
                "surface": "gateway_decision",
                "capability_id": "cap-case-a",
                "contract": strict_contract,
                "receipt": dm.build_run_receipt(
                    run_id="run-a-full-clean",
                    surface="gateway_decision",
                    fleet_id="fleet-gov-1",
                    capability_id="cap-case-a",
                    mode_label="full",
                    observed_shape=dict(base_min_shape),
                    observed_variance_kinds=[],
                    recorded_variance_sources=[],
                    degradation_declaration=None,
                    recorded_at_utc=RECORDED_UTC,
                ),
            },
            {
                "run_id": "run-b-declared-faster",
                "surface": "gateway_decision",
                "capability_id": "cap-case-a",
                "contract": strict_contract,
                "receipt": dm.build_run_receipt(
                    run_id="run-b-declared-faster",
                    surface="gateway_decision",
                    fleet_id="fleet-gov-1",
                    capability_id="cap-case-a",
                    mode_label="faster",
                    observed_shape=dict(base_min_shape, loop_count=3, routed_experts=4),
                    observed_variance_kinds=["residency"],
                    recorded_variance_sources=[residency_var],
                    degradation_declaration=dm.build_degradation_declaration(
                        run_id="run-b-declared-faster",
                        mode_name="faster",
                        what_reduced=["loop_count", "routed_experts"],
                        expected_quality_cost={
                            "status": "interval",
                            "lower": 0.02,
                            "upper": 0.08,
                            "metric": "pass_rate_drop",
                            "unit": "fraction",
                        },
                        selector="policy-budget-guard-v1",
                        selector_kind="policy",
                        declared_at_utc=DECLARED_UTC,
                        notes="Budget-selected faster mode with disclosed residency variance.",
                    ),
                    recorded_at_utc=RECORDED_UTC,
                ),
            },
            {
                "run_id": "run-c-undeclared-reduction",
                "surface": "evidence_packet",
                "capability_id": "cap-case-a",
                "contract": strict_contract,
                "receipt": dm.build_run_receipt(
                    run_id="run-c-undeclared-reduction",
                    surface="evidence_packet",
                    fleet_id="fleet-gov-1",
                    capability_id="cap-case-a",
                    mode_label="full",
                    declared_label="clean",
                    observed_shape=dict(base_min_shape, loop_count=2, verification_tier="minimal"),
                    observed_variance_kinds=[],
                    recorded_variance_sources=[],
                    degradation_declaration=None,
                    recorded_at_utc=RECORDED_UTC,
                ),
            },
            {
                "run_id": "run-d-degraded-blocked-full-contract",
                "surface": "capability_scorecard",
                "capability_id": "cap-case-b",
                "contract": allowed_faster_contract,
                "receipt": dm.build_run_receipt(
                    run_id="run-d-degraded-blocked-full-contract",
                    surface="capability_scorecard",
                    fleet_id="fleet-gov-1",
                    capability_id="cap-case-b",
                    mode_label="faster",
                    declared_label="verified",
                    observed_shape=dict(base_min_shape, loop_count=4, routed_experts=4),
                    observed_variance_kinds=[],
                    recorded_variance_sources=[],
                    degradation_declaration=dm.build_degradation_declaration(
                        run_id="run-d-degraded-blocked-full-contract",
                        mode_name="faster",
                        what_reduced=["loop_count", "routed_experts"],
                        expected_quality_cost="unknown",
                        selector="operator-case-b",
                        selector_kind="operator",
                        declared_at_utc=DECLARED_UTC,
                        notes="Allowance permits degraded mode but never satisfies full contract.",
                    ),
                    recorded_at_utc=RECORDED_UTC,
                ),
            },
            {
                "run_id": "run-e-unrecorded-variance-blocked",
                "surface": "evidence_packet",
                "capability_id": "cap-case-a",
                "contract": strict_contract,
                "receipt": dm.build_run_receipt(
                    run_id="run-e-unrecorded-variance-blocked",
                    surface="evidence_packet",
                    fleet_id="fleet-gov-1",
                    capability_id="cap-case-a",
                    mode_label="full",
                    declared_label="reproducible",
                    observed_shape=dict(base_min_shape),
                    observed_variance_kinds=["draft_acceptance"],
                    recorded_variance_sources=[],
                    degradation_declaration=None,
                    recorded_at_utc=RECORDED_UTC,
                ),
            },
            {
                "run_id": "run-f-post-hoc-declaration-blocked",
                "surface": "capability_scorecard",
                "capability_id": "cap-case-a",
                "contract": strict_contract,
                "receipt": dm.build_run_receipt(
                    run_id="run-f-post-hoc-declaration-blocked",
                    surface="capability_scorecard",
                    fleet_id="fleet-gov-1",
                    capability_id="cap-case-a",
                    mode_label="standard",
                    declared_label="safe",
                    observed_shape=dict(base_min_shape, context_tokens=8_000),
                    observed_variance_kinds=[],
                    recorded_variance_sources=[],
                    degradation_declaration=dm.build_degradation_declaration(
                        run_id="run-f-post-hoc-declaration-blocked",
                        mode_name="faster",
                        what_reduced=["context_tokens"],
                        expected_quality_cost={
                            "status": "interval",
                            "lower": 0.05,
                            "upper": 0.15,
                            "metric": "recall_drop",
                            "unit": "fraction",
                        },
                        selector="budget-posthoc",
                        selector_kind="budget",
                        declared_at_utc=POST_HOC_UTC,
                        notes="Post-hoc declaration stamped after receipt must fail closed.",
                    ),
                    recorded_at_utc=RECORDED_UTC,
                ),
            },
        ],
    }
