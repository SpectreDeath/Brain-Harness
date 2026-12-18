"""End-to-end Ontology-Spider pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .dialog_reasoner import load_facts_file, run_dialog_queries
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .laya_entropy import rank_attribute_entropy, score_laya_decision
from .memory_lifecycle import normalize_bitemporal_facts
from .ont_bundle import export_knowledge_graph_triples, pack_ont_bundle
from .shacl_prov import build_provo_named_graphs, filter_triples_shacl_af


def run_ont_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_ont_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_ont_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    facts: list[dict[str, Any]] = []
    for rel in manifest.get("fact_sources") or []:
        facts.extend(load_facts_file(base / str(rel), budgets=b))

    dlg_env = run_dialog_queries(
        facts,
        start_node=manifest.get("dialog_start"),
        target_node=manifest.get("dialog_target"),
        required_predicate=manifest.get("required_predicate"),
        max_depth=int(manifest.get("max_depth", 6)),
        source_label=f"{case_id}:dialog",
        budgets=b,
    )
    envelopes.append(dlg_env)

    entropy_summary: dict[str, Any] = {}
    if manifest.get("entropy_records"):
        rec_payload = bounded_read_json(base / str(manifest["entropy_records"]), b.max_bytes, operation="ont_entropy")
        e_env = rank_attribute_entropy(
            rec_payload["records"],
            target_attr=str(rec_payload.get("target_attribute") or "label"),
            source_label=str(manifest["entropy_records"]),
        )
        entropy_summary = e_env["facets"]["attribute_entropy"]["data"]
        envelopes.append(e_env)

    decision_summary: dict[str, Any] = {}
    if manifest.get("laya_decision"):
        ld = manifest["laya_decision"]
        d_env = score_laya_decision(
            ld["options"],
            ld["logits"],
            question_type=str(ld.get("question_type") or "ontology_route"),
            temperature=float(ld.get("temperature", 1.0)),
            source_label=f"{case_id}:laya_decision",
        )
        decision_summary = d_env["facets"]["laya_decision"]["data"]
        envelopes.append(d_env)

    policies = manifest.get("shacl_policies") or []
    shacl_env = filter_triples_shacl_af(
        facts,
        policies,
        subject_attributes=manifest.get("subject_attributes"),
        open_mode=bool(manifest.get("shacl_open_mode", True)),
        source_label=f"{case_id}:shacl_af",
    )
    envelopes.append(shacl_env)
    allowed_facts = shacl_env["facets"]["shacl_af_filter"]["data"]["allowed_triples"]

    provo_env = build_provo_named_graphs(
        allowed_facts,
        question_id=case_id,
        query_text=str(manifest.get("query_text") or "ontology_audit"),
        source_label=f"{case_id}:provo",
    )
    envelopes.append(provo_env)

    temp_env = normalize_bitemporal_facts(
        allowed_facts,
        reference_time=str(manifest.get("reference_time") or "2026-12-04T00:00:00Z"),
        as_of=manifest.get("as_of"),
        contradicted_ids=set(manifest.get("contradicted_ids") or []),
        source_label=f"{case_id}:temporal",
    )
    envelopes.append(temp_env)

    bundle = pack_ont_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    dlg_data = dlg_env["facets"]["dialog_reasoning"]["data"]
    shacl_data = shacl_env["facets"]["shacl_af_filter"]["data"]
    provo_data = provo_env["facets"]["provo_named_graphs"]["data"]
    temp_data = temp_env["facets"]["bitemporal_lifecycle"]["data"]

    return {
        "schema": "ont_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "dialog_summary": {k: v for k, v in dlg_data.items() if k != "reachable"},
        "entropy_summary": {k: v for k, v in entropy_summary.items() if k != "rankings"},
        "decision_summary": {k: v for k, v in decision_summary.items() if k != "ranked_options"},
        "shacl_summary": {k: v for k, v in shacl_data.items() if k not in ("allowed_triples", "blocked_triples")},
        "provo_summary": {k: v for k, v in provo_data.items() if k != "prov_edges"},
        "temporal_summary": {k: v for k, v in temp_data.items() if k != "facts"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
