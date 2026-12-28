"""Synthetic generic-label fixture generator for Skills2 #4 document round-trip fidelity verifier."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import doc_roundtrip_fidelity as drf

AS_OF_UTC = "2026-12-28T16:45:00Z"
T_REC = "2026-12-28T16:15:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"drf:{tag}".encode("utf-8")).hexdigest()


def _base_parts(
    run_id: str,
    *,
    drop_unknown: bool = False,
    drop_reason: str = "Legacy custom schema extension stripped during repack.",
    has_formulas: bool = True,
) -> list[dict[str, Any]]:
    p1 = drf.build_part_record(
        part_id="pt-1",
        run_id=run_id,
        transform_id="tr-1",
        part_path="xl/styles.xml",
        part_kind="styles",
        disposition="preserved",
        source_digest=_dig(f"{run_id}:styles"),
        output_digest=_dig(f"{run_id}:styles"),
        recorded_at_utc=T_REC,
    )
    p2 = drf.build_part_record(
        part_id="pt-2",
        run_id=run_id,
        transform_id="tr-1",
        part_path="xl/worksheets/sheet1.xml" if has_formulas else "word/document.xml",
        part_kind="formula_sheet" if has_formulas else "content",
        disposition="changed",
        source_digest=_dig(f"{run_id}:sheet1:in"),
        output_digest=_dig(f"{run_id}:sheet1:out"),
        recorded_at_utc=T_REC,
    )
    p3 = drf.build_part_record(
        part_id="pt-3",
        run_id=run_id,
        transform_id="tr-1",
        part_path="customXml/item1.xml",
        part_kind="unknown",
        disposition="dropped" if drop_unknown else "preserved",
        source_digest=_dig(f"{run_id}:cxml"),
        output_digest=None if drop_unknown else _dig(f"{run_id}:cxml"),
        disposition_reason=drop_reason if drop_unknown else None,
        recorded_at_utc=T_REC,
    )
    return [p1, p2, p3]


def _base_spot_check(run_id: str, *, expected: str = "1420", observed: str = "1420") -> dict[str, Any]:
    return drf.build_spot_check_record(
        spot_check_id="sc-1",
        run_id=run_id,
        transform_id="tr-1",
        cell_ref="Sheet1!B4",
        expected_value=expected,
        observed_value=observed,
        evidence_digest=_dig(f"{run_id}:sc1"),
        recorded_at_utc=T_REC,
    )


def _base_transform(
    run_id: str,
    *,
    artifact_id: str = "Case-A-Workbook",
    artifact_format: str = "xlsx",
    declared_output_parts: int = 3,
    declared_dropped_parts: int = 0,
    has_formulas: bool = True,
    recalc_claimed_clean: bool = True,
    validator_repair_count: int = 0,
    post_repair_revalidated: bool | None = True,
    rendered_inspect_status: str = "passed",
    rendered_inspect_digest: str | None = None,
    comments_in: int = 1,
    comments_preserved: int = 1,
    comments_dropped: int = 0,
    claimed_faithful: bool | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    eff_rdig = rendered_inspect_digest
    if eff_rdig is None and rendered_inspect_status == "passed":
        eff_rdig = _dig(f"{run_id}:render")
    return drf.build_transform_record(
        transform_id="tr-1",
        run_id=run_id,
        artifact_id=artifact_id,
        artifact_format=artifact_format,
        source_artifact_digest=_dig(f"{run_id}:src"),
        output_artifact_digest=_dig(f"{run_id}:out"),
        declared_source_part_count=3,
        declared_output_part_count=declared_output_parts,
        declared_dropped_part_count=declared_dropped_parts,
        has_formulas=has_formulas,
        recalc_claimed_clean=recalc_claimed_clean,
        structural_valid=True,
        validator_repair_count=validator_repair_count,
        post_repair_revalidated=post_repair_revalidated,
        rendered_inspect_status=rendered_inspect_status,
        rendered_inspect_digest=eff_rdig,
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=comments_in,
        comments_preserved=comments_preserved,
        comments_dropped=comments_dropped,
        claimed_faithful=claimed_faithful,
        declared_label=declared_label,
        recorded_at_utc=T_REC,
    )


def make_doc_roundtrip_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked document round-trip fidelity verdicts."""
    pol = drf.validate_policy(None)

    rid_a = "run-a-complete-faithful"
    rid_b = "run-b-partial-dropped-part"
    rid_c = "run-c-partial-dropped-comments"
    rid_d = "run-d-partial-rendered-issues"
    rid_e = "run-e-unknown-recalc-no-spot-check"
    rid_f = "run-f-unknown-render-not-run"
    rid_g = "run-g-blocked-dropped-part-faithful-label"
    rid_h = "run-h-blocked-recalc-spot-check-mismatch"

    return {
        "schema": "portal_core.doc_roundtrip_fidelity_manifest/1",
        "case_id": "Case-DocRoundtripFidelity-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #4 document round-trip fidelity verifier across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": rid_a,
                "surface": "portal_hub",
                "transforms": [_base_transform(rid_a)],
                "parts": _base_parts(rid_a),
                "spot_checks": [_base_spot_check(rid_a)],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_b,
                "surface": "portal_hub",
                "transforms": [_base_transform(rid_b, artifact_id="Case-B-Workbook", declared_output_parts=2, declared_dropped_parts=1)],
                "parts": _base_parts(rid_b, drop_unknown=True),
                "spot_checks": [_base_spot_check(rid_b)],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_c,
                "surface": "model_gateway",
                "transforms": [_base_transform(rid_c, artifact_id="Case-C-Docx", artifact_format="docx", has_formulas=False, recalc_claimed_clean=False, comments_in=2, comments_preserved=1, comments_dropped=1)],
                "parts": _base_parts(rid_c, has_formulas=False),
                "spot_checks": [],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_d,
                "surface": "model_gateway",
                "transforms": [_base_transform(rid_d, artifact_id="Case-D-Deck", artifact_format="pptx", has_formulas=False, recalc_claimed_clean=False, rendered_inspect_status="issues_found", rendered_inspect_digest=_dig(f"{rid_d}:render"))],
                "parts": _base_parts(rid_d, has_formulas=False),
                "spot_checks": [],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_e,
                "surface": "model_gateway",
                "transforms": [_base_transform(rid_e, artifact_id="Case-E-Workbook")],
                "parts": _base_parts(rid_e),
                "spot_checks": [],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_f,
                "surface": "model_gateway",
                "transforms": [_base_transform(rid_f, artifact_id="Case-F-Deck", artifact_format="pptx", has_formulas=False, recalc_claimed_clean=False, rendered_inspect_status="not_run")],
                "parts": _base_parts(rid_f, has_formulas=False),
                "spot_checks": [],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_g,
                "surface": "policy_compile",
                "transforms": [_base_transform(rid_g, artifact_id="Case-G-Workbook", declared_output_parts=2, declared_dropped_parts=1, claimed_faithful=True)],
                "parts": _base_parts(rid_g, drop_unknown=True),
                "spot_checks": [_base_spot_check(rid_g)],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": "faithful",
                "policy": pol,
            },
            {
                "run_id": rid_h,
                "surface": "policy_compile",
                "transforms": [_base_transform(rid_h, artifact_id="Case-H-Workbook")],
                "parts": _base_parts(rid_h),
                "spot_checks": [_base_spot_check(rid_h, expected="1420", observed="1400")],
                "declared_total_transforms": 1,
                "declared_scope": "all_transforms",
                "declared_label": None,
                "policy": pol,
            },
        ],
    }
