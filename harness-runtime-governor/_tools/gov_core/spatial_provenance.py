"""Runtime-governor core seam for Pylibs #3 spatial-provenance document extraction.

Wires three live offline governance surfaces:
1. ``knowledge_image`` — verified passage counts & OCR uncertainty projection (``claim_proven: false``).
2. ``webxtract`` — format support & verbatim preservation projection (``summarized_at_ingest: false``).
3. ``corpus_ingest`` — native vs OCR/missing-bbox/duplicate denominator projection.

De-scoped (unwired) surfaces: ``live_liteparse_runtime``,
``live_tesseract_ocr_engine``, ``live_pdf_raster_renderer``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_bytes

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "spatial_provenance.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.spatial_provenance import (  # noqa: E402
    DE_SCOPED_SURFACES,
    SPATIAL_PROVENANCE_LIMITATIONS,
    WIRED_SURFACES,
    SpatialProvenanceFailure,
    evaluate_spatial_provenance,
    export_spatial_provenance_kg_triples,
    project_to_corpus_ingest,
    project_to_knowledge_image,
    project_to_webxtract,
    strict_loads,
)

SPATIAL_PROVENANCE_MANIFEST_SCHEMA = "gov_core.spatial_provenance_manifest/1"
SPATIAL_PROVENANCE_FACET_SCHEMA = "gov_core.spatial_provenance/1"
SPATIAL_PROVENANCE_PIPELINE_REPORT_SCHEMA = "gov_core.spatial_provenance_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "source_document",
        "passages",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SpatialProvenanceFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_spatial_provenance_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case spatial-provenance manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise SpatialProvenanceFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in spatial-provenance manifest: {unknown_manifest}")
    if manifest.get("schema") != SPATIAL_PROVENANCE_MANIFEST_SCHEMA:
        raise SpatialProvenanceFailure("invalid_manifest_schema", f"schema must be {SPATIAL_PROVENANCE_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise SpatialProvenanceFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SpatialProvenanceFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise SpatialProvenanceFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise SpatialProvenanceFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise SpatialProvenanceFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SpatialProvenanceFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise SpatialProvenanceFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise SpatialProvenanceFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "knowledge_image"
        )
        if surface not in WIRED_SURFACES:
            raise SpatialProvenanceFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "fleet_id": fleet_id,
            "as_of_utc": eff_as_of,
            "source_document": c.get("source_document"),
            "passages": c.get("passages"),
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_spatial_provenance(**verify_source)
        kg_obj = export_spatial_provenance_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "verdict": report["verdict"],
                "partial": report["partial"],
                "complete": report["complete"],
                "claim_blocked": report["claim_blocked"],
                "format": report["format"],
                "format_supported": report["format_supported"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "knowledge_image_projection": project_to_knowledge_image(report),
                "webxtract_projection": project_to_webxtract(report),
                "corpus_ingest_projection": project_to_corpus_ingest(report),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": SPATIAL_PROVENANCE_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SPATIAL_PROVENANCE_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="spatial_provenance",
        facets={
            "spatial_provenance": make_facet(
                "spatial_provenance",
                facet_data,
                coverage=CoverageDeclaration(scope="spatial_provenance", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("spatial_provenance", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Spatial-provenance document extraction evaluations across knowledge_image, webxtract, and corpus_ingest (Pylibs #3)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": SPATIAL_PROVENANCE_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_spatial_provenance_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_spatial_provenance_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_spatial_provenance_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, SpatialProvenanceFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_spatial_provenance_manifest", path=str(mp)) from exc
