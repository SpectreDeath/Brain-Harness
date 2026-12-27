"""Synthetic generic-label fixture generator for Pylibs #3 spatial-provenance document extraction."""

from __future__ import annotations

from typing import Any

from _compose import spatial_provenance as sp

AS_OF_UTC = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"


def _doc(doc_id: str, *, fmt: str = "text_grid/1") -> dict[str, Any]:
    pages = [
        {
            "page_number": 1,
            "width": 612.0,
            "height": 792.0,
            "spans": [
                {
                    "x0": 10.0,
                    "y0": 20.0,
                    "x1": 200.0,
                    "y1": 36.0,
                    "text": "Clause alpha verbatim.",
                    "method": "native",
                    "confidence_low": 1.0,
                    "confidence_high": 1.0,
                },
                {
                    "x0": 10.0,
                    "y0": 50.0,
                    "x1": 220.0,
                    "y1": 66.0,
                    "text": "Scanned beta note.",
                    "method": "ocr",
                    "confidence_low": 0.72,
                    "confidence_high": 0.88,
                },
            ],
        }
    ]
    return sp.build_source_document(document_id=doc_id, fmt=fmt, pages=pages, captured_at_utc=T1)


def _doc_native_only(doc_id: str, *, fmt: str = "text_grid/1") -> dict[str, Any]:
    pages = [
        {
            "page_number": 1,
            "width": 612.0,
            "height": 792.0,
            "spans": [
                {
                    "x0": 10.0,
                    "y0": 20.0,
                    "x1": 200.0,
                    "y1": 36.0,
                    "text": "Clause alpha verbatim.",
                    "method": "native",
                    "confidence_low": 1.0,
                    "confidence_high": 1.0,
                },
            ],
        }
    ]
    return sp.build_source_document(document_id=doc_id, fmt=fmt, pages=pages, captured_at_utc=T1)


def make_spatial_provenance_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, incomplete, blocked, and unknown cases."""
    doc_native = _doc_native_only("doc-case-a-native")
    doc_ok = _doc("doc-case-a")
    doc_pdf = _doc("doc-case-f", fmt="pdf")

    p_native_only = sp.build_passage(
        passage_id="p-native-1",
        source_digest=doc_native["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    p_native = sp.build_passage(
        passage_id="p-native-1",
        source_digest=doc_ok["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    p_ocr = sp.build_passage(
        passage_id="p-ocr-1",
        source_digest=doc_ok["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 50.0, "x1": 220.0, "y1": 66.0},
        text="Scanned beta note.",
        extraction_method="ocr",
        confidence_interval={"low": 0.72, "high": 0.88},
    )
    p_ocr_as_native = sp.build_passage(
        passage_id="p-lie-native",
        source_digest=doc_ok["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 50.0, "x1": 220.0, "y1": 66.0},
        text="Scanned beta note.",
        extraction_method="native",
        declared_method="native",
        declared_label="verified",
        confidence_interval={"low": 0.99, "high": 1.0},
    )
    p_missing_bbox = sp.build_passage(
        passage_id="p-missing-bbox",
        source_digest=doc_ok["source_digest"],
        page_number=1,
        bbox=None,
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    p_oob = sp.build_passage(
        passage_id="p-oob",
        source_digest=doc_ok["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": -4.0, "x1": 900.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    p_pdf = sp.build_passage(
        passage_id="p-pdf-1",
        source_digest=doc_pdf["source_digest"],
        page_number=1,
        bbox={"x0": 10.0, "y0": 20.0, "x1": 200.0, "y1": 36.0},
        text="Clause alpha verbatim.",
        extraction_method="native",
        confidence_interval={"low": 1.0, "high": 1.0},
    )
    pol = sp.validate_policy(None)

    return {
        "schema": "gov_core.spatial_provenance_manifest/1",
        "case_id": "Case-SpatialProvenance-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for spatial-provenance document extraction (Pylibs #3).",
        "cases": [
            {
                "run_id": "run-a-completed-verified",
                "surface": "knowledge_image",
                "source_document": doc_native,
                "passages": [p_native_only],
                "policy": pol,
            },
            {
                "run_id": "run-b-partial-ocr-uncertain",
                "surface": "corpus_ingest",
                "source_document": doc_ok,
                "passages": [p_native, p_ocr],
                "policy": pol,
            },
            {
                "run_id": "run-c-blocked-ocr-labelled-native",
                "surface": "corpus_ingest",
                "source_document": doc_ok,
                "passages": [p_ocr_as_native],
                "policy": pol,
            },
            {
                "run_id": "run-d-incomplete-missing-bbox",
                "surface": "knowledge_image",
                "source_document": doc_ok,
                "passages": [p_missing_bbox],
                "policy": pol,
            },
            {
                "run_id": "run-e-blocked-bbox-out-of-page",
                "surface": "webxtract",
                "source_document": doc_ok,
                "passages": [p_oob],
                "policy": pol,
            },
            {
                "run_id": "run-f-unknown-unsupported-format",
                "surface": "webxtract",
                "source_document": doc_pdf,
                "passages": [p_pdf],
                "policy": pol,
            },
        ],
    }
