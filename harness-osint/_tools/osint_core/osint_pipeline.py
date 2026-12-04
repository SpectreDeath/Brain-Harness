"""Layer 5: End-to-end OSINT case pipeline runner (triage -> correlation/resolution/independence/ACH -> bundle/cards)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from .ach_matrix import build_ach_matrix
from .case_bundle import (
    export_geospatial_geojson,
    export_isnad_claims,
    export_knowledge_graph_triples,
    pack_case_bundle,
    render_case_record_markdown,
)
from .entity_pivots import correlate_entity_pivots
from .entity_resolution import resolve_entities
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path
from .osint_bridges import diff_osint_snapshots
from .provenance_eval import evaluate_source_independence
from .triage import render_osint_brief_html, triage_target


def _collect_inputs(
    source_path: str | Path,
    budgets: Budgets,
) -> tuple[list[Path], dict[str, Any]]:
    p = Path(source_path)
    if not p.exists():
        raise TargetFailure("not_found", f"case pipeline target does not exist: {sanitize_path(str(p))}", operation="run-case")

    if p.is_file() and p.suffix.lower() == ".json":
        manifest = json.loads(bounded_read_bytes(p, budgets.max_bytes, operation="case_manifest").decode("utf-8"))
        if not isinstance(manifest, dict):
            raise TargetFailure("malformed", "case manifest must be a JSON object", operation="run-case")
        base_dir = p.parent
        files: list[Path] = []
        if isinstance(manifest.get("captures"), list):
            for rel in manifest["captures"][: budgets.max_records]:
                cp = (base_dir / str(rel)).resolve()
                if base_dir.resolve() not in cp.parents and cp != base_dir.resolve():
                    raise TargetFailure("unsafe_path", "manifest capture path escapes manifest directory", operation="run-case")
                if cp.is_file():
                    files.append(cp)
        elif manifest.get("captures_dir"):
            cdir = (base_dir / str(manifest["captures_dir"])).resolve()
            if base_dir.resolve() not in cdir.parents and cdir != base_dir.resolve():
                raise TargetFailure("unsafe_path", "captures_dir escapes manifest directory", operation="run-case")
            if cdir.is_dir():
                files = sorted(f for f in cdir.iterdir() if f.is_file() and not f.name.startswith("."))[: budgets.max_records]
        return files, manifest

    if p.is_dir():
        files = sorted(
            f for f in p.iterdir()
            if f.is_file() and not f.name.startswith(".") and f.name != "case_manifest.json"
        )[: budgets.max_records]
        return files, {}

    return [p], {}


def run_osint_case_pipeline(
    source_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    case_id: str | None = None,
    title: str | None = None,
    hypotheses: Sequence[str | dict[str, Any]] | None = None,
    previous_bundle: dict[str, Any] | None = None,
    min_cluster_confidence: float = 0.5,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Execute passive OSINT triage, correlation, resolution, provenance independence, ACH & bundle exports."""
    b = budgets or Budgets()
    capture_files, manifest = _collect_inputs(source_path, b)
    if not capture_files:
        raise TargetFailure("empty_case", "no readable capture files found for case pipeline", operation="run-case")

    eff_case_id = case_id or str(manifest.get("case_id") or "OSINT-CASE-001")
    eff_title = title or (str(manifest["title"]) if manifest.get("title") else f"OSINT Investigation {eff_case_id}")
    eff_hyps = list(hypotheses) if hypotheses is not None else list(manifest.get("hypotheses") or [])

    raw_envelopes: list[dict[str, Any]] = []
    for fpath in capture_files:
        raw_envelopes.append(triage_target(fpath, budgets=b))

    analytical: list[dict[str, Any]] = []
    pivots_env = correlate_entity_pivots(raw_envelopes, budgets=b)
    clusters_env = resolve_entities(raw_envelopes, min_confidence=min_cluster_confidence, budgets=b)
    indep_env = evaluate_source_independence(raw_envelopes, budgets=b)
    analytical.extend([pivots_env, clusters_env, indep_env])

    ach_env: dict[str, Any] | None = None
    if eff_hyps:
        ach_env = build_ach_matrix(raw_envelopes, eff_hyps, budgets=b)
        analytical.append(ach_env)

    diff_env: dict[str, Any] | None = None
    if previous_bundle is not None:
        curr_snapshot = pack_case_bundle(raw_envelopes, case_metadata={"case_id": eff_case_id})
        diff_env = diff_osint_snapshots(previous_bundle, curr_snapshot, budgets=b)
        analytical.append(diff_env)

    all_envelopes = [*raw_envelopes, *analytical]
    bundle = pack_case_bundle(
        all_envelopes,
        case_metadata={"case_id": eff_case_id, "title": eff_title, "raw_capture_count": len(raw_envelopes)},
    )
    case_card_md = render_case_record_markdown(bundle, case_id=eff_case_id, title=eff_title)
    brief_html = render_osint_brief_html(bundle)
    kg_triples = export_knowledge_graph_triples(bundle)
    geojson = export_geospatial_geojson(bundle)
    isnad_claims = export_isnad_claims(bundle)

    written_files: list[str] = []
    if output_dir is not None:
        odir = Path(output_dir)
        odir.mkdir(parents=True, exist_ok=True)
        artifacts_to_write: list[tuple[str, str]] = [
            ("case_bundle.json", json.dumps(bundle, indent=2, ensure_ascii=False) + "\n"),
            ("case_card.md", case_card_md),
            ("osint_brief.html", brief_html),
            ("kg_triples.json", json.dumps(kg_triples, indent=2, ensure_ascii=False) + "\n"),
            ("geospatial.geojson", json.dumps(geojson, indent=2, ensure_ascii=False) + "\n"),
            ("isnad_claims.json", json.dumps(isnad_claims, indent=2, ensure_ascii=False) + "\n"),
        ]
        for fname, content in artifacts_to_write:
            (odir / fname).write_text(content, encoding="utf-8")
            written_files.append(fname)

    si_data = (indep_env.get("facets") or {}).get("source_independence", {}).get("data") or {}
    cl_data = (clusters_env.get("facets") or {}).get("entity_clusters", {}).get("data") or {}
    pv_data = (pivots_env.get("facets") or {}).get("entity_pivots", {}).get("data") or {}
    ach_data = ((ach_env or {}).get("facets") or {}).get("ach_matrix", {}).get("data") or {}

    return {
        "schema": "osint_core.case_pipeline/1",
        "case_id": eff_case_id,
        "title": eff_title,
        "bundle_id": bundle["bundle_id"],
        "raw_capture_count": len(raw_envelopes),
        "bundle_entry_count": bundle["entry_count"],
        "summary": {
            "effective_independent_sources": si_data.get("effective_independent_sources"),
            "circular_reporting_risk": si_data.get("circular_reporting_risk"),
            "entity_cluster_count": cl_data.get("cluster_count"),
            "entity_pivot_count": pv_data.get("pivot_count"),
            "leading_hypothesis_id": ach_data.get("leading_hypothesis_id"),
            "kg_triple_count": kg_triples.get("triple_count"),
            "geojson_feature_count": len(geojson.get("features") or []),
            "isnad_claim_count": len(isnad_claims.get("claims") or []),
        },
        "outputs_written": written_files,
        "bundle": bundle,
        "case_card_markdown": case_card_md,
    }
