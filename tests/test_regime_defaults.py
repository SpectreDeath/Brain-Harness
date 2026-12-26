"""Core unit tests & full negative-test matrix for Strata #4 regime-conditional defaults registry."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import regime_defaults as rd  # noqa: E402

AS_OF = "2026-12-26T12:00:00Z"
FRESH_TS = "2026-12-26T11:30:00Z"
NEWER_TS = "2026-12-26T11:55:00Z"
STALE_TS = "2026-01-01T00:00:00Z"
FUTURE_TS = "2026-12-27T12:00:00Z"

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


def _cells_positive() -> list[dict]:
    return [
        {"cell_id": "cell-a-1", "delta": 0.14, "sample_size": 8, "outcome": "win"},
        {"cell_id": "cell-a-2", "delta": 0.08, "sample_size": 6, "outcome": "win"},
        {"cell_id": "cell-a-3", "delta": -0.01, "sample_size": 2, "outcome": "loss", "note": "tail-case"},
    ]


def _cells_harmful() -> list[dict]:
    return [
        {"cell_id": "cell-b-1", "delta": -0.18, "sample_size": 10, "outcome": "loss"},
        {"cell_id": "cell-b-2", "delta": -0.07, "sample_size": 6, "outcome": "loss"},
        {"cell_id": "cell-b-3", "delta": 0.01, "sample_size": 2, "outcome": "win"},
    ]


def _entry_a(**overrides) -> dict:
    kw = dict(
        entry_id="ent-residency-a",
        default_name="residency.adaptation_mode",
        value="on",
        conservative_value="off",
        regime=REGIME_A,
        measured_delta=0.10,
        delta_interval={"lower": 0.04, "upper": 0.16, "confidence_level": 0.95},
        sample_size=16,
        denominator=16,
        cells=_cells_positive(),
        recorded_at_utc=FRESH_TS,
        source_surface="residency_adaptation",
        fleet_id="fleet-gov-1",
    )
    kw.update(overrides)
    return rd.build_registry_entry(**kw)


def _entry_b_harmful(**overrides) -> dict:
    kw = dict(
        entry_id="ent-residency-b",
        default_name="residency.adaptation_mode",
        value="on",
        conservative_value="off",
        regime=REGIME_B,
        measured_delta=-0.12,
        delta_interval={"lower": -0.19, "upper": -0.05, "confidence_level": 0.95},
        sample_size=18,
        denominator=18,
        cells=_cells_harmful(),
        recorded_at_utc=FRESH_TS,
        source_surface="residency_adaptation",
        fleet_id="fleet-gov-1",
    )
    kw.update(overrides)
    return rd.build_registry_entry(**kw)


# ---------------------------------------------------------------------------
# 1. Core regime resolution, regression attachment, and flip gating
# ---------------------------------------------------------------------------


def test_exact_regime_match_vs_harmful_off_vs_unknown_conservative() -> None:
    entries = [_entry_a(), _entry_b_harmful()]

    # Regime A: exact match, measured above floors -> default ON, losing cell retained.
    rep_a = rd.evaluate_regime_defaults(
        case_id="case-regime-a",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=entries,
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
        conservative_fallback="off",
    )
    assert rep_a["verdict"] == "measured_applied"
    assert rep_a["resolution"]["regime_status"] == "exact_match"
    assert rep_a["resolution"]["resolved_value"] == "on"
    assert rep_a["resolution"]["conservative_fallback_used"] is False
    assert rep_a["resolution"]["nearest_regime_used"] is False
    assert rep_a["resolution"]["regression_attached"] is False
    assert len(rep_a["resolution"]["losing_cells"]) == 1
    assert rep_a["absence_claimable"] is False

    # Regime B: harmful in regime -> forced OFF (conservative), regression attached, losing cells retained!
    rep_b = rd.evaluate_regime_defaults(
        case_id="case-regime-b",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=entries,
        target_default="residency.adaptation_mode",
        target_regime=REGIME_B,
        conservative_fallback="off",
    )
    assert rep_b["verdict"] == "harmful_disabled"
    assert rep_b["resolution"]["regime_status"] == "exact_match_harmful"
    assert rep_b["resolution"]["resolved_value"] == "off"
    assert rep_b["resolution"]["conservative_fallback_used"] is True
    assert rep_b["resolution"]["regression_attached"] is True
    assert rep_b["resolution"]["measured_delta"] == -0.12
    assert len(rep_b["resolution"]["losing_cells"]) == 2
    assert rep_b["absence_claimable"] is False

    # Unknown regime C: NEVER nearest-regime silently -> conservative fallback + regime_status='unknown'.
    rep_u = rd.evaluate_regime_defaults(
        case_id="case-regime-unknown",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=entries,
        target_default="residency.adaptation_mode",
        target_regime=REGIME_UNKNOWN,
        conservative_fallback="off",
    )
    assert rep_u["verdict"] == "unknown"
    assert rep_u["resolution"]["regime_status"] == "unknown"
    assert rep_u["resolution"]["resolved_value"] == "off"
    assert rep_u["resolution"]["conservative_fallback_used"] is True
    assert rep_u["resolution"]["nearest_regime_used"] is False
    assert rep_u["absence_claimable"] is False


def test_flip_gating_evidence_required_vs_folklore_refused_vs_unmeasured_override() -> None:
    entries = [_entry_b_harmful()]

    # Folklore / manual flip without evidence -> refused by default.
    rep_refused = rd.evaluate_regime_defaults(
        case_id="case-flip-folklore",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=entries,
        flip_requests=[
            {
                "flip_id": "flip-folklore-1",
                "default_name": "residency.adaptation_mode",
                "proposed_value": "on",
                "regime": REGIME_B,
                "override_reason": "folklore-intuition",
                "declared_label": "verified",
            }
        ],
    )
    assert rep_refused["verdict"] == "refused"
    fr0 = rep_refused["flip_results"][0]
    assert fr0["flip_verdict"] == "refused_no_evidence"
    assert fr0["flipped"] is False
    assert fr0["measured"] is False
    assert rep_refused["label_contradicts_shape"] is True
    assert rep_refused["absence_claimable"] is False

    # Explicit unmeasured override recorded as such, never labelled measured/flipped!
    rep_ov = rd.evaluate_regime_defaults(
        case_id="case-flip-override",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=entries,
        flip_requests=[
            {
                "flip_id": "flip-ov-1",
                "default_name": "residency.adaptation_mode",
                "proposed_value": "on",
                "regime": REGIME_B,
                "override_reason": "operator-emergency-test",
                "record_as_unmeasured_override": True,
                "declared_label": "measured",
            }
        ],
    )
    assert rep_ov["verdict"] == "partial"
    fr1 = rep_ov["flip_results"][0]
    assert fr1["flip_verdict"] == "recorded_unmeasured_override"
    assert fr1["flipped"] is False
    assert fr1["measured"] is False
    assert fr1["unmeasured_override"] is True
    assert rep_ov["label_contradicts_shape"] is True

    # Valid new evidence strictly after prior entry -> flip approved.
    good_ev = rd.build_evidence_record(
        evidence_id="ev-b-new-1",
        default_name="residency.adaptation_mode",
        proposed_value="on",
        regime=REGIME_B,
        measured_delta=0.11,
        delta_interval={"lower": 0.05, "upper": 0.17, "confidence_level": 0.95},
        sample_size=16,
        denominator=16,
        cells=_cells_positive(),
        recorded_at_utc=NEWER_TS,
        source_surface="residency_adaptation",
        fleet_id="fleet-gov-1",
    )
    rep_ok = rd.evaluate_regime_defaults(
        case_id="case-flip-approved",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=entries,
        flip_requests=[
            {
                "flip_id": "flip-good-1",
                "default_name": "residency.adaptation_mode",
                "proposed_value": "on",
                "regime": REGIME_B,
                "evidence_record": good_ev,
            }
        ],
    )
    assert rep_ok["verdict"] == "measured_applied"
    assert rep_ok["flip_results"][0]["flip_verdict"] == "flipped_with_evidence"
    assert rep_ok["flip_results"][0]["flipped"] is True
    assert rep_ok["flip_results"][0]["measured"] is True
    assert rep_ok["flip_results"][0]["losing_cell_count"] == 1


# ---------------------------------------------------------------------------
# 2. Missing / empty / null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_inputs_never_fabricate_pass() -> None:
    rep_empty = rd.evaluate_regime_defaults()
    assert rep_empty["verdict"] == "incomplete"
    assert rep_empty["absence_claimable"] is False

    rep_no_entries = rd.evaluate_regime_defaults(
        case_id="case-no-ent",
        as_of_utc=AS_OF,
        entries=[],
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
        conservative_fallback="off",
    )
    assert rep_no_entries["verdict"] == "unknown"
    assert rep_no_entries["resolution"]["resolved_value"] == "off"
    assert rep_no_entries["resolution"]["regime_status"] == "unknown"

    rep_null_entries = rd.evaluate_regime_defaults(
        case_id="case-null-ent",
        as_of_utc=AS_OF,
        entries=None,
        target_default="residency.adaptation_mode",
        target_regime=None,
        conservative_fallback="off",
    )
    assert rep_null_entries["verdict"] == "unknown"
    assert rep_null_entries["resolution"]["resolved_value"] == "off"

    # Entry with null denominator/interval reads unmeasured by shape (never measured_applied).
    unm_entry = rd.build_registry_entry(
        entry_id="ent-unm-1",
        default_name="residency.adaptation_mode",
        value="on",
        conservative_value="off",
        regime=REGIME_A,
        measured_delta=0.15,
        delta_interval=None,
        sample_size=None,
        denominator=None,
        recorded_at_utc=FRESH_TS,
        declared_label="measured",
    )
    rep_unm = rd.evaluate_regime_defaults(
        case_id="case-unmeasured-shape",
        as_of_utc=AS_OF,
        entries=[unm_entry],
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
        conservative_fallback="off",
    )
    assert rep_unm["verdict"] == "conservative_unmeasured"
    assert rep_unm["resolution"]["resolved_value"] == "off"
    assert rep_unm["label_contradicts_shape"] is True
    assert any("favourable_label_measured_contradicts_unmeasured" in c for c in rep_unm["contradictions"])


# ---------------------------------------------------------------------------
# 3. Type coercion & bounds
# ---------------------------------------------------------------------------


def test_type_coercion_and_extreme_bounds_blocked() -> None:
    # String-bools, bool-as-int, NaN, Infinity, huge ints, wrong timestamps/ids.
    with pytest.raises(rd.RegimeDefaultsFailure, match="type_error"):
        rd.validate_policy({"require_exact_regime": "true"})
    with pytest.raises(rd.RegimeDefaultsFailure, match="type_error"):
        rd.validate_policy({"allow_harmful_default": "false"})
    with pytest.raises(rd.RegimeDefaultsFailure, match="type_error"):
        rd.validate_policy({"min_cases": True})
    with pytest.raises(rd.RegimeDefaultsFailure, match="type_error"):
        rd.validate_policy({"min_delta_lower_bound": True})
    with pytest.raises(rd.RegimeDefaultsFailure, match="non_finite_number"):
        rd.validate_policy({"min_delta_lower_bound": float("nan")})
    with pytest.raises(rd.RegimeDefaultsFailure, match="non_finite_number"):
        rd.validate_policy({"min_delta_lower_bound": float("inf")})
    with pytest.raises(rd.RegimeDefaultsFailure, match="out_of_bounds"):
        rd.validate_policy({"min_cases": 10**400})
    with pytest.raises(rd.RegimeDefaultsFailure, match="out_of_bounds"):
        rd.validate_policy({"min_cases": 0})
    with pytest.raises(rd.RegimeDefaultsFailure, match="out_of_bounds"):
        rd.validate_policy({"min_delta_lower_bound": -0.05})
    with pytest.raises(rd.RegimeDefaultsFailure, match="invalid_timestamp"):
        rd.evaluate_regime_defaults(case_id="c1", as_of_utc=12345)  # type: ignore[arg-type]
    with pytest.raises(rd.RegimeDefaultsFailure, match="invalid_identifier"):
        rd.evaluate_regime_defaults(case_id=123, as_of_utc=AS_OF)  # type: ignore[arg-type]
    with pytest.raises(rd.RegimeDefaultsFailure, match="non_finite_json"):
        rd.strict_loads('{"x": NaN}')
    with pytest.raises(rd.RegimeDefaultsFailure, match="duplicate_json_key"):
        rd.strict_loads('{"a": 1, "a": 2}')


# ---------------------------------------------------------------------------
# 4. Label trust (shape over label)
# ---------------------------------------------------------------------------


def test_favourable_labels_contradicted_by_shape() -> None:
    for lbl in ("clean", "verified", "full", "latest", "safe", "measured"):
        ent = rd.build_registry_entry(
            entry_id=f"ent-{lbl}",
            default_name="residency.adaptation_mode",
            value="on",
            conservative_value="off",
            regime=REGIME_A,
            measured_delta=0.05,
            delta_interval=None,
            sample_size=None,
            denominator=None,
            recorded_at_utc=FRESH_TS,
            declared_label=lbl,
        )
        rep = rd.evaluate_regime_defaults(
            case_id=f"case-lbl-{lbl}",
            as_of_utc=AS_OF,
            entries=[ent],
            target_default="residency.adaptation_mode",
            target_regime=REGIME_A,
            declared_label=lbl,
        )
        assert rep["verdict"] == "conservative_unmeasured"
        assert rep["label_contradicts_shape"] is True
        assert any(f"favourable_label_{lbl}_contradicts_" in c for c in rep["contradictions"])

    # Subset presented as fleet/whole flagged.
    rep_sub = rd.evaluate_regime_defaults(
        case_id="case-subset-fleet",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=[_entry_a()],
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
        declared_scope="whole_fleet",
    )
    assert rep_sub["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in rep_sub["contradictions"]


# ---------------------------------------------------------------------------
# 5. Forgery, replay, stale, and verification / KG export
# ---------------------------------------------------------------------------


def test_forgery_replay_and_kg_export_verification() -> None:
    entries = [_entry_a(), _entry_b_harmful()]
    src = dict(
        case_id="case-verify-1",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        capability_id="cap-defaults",
        as_of_utc=AS_OF,
        entries=[_entry_a(capability_id="cap-defaults"), _entry_b_harmful(capability_id="cap-defaults")],
        target_default="residency.adaptation_mode",
        target_regime=REGIME_B,
        conservative_fallback="off",
    )
    rep = rd.evaluate_regime_defaults(**src)
    assert rep["verdict"] == "harmful_disabled"

    # Full source verification passes.
    v = rd.verify_evaluation_receipt(rep, **src)
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    assert v["absence_claimable"] is False

    # Verification without source records returns unknown/unverifiable instead of raising.
    v_nosrc = rd.verify_evaluation_receipt(rep)
    assert v_nosrc["verified"] is False
    assert v_nosrc["verdict"] == "unknown"
    assert v_nosrc["verification_mode"] == "unverifiable_no_source_records"

    # KG export verifies seal + source re-derivation and emits verbatim regime/delta/denominator.
    kg = rd.export_regime_defaults_kg_triples(rep, verify_source=src)
    assert kg["absence_claimable"] is False
    assert any(t["predicate"] == "regime_defaults_export_verification" and t["object"] == "source_rederived" for t in kg["triples"])
    assert any(t["predicate"] == "measured_delta" and t["object"] == "-0.12" for t in kg["triples"])
    assert any(t["predicate"] == "denominator" and t["object"] == "18" for t in kg["triples"])

    # Post-seal edit rejected.
    edited = copy.deepcopy(rep)
    edited["harmful_entry_count"] = 0
    with pytest.raises(rd.RegimeDefaultsFailure, match="forged_evaluation_seal"):
        rd.export_regime_defaults_kg_triples(edited)

    # Re-sealed verdict flip ("harmful_disabled" -> "measured_applied") rejected even without verify_source!
    flipped = copy.deepcopy(rep)
    flipped["verdict"] = "measured_applied"
    flipped["evaluation_seal"] = rd.compute_evaluation_seal(flipped)
    with pytest.raises(rd.RegimeDefaultsFailure, match="rederivation_mismatch"):
        rd.export_regime_defaults_kg_triples(flipped)

    # Missing seal on KG export raises RegimeDefaultsFailure, NEVER raw KeyError!
    with pytest.raises(rd.RegimeDefaultsFailure, match="missing_report_fields"):
        rd.export_regime_defaults_kg_triples({"case_id": "minimal", "verdict": "measured_applied"})

    # Post-seal edit on entry rejected.
    tampered_ent = copy.deepcopy(entries[0])
    tampered_ent["measured_delta"] = 0.99
    with pytest.raises(rd.RegimeDefaultsFailure, match="forged_entry_seal"):
        rd.evaluate_regime_defaults(
            case_id="c-tamp",
            surface="residency_adaptation",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            entries=[tampered_ent],
        )

    # Cross-surface / cross-capability / cross-fleet replay rejected.
    with pytest.raises(rd.RegimeDefaultsFailure, match="cross_surface_replay"):
        rd.evaluate_regime_defaults(
            case_id="c-xsurf",
            surface="injection_shield_ttl",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            entries=[_entry_a()],
        )
    with pytest.raises(rd.RegimeDefaultsFailure, match="cross_capability_replay"):
        rd.evaluate_regime_defaults(
            case_id="c-xcap",
            surface="residency_adaptation",
            fleet_id="fleet-gov-1",
            capability_id="cap-other",
            as_of_utc=AS_OF,
            entries=[_entry_a(capability_id="cap-defaults")],
        )
    with pytest.raises(rd.RegimeDefaultsFailure, match="replay_mismatch"):
        rd.verify_evaluation_receipt(rep, **{**src, "surface": "injection_shield_ttl"})

    # Stale entry presented as "latest" -> verdict='stale', conservative fallback, contradiction named.
    stale_ent = _entry_a(recorded_at_utc=STALE_TS, declared_label="latest")
    rep_stale = rd.evaluate_regime_defaults(
        case_id="c-stale",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=[stale_ent],
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
    )
    assert rep_stale["verdict"] == "stale"
    assert rep_stale["resolution"]["resolved_value"] == "off"
    assert rep_stale["label_contradicts_shape"] is True


# ---------------------------------------------------------------------------
# 6. Denominator & evidence abuse
# ---------------------------------------------------------------------------


def test_denominator_and_evidence_abuse_rejected() -> None:
    # Dropped losing cell rejected!
    with pytest.raises(rd.RegimeDefaultsFailure, match="dropped_losing_cells"):
        rd.build_registry_entry(
            entry_id="ent-drop-loss",
            default_name="residency.adaptation_mode",
            value="on",
            conservative_value="off",
            regime=REGIME_A,
            measured_delta=0.10,
            delta_interval={"lower": 0.04, "upper": 0.16, "confidence_level": 0.95},
            sample_size=16,
            denominator=16,
            cells=_cells_positive(),
            losing_cells=[],  # dropped cell-a-3!
            recorded_at_utc=FRESH_TS,
        )

    # Duplicate cells inflating denominator rejected!
    with pytest.raises(rd.RegimeDefaultsFailure, match="duplicate_cell_id"):
        rd.build_registry_entry(
            entry_id="ent-dup-cell",
            default_name="residency.adaptation_mode",
            value="on",
            conservative_value="off",
            regime=REGIME_A,
            measured_delta=0.10,
            delta_interval={"lower": 0.04, "upper": 0.16, "confidence_level": 0.95},
            sample_size=16,
            denominator=16,
            cells=[
                {"cell_id": "cell-1", "delta": 0.10, "sample_size": 8, "outcome": "win"},
                {"cell_id": "CELL-1", "delta": 0.10, "sample_size": 8, "outcome": "win"},
            ],
            recorded_at_utc=FRESH_TS,
        )

    # Inflated denominator disagreeing with cell sum rejected!
    bad_den = {
        "entry_id": "ent-bad-den",
        "default_name": "residency.adaptation_mode",
        "value": "on",
        "conservative_value": "off",
        "regime": REGIME_A,
        "measured_delta": 0.10,
        "delta_interval": {"lower": 0.04, "upper": 0.16, "confidence_level": 0.95},
        "sample_size": 16,
        "denominator": 999,
        "cells": _cells_positive(),
        "losing_cells": [_cells_positive()[2]],
        "recorded_at_utc": FRESH_TS,
    }
    with pytest.raises(rd.RegimeDefaultsFailure, match="denominator_mismatch"):
        rd.evaluate_regime_defaults(case_id="c-den", as_of_utc=AS_OF, entries=[bad_den])

    # Cross-regime evidence replay on flip rejected!
    ev_for_a = rd.build_evidence_record(
        evidence_id="ev-for-a",
        default_name="residency.adaptation_mode",
        proposed_value="on",
        regime=REGIME_A,
        measured_delta=0.12,
        delta_interval={"lower": 0.05, "upper": 0.18, "confidence_level": 0.95},
        sample_size=16,
        denominator=16,
        cells=_cells_positive(),
        recorded_at_utc=NEWER_TS,
    )
    with pytest.raises(rd.RegimeDefaultsFailure, match="cross_regime_replay"):
        rd.evaluate_regime_defaults(
            case_id="c-xreg",
            as_of_utc=AS_OF,
            entries=[_entry_b_harmful(source_surface=None, fleet_id=None)],
            flip_requests=[
                {
                    "flip_id": "flip-xreg",
                    "default_name": "residency.adaptation_mode",
                    "proposed_value": "on",
                    "regime": REGIME_B,
                    "evidence_record": ev_for_a,
                }
            ],
        )

    # Stale evidence presented as current on flip -> refused_stale_evidence.
    stale_ev = rd.build_evidence_record(
        evidence_id="ev-stale",
        default_name="residency.adaptation_mode",
        proposed_value="on",
        regime=REGIME_B,
        measured_delta=0.12,
        delta_interval={"lower": 0.05, "upper": 0.18, "confidence_level": 0.95},
        sample_size=16,
        denominator=16,
        cells=_cells_positive(),
        recorded_at_utc=STALE_TS,
        declared_label="latest",
    )
    rep_sev = rd.evaluate_regime_defaults(
        case_id="c-sev",
        as_of_utc=AS_OF,
        entries=[_entry_b_harmful(source_surface=None, fleet_id=None)],
        flip_requests=[
            {
                "flip_id": "flip-sev",
                "default_name": "residency.adaptation_mode",
                "proposed_value": "on",
                "regime": REGIME_B,
                "evidence_record": stale_ev,
            }
        ],
    )
    assert rep_sev["flip_results"][0]["flip_verdict"] == "refused_stale_evidence"
    assert rep_sev["flip_results"][0]["flipped"] is False
    assert rep_sev["label_contradicts_shape"] is True


# ---------------------------------------------------------------------------
# 7. Resolution abuse (partial match, case-variant, homoglyph, null fields)
# ---------------------------------------------------------------------------


def test_resolution_abuse_partial_case_variant_homoglyph_and_null_fields() -> None:
    entries = [_entry_a(source_surface=None, fleet_id=None)]

    # Partial regime (2 of 3 fields match, 1 null) -> unknown, conservative fallback, NEVER upgraded to exact!
    rep_partial = rd.evaluate_regime_defaults(
        case_id="c-partial",
        as_of_utc=AS_OF,
        entries=entries,
        target_default="residency.adaptation_mode",
        target_regime={"hardware_class": "hw-class-a", "model_class": "model-class-1", "coverage_class": None},
        conservative_fallback="off",
    )
    assert rep_partial["verdict"] == "unknown"
    assert rep_partial["resolution"]["regime_status"] == "unknown"
    assert rep_partial["resolution"]["resolved_value"] == "off"
    assert rep_partial["resolution"]["nearest_regime_used"] is False

    # Case-variant regime key ("HW-CLASS-A" vs "hw-class-a") -> NOT matched, conservative fallback, contradiction named!
    rep_case = rd.evaluate_regime_defaults(
        case_id="c-case",
        as_of_utc=AS_OF,
        entries=entries,
        target_default="residency.adaptation_mode",
        target_regime={"hardware_class": "HW-CLASS-A", "model_class": "model-class-1", "coverage_class": "cov-offline-fixture"},
        conservative_fallback="off",
    )
    assert rep_case["verdict"] == "unknown"
    assert rep_case["resolution"]["resolved_value"] == "off"
    assert any("case_variant_regime_not_matched" in c for c in rep_case["contradictions"])

    # Homoglyph (Cyrillic 'а' U+0430) in regime key rejected fail-closed!
    with pytest.raises(rd.RegimeDefaultsFailure, match="invalid_identifier"):
        rd.evaluate_regime_defaults(
            case_id="c-homoglyph",
            as_of_utc=AS_OF,
            entries=entries,
            target_default="residency.adaptation_mode",
            target_regime={"hardware_class": "hw-cl\u0430ss-a", "model_class": "model-class-1", "coverage_class": "cov-offline-fixture"},
        )


# ---------------------------------------------------------------------------
# 8. Policy flip & floor weakening blocked
# ---------------------------------------------------------------------------


def test_policy_flip_and_unknown_keys_blocked() -> None:
    for bad_key in ("force_default", "ignore_regime", "trust_folklore", "nearest_regime", "allow_all"):
        with pytest.raises(rd.RegimeDefaultsFailure, match="unknown_policy_key"):
            rd.validate_policy({bad_key: True})
    for field in ("min_cases", "min_delta_lower_bound", "max_evidence_age_seconds", "require_exact_regime"):
        with pytest.raises(rd.RegimeDefaultsFailure, match="null_policy_field"):
            rd.validate_policy({field: None})
    with pytest.raises(rd.RegimeDefaultsFailure, match="policy_floor_violation"):
        rd.validate_policy({"require_exact_regime": False})
    with pytest.raises(rd.RegimeDefaultsFailure, match="policy_floor_violation"):
        rd.validate_policy({"require_evidence_for_flip": False})
    with pytest.raises(rd.RegimeDefaultsFailure, match="policy_floor_violation"):
        rd.validate_policy({"allow_harmful_default": True})


# ---------------------------------------------------------------------------
# 9. Benign controls: determinism under shuffling & exact floor boundaries
# ---------------------------------------------------------------------------


def test_shuffled_entries_produce_identical_verdict_and_seal() -> None:
    entries = [_entry_a(), _entry_b_harmful()]
    base = rd.evaluate_regime_defaults(
        case_id="case-det",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=entries,
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
    )
    rng = random.Random(42)
    for _ in range(5):
        shuf = list(entries)
        rng.shuffle(shuf)
        cur = rd.evaluate_regime_defaults(
            case_id="case-det",
            surface="residency_adaptation",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            entries=shuf,
            target_default="residency.adaptation_mode",
            target_regime=REGIME_A,
        )
        assert cur["verdict"] == base["verdict"]
        assert cur["evaluation_seal"] == base["evaluation_seal"]
        assert cur == base


def test_boundary_values_at_exact_floors_accepted() -> None:
    pol = rd.validate_policy(
        {
            "min_cases": rd.MIN_CASES_FLOOR,
            "min_delta_lower_bound": rd.MIN_DELTA_LOWER_BOUND_FLOOR,
            "max_evidence_age_seconds": rd.MAX_EVIDENCE_AGE_FLOOR,
        }
    )
    assert pol["min_cases"] == 5
    assert pol["min_delta_lower_bound"] == 0.001
    assert pol["max_evidence_age_seconds"] == 60

    # Zero lower-bound floor is now rejected fail-closed (Item 0.3).
    with pytest.raises(rd.RegimeDefaultsFailure, match="out_of_bounds"):
        rd.validate_policy({"min_delta_lower_bound": 0.0})

    ent = rd.build_registry_entry(
        entry_id="ent-floor",
        default_name="residency.adaptation_mode",
        value="on",
        conservative_value="off",
        regime=REGIME_A,
        measured_delta=0.02,
        delta_interval={"lower": 0.001, "upper": 0.04, "confidence_level": 0.5},
        sample_size=5,
        denominator=5,
        cells=[{"cell_id": "c1", "delta": 0.02, "sample_size": 5, "outcome": "win"}],
        recorded_at_utc="2026-12-26T11:59:00Z",
    )
    rep = rd.evaluate_regime_defaults(
        case_id="case-floor",
        as_of_utc="2026-12-26T12:00:00Z",
        entries=[ent],
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
        policy=pol,
    )
    assert rep["verdict"] == "measured_applied"
    assert rep["resolution"]["resolved_value"] == "on"


def test_item0_missing_or_null_entry_seal_never_measured_applied() -> None:
    # Missing entry_seal and null entry_seal must both fall back to conservative_unmeasured
    # across core evaluation, KG export, and both projections (Strata #5 Item 0.1).
    for mode in ("missing", "null"):
        ent = _entry_a(declared_label="measured")
        if mode == "missing":
            del ent["entry_seal"]
        else:
            ent["entry_seal"] = None

        rep = rd.evaluate_regime_defaults(
            case_id=f"case-noseal-{mode}",
            surface="residency_adaptation",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            entries=[ent],
            target_default="residency.adaptation_mode",
            target_regime=REGIME_A,
            conservative_fallback="off",
        )
        assert rep["verdict"] == "conservative_unmeasured"
        assert rep["verdict"] != "measured_applied"
        assert rep["resolution"]["resolved_value"] == "off"
        assert rep["resolution"]["conservative_fallback_used"] is True
        assert rep["entry_audits"][0]["entry_seal_present"] is False
        assert rep["entry_audits"][0]["measured_by_shape"] is False
        assert rep["label_contradicts_shape"] is True

        kg = rd.export_regime_defaults_kg_triples(rep)
        assert any(t["predicate"] == "regime_defaults_verdict" and t["object"] == "conservative_unmeasured" for t in kg["triples"])
        assert not any(t["predicate"] == "regime_defaults_verdict" and t["object"] == "measured_applied" for t in kg["triples"])

        p_res = rd.project_to_residency_adaptation_default(rep)
        assert p_res["verdict"] == "conservative_unmeasured"
        assert p_res["effective_adaptation_mode"] == "off"
        assert p_res["conservative_fallback_used"] is True

        p_ttl = rd.project_to_injection_shield_ttl_default(rep)
        assert p_ttl["verdict"] == "conservative_unmeasured"
        assert p_ttl["effective_freshness_ttl_seconds"] == 3600
        assert p_ttl["conservative_fallback_used"] is True

        # Re-sealing a forged report that claims shape_status='measured' with entry_seal_present=False fails!
        forged = copy.deepcopy(rep)
        forged["entry_audits"][0]["shape_status"] = "measured"
        forged["entry_audits"][0]["effective_value"] = "on"
        forged["measured_entry_count"] = 1
        forged["unmeasured_entry_count"] = 0
        forged["resolution"]["regime_status"] = "exact_match"
        forged["resolution"]["resolved_value"] = "on"
        forged["resolution"]["conservative_fallback_used"] = False
        forged["verdict"] = "measured_applied"
        forged["evaluation_seal"] = rd.compute_evaluation_seal(forged)
        for fn in (
            rd.verify_evaluation_receipt,
            rd.export_regime_defaults_kg_triples,
            rd.project_to_residency_adaptation_default,
            rd.project_to_injection_shield_ttl_default,
        ):
            with pytest.raises(rd.RegimeDefaultsFailure, match="rederivation_mismatch"):
                fn(forged)


def test_item0_no_source_inflated_resolution_rejected_all_surfaces() -> None:
    # Re-sealed report with inflated resolution measured_delta=999 or denominator=99999
    # while entry_audits still hold 0.10/16 must be rejected on verify, KG export, and both projections (Item 0.2).
    rep = rd.evaluate_regime_defaults(
        case_id="case-inflated",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=[_entry_a()],
        target_default="residency.adaptation_mode",
        target_regime=REGIME_A,
        conservative_fallback="off",
    )
    assert rep["verdict"] == "measured_applied"

    for field, bad_val in (("measured_delta", 999.0), ("denominator", 99999)):
        forged = copy.deepcopy(rep)
        forged["resolution"][field] = bad_val
        forged["evaluation_seal"] = rd.compute_evaluation_seal(forged)
        for fn in (
            rd.verify_evaluation_receipt,
            rd.export_regime_defaults_kg_triples,
            rd.project_to_residency_adaptation_default,
            rd.project_to_injection_shield_ttl_default,
        ):
            with pytest.raises(rd.RegimeDefaultsFailure, match="rederivation_mismatch"):
                fn(forged)


def test_item0_missing_evidence_seal_never_flips() -> None:
    good_ev = rd.build_evidence_record(
        evidence_id="ev-noseal",
        default_name="residency.adaptation_mode",
        proposed_value="on",
        regime=REGIME_B,
        measured_delta=0.11,
        delta_interval={"lower": 0.05, "upper": 0.17, "confidence_level": 0.95},
        sample_size=16,
        denominator=16,
        cells=_cells_positive(),
        recorded_at_utc=NEWER_TS,
        source_surface="residency_adaptation",
        fleet_id="fleet-gov-1",
    )
    del good_ev["evidence_seal"]
    rep = rd.evaluate_regime_defaults(
        case_id="case-ev-noseal",
        surface="residency_adaptation",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        entries=[_entry_b_harmful()],
        flip_requests=[
            {
                "flip_id": "flip-ev-noseal",
                "default_name": "residency.adaptation_mode",
                "proposed_value": "on",
                "regime": REGIME_B,
                "evidence_record": good_ev,
            }
        ],
    )
    assert rep["verdict"] == "refused"
    assert rep["flip_results"][0]["flip_verdict"] == "refused_no_evidence"
    assert rep["flip_results"][0]["flipped"] is False
    assert rep["flip_results"][0]["measured"] is False


def test_card_both_copies_identical_and_declare_item1_limits() -> None:
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.regime_defaults",
        "regime_status",
        "losing_cells",
        "absence_claimable: false",
        "live_model_gateway_loop_count",
        "live_cuda_hip_runtime_probe",
        "live_kv_cache_defaults",
    ):
        assert marker in c1
