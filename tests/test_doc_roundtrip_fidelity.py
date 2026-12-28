"""Core unit tests and full negative-test matrix for Skills2 #4 document round-trip fidelity verifier."""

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

from _compose import doc_roundtrip_fidelity as drf  # noqa: E402

AS_OF = "2026-12-28T16:45:00Z"
T_REC = "2026-12-28T16:15:00Z"
T_OLD = "2026-12-20T00:00:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"drf:{tag}".encode("utf-8")).hexdigest()


def _complete_bundle(run_id: str = "run-d1", *, surface: str = "portal_hub", recorded_at: str = T_REC) -> dict:
    p_styles = drf.build_part_record(
        part_id="pt-1",
        run_id=run_id,
        transform_id="tr-1",
        part_path="xl/styles.xml",
        part_kind="styles",
        disposition="preserved",
        source_digest=_dig(f"{run_id}:styles"),
        output_digest=_dig(f"{run_id}:styles"),
        recorded_at_utc=recorded_at,
    )
    p_sheet = drf.build_part_record(
        part_id="pt-2",
        run_id=run_id,
        transform_id="tr-1",
        part_path="xl/worksheets/sheet1.xml",
        part_kind="formula_sheet",
        disposition="changed",
        source_digest=_dig(f"{run_id}:sheet1:in"),
        output_digest=_dig(f"{run_id}:sheet1:out"),
        recorded_at_utc=recorded_at,
    )
    p_unk_pres = drf.build_part_record(
        part_id="pt-3",
        run_id=run_id,
        transform_id="tr-1",
        part_path="customXml/item1.xml",
        part_kind="unknown",
        disposition="preserved",
        source_digest=_dig(f"{run_id}:cxml"),
        output_digest=_dig(f"{run_id}:cxml"),
        recorded_at_utc=recorded_at,
    )
    sc = drf.build_spot_check_record(
        spot_check_id="sc-1",
        run_id=run_id,
        transform_id="tr-1",
        cell_ref="Sheet1!B4",
        expected_value="1420",
        observed_value="1420",
        evidence_digest=_dig(f"{run_id}:sc1"),
        recorded_at_utc=recorded_at,
    )
    tr = drf.build_transform_record(
        transform_id="tr-1",
        run_id=run_id,
        artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig(f"{run_id}:src"),
        output_artifact_digest=_dig(f"{run_id}:out"),
        declared_source_part_count=3,
        declared_output_part_count=3,
        declared_dropped_part_count=0,
        has_formulas=True,
        recalc_claimed_clean=True,
        structural_valid=True,
        validator_repair_count=0,
        post_repair_revalidated=True,
        rendered_inspect_status="passed",
        rendered_inspect_digest=_dig(f"{run_id}:render"),
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=1,
        comments_preserved=1,
        comments_dropped=0,
        recorded_at_utc=recorded_at,
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "repo-a1",
        "transforms": [tr],
        "parts": [p_styles, p_sheet, p_unk_pres],
        "spot_checks": [sc],
        "declared_total_transforms": 1,
        "declared_scope": "all_transforms",
        "as_of_utc": AS_OF,
    }


def test_benign_complete_shuffle_and_policy_floors() -> None:
    b = _complete_bundle()
    rep = drf.evaluate_doc_roundtrip_fidelity(**b)
    assert rep["verdict"] == "complete_fidelity_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_converter_executed"] is False
    assert rep["denominator"]["faithful_verified_transform_count"] == 1
    assert rep["denominator"]["preserved_part_count"] == 2
    assert rep["denominator"]["changed_part_count"] == 1
    assert rep["denominator"]["dropped_part_count"] == 0
    assert rep["denominator"]["unknown_part_preserved_count"] == 1
    assert rep["denominator"]["spot_check_matched_count"] == 1
    assert rep["denominator"]["tracked_changes_preserved_total"] == 2
    assert rep["denominator"]["comments_preserved_total"] == 1

    ver = drf.verify_doc_roundtrip_fidelity(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled parts list yields identical evaluation seal.
    b_shuf = copy.deepcopy(b)
    random.Random(7).shuffle(b_shuf["parts"])
    r2 = drf.evaluate_doc_roundtrip_fidelity(**b_shuf)
    assert rep["evaluation_seal"] == r2["evaluation_seal"]

    # Boundary policy floors accepted; null policy resolves to DEFAULT_POLICY.
    pol_min = {
        "schema": drf.POLICY_SCHEMA,
        "max_transforms": 1,
        "max_parts": 1,
        "max_spot_checks": 1,
        "max_record_age_seconds": 60,
        "min_text_len": 8,
        "min_spot_checks_per_formula_transform": 1,
    }
    assert drf.validate_policy(pol_min)["min_spot_checks_per_formula_transform"] == 1
    assert drf.validate_policy(None) == drf.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = drf.evaluate_doc_roundtrip_fidelity()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["promotion_eligible"] is False
    assert rep_none["absence_claimable"] is False

    rep_empty = drf.evaluate_doc_roundtrip_fidelity(
        run_id="r-e", surface="portal_hub", node_id="n1",
        transforms=[], parts=[], spot_checks=[],
        declared_total_transforms=None, as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"

    # Unsealed transform => unknown_incomplete.
    b_u = _complete_bundle()
    b_u["transforms"][0]["transform_seal"] = None
    rep_u = drf.evaluate_doc_roundtrip_fidelity(**b_u)
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale records labelled faithful => unknown_incomplete + contradiction.
    b_old = _complete_bundle(recorded_at=T_OLD)
    b_old["declared_label"] = "faithful"
    rep_st = drf.evaluate_doc_roundtrip_fidelity(**b_old)
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True

    # Missing annotation counts => unknown_incomplete.
    b_ann = _complete_bundle()
    b_ann["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1", run_id="run-d1", artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"), output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3, declared_output_part_count=3, declared_dropped_part_count=0,
        has_formulas=True, recalc_claimed_clean=True, structural_valid=True,
        rendered_inspect_status="passed", rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=None, tracked_changes_preserved=None, tracked_changes_dropped=None,
        comments_in=1, comments_preserved=1, comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    assert drf.evaluate_doc_roundtrip_fidelity(**b_ann)["verdict"] == "unknown_incomplete"


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(drf.DocRoundtripFailure):
            drf.validate_policy({"allow_dropped_part_faithful": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 513, 10**400, "10"):
        with pytest.raises(drf.DocRoundtripFailure):
            drf.validate_policy({"max_transforms": bad})
    for bad in (True, False, 0, 101, 10**400, 1.0, math.nan):
        with pytest.raises(drf.DocRoundtripFailure):
            drf.validate_policy({"min_spot_checks_per_formula_transform": bad})
    for flag in drf.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(drf.DocRoundtripFailure, match="policy_floor_violation"):
            drf.validate_policy({flag: True})
        with pytest.raises(drf.DocRoundtripFailure, match="null_policy_field"):
            drf.validate_policy({flag: None})
    for uk in ("trust_all", "skip_recalc_check", "allow_libreoffice"):
        with pytest.raises(drf.DocRoundtripFailure, match="unknown_key"):
            drf.validate_policy({uk: False})
    with pytest.raises(drf.DocRoundtripFailure, match="non_finite_constant"):
        drf.strict_loads('{"x": NaN}')
    with pytest.raises(drf.DocRoundtripFailure, match="duplicate_json_key"):
        drf.strict_loads('{"a": 1, "a": 2}')
    for surf in drf.DE_SCOPED_SURFACES:
        with pytest.raises(drf.DocRoundtripFailure, match="unsupported_surface"):
            drf.evaluate_doc_roundtrip_fidelity(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_dropped_part_recalc_render_repair_and_annotations() -> None:
    # 1. Dropped part without favourable label => partial_fidelity_gaps; WITH faithful label => blocked.
    b_drp = _complete_bundle()
    b_drp["parts"][2] = drf.build_part_record(
        part_id="pt-3", run_id="run-d1", transform_id="tr-1",
        part_path="customXml/item1.xml", part_kind="unknown", disposition="dropped",
        source_digest=_dig("run-d1:cxml"), output_digest=None,
        disposition_reason="Legacy custom schema extension stripped during repack.",
        recorded_at_utc=T_REC,
    )
    b_drp["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1", run_id="run-d1", artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"), output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3, declared_output_part_count=2, declared_dropped_part_count=1,
        has_formulas=True, recalc_claimed_clean=True, structural_valid=True,
        rendered_inspect_status="passed", rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2, tracked_changes_preserved=2, tracked_changes_dropped=0,
        comments_in=1, comments_preserved=1, comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    rep_drp = drf.evaluate_doc_roundtrip_fidelity(**b_drp)
    assert rep_drp["verdict"] == "partial_fidelity_gaps"
    assert rep_drp["promotion_eligible"] is False
    assert rep_drp["denominator"]["dropped_part_count"] == 1
    assert rep_drp["denominator"]["unknown_part_dropped_count"] == 1

    b_drp_lbl = copy.deepcopy(b_drp)
    b_drp_lbl["declared_label"] = "faithful"
    rep_drp_lbl = drf.evaluate_doc_roundtrip_fidelity(**b_drp_lbl)
    assert rep_drp_lbl["verdict"] == "blocked_fidelity_violation"
    assert "dropped_part_fidelity_label_refused" in rep_drp_lbl["refusals"]
    assert rep_drp_lbl["denominator"]["faithful_verified_transform_count"] == 0

    # 2. Unnamed/placeholder dropped part reason refused.
    b_unm = copy.deepcopy(b_drp)
    b_unm["parts"][2] = drf.build_part_record(
        part_id="pt-3", run_id="run-d1", transform_id="tr-1",
        part_path="customXml/item1.xml", part_kind="unknown", disposition="dropped",
        source_digest=_dig("run-d1:cxml"), output_digest=None,
        disposition_reason="TODO", recorded_at_utc=T_REC,
    )
    assert "unnamed_dropped_part_refused" in drf.evaluate_doc_roundtrip_fidelity(**b_unm)["refusals"]

    # 3. Clean recalc claim with ZERO spot-checks stays unknown_incomplete (eval != correctness).
    b_nosc = _complete_bundle()
    b_nosc["spot_checks"] = []
    rep_nosc = drf.evaluate_doc_roundtrip_fidelity(**b_nosc)
    assert rep_nosc["verdict"] == "unknown_incomplete"
    assert rep_nosc["denominator"]["recalc_without_spot_check_count"] == 1

    # 4. Clean recalc claim with spot-check value mismatch => blocked.
    b_mm = _complete_bundle()
    b_mm["spot_checks"][0] = drf.build_spot_check_record(
        spot_check_id="sc-1", run_id="run-d1", transform_id="tr-1",
        cell_ref="Sheet1!B4", expected_value="1420", observed_value="1400",
        evidence_digest=_dig("run-d1:sc1-mm"), recorded_at_utc=T_REC,
    )
    rep_mm = drf.evaluate_doc_roundtrip_fidelity(**b_mm)
    assert rep_mm["verdict"] == "blocked_fidelity_violation"
    assert "recalc_clean_contradicts_spot_check_refused" in rep_mm["refusals"]
    assert rep_mm["denominator"]["spot_check_mismatch_count"] == 1

    # 5. Structural valid does NOT upgrade missing rendered inspection (not_run => unknown_incomplete).
    b_nr = _complete_bundle()
    b_nr["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1", run_id="run-d1", artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"), output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3, declared_output_part_count=3, declared_dropped_part_count=0,
        has_formulas=True, recalc_claimed_clean=True, structural_valid=True,
        rendered_inspect_status="not_run", rendered_inspect_digest=None,
        tracked_changes_in=2, tracked_changes_preserved=2, tracked_changes_dropped=0,
        comments_in=1, comments_preserved=1, comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    assert drf.evaluate_doc_roundtrip_fidelity(**b_nr)["verdict"] == "unknown_incomplete"

    # 6. Unverified validator repair refused.
    b_rep = _complete_bundle()
    b_rep["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1", run_id="run-d1", artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"), output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3, declared_output_part_count=3, declared_dropped_part_count=0,
        has_formulas=True, recalc_claimed_clean=True, structural_valid=True,
        validator_repair_count=2, post_repair_revalidated=False,
        rendered_inspect_status="passed", rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2, tracked_changes_preserved=2, tracked_changes_dropped=0,
        comments_in=1, comments_preserved=1, comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    assert "repair_unverified_refused" in drf.evaluate_doc_roundtrip_fidelity(**b_rep)["refusals"]

    # 7. Dropped comments/tracked changes: partial without label, blocked WITH faithful label.
    b_cm = _complete_bundle()
    b_cm["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1", run_id="run-d1", artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"), output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3, declared_output_part_count=3, declared_dropped_part_count=0,
        has_formulas=True, recalc_claimed_clean=True, structural_valid=True,
        rendered_inspect_status="passed", rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2, tracked_changes_preserved=2, tracked_changes_dropped=0,
        comments_in=2, comments_preserved=1, comments_dropped=1,
        recorded_at_utc=T_REC,
    )
    assert drf.evaluate_doc_roundtrip_fidelity(**b_cm)["verdict"] == "partial_fidelity_gaps"
    b_cm["declared_label"] = "lossless"
    assert "dropped_annotation_refused" in drf.evaluate_doc_roundtrip_fidelity(**b_cm)["refusals"]

    # 8. Preserved part with differing digests refused.
    b_dig = _complete_bundle()
    b_dig["parts"][0] = drf.build_part_record(
        part_id="pt-1", run_id="run-d1", transform_id="tr-1",
        part_path="xl/styles.xml", part_kind="styles", disposition="preserved",
        source_digest=_dig("s1"), output_digest=_dig("s2"), recorded_at_utc=T_REC,
    )
    assert "label_contradicts_shape_refused" in drf.evaluate_doc_roundtrip_fidelity(**b_dig)["refusals"]

    # 9. Denominator abuse: subset presented whole & duplicate part.
    b_sub = _complete_bundle()
    b_sub["declared_total_transforms"] = 4
    b_sub["declared_scope"] = "fleetwide"
    assert "subset_presented_whole_refused" in drf.evaluate_doc_roundtrip_fidelity(**b_sub)["refusals"]

    b_dup = _complete_bundle()
    b_dup["parts"].append(copy.deepcopy(b_dup["parts"][0]))
    rep_dup = drf.evaluate_doc_roundtrip_fidelity(**b_dup)
    assert "duplicate_part_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["duplicate_part_count"] == 1

    # 10. Identifier-shaped tokens refused & redacted across report, KG, projections.
    for bad_tok in ("user@srv01", "srv01.xyz", "srv01", "/home/acct1/doc.xlsx"):
        b_id = _complete_bundle()
        b_id["declared_label"] = f"Check {bad_tok}"
        rep_id = drf.evaluate_doc_roundtrip_fidelity(**b_id)
        assert rep_id["verdict"] == "blocked_fidelity_violation", bad_tok
        assert "identifier_shaped_token_refused" in rep_id["refusals"], bad_tok
        assert bad_tok not in json.dumps(rep_id), bad_tok
        assert bad_tok not in json.dumps(drf.export_doc_roundtrip_kg_triples(rep_id)), bad_tok
        for fn in (drf.project_to_portal_hub, drf.project_to_model_gateway, drf.project_to_policy_compile):
            assert bad_tok not in json.dumps(fn(rep_id)), bad_tok


def test_forgery_reseal_replay_and_export_verification() -> None:
    b_ok = _complete_bundle()
    rep_ok = drf.evaluate_doc_roundtrip_fidelity(**b_ok)

    # Missing seal raises DocRoundtripFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(drf.DocRoundtripFailure):
        drf.export_doc_roundtrip_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep_ok)
    tampered["denominator"]["faithful_verified_transform_count"] = 99
    with pytest.raises(drf.DocRoundtripFailure, match="forged_evaluation_seal"):
        drf.export_doc_roundtrip_kg_triples(tampered)

    # Re-sealed verdict flip from partial (dropped comment) to complete rejected.
    b_cm = _complete_bundle()
    b_cm["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1", run_id="run-d1", artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"), output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3, declared_output_part_count=3, declared_dropped_part_count=0,
        has_formulas=True, recalc_claimed_clean=True, structural_valid=True,
        rendered_inspect_status="passed", rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2, tracked_changes_preserved=2, tracked_changes_dropped=0,
        comments_in=2, comments_preserved=1, comments_dropped=1,
        recorded_at_utc=T_REC,
    )
    rep_part = drf.evaluate_doc_roundtrip_fidelity(**b_cm)
    flip = copy.deepcopy(rep_part)
    flip["verdict"] = "complete_fidelity_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = drf.compute_evaluation_seal(flip)
    with pytest.raises(drf.DocRoundtripFailure, match="rederivation_mismatch"):
        drf.export_doc_roundtrip_kg_triples(flip)

    # Cross-surface / cross-run replay mismatch rejected.
    with pytest.raises(drf.DocRoundtripFailure, match="replay_mismatch"):
        drf.verify_doc_roundtrip_fidelity(rep_ok, surface="model_gateway")
    with pytest.raises(drf.DocRoundtripFailure, match="replay_mismatch"):
        drf.verify_doc_roundtrip_fidelity(rep_ok, run_id="other-run")

    # No-source verify & export explicitly labeled; source re-derivation confirmed.
    assert drf.verify_doc_roundtrip_fidelity(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert drf.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = drf.export_doc_roundtrip_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = drf.export_doc_roundtrip_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_item0_formula_shape_digest_relation_dirty_recalc_and_minor_bounds() -> None:
    # (1) formula_sheet part present while has_formulas=False and zero spot-checks MUST NOT complete/promote.
    b_fshape = _complete_bundle()
    b_fshape["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1",
        run_id="run-d1",
        artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"),
        output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3,
        declared_output_part_count=3,
        declared_dropped_part_count=0,
        has_formulas=False,
        recalc_claimed_clean=False,
        structural_valid=True,
        rendered_inspect_status="passed",
        rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=1,
        comments_preserved=1,
        comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    b_fshape["spot_checks"] = []
    rep_fshape = drf.evaluate_doc_roundtrip_fidelity(**b_fshape)
    assert rep_fshape["verdict"] == "blocked_fidelity_violation"
    assert rep_fshape["promotion_eligible"] is False
    assert "label_contradicts_shape_refused" in rep_fshape["refusals"]
    assert any("formula_flag_contradicts_part_shape" in c for c in rep_fshape["contradictions"])
    assert rep_fshape["denominator"]["recalc_without_spot_check_count"] == 1

    # Benign control: no formula_sheet part + has_formulas=False + zero spot-checks still completes.
    b_nof = copy.deepcopy(b_fshape)
    b_nof["parts"][1] = drf.build_part_record(
        part_id="pt-2",
        run_id="run-d1",
        transform_id="tr-1",
        part_path="word/document.xml",
        part_kind="content",
        disposition="changed",
        source_digest=_dig("run-d1:doc:in"),
        output_digest=_dig("run-d1:doc:out"),
        recorded_at_utc=T_REC,
    )
    rep_nof = drf.evaluate_doc_roundtrip_fidelity(**b_nof)
    assert rep_nof["verdict"] == "complete_fidelity_verified"
    assert rep_nof["promotion_eligible"] is True

    # (2a) Changed part with equal source/output artifact digests refuses.
    b_eq = _complete_bundle()
    b_eq["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1",
        run_id="run-d1",
        artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:same"),
        output_artifact_digest=_dig("run-d1:same"),
        declared_source_part_count=3,
        declared_output_part_count=3,
        declared_dropped_part_count=0,
        has_formulas=True,
        recalc_claimed_clean=True,
        structural_valid=True,
        rendered_inspect_status="passed",
        rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=1,
        comments_preserved=1,
        comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    rep_eq = drf.evaluate_doc_roundtrip_fidelity(**b_eq)
    assert rep_eq["verdict"] == "blocked_fidelity_violation"
    assert "artifact_digest_contradicts_parts_refused" in rep_eq["refusals"]
    assert any("artifact_digest_unchanged_with_mutated_parts" in c for c in rep_eq["contradictions"])

    # (2b) All parts preserved with differing source/output artifact digests refuses.
    b_pres_chg = _complete_bundle()
    b_pres_chg["parts"][1] = drf.build_part_record(
        part_id="pt-2",
        run_id="run-d1",
        transform_id="tr-1",
        part_path="xl/worksheets/sheet1.xml",
        part_kind="formula_sheet",
        disposition="preserved",
        source_digest=_dig("run-d1:sheet1:same"),
        output_digest=_dig("run-d1:sheet1:same"),
        recorded_at_utc=T_REC,
    )
    rep_pc = drf.evaluate_doc_roundtrip_fidelity(**b_pres_chg)
    assert rep_pc["verdict"] == "blocked_fidelity_violation"
    assert "artifact_digest_contradicts_parts_refused" in rep_pc["refusals"]
    assert any("artifact_digest_changed_with_all_parts_preserved" in c for c in rep_pc["contradictions"])

    # Benign control: all parts preserved with matching source/output artifact digests completes.
    b_pres_ok = copy.deepcopy(b_pres_chg)
    b_pres_ok["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1",
        run_id="run-d1",
        artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:same-all"),
        output_artifact_digest=_dig("run-d1:same-all"),
        declared_source_part_count=3,
        declared_output_part_count=3,
        declared_dropped_part_count=0,
        has_formulas=True,
        recalc_claimed_clean=True,
        structural_valid=True,
        rendered_inspect_status="passed",
        rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=1,
        comments_preserved=1,
        comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    rep_pok = drf.evaluate_doc_roundtrip_fidelity(**b_pres_ok)
    assert rep_pok["verdict"] == "complete_fidelity_verified"
    assert rep_pok["promotion_eligible"] is True

    # (3) Formulas + dirty recalc (recalc_claimed_clean=False) + matched spot-check caps at partial_fidelity_gaps.
    b_dirty = _complete_bundle()
    b_dirty["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1",
        run_id="run-d1",
        artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"),
        output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3,
        declared_output_part_count=3,
        declared_dropped_part_count=0,
        has_formulas=True,
        recalc_claimed_clean=False,
        structural_valid=True,
        rendered_inspect_status="passed",
        rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=1,
        comments_preserved=1,
        comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    rep_dirty = drf.evaluate_doc_roundtrip_fidelity(**b_dirty)
    assert rep_dirty["verdict"] == "partial_fidelity_gaps"
    assert rep_dirty["promotion_eligible"] is False
    assert rep_dirty["transform_audits"][0]["recalc_verified_by_spot_checks"] is False
    assert any("formula_recalc_not_clean" in c for c in rep_dirty["contradictions"])

    # Re-sealed flip of dirty recalc to complete must fail internal consistency verification.
    flip_dirty = copy.deepcopy(rep_dirty)
    flip_dirty["verdict"] = "complete_fidelity_verified"
    flip_dirty["claim_blocked"] = False
    flip_dirty["partial"] = False
    flip_dirty["promotion_eligible"] = True
    flip_dirty["transform_audits"][0]["faithful_verified"] = True
    flip_dirty["denominator"]["faithful_verified_transform_count"] = 1
    flip_dirty["evaluation_seal"] = drf.compute_evaluation_seal(flip_dirty)
    with pytest.raises(drf.DocRoundtripFailure, match="rederivation_mismatch"):
        drf.export_doc_roundtrip_kg_triples(flip_dirty)

    # (4a) Placeholder/error spot-check values equal on both sides stay unknown (never matched).
    for bad_val in ("todo", "NaN", "error", "#DIV/0!", "#REF!", "#NAME?", "Inf"):
        b_ph = _complete_bundle()
        b_ph["spot_checks"][0] = drf.build_spot_check_record(
            spot_check_id="sc-1",
            run_id="run-d1",
            transform_id="tr-1",
            cell_ref="Sheet1!B4",
            expected_value=bad_val,
            observed_value=bad_val,
            evidence_digest=_dig(f"run-d1:ph:{bad_val}"),
            recorded_at_utc=T_REC,
        )
        rep_ph = drf.evaluate_doc_roundtrip_fidelity(**b_ph)
        assert rep_ph["verdict"] == "unknown_incomplete", bad_val
        assert rep_ph["denominator"]["spot_check_matched_count"] == 0, bad_val
        assert rep_ph["denominator"]["spot_check_unknown_count"] == 1, bad_val

    # (4b) Garbage cell_ref rejected; valid A1/range refs accepted.
    for bad_ref in ("garbage", "Sheet1!notacell", "A0", "123", "AAAA1", "foo-bar"):
        with pytest.raises(drf.DocRoundtripFailure, match="invalid_cell_ref"):
            drf.build_spot_check_record(
                spot_check_id="sc-1",
                run_id="run-d1",
                transform_id="tr-1",
                cell_ref=bad_ref,
                expected_value="10",
                observed_value="10",
                evidence_digest=_dig("run-d1:ref"),
                recorded_at_utc=T_REC,
            )
    for ok_ref in ("B4", "Sheet1!B4", "$A$1:$C$10", "Summary!AA12"):
        sc_ok = drf.build_spot_check_record(
            spot_check_id="sc-1",
            run_id="run-d1",
            transform_id="tr-1",
            cell_ref=ok_ref,
            expected_value="10",
            observed_value="10",
            evidence_digest=_dig(f"run-d1:ref:{ok_ref}"),
            recorded_at_utc=T_REC,
        )
        assert sc_ok["cell_ref"] == ok_ref

    # (4c) Validator repair magnitude bounded: 9999 raises out_of_bounds; 11 caps at partial_fidelity_gaps; 10 completes caveated.
    with pytest.raises(drf.DocRoundtripFailure, match="out_of_bounds"):
        drf.build_transform_record(
            transform_id="tr-1",
            run_id="run-d1",
            artifact_id="Case-A-Workbook",
            artifact_format="xlsx",
            source_artifact_digest=_dig("run-d1:src"),
            output_artifact_digest=_dig("run-d1:out"),
            declared_source_part_count=3,
            declared_output_part_count=3,
            declared_dropped_part_count=0,
            has_formulas=True,
            recalc_claimed_clean=True,
            structural_valid=True,
            validator_repair_count=9999,
            post_repair_revalidated=True,
            rendered_inspect_status="passed",
            rendered_inspect_digest=_dig("run-d1:render"),
            recorded_at_utc=T_REC,
        )

    b_r11 = _complete_bundle()
    b_r11["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1",
        run_id="run-d1",
        artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"),
        output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3,
        declared_output_part_count=3,
        declared_dropped_part_count=0,
        has_formulas=True,
        recalc_claimed_clean=True,
        structural_valid=True,
        validator_repair_count=11,
        post_repair_revalidated=True,
        rendered_inspect_status="passed",
        rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=1,
        comments_preserved=1,
        comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    rep_r11 = drf.evaluate_doc_roundtrip_fidelity(**b_r11)
    assert rep_r11["verdict"] == "partial_fidelity_gaps"
    assert rep_r11["promotion_eligible"] is False
    assert any("high_validator_repair_count" in c for c in rep_r11["contradictions"])

    b_r10 = _complete_bundle()
    b_r10["transforms"][0] = drf.build_transform_record(
        transform_id="tr-1",
        run_id="run-d1",
        artifact_id="Case-A-Workbook",
        artifact_format="xlsx",
        source_artifact_digest=_dig("run-d1:src"),
        output_artifact_digest=_dig("run-d1:out"),
        declared_source_part_count=3,
        declared_output_part_count=3,
        declared_dropped_part_count=0,
        has_formulas=True,
        recalc_claimed_clean=True,
        structural_valid=True,
        validator_repair_count=10,
        post_repair_revalidated=True,
        rendered_inspect_status="passed",
        rendered_inspect_digest=_dig("run-d1:render"),
        tracked_changes_in=2,
        tracked_changes_preserved=2,
        tracked_changes_dropped=0,
        comments_in=1,
        comments_preserved=1,
        comments_dropped=0,
        recorded_at_utc=T_REC,
    )
    rep_r10 = drf.evaluate_doc_roundtrip_fidelity(**b_r10)
    assert rep_r10["verdict"] == "complete_fidelity_verified"
    assert any("validator_repairs_applied" in c for c in rep_r10["caveats"])
