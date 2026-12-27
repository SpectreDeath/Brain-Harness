"""Synthetic generic-label fixture generator for Pylibs #7 LOD aggregation honesty."""

from __future__ import annotations

from typing import Any

from _compose import lod_aggregation as la

AS_OF_UTC = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"


def make_lod_aggregation_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial (flagged/dup), unknown (empty), incomplete (unsealed), and blocked (subset-as-whole)."""
    pol = la.validate_policy(None)
    s_base = la.build_series_spec(
        series_id="series-case-a",
        x_unit="seconds",
        y_unit="ms",
        resolution=10,
        x_origin=0,
        captured_at_utc=T1,
    )
    s_unsealed = dict(s_base)
    s_unsealed["series_seal"] = None

    pts_complete = [
        la.build_point(point_id="pt-a1", x=0, y=10, captured_at_utc=T1, source_ref="src:CaseA#row=1"),
        la.build_point(point_id="pt-a2", x=4, y=20, captured_at_utc=T1, source_ref="src:CaseA#row=2"),
        la.build_point(point_id="pt-a3", x=9, y=30, captured_at_utc=T1, source_ref="src:CaseA#row=3"),
        la.build_point(point_id="pt-a4", x=20, y=12.5, captured_at_utc=T1, source_ref="src:CaseA#row=4"),
        la.build_point(point_id="pt-a5", x=25, y=17.5, captured_at_utc=T1, source_ref="src:CaseA#row=5"),
    ]
    pts_flagged = [
        la.build_point(point_id="pt-b1", x=0, y=10, captured_at_utc=T1, source_ref="src:CaseB#row=1"),
        la.build_point(point_id="pt-b2", x=3, y=12, captured_at_utc=T1, source_ref="src:CaseB#row=2"),
        la.build_point(
            point_id="pt-b3",
            x=6,
            y=950,
            captured_at_utc=T1,
            source_ref="src:CaseB#row=3",
            flagged=True,
            flag_reason="outlier_spike",
        ),
    ]
    p_dup_base = la.build_point(point_id="pt-c1", x=0, y=15, captured_at_utc=T1, source_ref="src:CaseC#row=1")
    pts_dups = [
        p_dup_base,
        dict(p_dup_base),
        la.build_point(point_id="pt-c2", x=5, y=25, captured_at_utc=T1, source_ref="src:CaseC#row=2"),
    ]
    pt_unsealed = la.build_point(point_id="pt-e1", x=0, y=11, captured_at_utc=T1, source_ref="src:CaseE#row=1")
    pt_unsealed["point_seal"] = None
    pts_subset = [
        la.build_point(point_id="pt-f1", x=0, y=42, captured_at_utc=T1, source_ref="src:CaseF#row=1"),
    ]

    return {
        "schema": "gov_core.lod_aggregation_manifest/1",
        "case_id": "Case-LodAggregation-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for LOD aggregation honesty with preserved extremes and flagged anomalies (Pylibs #7).",
        "cases": [
            {
                "run_id": "run-a-complete-aggregated",
                "surface": "knowledge_image",
                "series": s_base,
                "points": pts_complete,
                "policy": pol,
            },
            {
                "run_id": "run-b-partial-flagged-extremes",
                "surface": "budget_ledger",
                "series": s_base,
                "points": pts_flagged,
                "policy": pol,
                "declared_label": "clean",
            },
            {
                "run_id": "run-c-partial-duplicates",
                "surface": "corpus_ingest",
                "series": s_base,
                "points": pts_dups,
                "policy": pol,
            },
            {
                "run_id": "run-d-unknown-empty-series",
                "surface": "knowledge_image",
                "series": s_base,
                "points": [],
                "policy": pol,
            },
            {
                "run_id": "run-e-incomplete-unsealed",
                "surface": "corpus_ingest",
                "series": s_unsealed,
                "points": [pt_unsealed],
                "policy": pol,
            },
            {
                "run_id": "run-f-blocked-subset-as-whole",
                "surface": "budget_ledger",
                "series": s_base,
                "points": pts_subset,
                "policy": pol,
                "declared_label": "clean",
                "declared_scope": "entire_dataset",
            },
        ],
    }
