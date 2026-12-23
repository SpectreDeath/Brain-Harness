"""Pure-stdlib UI/UX pipeline emitting pipeline_report/1, bundle/2 (uiuxb:<sha256>), and kg_triples/1."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .a11y_gates import run_a11y_gates
from .envelope import make_envelope
from .inventory import inventory_declared_roots
from .io_guard import TargetFailure, bounded_read_json, canonical_json, sha256_hex, utc_now_iso
from .patterns import load_pattern_index


def verify_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Bundle payload must be a JSON object", operation="inspect_bundle")
    expected = "uiuxb:" + sha256_hex(
        canonical_json({k: v for k, v in payload.items() if k != "bundle_id"})
    )
    bid = str(payload.get("bundle_id") or "")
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
    hname = str(bundle.get("harness") or "harness-ui-ux")
    bid = str(bundle.get("bundle_id") or "")
    triples: list[dict[str, Any]] = [
        {"subject": hname, "predicate": "emits_bundle", "object": bid, "provenance": bid, "inferred": False},
        {"subject": hname, "predicate": "domain", "object": "ui_ux_design_systems", "provenance": bid, "inferred": False},
    ]
    for env in bundle.get("envelopes") or []:
        ev = str(env.get("evidence_id") or "")
        kind = str(env.get("artifact", {}).get("detected_kind") or "")
        triples.append({"subject": bid, "predicate": "contains_evidence", "object": ev, "provenance": ev, "inferred": False})
        triples.append({"subject": ev, "predicate": "has_detected_kind", "object": kind, "provenance": ev, "inferred": False})
        facets = env.get("facets") or {}
        if "pattern_library" in facets:
            d = facets["pattern_library"]["data"]
            triples.append({"subject": f"uiux:patterns:{hname}", "predicate": "pattern_count", "object": str(d["pattern_count"]), "provenance": ev, "inferred": False})
            triples.append({"subject": f"uiux:patterns:{hname}", "predicate": "index_sha256", "object": str(d["index_sha256"]), "provenance": ev, "inferred": False})
            for pat in d.get("patterns") or []:
                triples.append({"subject": f"uiux:pattern:{pat['id']}", "predicate": "aria_role", "object": str(pat["aria_role"]), "provenance": ev, "inferred": False})
                triples.append({"subject": f"uiux:pattern:{pat['id']}", "predicate": "category", "object": str(pat["category"]), "provenance": ev, "inferred": False})
        if "a11y_gates" in facets:
            d = facets["a11y_gates"]["data"]
            subj = f"uiux:surface:{d['name']}"
            triples.append({"subject": subj, "predicate": "a11y_gate_passed", "object": str(d["gate_passed"]), "provenance": ev, "inferred": False})
            triples.append({"subject": subj, "predicate": "a11y_violation_count", "object": str(d["total_violations"]), "provenance": ev, "inferred": False})
            for gname in ("touch_targets", "keyboard", "reduced_motion"):
                g = d.get(gname) or {}
                triples.append({"subject": subj, "predicate": f"{gname}_passed", "object": str(g.get("gate_passed")), "provenance": ev, "inferred": False})
        if "design_inventory" in facets:
            d = facets["design_inventory"]["data"]
            triples.append({"subject": ev, "predicate": "design_token_count", "object": str(d["token_count"]), "provenance": ev, "inferred": False})
            triples.append({"subject": ev, "predicate": "component_count", "object": str(d["component_count"]), "provenance": ev, "inferred": False})
            for comp in d.get("components") or []:
                triples.append({"subject": f"uiux:component:{comp['root_id']}:{comp['name']}", "predicate": "defined_in", "object": str(comp["path"]), "provenance": ev, "inferred": False})
    return {
        "schema": "uiux_core.kg_triples/1",
        "harness": hname,
        "triples": triples,
        "triple_count": len(triples),
    }


def _load_or_inline(val: Any, base_dir: Path) -> dict[str, Any]:
    if isinstance(val, str):
        data = bounded_read_json(base_dir / val)
        if not isinstance(data, dict):
            raise TargetFailure("malformed", f"Referenced file must contain a JSON object: {val}", operation="run_pipeline")
        return data
    if isinstance(val, dict):
        return val
    raise TargetFailure("malformed", "Manifest section must be a file path or JSON object", operation="run_pipeline")


def run_pipeline(manifest_path: str | Path, *, detail: str = "complete") -> dict[str, Any]:
    mpath = Path(manifest_path).resolve()
    manifest = bounded_read_json(mpath)
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "UI/UX manifest must be a JSON object", operation="run_pipeline")
    base = mpath.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")

    envelopes: list[dict[str, Any]] = []

    if manifest.get("include_patterns", True):
        patterns_rel = manifest.get("patterns_dir")
        pdir = (base / patterns_rel) if isinstance(patterns_rel, str) and patterns_rel.strip() else None
        idx = load_pattern_index(pdir)
        envelopes.append(
            make_envelope(
                target_path=str(patterns_rel or "patterns/index.json"),
                detected_kind="pattern_library",
                facets={"pattern_library": {"data": idx}},
            )
        )

    if manifest.get("a11y"):
        strict = bool(manifest.get("a11y_strict", False))
        a11y_spec = _load_or_inline(manifest["a11y"], base)
        target_label = str(manifest["a11y"]) if isinstance(manifest["a11y"], str) else f"{mpath.name}#a11y"
        envelopes.append(run_a11y_gates(a11y_spec, strict=strict, target_path=target_label))

    if manifest.get("declared_roots"):
        roots = manifest["declared_roots"]
        if not isinstance(roots, list):
            raise TargetFailure("malformed", "declared_roots must be a list", operation="run_pipeline")
        envelopes.append(
            inventory_declared_roots(
                roots,
                base_dir=base,
                target_path=f"{mpath.name}#declared_roots",
            )
        )

    if not envelopes:
        raise TargetFailure("selection", "Manifest produced zero envelopes", operation="run_pipeline")

    bundle_body = {
        "schema": "uiux_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-ui-ux",
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "envelope_count": len(envelopes),
        "envelopes": envelopes,
    }
    bundle_id = "uiuxb:" + sha256_hex(canonical_json(bundle_body))
    bundle = {**bundle_body, "bundle_id": bundle_id}
    kg_triples = export_kg_triples(bundle)

    report: dict[str, Any] = {
        "schema": "uiux_core.pipeline_report/1",
        "harness": "harness-ui-ux",
        "case_id": case_id,
        "detail": detail,
        "bundle_id": bundle_id,
        "envelope_count": len(envelopes),
        "triple_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
    if detail == "summary":
        report.pop("bundle", None)
        report.pop("kg_triples", None)
    return report
