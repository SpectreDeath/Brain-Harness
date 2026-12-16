"""Layer 3: Electronics bundle packaging (elecb:<sha256>), KG triples export & SVG oscilloscope/Bode HTML brief."""

from __future__ import annotations

import html
import json
from pathlib import Path
import sys
from typing import Any, Sequence
from .io_guard import TargetFailure, utc_now_iso

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import bundle_checksum, verify_bundle_checksum, verify_envelope_integrity  # noqa: E402

BUNDLE_SCHEMA = "elec_core.bundle/2"
KG_SCHEMA = "elec_core.kg_triples/1"


def pack_elec_bundle(envelopes: Sequence[dict[str, Any]], *, case_metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pack verified elec_core envelopes into a deterministic ``evidence_format=2`` bundle (``elecb:<sha256>``)."""
    envs = [dict(e) for e in envelopes]
    if not envs:
        raise TargetFailure("selection", "At least one envelope is required to pack a bundle", operation="pack_elec_bundle")
    for idx, env in enumerate(envs):
        ev = env.get("evidence_id")
        if not isinstance(ev, str) or not ev.startswith("ev:"):
            raise TargetFailure("malformed", f"Envelope #{idx} missing ev:<sha256> evidence_id", operation="pack_elec_bundle")

    body = {
        "schema": BUNDLE_SCHEMA,
        "evidence_format": 2,
        "created_at_utc": utc_now_iso(),
        "case_metadata": case_metadata or {},
        "envelope_count": len(envs),
        "envelopes": envs,
    }
    return {**body, "bundle_id": bundle_checksum("elecb", body)}


def inspect_elec_bundle(bundle: dict[str, Any], *, kind: str | None = None) -> dict[str, Any]:
    """Verify bundle_id + every nested envelope evidence_id before filtering."""
    if not isinstance(bundle, dict) or not str(bundle.get("bundle_id") or "").startswith("elecb:"):
        raise TargetFailure("malformed", "Invalid elec_core bundle (missing elecb: bundle_id)", operation="inspect_elec_bundle")

    verify_bundle_checksum(bundle, expected_prefix="elecb", error_cls=TargetFailure, operation="inspect_elec_bundle", integrity_check="bundle_id")

    envs = bundle.get("envelopes") or []
    matched: list[dict[str, Any]] = []
    for idx, env in enumerate(envs):
        verify_envelope_integrity(
            env,
            required_keys=(),
            unsealed_keys=("evidence_id",),
            error_cls=TargetFailure,
            operation="inspect_elec_bundle",
            source_label=f"envelope#{idx}",
            integrity_check="evidence_id",
        )
        if not kind or env.get("artifact", {}).get("detected_kind") == kind:
            matched.append(env)

    return {
        "schema": "elec_core.bundle_inspection/1",
        "bundle_id": bundle["bundle_id"],
        "envelope_count": len(envs),
        "matched_count": len(matched),
        "matched_kinds": [m.get("artifact", {}).get("detected_kind") for m in matched],
    }


def export_knowledge_graph_triples(bundle_or_env: dict[str, Any]) -> dict[str, Any]:
    """Project verified electronics envelopes/bundles into ``elec_core.kg_triples/1``."""
    triples: list[dict[str, Any]] = []
    if "bundle_id" in bundle_or_env:
        subj_root = str(bundle_or_env["bundle_id"])
        envs = list(bundle_or_env.get("envelopes") or [])
    else:
        subj_root = str(bundle_or_env.get("evidence_id") or "ev:unknown")
        envs = [bundle_or_env]

    for env in envs:
        ev = str(env.get("evidence_id") or "ev:unknown")
        kind = str(env.get("artifact", {}).get("detected_kind") or "elec_artifact")
        triples.append({"subject": subj_root, "predicate": "contains_evidence", "object": ev, "provenance": ev, "inferred": False})
        triples.append({"subject": ev, "predicate": "has_detected_kind", "object": kind, "provenance": ev, "inferred": False})
        facets = env.get("facets") or {}
        if "erc_audit" in facets:
            d = facets["erc_audit"]["data"]
            triples.append({"subject": ev, "predicate": "erc_passed", "object": str(d["erc_passed"]), "provenance": ev, "inferred": False})
        if "ac_bode" in facets:
            d = facets["ac_bode"]["data"]
            triples.append({"subject": ev, "predicate": "bode_cutoff_3db_hz", "object": str(d["cutoff_3db_hz"]), "provenance": ev, "inferred": False})
        if "mosfet_gate_drive" in facets:
            d = facets["mosfet_gate_drive"]["data"]
            triples.append({"subject": f"part:{d['part']}", "predicate": "gate_drive_region_at_v", "object": f"{d['region']}@{d['v_drive_v']}V", "provenance": ev, "inferred": False})
        if "bom_dfm" in facets:
            d = facets["bom_dfm"]["data"]
            triples.append({"subject": f"pcb:{d['project']}", "predicate": "dfm_passed", "object": str(d["dfm_passed"]), "provenance": ev, "inferred": False})
            triples.append({"subject": f"pcb:{d['project']}", "predicate": "unit_bom_usd", "object": str(d["bom_summary"]["unit_board_bom_usd"]), "provenance": ev, "inferred": False})
        if "video_resources" in facets:
            for res in (facets["video_resources"]["data"].get("resources") or [])[:12]:
                triples.append({"subject": f"tool:{res['name']}", "predicate": "covers_category", "object": res["category"], "provenance": ev, "inferred": False})

    return {"schema": KG_SCHEMA, "subject": subj_root, "triple_count": len(triples), "triples": triples}


def _svg_polyline(xs: list[float], ys: list[float], *, stroke: str, width: int = 440, height: int = 160) -> str:
    if len(xs) < 2 or len(ys) < 2:
        return f'<svg width="{width}" height="{height}"></svg>'
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    dx = (xmax - xmin) or 1.0
    dy = (ymax - ymin) or 1.0
    pad = 16
    pts = []
    for x, y in zip(xs, ys):
        px = pad + ((x - xmin) / dx) * (width - 2 * pad)
        py = (height - pad) - ((y - ymin) / dy) * (height - 2 * pad)
        pts.append(f"{px:.1f},{py:.1f}")
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" style="background:#0d1117;border:1px solid #30363d;border-radius:6px;">'
        f'<polyline fill="none" stroke="{stroke}" stroke-width="2" points="{" ".join(pts)}" />'
        f'</svg>'
    )


def render_workbench_html(report: dict[str, Any]) -> str:
    """Render a self-contained dark-mode workbench HTML brief with SVG oscilloscope and Bode plots."""
    cid = html.escape(str(report.get("case_id") or "ELEC-WORKBENCH"))
    bode = report.get("ac_bode", {}).get("facets", {}).get("ac_bode", {}).get("data") or {}
    trans = report.get("transient_scope", {}).get("facets", {}).get("transient_scope", {}).get("data") or {}
    erc = report.get("erc_audit", {}).get("facets", {}).get("erc_audit", {}).get("data") or {}
    dfm = report.get("bom_dfm", {}).get("facets", {}).get("bom_dfm", {}).get("data") or {}

    bode_pts = bode.get("points") or []
    bode_svg = _svg_polyline([float(i) for i in range(len(bode_pts))], [float(p["mag_db"]) for p in bode_pts], stroke="#58a6ff")
    tr_pts = trans.get("samples") or []
    tr_svg = _svg_polyline([float(p["t_s"]) for p in tr_pts], [float(p["v_probe"]) for p in tr_pts], stroke="#3fb950")

    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8" /><title>Electronics Workbench — {cid}</title>
<style>body{{background:#0d1117;color:#e6edf3;font-family:Segoe UI,sans-serif;padding:24px;}} .card{{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:16px;margin-bottom:16px;}} .grid{{display:grid;grid-template-columns:1fr 1fr;gap:16px;}}</style>
</head>
<body>
  <h1>Electronics Workbench Report: {cid}</h1>
  <div class="grid">
    <div class="card"><h3>AC Bode Response (-3dB = {html.escape(str(bode.get('cutoff_3db_hz')))} Hz)</h3>{bode_svg}</div>
    <div class="card"><h3>Transient Oscilloscope (V_max = {html.escape(str(trans.get('v_max')))} V)</h3>{tr_svg}</div>
  </div>
  <div class="card"><h3>ERC &amp; DFM Summary</h3><pre>{html.escape(json.dumps({"erc": erc, "dfm": dfm}, indent=2))}</pre></div>
</body>
</html>
"""
