"""End-to-end literature & media distillation pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .dual_lens_distill import distill_dual_lens_skill
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .isnad_tfidf import compute_isnad_tfidf_links
from .lit_bundle import export_knowledge_graph_triples, pack_lit_bundle
from .transcript_vault import build_isnad_vault_item
from .webxtract import WebxtractBudgets, extract_html_file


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


def _summarize_webxtract_envelope(env: dict[str, Any]) -> dict[str, Any]:
    data = env["facets"]["webxtract"]["data"]
    cov = env["facets"]["webxtract"]["coverage"]
    uenv = data.get("untrusted_envelope") or {}
    ucore = uenv.get("core") or {}
    return {
        "source_label": data["source_label"],
        "evidence_id": env["evidence_id"],
        "sha256": data["sha256"],
        "bytes_read": data["bytes_read"],
        "title": data["title"],
        "authors": data["authors"],
        "date": data["date"],
        "clean_text_sha256": data["clean_text_sha256"],
        "clean_text_char_count": data["fields"]["clean_text"]["char_count"],
        "field_states": data["field_states"],
        "present_fields": data["present_fields"],
        "missing_fields": data["missing_fields"],
        "coverage_ratio": data["coverage_ratio"],
        "coverage": cov,
        "absence_claimable": data["absence_claimable"],
        "safety": data["safety"],
        "warnings": data["warnings"],
        "untrusted_envelope_summary": {
            "envelope_id": uenv.get("envelope_id"),
            "trust_class": ucore.get("trust_class"),
            "scan_verdict": ucore.get("scan_verdict"),
            "quarantined": ucore.get("quarantined"),
            "hit_count": ucore.get("hit_count", 0),
            "hidden_text_detected": bool((data.get("safety") or {}).get("hidden_text_detected", False)),
        },
    }


def run_webxtract_pipeline(
    manifest_path: str | Path,
    *,
    budgets: WebxtractBudgets | None = None,
) -> dict[str, Any]:
    """Run offline streaming HTML extraction for all pages in a manifest and pack a KG-ready bundle."""
    mp = Path(manifest_path)
    io_budgets = Budgets()
    manifest = bounded_read_json(mp, io_budgets.max_bytes, operation="run_webxtract_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_webxtract_pipeline", path=mp)

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_webxtract_pipeline", path=mp)

    pages = manifest.get("pages")
    if not isinstance(pages, list) or not pages:
        raise TargetFailure("selection", "Manifest must include non-empty 'pages' list", operation="run_webxtract_pipeline", path=mp)

    raw_limits_val = manifest.get("limits")
    if raw_limits_val is None:
        raw_limits: dict[str, Any] = {}
    elif isinstance(raw_limits_val, dict):
        raw_limits = raw_limits_val
    else:
        raise TargetFailure("malformed", "Manifest 'limits' must be a JSON object", operation="run_webxtract_pipeline", path=mp)
    if budgets is not None:
        wx_budgets = budgets
    else:
        defaults = WebxtractBudgets()

        def _limit_int(key: str, default_val: int) -> int:
            raw = raw_limits.get(key, default_val)
            if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
                raise ValueError(f"limit {key!r} must be a positive int (not bool/float/NaN/Infinity)")
            return raw

        try:
            wx_budgets = WebxtractBudgets(
                max_bytes=_limit_int("max_bytes", defaults.max_bytes),
                chunk_size=_limit_int("chunk_size", defaults.chunk_size),
                max_tags=_limit_int("max_tags", defaults.max_tags),
                max_depth=_limit_int("max_depth", defaults.max_depth),
                max_text_chars=_limit_int("max_text_chars", defaults.max_text_chars),
                max_authors=_limit_int("max_authors", defaults.max_authors),
                max_json_ld_bytes=_limit_int("max_json_ld_bytes", defaults.max_json_ld_bytes),
                max_json_ld_blocks=_limit_int("max_json_ld_blocks", defaults.max_json_ld_blocks),
                max_field_chars=_limit_int("max_field_chars", defaults.max_field_chars),
                max_warnings=_limit_int("max_warnings", defaults.max_warnings),
            )
        except (TypeError, ValueError) as exc:
            raise TargetFailure("malformed", f"Invalid webxtract limits: {exc}", operation="run_webxtract_pipeline", path=mp) from exc

    base = mp.parent.resolve()
    envelopes: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    for entry in pages:
        if isinstance(entry, str):
            rel = entry
        elif isinstance(entry, dict) and isinstance(entry.get("html_path"), str):
            rel = entry["html_path"]
        else:
            raise TargetFailure("malformed", "Each page entry must be a path string or object with 'html_path'", operation="run_webxtract_pipeline", path=mp)
        rel_path = Path(rel)
        if rel_path.is_absolute():
            raise TargetFailure("access", f"Absolute html_path not allowed in manifest: {rel}", operation="run_webxtract_pipeline", path=mp)
        target = (base / rel_path).resolve()
        try:
            target.relative_to(base)
        except ValueError as exc:
            raise TargetFailure("access", f"html_path escapes manifest directory: {rel}", operation="run_webxtract_pipeline", path=mp) from exc
        env = extract_html_file(target, budgets=wx_budgets)
        envelopes.append(env)
        summaries.append(_summarize_webxtract_envelope(env))

    bundle = pack_lit_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "lit_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "webxtract_summary": {
            "page_count": len(summaries),
            "absence_claimable": False,
            "script_execution": False,
            "network_access": False,
            "pages": summaries,
        },
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
