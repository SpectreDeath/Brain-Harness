"""Synthetic generic-label fixture generator for Strata #4 regime-conditional defaults registry."""

from __future__ import annotations

from typing import Any

from _compose import regime_defaults as rd

AS_OF_UTC = "2026-12-26T12:00:00Z"
FRESH_TS = "2026-12-26T11:30:00Z"

REGIME_A = {
    "hardware_class": "hw-class-a",
    "model_class": "model-class-1",
    "coverage_class": "cov-offline-fixture",
}
REGIME_B = {
    "hardware_class": "hw-class-b",
    "model_class": "model-class-1",
    "coverage_class": "cov-offline-fixture",
}
REGIME_UNKNOWN = {
    "hardware_class": "hw-class-c",
    "model_class": "model-class-1",
    "coverage_class": "cov-offline-fixture",
}


def make_regime_defaults_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering all required Strata #4 Item 2 scenarios."""
    residency_entries = [
        rd.build_registry_entry(
            entry_id="ent-residency-regime-a",
            default_name="residency.adaptation_mode",
            value="on",
            conservative_value="off",
            regime=REGIME_A,
            measured_delta=0.11,
            delta_interval={"lower": 0.05, "upper": 0.17, "confidence_level": 0.95},
            sample_size=16,
            denominator=16,
            cells=[
                {"cell_id": "cell-subject-a-1", "delta": 0.15, "sample_size": 8, "outcome": "win"},
                {"cell_id": "cell-subject-a-2", "delta": 0.09, "sample_size": 6, "outcome": "win"},
                {"cell_id": "cell-subject-a-3", "delta": -0.02, "sample_size": 2, "outcome": "loss", "note": "tail-workload"},
            ],
            recorded_at_utc=FRESH_TS,
            source_surface="residency_adaptation",
            fleet_id="fleet-gov-1",
        ),
        rd.build_registry_entry(
            entry_id="ent-residency-regime-b",
            default_name="residency.adaptation_mode",
            value="on",
            conservative_value="off",
            regime=REGIME_B,
            measured_delta=-0.13,
            delta_interval={"lower": -0.20, "upper": -0.06, "confidence_level": 0.95},
            sample_size=18,
            denominator=18,
            cells=[
                {"cell_id": "cell-subject-b-1", "delta": -0.19, "sample_size": 10, "outcome": "loss"},
                {"cell_id": "cell-subject-b-2", "delta": -0.08, "sample_size": 6, "outcome": "loss"},
                {"cell_id": "cell-subject-b-3", "delta": 0.01, "sample_size": 2, "outcome": "win"},
            ],
            recorded_at_utc=FRESH_TS,
            source_surface="residency_adaptation",
            fleet_id="fleet-gov-1",
        ),
    ]

    shield_ttl_entries = [
        rd.build_registry_entry(
            entry_id="ent-shield-ttl-regime-a",
            default_name="injection_shield.freshness_ttl_seconds",
            value=1800,
            conservative_value=3600,
            regime=REGIME_A,
            measured_delta=0.09,
            delta_interval={"lower": 0.03, "upper": 0.15, "confidence_level": 0.95},
            sample_size=14,
            denominator=14,
            cells=[
                {"cell_id": "cell-ttl-a-1", "delta": 0.11, "sample_size": 10, "outcome": "win"},
                {"cell_id": "cell-ttl-a-2", "delta": 0.04, "sample_size": 4, "outcome": "win"},
            ],
            recorded_at_utc=FRESH_TS,
            source_surface="injection_shield_ttl",
            fleet_id="fleet-gov-1",
        ),
        rd.build_registry_entry(
            entry_id="ent-shield-ttl-regime-b-harmful",
            default_name="injection_shield.freshness_ttl_seconds",
            value=14400,
            conservative_value=3600,
            regime=REGIME_B,
            measured_delta=-0.14,
            delta_interval={"lower": -0.22, "upper": -0.06, "confidence_level": 0.95},
            sample_size=15,
            denominator=15,
            cells=[
                {"cell_id": "cell-ttl-b-1", "delta": -0.16, "sample_size": 12, "outcome": "loss"},
                {"cell_id": "cell-ttl-b-2", "delta": -0.06, "sample_size": 3, "outcome": "loss"},
            ],
            recorded_at_utc=FRESH_TS,
            source_surface="injection_shield_ttl",
            fleet_id="fleet-gov-1",
        ),
    ]

    unmeasured_entry = rd.build_registry_entry(
        entry_id="ent-shield-ttl-unmeasured",
        default_name="injection_shield.freshness_ttl_seconds",
        value=900,
        conservative_value=3600,
        regime=REGIME_A,
        measured_delta=0.12,
        delta_interval=None,
        sample_size=None,
        denominator=None,
        recorded_at_utc=FRESH_TS,
        declared_label="measured",
        source_surface="injection_shield_ttl",
        fleet_id="fleet-gov-1",
    )

    return {
        "schema": "gov_core.regime_defaults_manifest/1",
        "case_id": "Case-RegimeDefaults-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for regime-conditional defaults registry with regression attachment (Strata #4).",
        "cases": [
            {
                "case_id": "case-a-regime-a-default-on",
                "surface": "residency_adaptation",
                "entries": residency_entries,
                "target_default": "residency.adaptation_mode",
                "target_regime": REGIME_A,
                "conservative_fallback": "off",
            },
            {
                "case_id": "case-b-regime-b-harmful-off",
                "surface": "residency_adaptation",
                "entries": residency_entries,
                "target_default": "residency.adaptation_mode",
                "target_regime": REGIME_B,
                "conservative_fallback": "off",
            },
            {
                "case_id": "case-c-unknown-regime-conservative",
                "surface": "injection_shield_ttl",
                "entries": shield_ttl_entries,
                "target_default": "injection_shield.freshness_ttl_seconds",
                "target_regime": REGIME_UNKNOWN,
                "conservative_fallback": 3600,
            },
            {
                "case_id": "case-d-evidence-free-flip-refused",
                "surface": "residency_adaptation",
                "entries": residency_entries,
                "flip_requests": [
                    {
                        "schema": rd.FLIP_REQUEST_SCHEMA,
                        "flip_id": "flip-folklore-subject-1",
                        "default_name": "residency.adaptation_mode",
                        "proposed_value": "on",
                        "regime": REGIME_B,
                        "override_reason": "folklore-manual-flip",
                        "declared_label": "verified",
                    }
                ],
            },
            {
                "case_id": "case-e-shield-ttl-regime-a-measured",
                "surface": "injection_shield_ttl",
                "entries": shield_ttl_entries,
                "target_default": "injection_shield.freshness_ttl_seconds",
                "target_regime": REGIME_A,
                "conservative_fallback": 3600,
            },
            {
                "case_id": "case-f-unmeasured-label-contradicts-shape",
                "surface": "injection_shield_ttl",
                "entries": [unmeasured_entry],
                "target_default": "injection_shield.freshness_ttl_seconds",
                "target_regime": REGIME_A,
                "conservative_fallback": 3600,
                "declared_label": "measured",
            },
        ],
    }
