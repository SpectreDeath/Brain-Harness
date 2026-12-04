"""Unified auto-routing OSINT triage gateway + XSS-safe dark-mode HTML/Mermaid case brief renderer."""

from __future__ import annotations

import html
import json
from pathlib import Path
import re
from typing import Any

from .archive_media import inspect_media_or_doc_metadata, inspect_news_feed, inspect_wayback_cdx
from .comms_forensics import inspect_eml_headers, inspect_pgp_key
from .dev_attrib import inspect_github_profile, inspect_package_registry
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
from .infra_tls_asn import inspect_asn_bgp, inspect_tls_cert
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path
from .osint_bridges import adapt_discovery_catalog, adapt_reach_envelope
from .public_power import inspect_court_docket, inspect_lobbying_fec, inspect_nonprofit990, inspect_usaspending
from .public_records import inspect_corporate_filing
from .tabular_scout import inspect_tabular_corpus
from .transcript_intel import inspect_transcript

PLUGIN = "osint_core.triage"


def _mermaid_label(text: str) -> str:
    cleaned = re.sub(r"[\[\]\"`<>|{}]", " ", text)
    return " ".join(cleaned.split())[:64] or "node"


def render_osint_brief_html(envelope: dict[str, Any]) -> str:
    """Render an escaped self-contained dark-mode HTML + Mermaid lineage/pivot brief for an OSINT envelope or bundle."""
    sub_envs: list[dict[str, Any]] | None = None
    if isinstance(envelope.get("entries"), list) and envelope.get("evidence_format") == 2:
        sub_envs = [e["envelope"] for e in envelope["entries"] if isinstance(e, dict) and isinstance(e.get("envelope"), dict)]
    case_meta = envelope.get("case_metadata") if isinstance(envelope.get("case_metadata"), dict) else {}
    art = envelope.get("artifact") or (
        {"path": case_meta.get("case_id") or envelope.get("bundle_id") or "bundle", "detected_kind": "osint_case_bundle"}
        if sub_envs is not None
        else {}
    )
    prov = envelope.get("source_provenance") or {"source_mode": "sealed_case_bundle" if sub_envs is not None else "offline_capture"}
    facets: dict[str, Any] = dict(envelope.get("facets") or {})
    if sub_envs:
        for se in sub_envs:
            for k, v in (se.get("facets") or {}).items():
                facets.setdefault(k, v)
    esc = html.escape

    rows = "\n".join(
        f"<tr><td><code>{esc(name)}</code></td><td>{esc(str(f.get('state')))}</td>"
        f"<td>{esc(str((f.get('coverage') or {}).get('status')))}</td>"
        f"<td>{esc(str((f.get('availability') or {}).get('reason') or ''))}</td></tr>"
        for name, f in sorted(facets.items())
    )

    # Mermaid graph: verified target node -> facets & inferred entity pivots/clusters
    mmd_lines = [
        "flowchart LR",
        f'  ROOT["{esc(_mermaid_label(str(art.get("detected_kind") or "target") + ": " + str(art.get("path") or "")))}"]:::verified',
    ]
    node_idx = 0
    for name, f in sorted(facets.items())[:12]:
        node_idx += 1
        fid = f"F{node_idx}"
        mmd_lines.append(f'  ROOT --> {fid}["{esc(_mermaid_label(name + " (" + str(f.get("state")) + ")"))}"]:::verified')

    pivots = ((facets.get("entity_pivots") or {}).get("data") or {}).get("pivots") or []
    for p in pivots[:12]:
        node_idx += 1
        pid = f"P{node_idx}"
        mmd_lines.append(f'  ROOT -. inferred .-> {pid}["{esc(_mermaid_label(str(p.get("pivot_type")) + ": " + str(p.get("value"))))}"]:::hypothesis')
    clusters = ((facets.get("entity_clusters") or {}).get("data") or {}).get("clusters") or []
    for cl in clusters[:12]:
        node_idx += 1
        cid = f"C{node_idx}"
        mmd_lines.append(f'  ROOT -. "cluster ({cl.get("confidence")})" .-> {cid}["{esc(_mermaid_label(str(cl.get("canonical_name"))))}"]:::hypothesis')
    mmd_lines.append("  classDef verified fill:#1f3a29,stroke:#238636,color:#c9d1d9;")
    mmd_lines.append("  classDef hypothesis fill:#3a2f15,stroke:#d29922,color:#f0f6fc;")
    mermaid_src = "\n".join(mmd_lines)

    gps = (facets.get("gps_coordinates") or {}).get("data") or {}
    gps_section = ""
    if isinstance(gps, dict) and gps.get("latitude") is not None and gps.get("longitude") is not None:
        gps_section = (
            f"<h2>Geospatial Fix</h2><p>Latitude: <code>{esc(str(gps['latitude']))}</code>, "
            f"Longitude: <code>{esc(str(gps['longitude']))}</code></p>"
        )

    ach_d = (facets.get("ach_matrix") or {}).get("data") or {}
    ach_section = ""
    if ach_d.get("rankings"):
        ach_rows = "\n".join(
            f"<tr><td>#{esc(str(r.get('rank')))}</td><td><code>{esc(str(r.get('hypothesis_id')))}</code> {esc(str(r.get('label')))}</td>"
            f"<td>{esc(str(r.get('inconsistent_count')))}</td><td>{esc(str(r.get('consistent_count')))}</td>"
            f"<td>{esc(str(r.get('weighted_score')))}</td></tr>"
            for r in ach_d.get("rankings") or []
        )
        ach_section = (
            "<h2>Analysis of Competing Hypotheses (ACH)</h2>"
            "<table><thead><tr><th>Rank</th><th>Hypothesis</th><th>Inconsistent (-2)</th><th>Consistent (+1)</th><th>Score</th></tr></thead>"
            f"<tbody>{ach_rows}</tbody></table>"
        )

    ind_d = (facets.get("source_independence") or {}).get("data") or {}
    ind_section = ""
    if ind_d:
        ind_section = (
            f"<h2>Source Independence</h2><p>Effective independent sources: <code>{esc(str(ind_d.get('effective_independent_sources')))}</code> / "
            f"<code>{esc(str(ind_d.get('raw_capture_count')))}</code> capture(s) | "
            f"Circular risk: <code>{esc(str(ind_d.get('circular_reporting_risk')))}</code></p>"
        )

    ev_id_display = envelope.get("evidence_id") or envelope.get("bundle_id") or ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>OSINT Brief — {esc(str(art.get('path') or 'target'))}</title>
  <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
  <script>mermaid.initialize({{startOnLoad:true, theme:'dark'}});</script>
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
     <strong>Evidence ID:</strong> <code>{esc(str(ev_id_display))}</code></p>
  <h2>Evidence &amp; Pivot Graph</h2>
  <pre class="mermaid">{mermaid_src}</pre>
  {gps_section}
  {ind_section}
  {ach_section}
  <h2>Facet Coverage Matrix</h2>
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
    if head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"%PDF-", b"PK\x03\x04")):
        return inspect_media_or_doc_metadata(path, budgets=budgets)
    if b"-----BEGIN CERTIFICATE-----" in raw[:4096] or low_name.endswith((".cer", ".der", ".crt")):
        return inspect_tls_cert(path, budgets=budgets)
    if b"-----BEGIN PGP PUBLIC KEY BLOCK-----" in raw[:4096]:
        return inspect_pgp_key(path, budgets=budgets)
    if path.suffix.lower() == ".eml":
        return inspect_eml_headers(path, budgets=budgets)

    text = raw[:65536].decode("utf-8", errors="replace").lstrip()
    if text.startswith("{"):
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            doc = None
        if isinstance(doc, dict):
            if doc.get("schema_version") == 1 and "channel" in doc and "action" in doc:
                return adapt_reach_envelope(path, budgets=budgets)
            if isinstance(doc.get("results"), list) and any(isinstance(r, dict) and ("source" in r or "access_method" in r) for r in doc["results"][:3]):
                return adapt_discovery_catalog(path, budgets=budgets)
            if "rdapConformance" in doc or "objectClassName" in doc or "ldhName" in doc:
                return inspect_rdap(path, budgets=budgets)
            if "Answer" in doc or "Question" in doc:
                return inspect_dns(path, budgets=budgets)
            if "video_id" in doc and ("transcript" in doc or "captions_available" in doc):
                return inspect_transcript(path, budgets=budgets)
            if isinstance(doc.get("organization"), dict) and ("filings_with_data" in doc or "ein" in doc["organization"]):
                return inspect_nonprofit990(path, budgets=budgets)
            if "generated_unique_award_id" in doc or ("recipient" in doc and "awarding_agency" in doc) or (isinstance(doc.get("results"), list) and any(isinstance(r, dict) and ("Recipient Name" in r or "Award ID" in r or "recipient_uei" in r) for r in doc["results"][:3])):
                return inspect_usaspending(path, budgets=budgets)
            if "docket_number" in doc or "docketNumber" in doc or (isinstance(doc.get("results"), list) and any(isinstance(r, dict) and ("docket_number" in r or "docketNumber" in r) for r in doc["results"][:3])):
                return inspect_court_docket(path, budgets=budgets)
            if "filing_uuid" in doc or (isinstance(doc.get("results"), list) and any(isinstance(r, dict) and ("committee_id" in r or "filing_uuid" in r or "registrant" in r) for r in doc["results"][:3])):
                return inspect_lobbying_fec(path, budgets=budgets)
            if "cik" in doc or "filings" in doc or ("schema" in doc and "properties" in doc) or ("data" in doc and "lei" in text[:4096].lower()):
                return inspect_corporate_filing(path, budgets=budgets)
            if ("login" in doc and "public_repos" in doc) or (isinstance(doc.get("user"), dict) and "login" in doc["user"]):
                return inspect_github_profile(path, budgets=budgets)
            if ("info" in doc and "releases" in doc) or "dist-tags" in doc:
                return inspect_package_registry(path, budgets=budgets)
            inner = doc.get("data") if isinstance(doc.get("data"), dict) else doc
            if "asns" in inner or ("prefix" in inner and "resource" in inner):
                return inspect_asn_bgp(path, budgets=budgets)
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
    if text.startswith("WEBVTT") or path.suffix.lower() in (".vtt", ".srt"):
        return inspect_transcript(path, budgets=budgets)
    if path.suffix.lower() in (".csv", ".tsv"):
        return inspect_tabular_corpus(path, budgets=budgets)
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
        if "osint_indicators" not in env.get("facets", {}) and not raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"%PDF-", b"PK\x03\x04")) and env["artifact"]["detected_kind"] not in ("osint_tls_cert", "osint_eml_headers", "osint_pgp_key"):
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
