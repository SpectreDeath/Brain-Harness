"""End-to-end literature & media distillation pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .dual_lens_distill import distill_dual_lens_skill
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .isnad_tfidf import compute_isnad_tfidf_links
from .lit_bundle import export_knowledge_graph_triples, pack_lit_bundle
from .transcript_vault import build_isnad_vault_item


def run_lit_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_lit_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_lit_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []
    tfidf_docs: list[dict[str, str]] = []

    dual_summary: dict[str, Any] = {}
    if manifest.get("chapter_path"):
        ch_txt = bounded_read_text(base / str(manifest["chapter_path"]), b.max_bytes, operation="chapter_read")
        d_env = distill_dual_lens_skill(
            ch_txt,
            skill_name=str(manifest.get("target_skill_name") or "distilled-chapter-skill"),
            source_label=str(manifest["chapter_path"]),
        )
        dual_summary = d_env["facets"]["dual_lens"]["data"]
        envelopes.append(d_env)
        tfidf_docs.append({"id": str(manifest["chapter_path"]), "text": ch_txt})

    vault_summary: dict[str, Any] = {}
    if manifest.get("transcript_path"):
        tr_txt = bounded_read_text(base / str(manifest["transcript_path"]), b.max_bytes, operation="transcript_read")
        claims = manifest.get("claims") or []
        v_env = build_isnad_vault_item(tr_txt, claims, source_id=str(manifest["transcript_path"]), budgets=b)
        vault_summary = v_env["facets"]["transcript_vault"]["data"]
        envelopes.append(v_env)
        tfidf_docs.append({"id": str(manifest["transcript_path"]), "text": tr_txt})

    tfidf_summary: dict[str, Any] = {}
    if tfidf_docs:
        t_env = compute_isnad_tfidf_links(tfidf_docs, budgets=b, source_label=f"{case_id}:tfidf")
        tfidf_summary = t_env["facets"]["isnad_tfidf"]["data"]
        envelopes.append(t_env)

    bundle = pack_lit_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "lit_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "dual_lens_summary": {k: v for k, v in dual_summary.items() if k not in ("skill_md", "card_md")},
        "vault_summary": {k: v for k, v in vault_summary.items() if k != "claims"},
        "tfidf_summary": tfidf_summary,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
