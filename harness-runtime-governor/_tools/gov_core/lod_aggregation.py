"""Runtime-governor core seam for Pylibs #7 LOD aggregation honesty.

Wires three live offline governance surfaces:
1. ``knowledge_image`` — provenance-bound aggregated summary view (``claim_proven: false``, resolution declared).
2. ``budget_ledger`` — numeric metric/cost LOD rollup preserving min/max extremes and flagged spend anomalies verbatim.
3. ``corpus_ingest`` — corpus/event-stream LOD bucketing with duplicate/flagged point preservation and resolution declaration.

De-scoped (unwired) surfaces: ``live_xy_gpu_renderer``,
``live_webgl_canvas_pipeline``, ``live_dataframe_engine``,
``live_dashboard_streaming_socket``.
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
if (_REPO_ROOT / "_compose" / "lod_aggregation.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.lod_aggregation import (  # noqa: E402
    DE_SCOPED_SURFACES,
    LOD_AGGREGATION_LIMITATIONS,
    WIRED_SURFACES,
    LodAggregationFailure,
    evaluate_lod_aggregation,
    export_lod_aggregation_kg_triples,
    project_to_budget_ledger,
    project_to_corpus_ingest,
    project_to_knowledge_image,
    strict_loads,
)

LOD_AGGREGATION_MANIFEST_SCHEMA = "gov_core.lod_aggregation_manifest/1"
LOD_AGGREGATION_FACET_SCHEMA = "gov_core.lod_aggregation/1"
LOD_AGGREGATION_PIPELINE_REPORT_SCHEMA = "gov_core.lod_aggregation_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "series",
        "points",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise LodAggregationFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_lod_aggregation_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case LOD aggregation manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise LodAggregationFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise LodAggregationFailure("unknown_key", f"Unknown key(s) in lod-aggregation manifest: {unknown_manifest}")
    if manifest.get("schema") != LOD_AGGREGATION_MANIFEST_SCHEMA:
        raise LodAggregationFailure("invalid_manifest_schema", f"schema must be {LOD_AGGREGATION_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise LodAggregationFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise LodAggregationFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise LodAggregationFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise LodAggregationFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise LodAggregationFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise LodAggregationFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise LodAggregationFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise LodAggregationFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "knowledge_image"
        )
        if surface not in WIRED_SURFACES:
            raise LodAggregationFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "fleet_id": fleet_id,
            "series": c.get("series"),
            "points": c.get("points"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_lod_aggregation(**verify_source)
        kg_obj = export_lod_aggregation_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "series_id": report["series_id"],
                "view_mode": report["view_mode"],
                "resolution": report["resolution"],
                "empty_bucket_policy": report["empty_bucket_policy"],
                "extremes_preserved_verbatim": True,
                "verdict": report["verdict"],
                "partial": report["partial"],
                "complete": report["complete"],
                "claim_blocked": report["claim_blocked"],
                "fleet_wide_verified": False,
                "global_min": report["global_min"],
                "global_max": report["global_max"],
                "flagged_point_ids": report["flagged_point_ids"],
                "flagged_bucket_indices": report["flagged_bucket_indices"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "buckets": report["buckets"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "knowledge_image_projection": project_to_knowledge_image(report, verify_source=verify_source),
                "budget_ledger_projection": project_to_budget_ledger(report, verify_source=verify_source),
                "corpus_ingest_projection": project_to_corpus_ingest(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_in_view_is_absence_in_data": False,
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": LOD_AGGREGATION_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(LOD_AGGREGATION_LIMITATIONS),
        "absence_in_view_is_absence_in_data": False,
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="lod_aggregation",
        facets={
            "lod_aggregation": make_facet(
                "lod_aggregation",
                facet_data,
                coverage=CoverageDeclaration(scope="lod_aggregation", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("lod_aggregation", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="LOD aggregation honesty with preserved extremes and flagged anomalies across knowledge_image, budget_ledger, and corpus_ingest (Pylibs #7)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_in_view_is_absence_in_data": False,
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": LOD_AGGREGATION_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "absence_in_view_is_absence_in_data": False,
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_lod_aggregation_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_lod_aggregation_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_lod_aggregation_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, LodAggregationFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_lod_aggregation_manifest", path=str(mp)) from exc
