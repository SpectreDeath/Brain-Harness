"""End-to-end stylometric, watermark, veracity & rhetorical forensics pipeline."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any

from .document import TextDocument, build_corpus_profiles, seal_text_envelope
from .envelope import make_signature
from .fingerprint import extract_linguistic_fingerprint
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .rhetoric_logic import audit_rhetoric_and_logic
from .stylo_bundle import export_knowledge_graph_triples, pack_stylo_bundle
from .stylometry import analyze_rolling_delta, compare_authors, verify_impostors
from .veracity import audit_veracity
from .watermarks import scan_watermarks

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import extract_record_entities  # noqa: E402


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    """Declarative request for single-pass stylometric, watermark, veracity & rhetoric analysis."""

    target_text: str | None = None
    records_payload: dict[str, Any] | None = None
    target_label: str = "inline:target"
    case_id: str = "inline-stylo"
    candidates: Mapping[str, str | Sequence[str]] | None = None
    impostors: Mapping[str, str | Sequence[str]] | None = None
    suspect_author: str | None = None
    watermark_text: str | None = None
    watermark_label: str | None = None
    vault_texts: Sequence[str] | None = None
    signatures_doc: dict[str, Any] | None = None
    rolling_window_size: int = 40
    rolling_step: int = 20
    impostor_iterations: int = 60
    impostor_mfw_size: int = 35
    impostor_seed: int = 42
    notes: str = ""

    @classmethod
    def from_dict(cls, spec: Mapping[str, Any]) -> AnalysisRequest:
        """Build an ``AnalysisRequest`` from an in-memory JSON specification."""
        if not isinstance(spec, Mapping):
            raise TargetFailure("malformed", "Analysis spec must be a JSON object", operation="AnalysisRequest.from_dict")
        raw_vault = spec.get("vault_texts")
        vault_list = [str(x) for x in raw_vault] if isinstance(raw_vault, list) else None
        raw_sigs = spec.get("signatures_doc")
        sigs_doc = dict(raw_sigs) if isinstance(raw_sigs, Mapping) else None
        raw_cands = spec.get("candidates")
        cands = dict(raw_cands) if isinstance(raw_cands, Mapping) else None
        raw_imps = spec.get("impostors")
        imps = dict(raw_imps) if isinstance(raw_imps, Mapping) else None
        raw_recs = spec.get("records_payload")
        recs = dict(raw_recs) if isinstance(raw_recs, Mapping) else None

        return cls(
            target_text=str(spec["target_text"]) if spec.get("target_text") is not None else None,
            records_payload=recs,
            target_label=str(spec.get("target_label") or "inline:target"),
            case_id=str(spec.get("case_id") or "inline-stylo"),
            candidates=cands,
            impostors=imps,
            suspect_author=str(spec["suspect_author"]) if spec.get("suspect_author") else None,
            watermark_text=str(spec["watermark_text"]) if spec.get("watermark_text") is not None else None,
            watermark_label=str(spec["watermark_label"]) if spec.get("watermark_label") else None,
            vault_texts=vault_list,
            signatures_doc=sigs_doc,
            rolling_window_size=int(spec.get("rolling_window_size", 40)),
            rolling_step=int(spec.get("rolling_step", 20)),
            impostor_iterations=int(spec.get("impostor_iterations", 60)),
            impostor_mfw_size=int(spec.get("impostor_mfw_size", 35)),
            impostor_seed=int(spec.get("impostor_seed", 42)),
            notes=str(spec.get("notes") or ""),
        )

    @classmethod
    def from_manifest(cls, manifest_path: str | Path, *, budgets: Budgets | None = None) -> AnalysisRequest:
        """Resolve a manifest JSON file and its relative corpus/reference paths into an ``AnalysisRequest``."""
        b = budgets or Budgets()
        mp = Path(manifest_path)
        manifest = bounded_read_json(mp, b.max_bytes, operation="run_stylo_pipeline")
        if not isinstance(manifest, dict):
            raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_stylo_pipeline", path=mp)

        base = mp.parent
        target_text: str | None = None
        records_payload: dict[str, Any] | None = None
        target_label = "inline:target"

        if manifest.get("target_path"):
            target_label = str(manifest["target_path"])
            target_text = bounded_read_text(base / target_label, b.max_bytes, operation="target_read")
        elif manifest.get("records_path"):
            target_label = str(manifest["records_path"])
            rec_doc = bounded_read_json(base / target_label, b.max_bytes, operation="records_read")
            if not isinstance(rec_doc, dict):
                raise TargetFailure("malformed", "records_path must resolve to a JSON object", operation="records_read")
            records_payload = rec_doc
        elif manifest.get("target_text"):
            target_text = str(manifest["target_text"])
        else:
            raise TargetFailure(
                "selection",
                "Manifest must declare 'target_path', 'records_path', or 'target_text'",
                operation="run_stylo_pipeline",
                path=mp,
            )

        candidates: dict[str, Any] | None = None
        if manifest.get("candidates_path"):
            c_doc = bounded_read_json(base / str(manifest["candidates_path"]), b.max_bytes, operation="candidates_read")
            if not isinstance(c_doc, dict):
                raise TargetFailure("malformed", "candidates_path must resolve to a JSON object", operation="run_stylo_pipeline")
            candidates = c_doc

        impostors: dict[str, Any] | None = None
        if manifest.get("impostors_path"):
            i_doc = bounded_read_json(base / str(manifest["impostors_path"]), b.max_bytes, operation="impostors_read")
            if not isinstance(i_doc, dict):
                raise TargetFailure("malformed", "impostors_path must resolve to a JSON object", operation="run_stylo_pipeline")
            impostors = i_doc

        watermark_text: str | None = None
        watermark_label: str | None = None
        if manifest.get("watermark_target_path"):
            watermark_label = str(manifest["watermark_target_path"])
            watermark_text = bounded_read_text(base / watermark_label, b.max_bytes, operation="watermark_read")

        vault_texts: list[str] | None = None
        if manifest.get("vault_path"):
            v_doc = bounded_read_json(base / str(manifest["vault_path"]), b.max_bytes, operation="vault_read")
            if isinstance(v_doc, list):
                vault_texts = [str(x) for x in v_doc]

        sigs_doc: dict[str, Any] | None = None
        if manifest.get("signatures_path"):
            s_doc = bounded_read_json(base / str(manifest["signatures_path"]), b.max_bytes, operation="signatures_read")
            if isinstance(s_doc, dict):
                sigs_doc = s_doc

        case_id = str(manifest.get("case_id") or "").strip()
        if not case_id:
            raise TargetFailure("selection", "Manifest missing required case_id", operation="run_stylo_pipeline", path=mp)
        return cls(
            target_text=target_text,
            records_payload=records_payload,
            target_label=target_label,
            case_id=case_id,
            candidates=candidates,
            impostors=impostors,
            suspect_author=str(manifest["suspect_author"]) if manifest.get("suspect_author") else None,
            watermark_text=watermark_text,
            watermark_label=watermark_label,
            vault_texts=vault_texts,
            signatures_doc=sigs_doc,
            rolling_window_size=int(manifest.get("rolling_window_size", 40)),
            rolling_step=int(manifest.get("rolling_step", 20)),
            impostor_iterations=int(manifest.get("impostor_iterations", 60)),
            impostor_mfw_size=int(manifest.get("impostor_mfw_size", 35)),
            impostor_seed=int(manifest.get("impostor_seed", 42)),
            notes=str(manifest.get("notes") or ""),
        )


def ingest_records_payload(payload: dict[str, Any], *, source_label: str = "records/1") -> tuple[str, dict[str, Any]]:
    """Validate a ``records/1`` JSON payload, concatenate text fields, and seal a ``records_ingest`` envelope."""
    if not isinstance(payload, dict) or not isinstance(payload.get("records"), list):
        raise TargetFailure("malformed", "Expected records/1 object with a 'records' list", operation="ingest_records")

    texts: list[str] = []
    documents: list[dict[str, Any]] = []
    for idx, rec in enumerate(payload["records"]):
        if not isinstance(rec, dict):
            raise TargetFailure("malformed", f"Record #{idx} must be an object", operation="ingest_records")
        rec_text = ""
        for key in ("text", "body", "content", "summary", "description", "title"):
            val = rec.get(key)
            if isinstance(val, str) and val.strip():
                rec_text = val.strip()
                break
        if not rec_text:
            rec_text = " ".join(f"{k}={v}" for k, v in sorted(rec.items()) if v is not None)
        texts.append(rec_text)
        documents.append({
            "doc_id": str(rec.get("doc_id") or rec.get("id") or f"doc-{idx + 1:03d}"),
            "author": str(rec.get("author") or "").strip() or None,
            "title": str(rec.get("title") or "").strip() or None,
            "char_count": len(rec_text),
            "word_count": len(rec_text.split()),
        })

    combined = "\n\n".join(texts).strip()
    if not combined:
        raise TargetFailure("selection", "No text fields found in records/1 payload", operation="ingest_records")

    max_doc_meta = 50
    doc = TextDocument.from_text(combined, operation="ingest_records")
    data: dict[str, Any] = {
        "record_count": len(payload["records"]),
        "extracted_chars": len(combined),
        "document_count": len(documents),
        "documents_returned": min(len(documents), max_doc_meta),
        "documents_truncated": len(documents) > max_doc_meta,
        "documents": documents[:max_doc_meta],
        "per_document_boundaries_preserved": False,
        "document_join_separator": "\\n\\n",
    }
    extracted = extract_record_entities(payload["records"], max_items=25)
    for field_name in ("entities", "authors", "domains"):
        if extracted[field_name]:
            data[field_name] = extracted[field_name]
    env = seal_text_envelope(
        doc,
        source_label=source_label,
        detected_kind="records_ingest",
        facet_name="records_ingest",
        facet_data=data,
        scope="records_ingest",
        item_count=len(payload["records"]),
        signatures=[make_signature("ingest", "records_1", data)],
    )
    return combined, env


def run_stylo_analysis(request: AnalysisRequest, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Execute single-pass stylometric, watermark, veracity & rhetorical analysis on an ``AnalysisRequest``."""
    b = budgets or Budgets()
    envelopes: list[dict[str, Any]] = []

    if request.records_payload is not None:
        target_text, rec_env = ingest_records_payload(request.records_payload, source_label=request.target_label)
        envelopes.append(rec_env)
    elif request.target_text is not None:
        target_text = request.target_text
    else:
        raise TargetFailure(
            "selection",
            "AnalysisRequest requires 'target_text' or 'records_payload'",
            operation="run_stylo_analysis",
        )

    target_doc = TextDocument.from_text(target_text, operation="run_stylo_analysis")
    fp_env = extract_linguistic_fingerprint(target_doc, source_label=request.target_label)
    envelopes.append(fp_env)

    stylo_summary: dict[str, Any] = {"limitations": list(fp_env.get("limitations") or [])}
    if request.candidates:
        cand_profiles = build_corpus_profiles(request.candidates, operation="run_stylo_analysis")
        cmp_env = compare_authors(target_doc, cand_profiles, source_label=request.target_label)
        envelopes.append(cmp_env)
        rd_env = analyze_rolling_delta(
            target_doc,
            cand_profiles,
            window_size=request.rolling_window_size,
            step=request.rolling_step,
            budgets=b,
            source_label=request.target_label,
        )
        envelopes.append(rd_env)
        cmp_lims = list(cmp_env.get("limitations") or [])
        rd_lims = list(rd_env.get("limitations") or [])
        fp_lims = list(fp_env.get("limitations") or [])
        stylo_summary = {
            "top_candidate": cmp_env["facets"]["stylometry"]["data"]["top_candidate"],
            "confidence_margin": cmp_env["facets"]["stylometry"]["data"]["confidence_margin"],
            "rolling_windows": rd_env["facets"]["stylometry"]["data"]["window_count"],
            "shift_detected": rd_env["facets"]["stylometry"]["data"]["shift_detected"],
            "limitations": list(dict.fromkeys(fp_lims + cmp_lims + rd_lims)),
        }

        if request.impostors and request.suspect_author:
            if request.suspect_author not in cand_profiles:
                raise TargetFailure(
                    "selection",
                    f"Suspect author {request.suspect_author!r} not found in candidates",
                    operation="run_stylo_analysis",
                )
            imp_profiles = build_corpus_profiles(request.impostors, operation="run_stylo_analysis")
            imp_env = verify_impostors(
                target_doc,
                request.suspect_author,
                cand_profiles[request.suspect_author].samples,
                imp_profiles,
                iterations=request.impostor_iterations,
                mfw_size=request.impostor_mfw_size,
                seed=request.impostor_seed,
                source_label=request.target_label,
            )
            envelopes.append(imp_env)
            stylo_summary["impostors_verified"] = imp_env["facets"]["stylometry"]["data"]["verified"]
            stylo_summary["impostors_confidence"] = imp_env["facets"]["stylometry"]["data"]["confidence"]

    if request.watermark_text is not None:
        wm_doc = TextDocument.from_text(request.watermark_text, operation="scan_watermarks")
        wm_label = request.watermark_label or request.target_label
    else:
        wm_doc = target_doc
        wm_label = request.target_label
    wm_env = scan_watermarks(wm_doc, source_label=wm_label)
    envelopes.append(wm_env)

    ver_env = audit_veracity(
        target_doc,
        vault_texts=request.vault_texts,
        signatures_doc=request.signatures_doc,
        source_label=request.target_label,
    )
    envelopes.append(ver_env)

    rl_env = audit_rhetoric_and_logic(target_doc, budgets=b, source_label=request.target_label)
    envelopes.append(rl_env)

    bundle = pack_stylo_bundle(envelopes, case_id=request.case_id, notes=request.notes)
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "stylo_core.pipeline_report/1",
        "case_id": request.case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "fingerprint_summary": {
            "token_count": fp_env["facets"]["fingerprint"]["data"]["token_count"],
            "type_token_ratio": fp_env["facets"]["fingerprint"]["data"]["type_token_ratio"],
            "avg_sentence_length": fp_env["facets"]["fingerprint"]["data"]["avg_sentence_length"],
        },
        "stylometry_summary": stylo_summary,
        "watermark_summary": {
            "status": wm_env["facets"]["watermarks"]["data"]["status"],
            "invisible_marker_count": wm_env["facets"]["watermarks"]["data"]["invisible_marker_count"],
            "provider_signature": wm_env["facets"]["watermarks"]["data"]["provider_signature"],
        },
        "veracity_summary": ver_env["facets"]["veracity"]["data"]["trust_score"],
        "rhetoric_summary": {
            "contradiction_count": rl_env["facets"]["rhetoric_logic"]["data"]["contradiction_count"],
            "rhetorical_anomaly_detected": rl_env["facets"]["rhetoric_logic"]["data"]["rhetorical_anomaly_detected"],
            "emphatic_qualifiers_count": rl_env["facets"]["rhetoric_logic"]["data"]["emphatic_qualifiers_count"],
        },
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_stylo_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Execute full stylometric, watermark, veracity, and rhetorical-logic pipeline on a manifest."""
    b = budgets or Budgets()
    request = AnalysisRequest.from_manifest(manifest_path, budgets=b)
    return run_stylo_analysis(request, budgets=b)
