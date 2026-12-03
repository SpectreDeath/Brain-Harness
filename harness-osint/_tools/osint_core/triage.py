"""Unified auto-routing OSINT triage gateway + XSS-safe dark-mode HTML/Mermaid case brief renderer."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .archive_media import inspect_media_or_doc_metadata, inspect_news_feed, inspect_wayback_cdx
from .entity_pivots import correlate_entity_pivots, extract_osint_indicators
from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .infra_recon import inspect_ct_logs, inspect_dns, inspect_rdap, inspect_web_surface
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path

PLUGIN = "osint_core.triage"


def render_osint_brief_html(envelope: dict[str, Any]) -> str:
    """Render an escaped self-contained dark-mode HTML + Mermaid brief for an OSINT envelope."""
    art = envelope.get("artifact") or {}
    prov = envelope.get("source_provenance") or {}
    facets = envelope.get("facets") or {}
    esc = html.escape

    rows = "\n".join(
        f"<tr><td><code>{esc(name)}</code></td><td>{esc(str(f.get('state')))}</td>"
        f"<td>{esc(str((f.get('coverage') or {}).get('status')))}</td>"
        f"<td>{esc(str((f.get('availability') or {}).get('reason') or ''))}</td></tr>"
        for name, f in sorted(facets.items())
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>OSINT Brief — {esc(str(art.get('path') or 'target'))}</title>
  <style>
    body {{ background:#0d1117; color:#c9d1d9; font-family:system-ui,sans-serif; max-width:960px; margin:2rem auto; padding:0 1rem; }}
    table {{ width:100%; border-collapse:collapse; margin-top:1rem; }}
    th,td {{ border:1px solid #30363d; padding:8px; text-align:left; }}
    th {{ background:#161b22; }}
    code {{ color:#79c0ff; }}
  </style>
</head>
<body>
  <h1>OSINT Triage Brief</h1>
  <p><strong>Target:</strong> <code>{esc(str(art.get('path') or ''))}</code> |
     <strong>Kind:</strong> <code>{esc(str(art.get('detected_kind') or ''))}</code> |
     <strong>Source Mode:</strong> <code>{esc(str(prov.get('source_mode') or 'offline_capture'))}</code> |
     <strong>Evidence ID:</strong> <code>{esc(str(envelope.get('evidence_id') or ''))}</code></p>
  <table>
    <thead><tr><th>Facet</th><th>State</th><th>Coverage</th><th>Reason / Note</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
</body>
</html>
"""


def _route_file(path: Path, raw: bytes, budgets: Budgets) -> dict[str, Any]:
    head = raw[:64]
    low_name = path.name.lower()
    if head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"%PDF-")):
        return inspect_media_or_doc_metadata(path, budgets=budgets)

    text = raw[:65536].decode("utf-8", errors="replace").lstrip()
    if text.startswith("{"):
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            doc = None
        if isinstance(doc, dict):
            if "rdapConformance" in doc or "objectClassName" in doc or "ldhName" in doc:
                return inspect_rdap(path, budgets=budgets)
            if "Answer" in doc or "Question" in doc:
                return inspect_dns(path, budgets=budgets)
            if isinstance(doc.get("articles"), list) or isinstance(doc.get("items"), list):
                return inspect_news_feed(path, budgets=budgets)
            if "headers" in doc or "body" in doc:
                return inspect_web_surface(path, budgets=budgets)
    elif text.startswith("["):
        try:
            arr = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            arr = None
        if isinstance(arr, list) and arr:
            if isinstance(arr[0], dict) and ("issuer_name" in arr[0] or "name_value" in arr[0]):
                return inspect_ct_logs(path, budgets=budgets)
            if isinstance(arr[0], list) and "timestamp" in str(arr[0]).lower():
                return inspect_wayback_cdx(path, budgets=budgets)
            if isinstance(arr[0], dict) and ("Answer" in arr[0] or "Question" in arr[0]):
                return inspect_dns(path, budgets=budgets)

    if text.startswith("<") and any(tok in text[:512].lower() for tok in ("<rss", "<feed")):
        return inspect_news_feed(path, budgets=budgets)
    if "robots.txt" in low_name or "security.txt" in low_name or "<html" in text[:1024].lower():
        return inspect_web_surface(path, budgets=budgets)
    return extract_osint_indicators(path, budgets=budgets)


def triage_target(
    path: str | Path,
    *,
    html_out: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Auto-detect and analyze a local OSINT capture file or directory case folder passively."""
    b = budgets or Budgets()
    p = Path(path)
    if not p.exists():
        raise TargetFailure("selection", f"Target does not exist: {sanitize_path(p)}", operation="triage", path=p)

    if p.is_dir():
        envelopes: list[dict[str, Any]] = []
        skipped = 0
        files = sorted(f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts)
        for fp in files[: b.max_members]:
            try:
                raw = bounded_read_bytes(fp, b.max_bytes, operation="triage_dir")
                envelopes.append(_route_file(fp, raw, b))
            except TargetFailure:
                skipped += 1
        truncated = len(files) > b.max_members
        corr = correlate_entity_pivots(envelopes, budgets=b)
        cov = CoverageDeclaration.partial(omitted_count=max(0, len(files) - len(envelopes)), scope="records", truncated=truncated) if (truncated or skipped) else CoverageDeclaration.complete(scope="records")
        facets = {
            "case_inventory": make_facet(
                "case_inventory",
                {
                    "scanned_files": len(envelopes),
                    "skipped_files": skipped,
                    "member_evidence_ids": [e.get("evidence_id") for e in envelopes],
                },
                coverage=cov,
                item_count=len(envelopes),
            ),
            "entity_pivots": corr["facets"]["entity_pivots"],
        }
        digest = sha256_hex(",".join(str(e.get("evidence_id") or "") for e in envelopes))
        art = make_artifact(str(p), digest, 0, "osint_directory", f"OSINT directory ({len(envelopes)} captures)")
        env = build_envelope(
            artifact=art,
            facets=facets,
            signatures=[make_signature("osint_case_dir", sanitize_path(p), {"captures": len(envelopes)})],
            tool="osint_triage.dir",
            plugin=PLUGIN,
            source_provenance=make_source_provenance(source_mode="offline_capture"),
            budgets=b,
        )
    else:
        raw = bounded_read_bytes(p, b.max_bytes, operation="triage")
        env = _route_file(p, raw, b)
        # Attach passive indicators when specialist parsed a JSON/HTML/text capture
        if "osint_indicators" not in env.get("facets", {}) and not raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"%PDF-")):
            ind_env = extract_osint_indicators(p, budgets=b)
            facets = dict(env["facets"])
            facets["osint_indicators"] = ind_env["facets"]["osint_indicators"]
            env = build_envelope(
                artifact=env["artifact"],
                facets=facets,
                signatures=env["signatures"] + ind_env["signatures"],
                tool=env["provider"]["tool"],
                plugin=PLUGIN,
                source_provenance=env.get("source_provenance"),
                budgets=b,
            )

    if html_out is not None:
        out_p = Path(html_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(render_osint_brief_html(env), encoding="utf-8")
    return env
