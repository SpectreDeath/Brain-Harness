"""Core unit tests and full negative-test matrix for Skills2 #5 design slop detector + context override hierarchy."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import design_slop_detector as dsd  # noqa: E402

AS_OF = "2026-12-28T17:00:00Z"
T_REC = "2026-12-28T16:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"dsd:{tag}".encode("utf-8")).hexdigest()


def _base_contexts(run_id: str = "run-dsd1", *, industry: str = "fintech", recorded_at: str = T_REC) -> list[dict]:
    tokens = {"palette_id": "neutral-1", "radius_px": 8, "density": "balanced", "font_pair": "sans-mono"}
    return [
        dsd.build_context_record(
            context_id="ctx-product",
            run_id=run_id,
            doc_kind="PRODUCT.md",
            target_scope="global",
            industry=industry,
            content_digest=_dig(f"{run_id}:product"),
            tokens=tokens,
            recorded_at_utc=recorded_at,
        ),
        dsd.build_context_record(
            context_id="ctx-design",
            run_id=run_id,
            doc_kind="DESIGN.md",
            target_scope="global",
            industry=industry,
            content_digest=_dig(f"{run_id}:design"),
            tokens=tokens,
            recorded_at_utc=recorded_at,
        ),
        dsd.build_context_record(
            context_id="ctx-master",
            run_id=run_id,
            doc_kind="MASTER.md",
            target_scope="global",
            industry=industry,
            a11y_contrast_min_tenths=45,
            a11y_min_font_px=12,
            a11y_min_touch_target_px=44,
            a11y_require_focus_ring=True,
            a11y_require_reduced_motion=True,
            content_digest=_dig(f"{run_id}:master"),
            tokens=tokens,
            recorded_at_utc=recorded_at,
        ),
    ]


def _full_clean_signals(**overrides: object) -> dict[str, object]:
    sig: dict[str, object] = {
        "contrast_ratio_tenths": 72,
        "body_font_px": 15,
        "touch_target_px": 48,
        "has_focus_ring": True,
        "respects_reduced_motion": True,
        "has_gradient_text": False,
        "nested_card_depth": 1,
        "has_grey_on_color": False,
        "font_family_count": 2,
        "primary_cta_count": 1,
        "glassmorphism_layers": 0,
        "shadow_stack_count": 0,
        "has_placeholder_copy": False,
        "color_only_status": False,
        "missing_semantic_landmark": False,
        "missing_control_label": False,
        "infinite_pulse_count": 0,
        "has_dark_pattern_urgency": False,
    }
    sig.update(overrides)
    return sig


def _complete_bundle(run_id: str = "run-dsd1", *, surface: str = "portal_hub", recorded_at: str = T_REC) -> dict:
    s1 = dsd.build_surface_record(
        surface_id="surf-home",
        run_id=run_id,
        page_path="pages/home.html",
        industry="fintech",
        scan_status="scanned",
        scan_digest=_dig(f"{run_id}:surf-home"),
        observed_signals=_full_clean_signals(),
        recorded_at_utc=recorded_at,
    )
    m1 = dsd.build_move_record(
        move_id="mov-1",
        run_id=run_id,
        target_surface_id="surf-home",
        move_kind="polish",
        before_rule_ids=["slop_gradient_text", "slop_nested_cards"],
        after_rule_ids=[],
        before_digest=_dig(f"{run_id}:mov1:before"),
        after_digest=_dig(f"{run_id}:mov1:after"),
        rationale="Removed decorative gradient heading fill and flattened nested card wrapper.",
        recorded_at_utc=recorded_at,
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "repo-a1",
        "contexts": _base_contexts(run_id, recorded_at=recorded_at),
        "surfaces": [s1],
        "findings": [],
        "moves": [m1],
        "declared_total_surfaces": 1,
        "declared_scope": "all_surfaces",
        "as_of_utc": AS_OF,
    }


def test_rule_catalog_derived_and_benign_complete_shuffle() -> None:
    assert dsd.RULE_CATALOG_COUNT == len(dsd.SLOP_RULES) == 62
    cats = dsd.derive_rule_category_counts()
    assert sum(cats.values()) == dsd.RULE_CATALOG_COUNT
    assert list(cats.keys()) == [
        "accessibility_floor",
        "ai_slop_visual_tells",
        "layout_hierarchy",
        "typography_and_color",
        "interaction_and_motion",
        "content_and_industry_fit",
    ]

    b = _complete_bundle()
    rep = dsd.evaluate_design_slop_audit(**b)
    assert rep["verdict"] == "complete_clean_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["rule_catalog_count"] == 62
    assert rep["denominator"]["clean_verified_surface_count"] == 1
    assert rep["denominator"]["move_improved_count"] == 1
    assert rep["denominator"]["unscanned_surface_count"] == 0

    ver = dsd.verify_design_slop_audit(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled contexts yield identical evaluation seal.
    b_shuf = copy.deepcopy(b)
    random.Random(11).shuffle(b_shuf["contexts"])
    rep2 = dsd.evaluate_design_slop_audit(**b_shuf)
    assert rep["evaluation_seal"] == rep2["evaluation_seal"]

    # Boundary policy floors accepted; null policy resolves to DEFAULT_POLICY.
    pol_min = {
        "schema": dsd.POLICY_SCHEMA,
        "max_surfaces": 1,
        "max_contexts": 1,
        "max_findings": 1,
        "max_moves": 1,
        "max_record_age_seconds": 60,
        "min_text_len": 8,
        "a11y_contrast_floor_tenths": 45,
        "a11y_font_px_floor": 12,
        "a11y_touch_target_px_floor": 44,
    }
    assert dsd.validate_policy(pol_min)["a11y_contrast_floor_tenths"] == 45
    assert dsd.validate_policy(None) == dsd.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = dsd.evaluate_design_slop_audit()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["promotion_eligible"] is False
    assert rep_none["absence_claimable"] is False

    rep_empty = dsd.evaluate_design_slop_audit(
        run_id="r-e",
        surface="portal_hub",
        node_id="n1",
        contexts=[],
        surfaces=[],
        findings=[],
        moves=[],
        declared_total_surfaces=None,
        as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["missing_global_context_kinds"] == ["PRODUCT.md", "DESIGN.md", "MASTER.md"]

    # Missing MASTER.md keeps verdict unknown_incomplete even if surface has 0 findings.
    b_nomaster = _complete_bundle()
    b_nomaster["contexts"] = [c for c in b_nomaster["contexts"] if c["doc_kind"] != "MASTER.md"]
    rep_nm = dsd.evaluate_design_slop_audit(**b_nomaster)
    assert rep_nm["verdict"] == "unknown_incomplete"
    assert rep_nm["missing_global_context_kinds"] == ["MASTER.md"]

    # Unsealed context record => unknown_incomplete.
    b_u = _complete_bundle()
    b_u["contexts"][0]["context_seal"] = None
    rep_u = dsd.evaluate_design_slop_audit(**b_u)
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale records labelled clean => unknown_incomplete + contradiction.
    b_old = _complete_bundle(recorded_at=T_OLD)
    b_old["declared_label"] = "clean"
    rep_st = dsd.evaluate_design_slop_audit(**b_old)
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(dsd.DesignSlopFailure):
            dsd.validate_policy({"allow_page_override_a11y_widening": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 513, 10**400, "10"):
        with pytest.raises(dsd.DesignSlopFailure):
            dsd.validate_policy({"max_surfaces": bad})
    for bad in (True, False, 44, 211, 10**400, 45.0, math.nan):
        with pytest.raises(dsd.DesignSlopFailure):
            dsd.validate_policy({"a11y_contrast_floor_tenths": bad})
    for flag in dsd.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(dsd.DesignSlopFailure, match="policy_floor_violation"):
            dsd.validate_policy({flag: True})
        with pytest.raises(dsd.DesignSlopFailure, match="null_policy_field"):
            dsd.validate_policy({flag: None})
    for uk in ("trust_taste", "skip_a11y", "allow_live_browser"):
        with pytest.raises(dsd.DesignSlopFailure, match="unknown_key"):
            dsd.validate_policy({uk: False})
    with pytest.raises(dsd.DesignSlopFailure, match="non_finite_constant"):
        dsd.strict_loads('{"x": NaN}')
    with pytest.raises(dsd.DesignSlopFailure, match="duplicate_json_key"):
        dsd.strict_loads('{"a": 1, "a": 2}')
    for surf in dsd.DE_SCOPED_SURFACES:
        with pytest.raises(dsd.DesignSlopFailure, match="unsupported_surface"):
            dsd.evaluate_design_slop_audit(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_overrides_severity_signals_moves_unscanned_and_labels() -> None:
    # 1. Page override widening a11y floor relative to MASTER.md refuses (even with higher policy floor check).
    b_aw = _complete_bundle()
    b_aw["contexts"].append(
        dsd.build_context_record(
            context_id="ctx-page-home",
            run_id="run-dsd1",
            doc_kind="PAGE_OVERRIDE",
            target_scope="surf-home",
            industry="fintech",
            a11y_contrast_min_tenths=32,
            content_digest=_dig("run-dsd1:page-home"),
            tokens={"palette_id": "neutral-1"},
            recorded_at_utc=T_REC,
        )
    )
    rep_aw = dsd.evaluate_design_slop_audit(**b_aw)
    assert rep_aw["verdict"] == "blocked_design_violation"
    assert "page_override_widens_a11y_floor_refused" in rep_aw["refusals"]
    assert rep_aw["denominator"]["a11y_override_widening_count"] == 1
    assert any("a11y_contrast_widened" in c for c in rep_aw["override_conflicts"])

    # 2. Non-a11y page override conflicting with MASTER.md is named explicitly (partial_slop_gaps).
    b_ov = _complete_bundle()
    b_ov["contexts"].append(
        dsd.build_context_record(
            context_id="ctx-page-home",
            run_id="run-dsd1",
            doc_kind="PAGE_OVERRIDE",
            target_scope="surf-home",
            industry="fintech",
            content_digest=_dig("run-dsd1:page-ov"),
            tokens={"palette_id": "dark-alt", "radius_px": 16},
            recorded_at_utc=T_REC,
        )
    )
    rep_ov = dsd.evaluate_design_slop_audit(**b_ov)
    assert rep_ov["verdict"] == "partial_slop_gaps"
    assert rep_ov["denominator"]["override_conflict_count"] == 2
    assert any("token_override" in c and "palette_id" in c for c in rep_ov["override_conflicts"])

    # 3. Severity downgrade (calling P0 a11y floor finding P3) refuses; derived severity stays P0.
    b_sev = _complete_bundle()
    b_sev["moves"] = []
    b_sev["findings"] = [
        dsd.build_finding_record(
            finding_id="f-1",
            run_id="run-dsd1",
            surface_id="surf-home",
            rule_id="a11y_low_contrast_text",
            evidence_digest=_dig("run-dsd1:f1"),
            evidence_note="Footer muted caption measured at 2.8:1 against card background.",
            declared_severity="P3",
            recorded_at_utc=T_REC,
        )
    ]
    rep_sev = dsd.evaluate_design_slop_audit(**b_sev)
    assert rep_sev["verdict"] == "blocked_design_violation"
    assert "severity_downgrade_refused" in rep_sev["refusals"]
    assert rep_sev["finding_audits"][0]["derived_severity"] == "P0"
    assert rep_sev["denominator"]["p0_count"] == 1

    # 4. Omitted finding still present in surface observed_signals is derived and refuses.
    b_om = _complete_bundle()
    b_om["moves"] = []
    b_om["surfaces"][0] = dsd.build_surface_record(
        surface_id="surf-home",
        run_id="run-dsd1",
        page_path="pages/home.html",
        industry="fintech",
        scan_status="scanned",
        scan_digest=_dig("run-dsd1:surf-slop"),
        observed_signals={"has_gradient_text": True, "nested_card_depth": 3, "has_grey_on_color": True},
        recorded_at_utc=T_REC,
    )
    rep_om = dsd.evaluate_design_slop_audit(**b_om)
    assert rep_om["verdict"] == "blocked_design_violation"
    assert "signal_finding_omitted_refused" in rep_om["refusals"]
    assert rep_om["denominator"]["derived_signal_finding_count"] == 3

    # 5. Taste label over active slop findings refuses.
    b_tl = _complete_bundle()
    b_tl["moves"] = []
    b_tl["declared_label"] = "polished"
    b_tl["findings"] = [
        dsd.build_finding_record(
            finding_id="f-slop",
            run_id="run-dsd1",
            surface_id="surf-home",
            rule_id="slop_gradient_text",
            evidence_digest=_dig("run-dsd1:fslop"),
            evidence_note="Hero headline applies purple-to-cyan gradient text fill.",
            recorded_at_utc=T_REC,
        )
    ]
    rep_tl = dsd.evaluate_design_slop_audit(**b_tl)
    assert rep_tl["verdict"] == "blocked_design_violation"
    assert "taste_label_contradicts_shape_refused" in rep_tl["refusals"]

    # 6. Unscanned surface stays in denominator as unknown; favourable label blocks.
    b_un = _complete_bundle()
    b_un["declared_total_surfaces"] = 2
    b_un["surfaces"].append(
        dsd.build_surface_record(
            surface_id="surf-billing",
            run_id="run-dsd1",
            page_path="pages/billing.html",
            industry="fintech",
            scan_status="unscanned",
            scan_digest=None,
            recorded_at_utc=T_REC,
        )
    )
    rep_un = dsd.evaluate_design_slop_audit(**b_un)
    assert rep_un["verdict"] == "unknown_incomplete"
    assert rep_un["denominator"]["unscanned_surface_count"] == 1
    assert rep_un["denominator"]["anti_pattern_unscanned_surface_count"] == 1

    b_un_lbl = copy.deepcopy(b_un)
    b_un_lbl["declared_label"] = "clean"
    rep_ul = dsd.evaluate_design_slop_audit(**b_un_lbl)
    assert rep_ul["verdict"] == "blocked_design_violation"
    assert "unscanned_surface_clean_label_refused" in rep_ul["refusals"]

    # 7. Move delta tampering, hiding active finding, and placeholder rationale refuse.
    b_md = _complete_bundle()
    b_md["moves"] = [
        dsd.build_move_record(
            move_id="mov-fake",
            run_id="run-dsd1",
            target_surface_id="surf-home",
            move_kind="quieter",
            before_rule_ids=["slop_gradient_text"],
            after_rule_ids=["slop_gradient_text"],
            before_finding_count=5,
            after_finding_count=0,
            before_digest=_dig("m:b"),
            after_digest=_dig("m:a"),
            rationale="Simplified palette contrast and removed noisy chrome badges.",
            recorded_at_utc=T_REC,
        )
    ]
    assert "move_delta_mismatch_refused" in dsd.evaluate_design_slop_audit(**b_md)["refusals"]

    b_mh = _complete_bundle()
    b_mh["findings"] = [
        dsd.build_finding_record(
            finding_id="f-still",
            run_id="run-dsd1",
            surface_id="surf-home",
            rule_id="slop_gradient_text",
            evidence_digest=_dig("run-dsd1:fstill"),
            evidence_note="Hero headline still renders gradient fill after move.",
            recorded_at_utc=T_REC,
        )
    ]
    assert "move_hides_active_finding_refused" in dsd.evaluate_design_slop_audit(**b_mh)["refusals"]

    b_pr = _complete_bundle()
    b_pr["moves"] = [
        dsd.build_move_record(
            move_id="mov-todo",
            run_id="run-dsd1",
            target_surface_id="surf-home",
            move_kind="distill",
            before_rule_ids=["slop_nested_cards"],
            after_rule_ids=[],
            before_digest=_dig("mt:b"),
            after_digest=_dig("mt:a"),
            rationale="TODO",
            recorded_at_utc=T_REC,
        )
    ]
    assert "placeholder_rationale_refused" in dsd.evaluate_design_slop_audit(**b_pr)["refusals"]

    # 8. Denominator abuse: subset presented whole & duplicate surface.
    b_sub = _complete_bundle()
    b_sub["declared_total_surfaces"] = 4
    b_sub["declared_scope"] = "fleetwide"
    assert "subset_presented_whole_refused" in dsd.evaluate_design_slop_audit(**b_sub)["refusals"]

    b_dup = _complete_bundle()
    b_dup["surfaces"].append(copy.deepcopy(b_dup["surfaces"][0]))
    assert "duplicate_surface_refused" in dsd.evaluate_design_slop_audit(**b_dup)["refusals"]

    # 9. Identifier-shaped tokens refused & redacted across report, KG, projections.
    for bad_tok in ("user@srv01", "srv01.xyz", "srv01", "/home/acct1/ui.html"):
        b_id = _complete_bundle()
        b_id["declared_label"] = f"Audit {bad_tok}"
        rep_id = dsd.evaluate_design_slop_audit(**b_id)
        assert rep_id["verdict"] == "blocked_design_violation", bad_tok
        assert "identifier_shaped_token_refused" in rep_id["refusals"], bad_tok
        assert bad_tok not in json.dumps(rep_id), bad_tok
        assert bad_tok not in json.dumps(dsd.export_design_slop_kg_triples(rep_id)), bad_tok
        for fn in (dsd.project_to_portal_hub, dsd.project_to_model_gateway, dsd.project_to_policy_compile):
            assert bad_tok not in json.dumps(fn(rep_id)), bad_tok


def test_forgery_reseal_replay_and_export_verification() -> None:
    b_ok = _complete_bundle()
    rep_ok = dsd.evaluate_design_slop_audit(**b_ok)

    # Missing seal raises DesignSlopFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(dsd.DesignSlopFailure):
        dsd.export_design_slop_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep_ok)
    tampered["denominator"]["clean_verified_surface_count"] = 99
    with pytest.raises(dsd.DesignSlopFailure, match="forged_evaluation_seal"):
        dsd.export_design_slop_kg_triples(tampered)

    # Re-sealed verdict flip from partial (active P1 finding) to complete rejected.
    b_p = _complete_bundle()
    b_p["moves"] = []
    b_p["findings"] = [
        dsd.build_finding_record(
            finding_id="f-p1",
            run_id="run-dsd1",
            surface_id="surf-home",
            rule_id="slop_gradient_text",
            evidence_digest=_dig("run-dsd1:fp1"),
            evidence_note="Hero headline uses gradient text fill over dark card.",
            recorded_at_utc=T_REC,
        )
    ]
    rep_part = dsd.evaluate_design_slop_audit(**b_p)
    assert rep_part["verdict"] == "partial_slop_gaps"
    flip = copy.deepcopy(rep_part)
    flip["verdict"] = "complete_clean_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = dsd.compute_evaluation_seal(flip)
    with pytest.raises(dsd.DesignSlopFailure, match="rederivation_mismatch"):
        dsd.export_design_slop_kg_triples(flip)

    # Cross-surface / cross-run replay mismatch rejected.
    with pytest.raises(dsd.DesignSlopFailure, match="replay_mismatch"):
        dsd.verify_design_slop_audit(rep_ok, surface="model_gateway")
    with pytest.raises(dsd.DesignSlopFailure, match="replay_mismatch"):
        dsd.verify_design_slop_audit(rep_ok, run_id="other-run")

    # No-source verify & export explicitly labeled; source re-derivation confirmed.
    assert dsd.verify_design_slop_audit(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert dsd.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = dsd.export_design_slop_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = dsd.export_design_slop_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_signal_completeness_and_master_token_denominators() -> None:
    """Permanent negative tests for Skills2 #5 residuals: missing signal keys & empty MASTER tokens."""
    # Benign full-signal + populated-master control still completes & promotes.
    b_ctrl = _complete_bundle()
    rep_ctrl = dsd.evaluate_design_slop_audit(**b_ctrl)
    assert rep_ctrl["verdict"] == "complete_clean_verified"
    assert rep_ctrl["promotion_eligible"] is True
    assert rep_ctrl["denominator"]["missing_signal_key_count"] == 0
    assert rep_ctrl["denominator"]["incomplete_signal_surface_count"] == 0
    assert rep_ctrl["denominator"]["empty_master_token_count"] == 0
    assert rep_ctrl["denominator"]["master_token_count"] == 4
    assert rep_ctrl["surface_audits"][0]["observed_signal_count"] == len(dsd.REQUIRED_SIGNAL_KEYS)
    assert rep_ctrl["surface_audits"][0]["missing_signal_count"] == 0

    # Residual (1a): scanned surface with observed_signals: {} must NOT be clean/promoted.
    b_empty = _complete_bundle()
    b_empty["surfaces"] = [
        dsd.build_surface_record(
            surface_id="surf-home",
            run_id="run-dsd1",
            page_path="pages/home.html",
            industry="fintech",
            scan_status="scanned",
            scan_digest=_dig("run-dsd1:surf-home"),
            observed_signals={},
            recorded_at_utc=T_REC,
        )
    ]
    b_empty["declared_label"] = "clean"
    rep_empty = dsd.evaluate_design_slop_audit(**b_empty)
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["promotion_eligible"] is False
    assert rep_empty["claim_blocked"] is True
    assert rep_empty["surface_audits"][0]["clean_verified"] is False
    assert rep_empty["surface_audits"][0]["missing_signal_count"] == len(dsd.REQUIRED_SIGNAL_KEYS)
    assert rep_empty["denominator"]["missing_signal_key_count"] == len(dsd.REQUIRED_SIGNAL_KEYS)
    assert rep_empty["denominator"]["incomplete_signal_surface_count"] == 1
    assert "incomplete_surface_signals" in rep_empty["reasons"]
    assert f"missing_signal_keys:surf-home:{len(dsd.REQUIRED_SIGNAL_KEYS)}" in rep_empty["caveats"]
    assert rep_empty["label_contradicts_shape"] is True

    # Residual (1b): only contrast_ratio_tenths present => missing count is len(REQUIRED)-1.
    b_only = _complete_bundle()
    b_only["surfaces"] = [
        dsd.build_surface_record(
            surface_id="surf-home",
            run_id="run-dsd1",
            page_path="pages/home.html",
            industry="fintech",
            scan_status="scanned",
            scan_digest=_dig("run-dsd1:surf-home"),
            observed_signals={"contrast_ratio_tenths": 72},
            recorded_at_utc=T_REC,
        )
    ]
    rep_only = dsd.evaluate_design_slop_audit(**b_only)
    assert rep_only["verdict"] == "unknown_incomplete"
    assert rep_only["promotion_eligible"] is False
    assert rep_only["surface_audits"][0]["observed_signal_count"] == 1
    assert rep_only["surface_audits"][0]["missing_signal_count"] == len(dsd.REQUIRED_SIGNAL_KEYS) - 1
    assert rep_only["denominator"]["missing_signal_key_count"] == len(dsd.REQUIRED_SIGNAL_KEYS) - 1

    # Residual (1c): a11y signal keys dropped => unknown_incomplete naming exact dropped keys.
    a11y_drop = ("has_focus_ring", "respects_reduced_motion", "color_only_status", "missing_semantic_landmark", "missing_control_label")
    partial_sigs = _full_clean_signals()
    for k in a11y_drop:
        partial_sigs.pop(k)
    b_drop = _complete_bundle()
    b_drop["surfaces"] = [
        dsd.build_surface_record(
            surface_id="surf-home",
            run_id="run-dsd1",
            page_path="pages/home.html",
            industry="fintech",
            scan_status="scanned",
            scan_digest=_dig("run-dsd1:surf-home"),
            observed_signals=partial_sigs,
            recorded_at_utc=T_REC,
        )
    ]
    rep_drop = dsd.evaluate_design_slop_audit(**b_drop)
    assert rep_drop["verdict"] == "unknown_incomplete"
    assert rep_drop["promotion_eligible"] is False
    assert rep_drop["surface_audits"][0]["missing_signal_count"] == len(a11y_drop)
    assert rep_drop["surface_audits"][0]["missing_signal_keys"] == sorted(a11y_drop)

    # Forged re-seal claiming complete_clean_verified over missing signals is rejected.
    forged_sig = copy.deepcopy(rep_drop)
    forged_sig["verdict"] = "complete_clean_verified"
    forged_sig["claim_blocked"] = False
    forged_sig["partial"] = False
    forged_sig["promotion_eligible"] = True
    forged_sig["evaluation_seal"] = dsd.compute_evaluation_seal(forged_sig)
    with pytest.raises(dsd.DesignSlopFailure, match="rederivation_mismatch"):
        dsd.export_design_slop_kg_triples(forged_sig)

    # Residual (2a): MASTER.md with empty tokens: {} must NOT complete.
    b_tok = _complete_bundle()
    b_tok["contexts"][2] = dsd.build_context_record(
        context_id="ctx-master",
        run_id="run-dsd1",
        doc_kind="MASTER.md",
        target_scope="global",
        industry="fintech",
        a11y_contrast_min_tenths=45,
        a11y_min_font_px=12,
        a11y_min_touch_target_px=44,
        a11y_require_focus_ring=True,
        a11y_require_reduced_motion=True,
        content_digest=_dig("run-dsd1:master-empty-tokens"),
        tokens={},
        recorded_at_utc=T_REC,
    )
    rep_tok = dsd.evaluate_design_slop_audit(**b_tok)
    assert rep_tok["verdict"] == "unknown_incomplete"
    assert rep_tok["promotion_eligible"] is False
    assert rep_tok["claim_blocked"] is True
    assert rep_tok["surface_audits"][0]["clean_verified"] is False
    assert rep_tok["denominator"]["master_token_count"] == 0
    assert rep_tok["denominator"]["empty_master_token_count"] == 1
    assert "empty_master_context_tokens" in rep_tok["reasons"]

    # Residual (2b): MASTER.md with tokens: None behaves identically.
    b_tok_none = _complete_bundle()
    b_tok_none["contexts"][2] = dsd.build_context_record(
        context_id="ctx-master",
        run_id="run-dsd1",
        doc_kind="MASTER.md",
        target_scope="global",
        industry="fintech",
        content_digest=_dig("run-dsd1:master-none-tokens"),
        tokens=None,
        recorded_at_utc=T_REC,
    )
    rep_tok_none = dsd.evaluate_design_slop_audit(**b_tok_none)
    assert rep_tok_none["verdict"] == "unknown_incomplete"
    assert rep_tok_none["denominator"]["empty_master_token_count"] == 1

    # Forged re-seal claiming complete_clean_verified over empty MASTER tokens is rejected.
    forged_tok = copy.deepcopy(rep_tok)
    forged_tok["verdict"] = "complete_clean_verified"
    forged_tok["claim_blocked"] = False
    forged_tok["partial"] = False
    forged_tok["promotion_eligible"] = True
    forged_tok["evaluation_seal"] = dsd.compute_evaluation_seal(forged_tok)
    with pytest.raises(dsd.DesignSlopFailure, match="rederivation_mismatch"):
        dsd.export_design_slop_kg_triples(forged_tok)
