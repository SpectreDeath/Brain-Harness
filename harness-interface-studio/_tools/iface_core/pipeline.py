"""Pure-stdlib Interface Studio pipeline emitting pipeline_report/1, bundle/2 & kg_triples/1."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .gradio_audit import audit_gradio_blocks
from .io_guard import TargetFailure, bounded_read_json, canonical_json, sha256_hex, utc_now_iso
from .primitives import audit_ui_primitive
from .stream_guard import audit_streaming_endpoint
from .timeline_ax import compile_hyperframes_timeline, route_desktop_ax_tree


def verify_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    expected = "ifaceb:" + sha256_hex(
        canonical_json({k: v for k, v in payload.items() if k != "bundle_id"})
    )
    bid = payload.get("bundle_id", "")
    if bid != expected:
        raise TargetFailure("integrity", f"Bundle checksum mismatch: {bid} != {expected}", operation="inspect_bundle")
    envelopes = payload.get("envelopes")
    if not isinstance(envelopes, list):
        raise TargetFailure("malformed", "Bundle 'envelopes' must be a list", operation="inspect_bundle")
    if "envelope_count" in payload and payload["envelope_count"] != len(envelopes):
        raise TargetFailure("integrity", "Bundle envelope_count mismatch", operation="inspect_bundle")
    for idx, env in enumerate(envelopes):
        if not isinstance(env, dict) or not str(env.get("evidence_id") or "").startswith("ev:"):
            raise TargetFailure("integrity", f"Envelope {idx} missing valid evidence_id", operation="inspect_bundle")
        exp_ev = "ev:" + sha256_hex(canonical_json({k: v for k, v in env.items() if k != "evidence_id"}))
        if env.get("evidence_id") != exp_ev:
            raise TargetFailure("integrity", f"Envelope {idx} checksum mismatch", operation="inspect_bundle")
    return {"valid": True, "bundle_id": bid, "envelope_count": len(envelopes)}


def export_kg_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    hname = str(bundle.get("harness") or "harness-interface-studio")
    bid = str(bundle.get("bundle_id") or "")
    triples: list[dict[str, Any]] = [
        {"subject": hname, "predicate": "emits_bundle", "object": bid, "provenance": bid, "inferred": False},
        {"subject": hname, "predicate": "domain", "object": "interface_engineering", "provenance": bid, "inferred": False},
    ]
    for env in bundle.get("envelopes") or []:
        ev = str(env.get("evidence_id") or "")
        kind = str(env.get("artifact", {}).get("detected_kind") or "")
        triples.append({"subject": bid, "predicate": "contains_evidence", "object": ev, "provenance": ev, "inferred": False})
        triples.append({"subject": ev, "predicate": "has_detected_kind", "object": kind, "provenance": ev, "inferred": False})
        facets = env.get("facets") or {}
        if "ui_primitive" in facets:
            d = facets["ui_primitive"]["data"]
            triples.append({"subject": f"ui:{d['name']}", "predicate": "primitive_valid", "object": str(d["valid"]), "provenance": ev, "inferred": False})
        if "gradio_audit" in facets:
            d = facets["gradio_audit"]["data"]
            triples.append({"subject": f"gradio:{d['app_name']}", "predicate": "dag_acyclic", "object": str(d["dag_acyclic"]), "provenance": ev, "inferred": False})
        if "streaming_guard" in facets:
            d = facets["streaming_guard"]["data"]
            triples.append({"subject": f"route:{d['route']}", "predicate": "stream_valid", "object": str(d["valid"]), "provenance": ev, "inferred": False})
        if "hyperframes_timeline" in facets:
            d = facets["hyperframes_timeline"]["data"]
            triples.append({"subject": ev, "predicate": "timeline_frames", "object": str(d["total_frames"]), "provenance": ev, "inferred": False})
        if "desktop_ax" in facets:
            d = facets["desktop_ax"]["data"]
            triples.append({"subject": f"ax:{d['snapshot_id']}", "predicate": "allocated_refs", "object": str(d["allocated_ref_count"]), "provenance": ev, "inferred": False})
    return {"schema": "iface_core.kg_triples/1", "harness": hname, "triples": triples, "triple_count": len(triples)}


def _load_or_inline(val: Any, base_dir: Path) -> dict[str, Any]:
    if isinstance(val, str):
        return bounded_read_json(base_dir / val)
    if isinstance(val, dict):
        return val
    raise TargetFailure("malformed", "Manifest section must be a file path or JSON object", operation="run_pipeline")


def run_pipeline(manifest_path: str | Path, *, detail: str = "complete") -> dict[str, Any]:
    mpath = Path(manifest_path).resolve()
    manifest = bounded_read_json(mpath)
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Interface Studio manifest must be a JSON object", operation="run_pipeline")
    base = mpath.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []
    if manifest.get("primitive"):
        envelopes.append(audit_ui_primitive(_load_or_inline(manifest["primitive"], base), target_path=str(manifest["primitive"])))
    if manifest.get("gradio"):
        envelopes.append(audit_gradio_blocks(_load_or_inline(manifest["gradio"], base), target_path=str(manifest["gradio"])))
    if manifest.get("streaming"):
        envelopes.append(audit_streaming_endpoint(_load_or_inline(manifest["streaming"], base), target_path=str(manifest["streaming"])))
    if manifest.get("timeline"):
        envelopes.append(compile_hyperframes_timeline(_load_or_inline(manifest["timeline"], base), target_path=str(manifest["timeline"])))
    if manifest.get("desktop_ax"):
        envelopes.append(route_desktop_ax_tree(_load_or_inline(manifest["desktop_ax"], base), target_path=str(manifest["desktop_ax"])))

    if not envelopes:
        envelopes = [audit_ui_primitive({"name": "default-dialog", "aria_role": "dialog"}, target_path=mpath.name)]

    bundle_body = {
        "schema": "iface_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-interface-studio",
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "envelope_count": len(envelopes),
        "envelopes": envelopes,
    }
    bundle_id = "ifaceb:" + sha256_hex(canonical_json(bundle_body))
    bundle = {**bundle_body, "bundle_id": bundle_id}
    kg_triples = export_kg_triples(bundle)
    return {
        "schema": "iface_core.pipeline_report/1",
        "harness": "harness-interface-studio",
        "case_id": case_id,
        "detail": detail,
        "bundle_id": bundle_id,
        "envelope_count": len(envelopes),
        "triple_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
