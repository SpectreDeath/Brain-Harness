"""End-to-end memory-graph pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .ebbinghaus_decay import evaluate_ebbinghaus_decay
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .mem_bundle import export_knowledge_graph_triples, pack_mem_bundle
from .minhash_lsh import deduplicate_entities_minhash
from .okf_bm25 import rank_okf_bm25
from .promotion import create_promotion_proposal, demote_or_rollback_promotion, evaluate_promotion_gate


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


def run_promotion_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Run governed memory promotion proposal -> grove A/B CI gate -> optional rollback/demotion pipeline."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_promotion_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_promotion_pipeline", path=mp)

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_promotion_pipeline", path=mp)

    prop_env = create_promotion_proposal(
        manifest.get("memory"),
        prior_asset=manifest.get("prior_asset"),
        target_kind=str(manifest.get("target_kind") or "skill"),
        existing_claims=manifest.get("existing_claims") or (),
        as_of_utc=manifest.get("as_of_utc"),
        candidate_revision_id=manifest.get("candidate_revision_id"),
        allow_flagged=bool(manifest.get("allow_flagged", False)) if isinstance(manifest.get("allow_flagged", False), bool) else manifest["allow_flagged"],
        source_label=f"{case_id}:proposal",
    )
    envelopes = [prop_env]

    gate_env = evaluate_promotion_gate(
        prop_env,
        manifest.get("held_out_examples") or (),
        training_example_ids=manifest.get("training_example_ids") or (),
        min_samples=manifest.get("min_samples", 5),
        confidence_level=manifest.get("confidence_level", 0.95),
        min_lower_bound=manifest.get("min_lower_bound", 0.0),
        active_is_candidate=bool(manifest.get("active_is_candidate", False)) if isinstance(manifest.get("active_is_candidate", False), bool) else manifest["active_is_candidate"],
        source_label=f"{case_id}:gate",
    )
    envelopes.append(gate_env)

    demotion_summary: dict[str, Any] = {}
    demotion_cfg = manifest.get("demotion")
    if isinstance(demotion_cfg, dict) and demotion_cfg.get("reason"):
        state_env = demote_or_rollback_promotion(
            gate_env,
            reason=str(demotion_cfg["reason"]),
            action=str(demotion_cfg.get("action") or "rollback"),
            as_of_utc=demotion_cfg.get("as_of_utc"),
            source_label=f"{case_id}:demotion",
        )
        demotion_summary = {
            k: v
            for k, v in state_env["facets"]["memory_promotion_state"]["data"].items()
            if k not in ("active_asset", "rollback_target", "history")
        }
        envelopes.append(state_env)

    bundle = pack_mem_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    prop_data = prop_env["facets"]["memory_promotion_proposal"]["data"]
    gate_data = gate_env["facets"]["memory_promotion_gate"]["data"]
    return {
        "schema": "mem_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "promotion_summary": {
            "proposal_id": prop_data["proposal_id"],
            "memory_id": prop_data["memory_id"],
            "target_kind": prop_data["target_kind"],
            "provenance": prop_data["provenance"],
            "expiry_state": prop_data["expiry_state"],
            "decision": gate_data["decision"],
            "promoted": gate_data["promoted"],
            "rollback": gate_data["rollback"],
            "next_state": gate_data["next_state"],
            "mean_delta": gate_data["mean_delta"],
            "ci_lower": gate_data["ci_lower"],
            "ci_upper": gate_data["ci_upper"],
            "active_revision_id": gate_data["active_asset"]["revision_id"],
            "executable": False,
            "demotion": demotion_summary,
        },
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
