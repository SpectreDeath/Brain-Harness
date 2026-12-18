"""Pure-stdlib Data-Viz pipeline emitting ``pipeline_report/1``, ``viz_core.bundle/2`` & ``viz_core.kg_triples/1``."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .eda import analyze_correlations, build_visual_artifacts, summarize_table, write_artifacts
from .io_guard import Budgets, TargetFailure, bounded_read_json, canonical_json, sha256_hex
from .tabular import extract_json_rows, load_table

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import (  # noqa: E402
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    bundle_checksum,
    confine_manifest_path,
    deliver_budgeted_result as _deliver_budgeted_contract,
    extract_record_entities,
    inspect_standard_bundle,
    pack_standard_bundle,
    project_extracted_entity_triples,
    project_record_entity_triples,
    verify_bundle_checksum,
    verify_envelope_integrity as _verify_envelope_contract,
)

VIZ_BUNDLE_SCHEMA = "viz_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def verify_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    bid = verify_bundle_checksum(payload, expected_prefix="vizb", error_cls=TargetFailure, operation="inspect_bundle")
    inspect_standard_bundle(payload, expected_schema=VIZ_BUNDLE_SCHEMA, prefix="vizb", verify=True, operation="inspect_bundle", error_cls=TargetFailure)
    return {"valid": True, "bundle_id": bid, "envelope_count": len(payload.get("envelopes") or [])}


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("vizb", core_body)


def _load_source_records(path: Path, budgets: Budgets) -> list[dict[str, Any]]:
    """Return raw object records if ``path`` is JSON list, ``records/1``, or ``envelope/1`` (for entity projection)."""
    if path.suffix.lower() != ".json":
        return []
    raw = bounded_read_json(path, budgets.max_bytes)
    try:
        rows, _label = extract_json_rows(raw, path.stem)
    except TargetFailure:
        return []
    return rows


def export_kg_triples(bundle: dict[str, Any], *, source_records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Project verified EDA distributions, correlations, outliers, charts & entities into ``kg_triples/1``."""
    hname = str(bundle.get("harness") or "harness-data-viz")
    bid = str(bundle.get("bundle_id") or "")
    triples: list[dict[str, Any]] = [
        {"subject": hname, "predicate": "emits_bundle", "object": bid, "provenance": bid, "inferred": False},
        {"subject": hname, "predicate": "domain", "object": "data_analysis_and_visualization", "provenance": bid, "inferred": False},
    ]
    for env in bundle.get("envelopes") or []:
        ev = str(env.get("evidence_id") or "")
        kind = str((env.get("artifact") or {}).get("detected_kind") or "")
        triples.append({"subject": bid, "predicate": "contains_evidence", "object": ev, "provenance": ev, "inferred": False})
        triples.append({"subject": ev, "predicate": "has_detected_kind", "object": kind, "provenance": ev, "inferred": False})
        facets = env.get("facets") or {}

        if "eda_summary" in facets:
            d = facets["eda_summary"]["data"]
            ds_subj = f"dataset:{d['dataset']}"
            triples.append({"subject": ev, "predicate": "profiles_dataset", "object": ds_subj, "provenance": ev, "inferred": False})
            triples.append({"subject": ds_subj, "predicate": "row_count", "object": str(d["row_count"]), "provenance": ev, "inferred": False})
            triples.append({"subject": ds_subj, "predicate": "column_count", "object": str(d["column_count"]), "provenance": ev, "inferred": False})
            for col in d.get("outlier_columns") or []:
                triples.append({"subject": ds_subj, "predicate": "has_outlier_column", "object": col, "provenance": ev, "inferred": True})
            ext_ents = d.get("extracted_entities")
            if isinstance(ext_ents, dict):
                triples.extend(project_extracted_entity_triples(ext_ents, subject=ds_subj, provenance=ev))
            elif source_records:
                triples.extend(project_record_entity_triples(source_records, subject=ds_subj, provenance=ev))

        if "correlations" in facets:
            d = facets["correlations"]["data"]
            ds_subj = f"dataset:{d['dataset']}"
            for pair in (d.get("top_pairs") or [])[:10]:
                r_val = float(pair.get("pearson_r") or 0.0)
                if abs(r_val) >= 0.5:
                    triples.append({
                        "subject": ds_subj,
                        "predicate": "strong_correlation",
                        "object": f"{pair['x']}<->{pair['y']}:r={r_val}",
                        "provenance": ev,
                        "inferred": True,
                    })

        if "charts" in facets:
            d = facets["charts"]["data"]
            ds_subj = f"dataset:{d['dataset']}"
            triples.append({"subject": ds_subj, "predicate": "generated_chart_count", "object": str(d["chart_count"]), "provenance": ev, "inferred": False})
            for ch in (d.get("charts") or [])[:20]:
                triples.append({"subject": ds_subj, "predicate": "renders_chart_kind", "object": str(ch.get("kind") or "chart"), "provenance": ev, "inferred": False})

    return {"schema": "viz_core.kg_triples/1", "harness": hname, "triples": triples, "triple_count": len(triples)}


def deliver_budgeted_result(
    payload: dict[str, Any],
    *,
    detail: str = "auto",
    max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES * 2,
) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=VIZ_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_standard_bundle(p, expected_schema=VIZ_BUNDLE_SCHEMA, prefix="vizb", verify=False, error_cls=TargetFailure),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )


def run_pipeline(
    target_path: str | Path,
    *,
    detail: str = "complete",
    html_out: str | Path | None = None,
    svg_dir: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Execute end-to-end EDA, correlation, and SVG/Vega-Lite/HTML charting on a manifest or dataset/records file."""
    b = budgets or Budgets()
    tpath = Path(target_path).resolve()
    if not tpath.is_file():
        raise TargetFailure("selection", f"Input target not found: {tpath.name}", operation="run_pipeline")

    dataset_paths: list[Path] = []
    case_id = f"viz-{tpath.stem}"

    if tpath.suffix.lower() == ".json":
        raw = bounded_read_json(tpath, b.max_bytes)
        if isinstance(raw, dict) and ("datasets" in raw or "dataset" in raw) and "records" not in raw:
            case_id = str(raw.get("case_id") or "").strip()
            if not case_id:
                raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
            raw_list = raw.get("datasets") if raw.get("datasets") is not None else [raw["dataset"]]
            if not isinstance(raw_list, list) or not raw_list:
                raise TargetFailure("malformed", "Manifest 'datasets' must be a non-empty list", operation="run_pipeline")
            base = tpath.parent
            harness_root = Path(__file__).resolve().parents[2]
            allowed_root = harness_root if base.is_relative_to(harness_root) else base
            for rel in raw_list:
                dataset_paths.append(
                    confine_manifest_path(base, rel, allowed_root=allowed_root, operation="run_pipeline", error_cls=TargetFailure)
                )
        else:
            dataset_paths = [tpath]
    else:
        dataset_paths = [tpath]

    envelopes: list[dict[str, Any]] = []
    all_records: list[dict[str, Any]] = []
    total_charts = 0
    total_rows = 0
    outlier_cols: list[str] = []
    top_corr: dict[str, Any] | None = None
    last_html = ""
    last_svgs: dict[str, str] = {}
    last_chart_specs: list[dict[str, Any]] = []

    for dpath in dataset_paths:
        table = load_table(dpath, budgets=b)
        src_recs = _load_source_records(dpath, b)
        all_records.extend(src_recs)
        eda_env = summarize_table(table, source_path=dpath.name, budgets=b)
        if src_recs:
            ext_ents = extract_record_entities(src_recs)
            if any(ext_ents.values()):
                eda_env["facets"]["eda_summary"]["data"]["extracted_entities"] = ext_ents
                body = {k: v for k, v in eda_env.items() if k != "evidence_id"}
                eda_env["evidence_id"] = "ev:" + sha256_hex(canonical_json(body))
        corr_env = analyze_correlations(table, source_path=dpath.name)
        chart_env, svgs, html_doc = build_visual_artifacts(table, eda_env, corr_env, source_path=dpath.name, budgets=b)

        envelopes.extend([eda_env, corr_env, chart_env])
        total_rows += table.row_count
        total_charts += chart_env["facets"]["charts"]["data"]["chart_count"]
        outlier_cols.extend(eda_env["facets"]["eda_summary"]["data"]["outlier_columns"])
        pairs = corr_env["facets"]["correlations"]["data"].get("top_pairs") or []
        if pairs and top_corr is None:
            top_corr = pairs[0]
        last_svgs = svgs
        last_chart_specs = chart_env["facets"]["charts"]["data"]["charts"]
        last_html = html_doc

    write_artifacts(last_svgs, last_chart_specs, last_html, html_out=html_out, svg_dir=svg_dir)

    bundle = pack_standard_bundle(
        envelopes,
        schema=VIZ_BUNDLE_SCHEMA,
        prefix="vizb",
        case_id=case_id,
        notes=f"Pure-stdlib exploratory analysis and SVG/Vega-Lite visual synthesis across {len(dataset_paths)} dataset(s).",
        verify_integrity=True,
        error_cls=TargetFailure,
    )
    bundle["harness"] = "harness-data-viz"
    # Re-seal bundle_id after tagging harness so verify_bundle matches bundle_checksum("vizb", {k != "bundle_id"})
    core_body = {k: v for k, v in bundle.items() if k != "bundle_id"}
    bundle_id = bundle_checksum("vizb", core_body)
    bundle["bundle_id"] = bundle_id

    kg_triples = export_kg_triples(bundle, source_records=all_records)
    return {
        "schema": "viz_core.pipeline_report/1",
        "harness": "harness-data-viz",
        "case_id": case_id,
        "detail": detail,
        "bundle_id": bundle_id,
        "dataset_count": len(dataset_paths),
        "total_rows": total_rows,
        "chart_count": total_charts,
        "outlier_columns": sorted(set(outlier_cols)),
        "top_correlation": top_corr,
        "envelope_count": len(envelopes),
        "triple_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }


__all__ = [
    "VIZ_BUNDLE_SCHEMA",
    "deliver_budgeted_result",
    "export_kg_triples",
    "run_pipeline",
    "verify_bundle",
    "verify_envelope_integrity",
]
