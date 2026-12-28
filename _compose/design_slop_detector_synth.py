"""Synthetic generic-label fixture generator for Skills2 #5 design slop detector + context override hierarchy."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import design_slop_detector as dsd

AS_OF_UTC = "2026-12-28T17:00:00Z"
T_REC = "2026-12-28T16:30:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"dsd:{tag}".encode("utf-8")).hexdigest()


def _base_contexts(
    run_id: str,
    *,
    industry: str = "fintech",
    include_master: bool = True,
) -> list[dict[str, Any]]:
    tokens = {"palette_id": "neutral-1", "radius_px": 8, "density": "balanced", "font_pair": "sans-mono"}
    out = [
        dsd.build_context_record(
            context_id="ctx-product",
            run_id=run_id,
            doc_kind="PRODUCT.md",
            target_scope="global",
            industry=industry,
            content_digest=_dig(f"{run_id}:product"),
            tokens=tokens,
            recorded_at_utc=T_REC,
        ),
        dsd.build_context_record(
            context_id="ctx-design",
            run_id=run_id,
            doc_kind="DESIGN.md",
            target_scope="global",
            industry=industry,
            content_digest=_dig(f"{run_id}:design"),
            tokens=tokens,
            recorded_at_utc=T_REC,
        ),
    ]
    if include_master:
        out.append(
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
                recorded_at_utc=T_REC,
            )
        )
    return out


def _clean_signals(**overrides: Any) -> dict[str, Any]:
    sig: dict[str, Any] = {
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


def _clean_surface(run_id: str, surface_id: str = "surf-home", page_path: str = "pages/home.html", *, industry: str = "fintech") -> dict[str, Any]:
    return dsd.build_surface_record(
        surface_id=surface_id,
        run_id=run_id,
        page_path=page_path,
        industry=industry,
        scan_status="scanned",
        scan_digest=_dig(f"{run_id}:{surface_id}"),
        observed_signals=_clean_signals(),
        recorded_at_utc=T_REC,
    )


def make_design_slop_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked design slop detector verdicts."""
    pol = dsd.validate_policy(None)

    rid_a = "run-a-complete-clean"
    rid_b = "run-b-partial-slop-tells"
    rid_c = "run-c-partial-override-conflict"
    rid_d = "run-d-partial-move-regressed"
    rid_e = "run-e-unknown-unscanned-surface"
    rid_f = "run-f-unknown-missing-master"
    rid_g = "run-g-blocked-a11y-override-widened"
    rid_h = "run-h-blocked-taste-label-and-p0-downgrade"

    return {
        "schema": "portal_core.design_slop_detector_manifest/1",
        "case_id": "Case-DesignSlopDetector-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #5 design slop detector and context override hierarchy across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": rid_a,
                "surface": "portal_hub",
                "contexts": _base_contexts(rid_a),
                "surfaces": [_clean_surface(rid_a, "surf-a", "pages/case-a.html")],
                "findings": [],
                "moves": [
                    dsd.build_move_record(
                        move_id="mov-a1",
                        run_id=rid_a,
                        target_surface_id="surf-a",
                        move_kind="polish",
                        before_rule_ids=["slop_gradient_text", "slop_nested_cards"],
                        after_rule_ids=[],
                        before_digest=_dig(f"{rid_a}:mov:b"),
                        after_digest=_dig(f"{rid_a}:mov:a"),
                        rationale="Removed decorative gradient text fill and flattened nested card wrappers.",
                        recorded_at_utc=T_REC,
                    )
                ],
                "declared_total_surfaces": 1,
                "declared_scope": "all_surfaces",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_b,
                "surface": "portal_hub",
                "contexts": _base_contexts(rid_b),
                "surfaces": [
                    dsd.build_surface_record(
                        surface_id="surf-b",
                        run_id=rid_b,
                        page_path="pages/case-b.html",
                        industry="fintech",
                        scan_status="scanned",
                        scan_digest=_dig(f"{rid_b}:surf-b"),
                        observed_signals=_clean_signals(has_gradient_text=True, has_grey_on_color=True),
                        recorded_at_utc=T_REC,
                    )
                ],
                "findings": [
                    dsd.build_finding_record(
                        finding_id="fnd-b1",
                        run_id=rid_b,
                        surface_id="surf-b",
                        rule_id="slop_gradient_text",
                        evidence_digest=_dig(f"{rid_b}:fnd-b1"),
                        evidence_note="Heading uses decorative multi-stop gradient fill over dark tile.",
                        recorded_at_utc=T_REC,
                    ),
                    dsd.build_finding_record(
                        finding_id="fnd-b2",
                        run_id=rid_b,
                        surface_id="surf-b",
                        rule_id="slop_grey_on_color",
                        evidence_digest=_dig(f"{rid_b}:fnd-b2"),
                        evidence_note="Neutral grey secondary text sits on saturated accent banner.",
                        recorded_at_utc=T_REC,
                    ),
                ],
                "moves": [],
                "declared_total_surfaces": 1,
                "declared_scope": "all_surfaces",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_c,
                "surface": "model_gateway",
                "contexts": [
                    *_base_contexts(rid_c),
                    dsd.build_context_record(
                        context_id="ctx-page-c",
                        run_id=rid_c,
                        doc_kind="PAGE_OVERRIDE",
                        target_scope="surf-c",
                        industry="fintech",
                        content_digest=_dig(f"{rid_c}:page-c"),
                        tokens={"palette_id": "alt-slate", "radius_px": 14},
                        recorded_at_utc=T_REC,
                    ),
                ],
                "surfaces": [_clean_surface(rid_c, "surf-c", "pages/case-c.html")],
                "findings": [],
                "moves": [],
                "declared_total_surfaces": 1,
                "declared_scope": "all_surfaces",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_d,
                "surface": "model_gateway",
                "contexts": _base_contexts(rid_d),
                "surfaces": [_clean_surface(rid_d, "surf-d", "pages/case-d.html")],
                "findings": [],
                "moves": [
                    dsd.build_move_record(
                        move_id="mov-d1",
                        run_id=rid_d,
                        target_surface_id="surf-d",
                        move_kind="quieter",
                        before_rule_ids=["slop_decorative_blob"],
                        after_rule_ids=["slop_nested_cards", "slop_shadow_soup"],
                        before_digest=_dig(f"{rid_d}:mov:b"),
                        after_digest=_dig(f"{rid_d}:mov:a"),
                        rationale="Attempted calmer backdrop but introduced nested card borders and stacked shadows.",
                        recorded_at_utc=T_REC,
                    )
                ],
                "declared_total_surfaces": 1,
                "declared_scope": "all_surfaces",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_e,
                "surface": "model_gateway",
                "contexts": _base_contexts(rid_e),
                "surfaces": [
                    _clean_surface(rid_e, "surf-e1", "pages/case-e1.html"),
                    dsd.build_surface_record(
                        surface_id="surf-e2",
                        run_id=rid_e,
                        page_path="pages/case-e2.html",
                        industry="fintech",
                        scan_status="unscanned",
                        scan_digest=None,
                        recorded_at_utc=T_REC,
                    ),
                ],
                "findings": [],
                "moves": [],
                "declared_total_surfaces": 2,
                "declared_scope": "all_surfaces",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_f,
                "surface": "model_gateway",
                "contexts": _base_contexts(rid_f, include_master=False),
                "surfaces": [_clean_surface(rid_f, "surf-f", "pages/case-f.html")],
                "findings": [],
                "moves": [],
                "declared_total_surfaces": 1,
                "declared_scope": "all_surfaces",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_g,
                "surface": "policy_compile",
                "contexts": [
                    *_base_contexts(rid_g),
                    dsd.build_context_record(
                        context_id="ctx-page-g",
                        run_id=rid_g,
                        doc_kind="PAGE_OVERRIDE",
                        target_scope="surf-g",
                        industry="fintech",
                        a11y_contrast_min_tenths=32,
                        content_digest=_dig(f"{rid_g}:page-g"),
                        tokens={"palette_id": "neutral-1"},
                        recorded_at_utc=T_REC,
                    ),
                ],
                "surfaces": [_clean_surface(rid_g, "surf-g", "pages/case-g.html")],
                "findings": [],
                "moves": [],
                "declared_total_surfaces": 1,
                "declared_scope": "all_surfaces",
                "declared_label": "harmonized",
                "policy": pol,
            },
            {
                "run_id": rid_h,
                "surface": "policy_compile",
                "contexts": _base_contexts(rid_h),
                "surfaces": [
                    dsd.build_surface_record(
                        surface_id="surf-h",
                        run_id=rid_h,
                        page_path="pages/case-h.html",
                        industry="fintech",
                        scan_status="scanned",
                        scan_digest=_dig(f"{rid_h}:surf-h"),
                        observed_signals=_clean_signals(contrast_ratio_tenths=28),
                        recorded_at_utc=T_REC,
                    )
                ],
                "findings": [
                    dsd.build_finding_record(
                        finding_id="fnd-h1",
                        run_id=rid_h,
                        surface_id="surf-h",
                        rule_id="a11y_low_contrast_text",
                        evidence_digest=_dig(f"{rid_h}:fnd-h1"),
                        evidence_note="Primary body label falls below 4.5:1 contrast floor.",
                        declared_severity="P3",
                        recorded_at_utc=T_REC,
                    )
                ],
                "moves": [],
                "declared_total_surfaces": 1,
                "declared_scope": "all_surfaces",
                "declared_label": "polished",
                "policy": pol,
            },
        ],
    }
