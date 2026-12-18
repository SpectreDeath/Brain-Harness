"""End-to-end memory-graph pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .ebbinghaus_decay import evaluate_ebbinghaus_decay
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .mem_bundle import export_knowledge_graph_triples, pack_mem_bundle
from .minhash_lsh import deduplicate_entities_minhash
from .okf_bm25 import rank_okf_bm25


def run_mem_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_mem_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_mem_pipeline", path=mp)

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    decay_summary: dict[str, Any] = {}
    if manifest.get("memories"):
        e_env = evaluate_ebbinghaus_decay(
            manifest["memories"],
            retention_floor=float(manifest.get("retention_floor", 0.35)),
            source_label=f"{case_id}:decay",
        )
        decay_summary = e_env["facets"]["ebbinghaus_retention"]["data"]
        envelopes.append(e_env)

    dedup_summary: dict[str, Any] = {}
    if manifest.get("entities"):
        m_env = deduplicate_entities_minhash(
            manifest["entities"],
            min_entropy_bits=float(manifest.get("min_entropy_bits", 1.5)),
            jaccard_threshold=float(manifest.get("jaccard_threshold", 0.65)),
            source_label=f"{case_id}:dedup",
        )
        dedup_summary = m_env["facets"]["minhash_dedup"]["data"]
        envelopes.append(m_env)

    bm25_summary: dict[str, Any] = {}
    if manifest.get("okf_documents") and manifest.get("okf_query"):
        b_env = rank_okf_bm25(manifest["okf_documents"], query=str(manifest["okf_query"]), source_label=f"{case_id}:bm25")
        bm25_summary = b_env["facets"]["okf_bm25"]["data"]
        envelopes.append(b_env)

    bundle = pack_mem_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "mem_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "decay_summary": {k: v for k, v in decay_summary.items() if k != "items"},
        "dedup_summary": {k: v for k, v in dedup_summary.items() if k != "duplicates"},
        "bm25_summary": {k: v for k, v in bm25_summary.items() if k != "rankings"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
