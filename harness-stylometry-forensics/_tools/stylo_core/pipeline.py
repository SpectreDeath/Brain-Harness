"""End-to-end stylometric, watermark, veracity & rhetorical forensics pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .fingerprint import extract_linguistic_fingerprint
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .rhetoric_logic import audit_rhetoric_and_logic
from .stylo_bundle import export_knowledge_graph_triples, pack_stylo_bundle
from .stylometry import analyze_rolling_delta, compare_authors, verify_impostors
from .veracity import audit_veracity
from .watermarks import scan_watermarks


def ingest_records_payload(payload: dict[str, Any], *, source_label: str = "records/1") -> tuple[str, dict[str, Any]]:
    """Validate a ``records/1`` JSON payload, concatenate text fields, and seal a ``records_ingest`` envelope."""
    if not isinstance(payload, dict) or not isinstance(payload.get("records"), list):
        raise TargetFailure("malformed", "Expected records/1 object with a 'records' list", operation="ingest_records")

    texts: list[str] = []
    for idx, rec in enumerate(payload["records"]):
        if not isinstance(rec, dict):
            raise TargetFailure("malformed", f"Record #{idx} must be an object", operation="ingest_records")
        for key in ("text", "body", "content", "summary", "description", "title"):
            val = rec.get(key)
            if isinstance(val, str) and val.strip():
                texts.append(val.strip())
                break
        else:
            texts.append(" ".join(f"{k}={v}" for k, v in sorted(rec.items()) if v is not None))

    combined = "\n\n".join(texts).strip()
    if not combined:
        raise TargetFailure("selection", "No text fields found in records/1 payload", operation="ingest_records")

    data = {"record_count": len(payload["records"]), "extracted_chars": len(combined)}
    facet = make_facet("records_ingest", data, coverage=CoverageDeclaration.complete("records_ingest"), item_count=len(payload["records"]))
    env = make_envelope(
        target_path=source_label,
        detected_kind="records_ingest",
        facets={"records_ingest": facet},
        signatures=[make_signature("ingest", "records_1", data)],
        sha256=sha256_hex(combined.encode("utf-8")),
        size_bytes=len(combined.encode("utf-8")),
    )
    return combined, env


def run_stylo_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Execute full stylometric, watermark, veracity, and rhetorical-logic pipeline on a manifest."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_stylo_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_stylo_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "STYLO-DEMO-001")
    envelopes: list[dict[str, Any]] = []

    target_text = ""
    target_label = "inline:target"
    if manifest.get("target_path"):
        tp = base / str(manifest["target_path"])
        target_text = bounded_read_text(tp, b.max_bytes, operation="target_read")
        target_label = str(manifest["target_path"])
    elif manifest.get("records_path"):
        rp = base / str(manifest["records_path"])
        rec_doc = bounded_read_json(rp, b.max_bytes, operation="records_read")
        target_text, rec_env = ingest_records_payload(rec_doc, source_label=str(manifest["records_path"]))
        target_label = str(manifest["records_path"])
        envelopes.append(rec_env)
    elif manifest.get("target_text"):
        target_text = str(manifest["target_text"])
    else:
        raise TargetFailure("selection", "Manifest must declare 'target_path', 'records_path', or 'target_text'", operation="run_stylo_pipeline", path=mp)

    fp_env = extract_linguistic_fingerprint(target_text, source_label=target_label)
    envelopes.append(fp_env)

    stylo_summary: dict[str, Any] = {}
    if manifest.get("candidates_path"):
        candidates = bounded_read_json(base / str(manifest["candidates_path"]), b.max_bytes, operation="candidates_read")
        if not isinstance(candidates, dict):
            raise TargetFailure("malformed", "candidates_path must resolve to a JSON object", operation="run_stylo_pipeline")
        cmp_env = compare_authors(target_text, candidates, source_label=target_label)
        envelopes.append(cmp_env)
        rd_env = analyze_rolling_delta(
            target_text,
            candidates,
            window_size=int(manifest.get("rolling_window_size", 40)),
            step=int(manifest.get("rolling_step", 20)),
            budgets=b,
            source_label=target_label,
        )
        envelopes.append(rd_env)
        stylo_summary = {
            "top_candidate": cmp_env["facets"]["stylometry"]["data"]["top_candidate"],
            "confidence_margin": cmp_env["facets"]["stylometry"]["data"]["confidence_margin"],
            "rolling_windows": rd_env["facets"]["stylometry"]["data"]["window_count"],
            "shift_detected": rd_env["facets"]["stylometry"]["data"]["shift_detected"],
        }

        if manifest.get("impostors_path") and manifest.get("suspect_author"):
            imp_doc = bounded_read_json(base / str(manifest["impostors_path"]), b.max_bytes, operation="impostors_read")
            if not isinstance(imp_doc, dict):
                raise TargetFailure("malformed", "impostors_path must resolve to a JSON object", operation="run_stylo_pipeline")
            suspect_id = str(manifest["suspect_author"])
            suspect_samples = candidates.get(suspect_id)
            suspect_list = [suspect_samples] if isinstance(suspect_samples, str) else list(suspect_samples or [])
            imp_env = verify_impostors(
                target_text,
                suspect_id,
                suspect_list,
                imp_doc,
                iterations=int(manifest.get("impostor_iterations", 60)),
                mfw_size=int(manifest.get("impostor_mfw_size", 35)),
                seed=int(manifest.get("impostor_seed", 42)),
                source_label=target_label,
            )
            envelopes.append(imp_env)
            stylo_summary["impostors_verified"] = imp_env["facets"]["stylometry"]["data"]["verified"]
            stylo_summary["impostors_confidence"] = imp_env["facets"]["stylometry"]["data"]["confidence"]

    wm_target = target_text
    wm_label = target_label
    if manifest.get("watermark_target_path"):
        wm_label = str(manifest["watermark_target_path"])
        wm_target = bounded_read_text(base / wm_label, b.max_bytes, operation="watermark_read")
    wm_env = scan_watermarks(wm_target, source_label=wm_label)
    envelopes.append(wm_env)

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

    ver_env = audit_veracity(target_text, vault_texts=vault_texts, signatures_doc=sigs_doc, source_label=target_label)
    envelopes.append(ver_env)

    rl_env = audit_rhetoric_and_logic(target_text, budgets=b, source_label=target_label)
    envelopes.append(rl_env)

    bundle = pack_stylo_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "stylo_core.pipeline_report/1",
        "case_id": case_id,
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
