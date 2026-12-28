"""Synthetic generic-label fixture generator for Medallion #7 metric caveat semantics surface."""

from __future__ import annotations

from typing import Any

from _compose import metric_caveat_semantics as mcs

AS_OF_UTC = "2026-12-28T14:40:00Z"
T0 = "2026-12-28T13:00:00Z"
T1 = "2026-12-28T13:05:00Z"
T2 = "2026-12-28T13:10:00Z"
W_START = "2026-01-01T00:00:00Z"
W_END = "2026-12-31T23:59:59Z"
W_OBS_S = "2026-06-01T00:00:00Z"
W_OBS_E = "2026-06-30T23:59:59Z"
W_OUT_S = "2025-01-01T00:00:00Z"
W_OUT_E = "2025-06-01T00:00:00Z"


def make_metric_caveat_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering caveated verified, honest nulling, partial, unknown, and blocked cases."""
    pol = mcs.validate_policy(None)
    def_a = mcs.build_definition_record(
        definition_id="def-a1", metric_name="reliability_pct", formula_spec="known_completed / total_events",
        grain="subject_season", numerator_label="completed_events", denominator_label="total_events",
        regime_id="regime-modern", valid_from_utc=W_START, valid_to_utc=W_END,
        max_unknown_share_bps=2_000, required_caveat_ids=("cav-a1",), recorded_at_utc=T0,
    )
    cav_a = mcs.build_caveat_record(
        caveat_id="cav-a1", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern",
        caveat_kind="unknown_cause_nulling",
        caveat_text="Null when unknown cause share exceeds 20 percent of total events.",
        severity="mandatory", recorded_at_utc=T1,
    )
    def_a2 = mcs.build_definition_record(
        definition_id="def-a2", metric_name="reliability_pct", formula_spec="known_completed / started_events",
        grain="subject_season", numerator_label="completed_events", denominator_label="started_events",
        regime_id="regime-modern", valid_from_utc=W_START, valid_to_utc=W_END,
        max_unknown_share_bps=2_000, required_caveat_ids=("cav-a2",), recorded_at_utc=T0,
    )
    cav_a2 = mcs.build_caveat_record(
        caveat_id="cav-a2", metric_name="reliability_pct", definition_id="def-a2",
        definition_digest=def_a2["definition_digest"], regime_id="regime-modern",
        caveat_kind="definition_scope",
        caveat_text="Alternative denominator counts started events rather than scheduled events.",
        severity="mandatory", recorded_at_utc=T1,
    )

    obs_keep = mcs.build_observation_record(
        observation_id="obs-a-keep", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OBS_S, observed_window_end_utc=W_OBS_E,
        value_present=True, raw_value=8000, value_scale=100, value_unit="pct",
        known_count=80, unknown_cause_count=20, denominator_count=100,
        claimed_unknown_share_bps=2_000, caveat_ids=("cav-a1",), declared_total_rows=100,
        declared_scope="all_rows", recorded_at_utc=T2,
    )
    obs_null = mcs.build_observation_record(
        observation_id="obs-b-null", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OBS_S, observed_window_end_utc=W_OBS_E,
        value_present=True, raw_value=7500, value_scale=100, value_unit="pct",
        known_count=75, unknown_cause_count=25, denominator_count=100,
        claimed_unknown_share_bps=2_500, caveat_ids=("cav-a1",), declared_total_rows=100,
        declared_scope="all_rows", recorded_at_utc=T2,
    )
    obs_out = mcs.build_observation_record(
        observation_id="obs-c-out", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OUT_S, observed_window_end_utc=W_OUT_E,
        value_present=True, raw_value=9000, value_scale=100, value_unit="pct",
        known_count=90, unknown_cause_count=10, denominator_count=100,
        claimed_unknown_share_bps=1_000, caveat_ids=("cav-a1",), declared_total_rows=100,
        recorded_at_utc=T2,
    )
    obs_noden = mcs.build_observation_record(
        observation_id="obs-d-noden", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OBS_S, observed_window_end_utc=W_OBS_E,
        value_present=True, raw_value=9000, value_scale=100, value_unit="pct",
        known_count=None, unknown_cause_count=None, denominator_count=None,
        claimed_unknown_share_bps=None, caveat_ids=("cav-a1",), recorded_at_utc=T2,
    )
    obs_strip = mcs.build_observation_record(
        observation_id="obs-e-strip", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OBS_S, observed_window_end_utc=W_OBS_E,
        value_present=True, raw_value=9000, value_scale=100, value_unit="pct",
        known_count=90, unknown_cause_count=10, denominator_count=100,
        claimed_unknown_share_bps=1_000, caveat_ids=(), caveat_stripped=True,
        declared_total_rows=100, recorded_at_utc=T2,
    )
    obs_excl = mcs.build_observation_record(
        observation_id="obs-f-excl", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OBS_S, observed_window_end_utc=W_OBS_E,
        value_present=True, raw_value=10000, value_scale=100, value_unit="pct",
        known_count=80, unknown_cause_count=20, denominator_count=80,
        claimed_unknown_share_bps=0, caveat_ids=("cav-a1",), declared_total_rows=80,
        recorded_at_utc=T2,
    )
    obs_sub = mcs.build_observation_record(
        observation_id="obs-g-sub", metric_name="reliability_pct", definition_id="def-a1",
        definition_digest=def_a["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OBS_S, observed_window_end_utc=W_OBS_E,
        value_present=True, raw_value=6000, value_scale=100, value_unit="pct",
        known_count=60, unknown_cause_count=40, denominator_count=100,
        claimed_unknown_share_bps=4_000, computed_over_known_only=True,
        caveat_ids=("cav-a1",), declared_total_rows=100, recorded_at_utc=T2,
    )
    obs_v2 = mcs.build_observation_record(
        observation_id="obs-h-v2", metric_name="reliability_pct", definition_id="def-a2",
        definition_digest=def_a2["definition_digest"], regime_id="regime-modern", grain="subject_season",
        observed_window_start_utc=W_OBS_S, observed_window_end_utc=W_OBS_E,
        value_present=True, raw_value=9000, value_scale=100, value_unit="pct",
        known_count=90, unknown_cause_count=10, denominator_count=100,
        claimed_unknown_share_bps=1_000, caveat_ids=("cav-a2",), declared_total_rows=100,
        recorded_at_utc=T2,
    )
    agg_drift = mcs.build_aggregate_record(
        aggregate_id="agg-drift", metric_name="reliability_pct",
        observation_ids=["obs-a-keep", "obs-h-v2"], declared_total_observations=2,
        recorded_at_utc=T2,
    )

    return {
        "schema": "portal_core.metric_caveat_semantics_manifest/1",
        "case_id": "Case-MetricCaveatSemantics-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #7 metric caveat semantics across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": "run-a-verified-caveated-at-floor",
                "surface": "portal_hub",
                "definitions": [def_a],
                "caveats": [cav_a],
                "observations": [obs_keep],
                "policy": pol,
                "declared_scope": "catalog",
                "declared_total_metrics": 1,
            },
            {
                "run_id": "run-b-honest-unknown-cause-nulled",
                "surface": "model_gateway",
                "definitions": [def_a],
                "caveats": [cav_a],
                "observations": [obs_null],
                "policy": pol,
            },
            {
                "run_id": "run-c-partial-regime-mismatch",
                "surface": "portal_hub",
                "definitions": [def_a],
                "caveats": [cav_a],
                "observations": [obs_out],
                "policy": pol,
            },
            {
                "run_id": "run-d-unknown-missing-denominator",
                "surface": "model_gateway",
                "definitions": [def_a],
                "caveats": [cav_a],
                "observations": [obs_noden],
                "policy": pol,
            },
            {
                "run_id": "run-e-blocked-caveat-stripped",
                "surface": "policy_compile",
                "definitions": [def_a],
                "caveats": [cav_a],
                "observations": [obs_strip],
                "policy": pol,
            },
            {
                "run_id": "run-f-blocked-unknown-excluded-from-denom",
                "surface": "policy_compile",
                "definitions": [def_a],
                "caveats": [cav_a],
                "observations": [obs_excl],
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-known-subset-presented-whole",
                "surface": "policy_compile",
                "definitions": [def_a],
                "caveats": [cav_a],
                "observations": [obs_sub],
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-definition-drift-merge",
                "surface": "policy_compile",
                "definitions": [def_a, def_a2],
                "caveats": [cav_a, cav_a2],
                "observations": [obs_keep, obs_v2],
                "aggregates": [agg_drift],
                "policy": pol,
            },
        ],
    }
