"""Core unit tests & full negative-test matrix for Pylibs #3 spatial-provenance document extraction."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import spatial_provenance as sp  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
STALE_T = "2026-12-20T00:00:00Z"
FUTURE_T = "2026-12-28T12:00:00Z"


def _doc_and_passages(*, fmt: str = "text_grid/1", ts: str = T1, dpc: int | None = None, **kw) -> tuple[dict, list[dict]]:
    pages = [
        {
            "page_number": 1,
            "width": 612.0,
            "height": 792.0,
            "spans": [
                {"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0, "text": "Clause alpha verbatim.", "method": "native", "confidence_low": 1.0, "confidence_high": 1.0},
                {"x0": 10.0, "y0": 50.0, "x1": 220.0, "y1": 66.0, "text": "Scanned beta note.", "method": "ocr", "confidence_low": 0.72, "confidence_high": 0.88},
            ],
        }
    ]
    doc = sp.build_source_document(document_id="doc-case-a", fmt=fmt, pages=pages, captured_at_utc=ts, declared_page_count=dpc, **kw)
    p_native = sp.build_passage(
        passage_id="p-1",
        source_digest=doc["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    p_ocr = sp.build_passage(
        passage_id="p-2",
        source_digest=doc["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 50.0, "x1": 220.0, "y1": 66.0},
        text="Scanned beta note.",
        extraction_method="ocr",
        confidence_interval={"low": 0.72, "high": 0.88},
    )
    return doc, [p_native, p_ocr]


def _native_only_doc_and_passage() -> tuple[dict, dict]:
    pages = [
        {
            "page_number": 1,
            "width": 612.0,
            "height": 792.0,
            "spans": [
                {"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0, "text": "Clause alpha verbatim.", "method": "native", "confidence_low": 1.0, "confidence_high": 1.0},
            ],
        }
    ]
    doc = sp.build_source_document(document_id="doc-case-a-nat", fmt="text_grid/1", pages=pages, captured_at_utc=T1)
    p = sp.build_passage(
        passage_id="p-1",
        source_digest=doc["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    return doc, p


def test_core_native_verified_ocr_uncertain_and_plain_lines_parser() -> None:
    doc_nat, p_nat = _native_only_doc_and_passage()
    doc, passages = _doc_and_passages()
    # Native-only full-span doc -> completed_verified!
    r_nat = sp.evaluate_spatial_provenance(
        run_id="r-nat", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc_nat, passages=[p_nat]
    )
    assert r_nat["verdict"] == "completed_verified"
    assert r_nat["complete"] is True
    assert r_nat["partial"] is False
    assert r_nat["claim_blocked"] is False
    assert r_nat["summarized_at_ingest"] is False
    assert r_nat["absence_claimable"] is False
    assert r_nat["denominator"]["native_verified_count"] == 1
    assert r_nat["denominator"]["source_span_count"] == 1
    assert r_nat["denominator"]["extracted_span_count"] == 1
    assert r_nat["denominator"]["unextracted_span_count"] == 0
    assert r_nat["denominator"]["span_coverage_complete"] is True

    # Native + OCR -> partial_ocr_uncertain (OCR never hidden or labelled native)!
    r_ocr = sp.evaluate_spatial_provenance(
        run_id="r-ocr", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc, passages=passages
    )
    assert r_ocr["verdict"] == "partial_ocr_uncertain"
    assert r_ocr["complete"] is False
    assert r_ocr["claim_blocked"] is True
    assert r_ocr["denominator"]["native_verified_count"] == 1
    assert r_ocr["denominator"]["ocr_uncertain_count"] == 1

    # Own plain_lines/1 parser preserves verbatim lines & bboxes -> completed_verified!
    pl_doc, pl_passages = sp.parse_plain_lines_document(
        document_id="doc-lines-1", raw_text="Line one\nLine two\nLine three", captured_at_utc=T1
    )
    r_pl = sp.evaluate_spatial_provenance(
        run_id="r-pl", surface="webxtract", as_of_utc=AS_OF, source_document=pl_doc, passages=pl_passages
    )
    assert r_pl["verdict"] == "completed_verified"
    assert r_pl["denominator"]["native_verified_count"] == 3


def test_missing_empty_null_and_unsupported_format() -> None:
    r_none = sp.evaluate_spatial_provenance()
    assert r_none["verdict"] == "incomplete"
    assert r_none["complete"] is False
    assert r_none["absence_claimable"] is False

    # Unsupported format (pdf) -> unknown (NEVER empty/complete)!
    doc_pdf, ps_pdf = _doc_and_passages(fmt="pdf")
    r_pdf = sp.evaluate_spatial_provenance(
        run_id="r-pdf", surface="webxtract", as_of_utc=AS_OF, source_document=doc_pdf, passages=ps_pdf
    )
    assert r_pdf["verdict"] == "unknown"
    assert r_pdf["format_supported"] is False
    assert r_pdf["complete"] is False
    assert "unsupported_format:pdf" in r_pdf["reasons"]

    # Empty document / empty passages -> unknown!
    doc_ok, _ = _doc_and_passages()
    r_empty = sp.evaluate_spatial_provenance(
        run_id="r-emp", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc_ok, passages=[]
    )
    assert r_empty["verdict"] == "unknown"
    assert "empty_document_or_passages" in r_empty["reasons"]

    # Missing bbox -> incomplete (provenance unknown, never fabricated)!
    p_nobb = sp.build_passage(
        passage_id="p-nobb",
        source_digest=doc_ok["source_digest"],
        page_number=1,
        bbox=None,
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    r_nobb = sp.evaluate_spatial_provenance(
        run_id="r-nobb", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc_ok, passages=[p_nobb]
    )
    assert r_nobb["verdict"] == "incomplete"
    assert r_nobb["denominator"]["missing_bbox_count"] == 1

    # Unsealed passage -> incomplete!
    p_uns = copy.deepcopy(sp.build_passage(
        passage_id="p-uns",
        source_digest=doc_ok["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    ))
    del p_uns["passage_seal"]
    r_uns = sp.evaluate_spatial_provenance(
        run_id="r-uns", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc_ok, passages=[p_uns]
    )
    assert r_uns["verdict"] == "incomplete"
    assert r_uns["denominator"]["unsealed_count"] == 1


def test_tailored_abuse_bbox_page_count_ocr_as_native_coords_and_duplicates() -> None:
    doc, passages = _doc_and_passages()

    # Bbox out of page (x1 > width and negative y0)!
    p_oob = sp.build_passage(
        passage_id="p-oob",
        source_digest=doc["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": -5.0, "x1": 900.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    r_oob = sp.evaluate_spatial_provenance(
        run_id="r-oob", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc, passages=[p_oob]
    )
    assert r_oob["verdict"] == "blocked_relocation_mismatch"
    assert "bbox_out_of_page" in r_oob["reasons"]

    # Page count mismatch!
    doc_pcm, ps_pcm = _doc_and_passages(dpc=5)
    r_pcm = sp.evaluate_spatial_provenance(
        run_id="r-pcm", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc_pcm, passages=[ps_pcm[0]]
    )
    assert r_pcm["verdict"] == "blocked_relocation_mismatch"
    assert "page_count_mismatch" in r_pcm["reasons"]

    # OCR text labelled native -> blocked + contradiction named!
    p_lie_nat = sp.build_passage(
        passage_id="p-lie",
        source_digest=doc["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 50.0, "x1": 220.0, "y1": 66.0},
        text="Scanned beta note.",
        extraction_method="native",
        declared_method="native",
        declared_label="verified",
        confidence_interval={"low": 0.99, "high": 1.0},
    )
    r_lie = sp.evaluate_spatial_provenance(
        run_id="r-lie", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc, passages=[p_lie_nat]
    )
    assert r_lie["verdict"] == "blocked_relocation_mismatch"
    assert "ocr_labelled_as_native:p-lie" in r_lie["contradictions"]

    # Passage not at coordinates & wrong text at coordinates!
    p_wrong_coord = sp.build_passage(
        passage_id="p-wc",
        source_digest=doc["source_digest"],
        page_number=1,
        bbox={"x0": 300.0, "y0": 300.0, "x1": 400.0, "y1": 320.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    r_wc = sp.evaluate_spatial_provenance(
        run_id="r-wc", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc, passages=[p_wrong_coord]
    )
    assert r_wc["verdict"] == "blocked_relocation_mismatch"
    assert "passage_not_at_coordinates" in r_wc["reasons"]

    # Duplicate passage under distinct ID never inflates distinct_verified_count!
    doc_nat, p_nat = _native_only_doc_and_passage()
    p_dup = sp.build_passage(
        passage_id="p-1-copy",
        source_digest=doc_nat["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    r_dup = sp.evaluate_spatial_provenance(
        run_id="r-dup", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc_nat, passages=[p_nat, p_dup]
    )
    assert r_dup["verdict"] == "partial_ocr_uncertain"
    assert r_dup["denominator"]["passage_count"] == 2
    assert r_dup["denominator"]["distinct_verified_count"] == 1
    assert r_dup["denominator"]["duplicate_count"] == 1
    assert r_dup["denominator"]["source_span_count"] == 1
    assert r_dup["denominator"]["extracted_span_count"] == 1
    assert r_dup["denominator"]["unextracted_span_count"] == 0

    # Duplicate passage_id raises!
    with pytest.raises(sp.SpatialProvenanceFailure, match="duplicate_passage_id"):
        sp.evaluate_spatial_provenance(
            run_id="r-dupid", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc, passages=[passages[0], passages[0]]
        )


def test_type_coercion_policy_flips_forgery_stale_future_and_subset_as_fleet() -> None:
    for bad_k in (
        "trust_ocr_as_native",
        "skip_relocation",
        "allow_missing_bbox",
        "allow_unsupported_format",
        "trust_label",
        "allow_summarized",
        "skip_stale_check",
    ):
        with pytest.raises(sp.SpatialProvenanceFailure, match="policy_floor_violation"):
            sp.validate_policy({bad_k: True})
        with pytest.raises(sp.SpatialProvenanceFailure, match="type_error"):
            sp.validate_policy({bad_k: "false"})
    with pytest.raises(sp.SpatialProvenanceFailure, match="unknown_policy_key"):
        sp.validate_policy({"bypass_bbox": True})
    with pytest.raises(sp.SpatialProvenanceFailure, match="null_policy_field"):
        sp.validate_policy({"min_ocr_confidence": None})
    with pytest.raises(sp.SpatialProvenanceFailure, match="type_error"):
        sp.validate_policy({"max_pages": True})
    for bad_b in (0, -2, 10**400, 2.5):
        with pytest.raises(sp.SpatialProvenanceFailure):
            sp.validate_policy({"max_pages": bad_b})
    with pytest.raises(sp.SpatialProvenanceFailure, match="non_finite_json"):
        sp.strict_loads('{"x": NaN}')
    with pytest.raises(sp.SpatialProvenanceFailure, match="non_finite_json"):
        sp.strict_loads('{"x": Infinity}')
    with pytest.raises(sp.SpatialProvenanceFailure, match="duplicate_json_key"):
        sp.strict_loads('{"a": 1, "a": 2}')

    # Stale & future document!
    doc_st, ps_st = _doc_and_passages(ts=STALE_T)
    assert sp.evaluate_spatial_provenance(run_id="r-st", surface="webxtract", as_of_utc=AS_OF, source_document=doc_st, passages=[ps_st[0]])["verdict"] == "stale_record"

    doc_fut, ps_fut = _doc_and_passages(ts=FUTURE_T)
    with pytest.raises(sp.SpatialProvenanceFailure, match="future_timestamp"):
        sp.evaluate_spatial_provenance(run_id="r-fut", surface="webxtract", as_of_utc=AS_OF, source_document=doc_fut, passages=[ps_fut[0]])

    # Subset presented as fleet never reads completed_verified!
    doc, ps = _doc_and_passages()
    r_sub = sp.evaluate_spatial_provenance(
        run_id="r-sub", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc, passages=[ps[0]], declared_scope="fleet"
    )
    assert r_sub["verdict"] == "incomplete"
    assert r_sub["complete"] is False
    assert r_sub["claim_blocked"] is True
    assert "subset_presented_as_fleet_whole" in r_sub["contradictions"]

    # Missing seal on KG export raises SpatialProvenanceFailure (never raw KeyError).
    with pytest.raises(sp.SpatialProvenanceFailure, match="missing_report_fields"):
        sp.export_spatial_provenance_kg_triples({"run_id": "x"})

    # Clean verified report + source verification + re-sealed forgery rejection across ALL no-source surfaces!
    doc_nat, p_nat = _native_only_doc_and_passage()
    r_ok = sp.evaluate_spatial_provenance(
        run_id="r-ok", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc_nat, passages=[p_nat]
    )
    assert r_ok["verdict"] == "completed_verified"
    assert sp.verify_spatial_provenance_evaluation(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert (
        sp.verify_spatial_provenance_evaluation(
            r_ok, run_id="r-ok", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc_nat, passages=[p_nat]
        )["verified"]
        is True
    )
    for mut in (
        lambda r: r.update({"verdict": "partial_ocr_uncertain"}),
        lambda r: r["denominator"].update({"native_verified_count": 9}),
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"summarized_at_ingest": True}),
        lambda r: r.update({"recorded_at_utc": FUTURE_T}),
        lambda r: r.update({"source_digest": None}),
        lambda r: r.update({"skip_relocation": True}),
        lambda r: r.update({"declared_scope": "fleet"}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = sp.compute_evaluation_seal(forged)
        for fn in (
            sp.verify_spatial_provenance_evaluation,
            sp.export_spatial_provenance_kg_triples,
            sp.project_to_knowledge_image,
            sp.project_to_webxtract,
            sp.project_to_corpus_ingest,
        ):
            with pytest.raises(sp.SpatialProvenanceFailure):
                fn(forged)


def test_determinism_boundary_floor_and_card_parity() -> None:
    pol = sp.validate_policy({"max_pages": 1, "max_record_age_seconds": sp.MAX_RECORD_AGE_FLOOR})
    boundary_ts = "2026-12-27T11:59:00Z"  # exactly 60s == MAX_RECORD_AGE_FLOOR
    doc, ps = _doc_and_passages(ts=boundary_ts)
    r1 = sp.evaluate_spatial_provenance(run_id="r-det", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc, passages=ps, policy=pol)
    r2 = sp.evaluate_spatial_provenance(run_id="r-det", surface="corpus_ingest", as_of_utc=AS_OF, source_document=doc, passages=list(reversed(ps)), policy=pol)
    assert r1["evaluation_seal"] == r2["evaluation_seal"]
    assert r1["verdict"] == "partial_ocr_uncertain"  # boundary timestamp accepted (not stale_record!)

    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.spatial_provenance",
        "ocr_uncertain",
        "live_liteparse_runtime",
        "live_tesseract_ocr_engine",
        "live_pdf_raster_renderer",
    ):
        assert marker in c_a


def test_item0_subset_scope_synonyms_and_shape_derived_span_coverage() -> None:
    """Permanent negative test (Pylibs #3 residual 1): subset never completes under any scope synonym."""
    doc, ps = _doc_and_passages()  # 2 spans (1 native, 1 ocr)
    for scope in (
        None,
        "document",
        "all",
        "complete",
        "full_document",
        "entire_document",
        "fleet-wide",
        "fleet_wide",
        "whole_document",
        "custom_unlisted_synonym",
    ):
        r = sp.evaluate_spatial_provenance(
            run_id="r-sub-syn",
            surface="knowledge_image",
            as_of_utc=AS_OF,
            source_document=doc,
            passages=[ps[0]],
            declared_scope=scope,
        )
        assert r["verdict"] == "incomplete", f"scope={scope!r} unexpectedly returned {r['verdict']}"
        assert r["complete"] is False
        assert r["claim_blocked"] is True
        assert r["denominator"]["source_span_count"] == 2
        assert r["denominator"]["extracted_span_count"] == 1
        assert r["denominator"]["unextracted_span_count"] == 1
        assert r["denominator"]["span_coverage_complete"] is False
        assert "subset_unextracted_spans" in r["reasons"]
        kg = sp.export_spatial_provenance_kg_triples(r)
        assert any(t["predicate"] == "spprov_complete" and t["object"] == "false" for t in kg["triples"])
        assert any(t["predicate"] == "spprov_unextracted_span_count" and t["object"] == "1" for t in kg["triples"])
        for proj_fn in (sp.project_to_knowledge_image, sp.project_to_webxtract, sp.project_to_corpus_ingest):
            proj = proj_fn(r)
            assert proj["complete"] is False
            assert proj["claim_blocked"] is True

    # Re-sealed flip claiming completed_verified with unextracted spans fails closed on every no-source surface.
    r_sub = sp.evaluate_spatial_provenance(
        run_id="r-sub-flip", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc, passages=[ps[0]], declared_scope="full_document"
    )
    forged = copy.deepcopy(r_sub)
    forged.update({"verdict": "completed_verified", "partial": False, "complete": True, "claim_blocked": False})
    forged["evaluation_seal"] = sp.compute_evaluation_seal(forged)
    for fn in (
        sp.verify_spatial_provenance_evaluation,
        sp.export_spatial_provenance_kg_triples,
        sp.project_to_knowledge_image,
        sp.project_to_webxtract,
        sp.project_to_corpus_ingest,
    ):
        with pytest.raises(sp.SpatialProvenanceFailure):
            fn(forged)


def test_item0_no_source_null_required_fields_rejected_everywhere() -> None:
    """Permanent negative test (Pylibs #3 residual 2): no-source verify/KG/projections reject null required fields."""
    doc_nat, p_nat = _native_only_doc_and_passage()
    r_ok = sp.evaluate_spatial_provenance(
        run_id="r-ok-null", surface="knowledge_image", as_of_utc=AS_OF, source_document=doc_nat, passages=[p_nat]
    )
    assert r_ok["verdict"] == "completed_verified"

    top_muts = (
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"limitations": None}),
        lambda r: r.update({"wired_surfaces": None}),
        lambda r: r.update({"de_scoped_surfaces": None}),
        lambda r: r.update({"unwired_surfaces_status": None}),
        lambda r: r.update({"reasons": None}),
        lambda r: r.update({"contradictions": None}),
        lambda r: r.update({"policy_hash": None}),
    )
    audit_muts = (
        lambda r: r["passage_audits"][0].update({"confidence_interval": None}),
        lambda r: r["passage_audits"][0].update({"extraction_method": None}),
        lambda r: r["passage_audits"][0].update({"page_number": None}),
        lambda r: r["passage_audits"][0].update({"source_digest": None}),
        lambda r: r["passage_audits"][0].update({"text_digest": None}),
        lambda r: r["passage_audits"][0].update({"passage_seal_present": None}),
        lambda r: r["passage_audits"][0].update({"reasons": None}),
        lambda r: r["passage_audits"][0].update({"contradictions": None}),
        lambda r: r["passage_audits"][0].update({"bbox": None}),
    )
    for mut in top_muts + audit_muts:
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = sp.compute_evaluation_seal(forged)
        for fn in (
            sp.verify_spatial_provenance_evaluation,
            sp.export_spatial_provenance_kg_triples,
            sp.project_to_knowledge_image,
            sp.project_to_webxtract,
            sp.project_to_corpus_ingest,
        ):
            with pytest.raises(sp.SpatialProvenanceFailure):
                fn(forged)
