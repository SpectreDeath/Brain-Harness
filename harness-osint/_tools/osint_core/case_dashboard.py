"""Layer 5: Localhost interactive browser OSINT Case Manager UI (pure Python 3.11+ stdlib).

Serves a dark-mode multi-source investigation console backed by ``osint_core`` JSON
APIs over ``http.server.ThreadingHTTPServer`` bound strictly to loopback
(``127.0.0.1`` / ``localhost`` / ``::1``). Connects to external data sources in place
without importing case data into the harness repository.
"""

from __future__ import annotations

from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from typing import Any, Sequence
from urllib.parse import parse_qs, unquote, urlparse
import webbrowser

from .case_manager import (
    VALID_CASE_STATUSES,
    VALID_CASE_TRANSITIONS,
    VALID_ENTITY_TYPES,
    VALID_SOURCE_KINDS,
    VALID_SOURCE_MODES,
    VALID_TASK_PRIORITIES,
    VALID_TASK_STATUSES,
    add_case_entity,
    add_case_evidence,
    add_case_note,
    add_case_task,
    audit_sources,
    build_source_descriptors,
    connect_data_source,
    create_case,
    default_sources_registry_path,
    disconnect_data_source,
    ensure_external_storage_path,
    export_case_dossier,
    get_case,
    list_cases_across_sources,
    load_sources_registry,
    search_cases_across_sources,
    transition_case_status,
    update_case_task,
    validate_case_id,
)
from .cloud_storage import SUPPORTED_CLOUD_PROVIDERS, link_cloud_to_case
from .cross_source_reasoner import reason_across_sources
from .io_guard import Budgets, TargetFailure, sanitize_path
from .threat_intel import build_enrichment_plan
from .triage import triage_target

DASHBOARD_SCHEMA = "osint_core.case_dashboard/2"
_MAX_BODY_BYTES = 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _parse_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, list):
        return [str(t).strip() for t in raw_tags if str(t).strip()]
    if isinstance(raw_tags, str):
        return [t.strip() for t in raw_tags.split(",") if t.strip()]
    return []


def _normalize_mount_spec(spec: str | Path | tuple[str, str | Path], *, allow_in_repo: bool = False) -> dict[str, Any]:
    if isinstance(spec, tuple):
        raw_sid, raw_path = spec
    else:
        raw_sid, raw_path = "", spec
    root = ensure_external_storage_path(raw_path, allow_in_repo=allow_in_repo, operation="mount_data_source")
    slug = re.sub(r"[^a-z0-9._-]+", "-", (raw_sid or root.name or "source").strip().lower()).strip("-._") or "source"
    return {
        "source_id": slug[:48],
        "label": root.name or slug,
        "root_path": str(root),
        "mode": "read_write",
        "kind": "local_dir",
        "cloud_uri": None,
        "ephemeral": True,
    }


def _collect_runtime_sources(
    *,
    ephemeral_sources: list[dict[str, Any]],
    sources_registry: Path | None,
    use_registry: bool,
    allow_in_repo: bool,
) -> list[dict[str, Any]]:
    combined: list[dict[str, Any]] = []
    seen_roots: set[Path] = set()
    seen_ids: set[str] = set()
    if use_registry:
        _, persisted = load_sources_registry(sources_registry, allow_in_repo=allow_in_repo)
        for src in persisted:
            r = Path(str(src["root_path"])).resolve()
            combined.append({**src, "root_path": str(r), "ephemeral": False})
            seen_roots.add(r)
            seen_ids.add(str(src["source_id"]))
    for eph in ephemeral_sources:
        r = Path(str(eph["root_path"])).resolve()
        if r in seen_roots:
            continue
        sid = str(eph["source_id"])
        suffix = 2
        base_sid = sid
        while sid in seen_ids:
            sid = f"{base_sid[:44]}-{suffix}"
            suffix += 1
        combined.append({**eph, "source_id": sid, "root_path": str(r), "ephemeral": True})
        seen_roots.add(r)
        seen_ids.add(sid)
    return combined


def _public_source_rows(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for d in build_source_descriptors(sources):
        rows.append({
            "source_id": d["source_id"],
            "label": d["label"],
            "location": sanitize_path(d["root_path"]),
            "mode": d["mode"],
            "kind": d["kind"],
            "cloud_uri": d["cloud_uri"],
            "ephemeral": d["ephemeral"],
            "available": d["available"],
            "in_repo": d["in_repo"],
            "storage_policy": d["storage_policy"],
            "case_count": d["case_count"],
        })
    return rows


def _build_overview_payload(
    harness_root: Path,
    sources: list[dict[str, Any]],
    records_dir: Path | None,
) -> dict[str, Any]:
    listed = list_cases_across_sources(sources, budgets=Budgets())
    cases = list(listed.get("cases") or [])
    status_counts = {st: 0 for st in VALID_CASE_STATUSES}
    totals = {
        "sources": len(sources),
        "cases": len(cases),
        "entities": 0,
        "tasks": 0,
        "evidence": 0,
        "notes": 0,
        "cloud_links": 0,
    }
    for row in cases:
        st = str(row.get("status") or "open")
        status_counts[st] = status_counts.get(st, 0) + 1
        totals["entities"] += int(row.get("entity_count") or 0)
        totals["tasks"] += int(row.get("task_count") or 0)
        totals["evidence"] += int(row.get("evidence_count") or 0)
        totals["notes"] += int(row.get("note_count") or 0)
        totals["cloud_links"] += int(row.get("cloud_link_count") or 0)
    return {
        "schema": DASHBOARD_SCHEMA,
        "storage_policy": "in_place_no_import",
        "harness_root": sanitize_path(str(harness_root)),
        "records_dir": sanitize_path(str(records_dir)) if records_dir is not None else "<in-source _records>",
        "totals": totals,
        "status_counts": status_counts,
        "enums": {
            "case_statuses": list(VALID_CASE_STATUSES),
            "case_transitions": {k: list(v) for k, v in VALID_CASE_TRANSITIONS.items()},
            "entity_types": list(VALID_ENTITY_TYPES),
            "task_statuses": list(VALID_TASK_STATUSES),
            "task_priorities": list(VALID_TASK_PRIORITIES),
            "cloud_providers": list(SUPPORTED_CLOUD_PROVIDERS),
            "source_modes": list(VALID_SOURCE_MODES),
            "source_kinds": list(VALID_SOURCE_KINDS),
        },
        "sources": _public_source_rows(sources),
        "cases": cases,
    }


def render_case_dashboard_html() -> str:
    """Render the self-contained dark-mode multi-source OSINT Case Manager HTML/CSS/JS SPA."""
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>OSINT Harness — Multi-Source Case Manager &amp; Custody Console</title>
<style>
  :root {
    --bg: #0b0f17;
    --panel: #131a26;
    --panel2: #182132;
    --border: #283449;
    --text: #e6edf7;
    --muted: #8ea0b8;
    --accent: #38bdf8;
    --ok: #34d399;
    --warn: #fbbf24;
    --err: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    font-size: 14px;
    line-height: 1.45;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding: 14px 20px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  header h1 { margin: 0; font-size: 18px; letter-spacing: 0.2px; }
  .subtitle { color: var(--muted); font-size: 12px; }
  .top-badges { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .pill {
    display: inline-block;
    padding: 3px 9px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    border: 1px solid var(--border);
    background: var(--panel2);
    color: var(--text);
  }
  .pill.ok { border-color: rgba(52,211,153,0.4); color: var(--ok); }
  .pill.warn { border-color: rgba(251,191,36,0.4); color: var(--warn); }
  .pill.err { border-color: rgba(248,113,113,0.4); color: var(--err); }
  .pill.accent { border-color: rgba(56,189,248,0.4); color: var(--accent); }
  .layout {
    display: grid;
    grid-template-columns: 350px 1fr;
    min-height: calc(100vh - 64px);
  }
  @media (max-width: 960px) {
    .layout { grid-template-columns: 1fr; }
  }
  aside {
    background: var(--panel);
    border-right: 1px solid var(--border);
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  main { padding: 18px 22px; overflow-x: auto; }
  .card {
    background: var(--panel2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px 14px;
    margin-bottom: 14px;
  }
  .card h3 { margin: 0 0 10px 0; font-size: 14px; color: var(--accent); }
  label { display: block; font-size: 11px; color: var(--muted); margin-bottom: 4px; text-transform: uppercase; letter-spacing: 0.4px; }
  input, select, textarea {
    width: 100%;
    padding: 7px 9px;
    background: #0d1420;
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text);
    font-family: inherit;
    font-size: 13px;
  }
  textarea { min-height: 62px; resize: vertical; }
  button {
    cursor: pointer;
    padding: 7px 12px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: #1f2b3f;
    color: var(--text);
    font-weight: 600;
    font-size: 12px;
  }
  button.primary { background: #0284c7; border-color: #38bdf8; color: #fff; }
  button.ok { background: #059669; border-color: #34d399; color: #fff; }
  button.warn { background: #b45309; border-color: #fbbf24; color: #fff; }
  button:hover { filter: brightness(1.1); }
  .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
  .case-list, .src-list { display: flex; flex-direction: column; gap: 8px; max-height: 290px; overflow-y: auto; }
  .case-item, .src-item {
    text-align: left;
    padding: 9px 11px;
    border-radius: 7px;
    border: 1px solid var(--border);
    background: #0e1624;
    width: 100%;
  }
  .case-item.selected { border-color: var(--accent); background: #132238; }
  .case-item-title { font-weight: 700; color: var(--text); margin-bottom: 3px; }
  .case-item-meta { font-size: 11px; color: var(--muted); }
  .tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }
  .tab-btn { background: var(--panel); }
  .tab-btn.active { background: #0284c7; border-color: var(--accent); color: #fff; }
  .tab-panel { display: none; }
  .tab-panel.active { display: block; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; margin-top: 8px; }
  th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; }
  code, pre {
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 12px;
  }
  pre {
    background: #0b1019;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px;
    overflow: auto;
    max-height: 360px;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .banner {
    padding: 8px 12px;
    border-radius: 6px;
    margin-bottom: 12px;
    font-size: 12.5px;
    display: none;
  }
  .banner.show { display: block; }
  .banner.ok { background: rgba(5,150,105,0.2); border: 1px solid var(--ok); color: #d1fae5; }
  .banner.err { background: rgba(220,38,38,0.2); border: 1px solid var(--err); color: #fee2e2; }
  .muted { color: var(--muted); }
</style>
</head>
<body>
<header>
  <div>
    <h1>OSINT Harness — Multi-Source Case Manager</h1>
    <div class="subtitle">In-place external storage editing across multiple data sources — repository imports blocked</div>
  </div>
  <div class="top-badges" id="top-badges">
    <span class="pill ok">In-Place Mode</span>
    <span class="pill accent">Loopback Only</span>
  </div>
</header>

<div class="layout">
  <aside>
    <div class="card" style="margin-bottom:0;">
      <h3>Connected Data Sources (<span id="src-count">0</span>)</h3>
      <div class="src-list" id="src-list">
        <div class="muted">No external data sources mounted yet.</div>
      </div>
      <hr style="border:none; border-top:1px solid var(--border); margin:10px 0;" />
      <label>External Folder / Drive / Synced Vault Path</label>
      <input type="text" id="src-path" placeholder="E:\\Investigations\\ClientA" />
      <div class="grid-2" style="margin-top:6px;">
        <div><label>Source ID (opt)</label><input type="text" id="src-id" placeholder="client-a" /></div>
        <div><label>Label</label><input type="text" id="src-label" placeholder="Client A Vault" /></div>
      </div>
      <div class="grid-2" style="margin-top:6px;">
        <div>
          <label>Mode</label>
          <select id="src-mode">
            <option value="read_write">read_write (in-place)</option>
            <option value="read_only">read_only</option>
          </select>
        </div>
        <div>
          <label>Kind</label>
          <select id="src-kind">
            <option value="local_dir">local_dir</option>
            <option value="synced_cloud">synced_cloud</option>
            <option value="network_share">network_share</option>
            <option value="removable_drive">removable_drive</option>
          </select>
        </div>
      </div>
      <div class="row" style="margin-top:8px;">
        <label style="display:flex; align-items:center; gap:5px; text-transform:none; margin:0;">
          <input type="checkbox" id="src-create" style="width:auto;" /> Create folder if missing
        </label>
        <button class="primary" onclick="connectSource()">Connect Source</button>
      </div>
    </div>

    <div class="card" style="margin-bottom:0;">
      <h3>Search &amp; Audit All Sources</h3>
      <div class="row" style="margin-bottom:8px;">
        <input type="text" id="search-query" placeholder="Search domain, IP, tag, note, hash..." />
      </div>
      <div class="grid-2" style="margin-bottom:8px;">
        <select id="filter-status">
          <option value="">All Statuses</option>
          <option value="open">open</option>
          <option value="active">active</option>
          <option value="paused">paused</option>
          <option value="closed">closed</option>
          <option value="archived">archived</option>
        </select>
        <select id="filter-source">
          <option value="">All Sources</option>
        </select>
      </div>
      <div class="row" style="margin-bottom:8px;">
        <input type="text" id="filter-tag" placeholder="Tag filter" />
      </div>
      <div class="row">
        <button class="primary" onclick="runSearch()">Search</button>
        <button onclick="resetSearch()">Reset</button>
        <button class="ok" onclick="auditFleet(false)">Audit Chains</button>
        <button onclick="auditFleet(true)">Rebuild Index</button>
      </div>
      <div id="audit-badge" class="muted" style="margin-top:8px; font-size:12px;"></div>
    </div>

    <div class="card" style="margin-bottom:0;">
      <h3>Case Directory (<span id="dir-count">0</span>)</h3>
      <div class="case-list" id="case-list">
        <div class="muted">No cases loaded.</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:0;">
      <h3>+ New Case (In-Place)</h3>
      <label>Target Data Source (where case is stored)</label>
      <select id="new-source"></select>
      <div class="grid-2" style="margin-top:6px;">
        <div><label>Case ID</label><input type="text" id="new-cid" placeholder="CASE-2026-001" /></div>
        <div><label>Lead Analyst</label><input type="text" id="new-lead" placeholder="analyst" /></div>
      </div>
      <label style="margin-top:6px;">Title</label>
      <input type="text" id="new-title" placeholder="Infrastructure &amp; Attribution Review" />
      <label style="margin-top:6px;">Tags (comma-separated)</label>
      <input type="text" id="new-tags" placeholder="infra, attribution, phishing" />
      <label style="margin-top:6px;">Summary</label>
      <textarea id="new-summary" placeholder="Scope, hypothesis, and boundaries"></textarea>
      <div style="margin-top:8px;">
        <button class="primary" onclick="createNewCase()">Create In-Place Case</button>
      </div>
    </div>
  </aside>

  <main>
    <div id="flash-banner" class="banner"></div>

    <div class="card" id="cross-source-lab">
      <div class="row" style="justify-content:space-between; margin-bottom:8px;">
        <div>
          <h3 style="margin:0;">Cross-Source Analytical Reasoning Lab (Read-Only Synthesis Across All Sources)</h3>
          <div class="muted" style="font-size:12px;">Correlates subjects, passive indicators, file hashes, cloud links, notes &amp; raw drops across every connected folder without copying files.</div>
        </div>
        <button class="primary" onclick="runReasoning()">Synthesize Across All Sources</button>
      </div>
      <div class="grid-2" style="margin-bottom:8px;">
        <div><label>Analytical Question (optional)</label><input type="text" id="reason-q" placeholder="How are Client A and Archive Vault linked via shared infrastructure?" /></div>
        <div><label>Seed Indicators (optional, comma-separated)</label><input type="text" id="reason-seeds" placeholder="c2.example.org, 93.184.216.34" /></div>
      </div>
      <div id="reason-summary" class="muted" style="font-size:12.5px;">Click <strong>Synthesize Across All Sources</strong> to discover shared pivots, transitive case/artifact clusters, unified timelines, and open investigative leads.</div>
      <div id="reason-details" style="display:none; margin-top:10px;">
        <div class="grid-2">
          <div>
            <label>Shared Bridges (&gt;= 2 Sources)</label>
            <table>
              <thead><tr><th>Type</th><th>Value</th><th>Sources</th><th>Containers</th></tr></thead>
              <tbody id="reason-bridges-tbody"></tbody>
            </table>
          </div>
          <div>
            <label>Inferred Clusters &amp; Recommended Next Pivots</label>
            <table>
              <thead><tr><th>Cluster / Priority</th><th>Details</th></tr></thead>
              <tbody id="reason-clusters-tbody"></tbody>
            </table>
          </div>
        </div>
        <label style="margin-top:10px;">Markdown Synthesis &amp; Mermaid Link Graph</label>
        <pre id="reason-out" style="max-height:260px;"></pre>
      </div>
    </div>

    <div id="no-case-view" class="card">
      <h3>No Case Selected</h3>
      <p class="muted">Connect one or more external folders/drives on the left (zero files are imported into the git repository) and select or create an investigation case to edit it directly where it lives.</p>
    </div>

    <div id="case-workspace" style="display:none;">
      <div class="card">
        <div class="row" style="justify-content:space-between;">
          <div>
            <h2 id="ws-title" style="margin:0 0 4px 0;">CASE</h2>
            <div id="ws-meta" class="muted"></div>
          </div>
          <div class="row" id="ws-badges"></div>
        </div>
      </div>

      <div class="tabs">
        <button class="tab-btn active" data-tab="tab-overview" onclick="switchTab('tab-overview')">1. Overview &amp; Custody Chain</button>
        <button class="tab-btn" data-tab="tab-entities" onclick="switchTab('tab-entities')">2. Subjects, Tasks &amp; Notes</button>
        <button class="tab-btn" data-tab="tab-evidence" onclick="switchTab('tab-evidence')">3. Evidence, Cloud Vaults &amp; VT Enrich</button>
        <button class="tab-btn" data-tab="tab-export" onclick="switchTab('tab-export')">4. Dossier Export, ICM Records &amp; Triage</button>
      </div>

      <section id="tab-overview" class="tab-panel active">
        <div class="grid-2">
          <div class="card">
            <h3>Case Lifecycle Transition</h3>
            <div class="grid-2">
              <div>
                <label>Target Status</label>
                <select id="tr-status">
                  <option value="active">active</option>
                  <option value="paused">paused</option>
                  <option value="closed">closed</option>
                  <option value="archived">archived</option>
                  <option value="open">open</option>
                </select>
              </div>
              <div>
                <label>Reason</label>
                <input type="text" id="tr-reason" placeholder="Escalated to active triage" />
              </div>
            </div>
            <div style="margin-top:8px;">
              <button class="warn" onclick="transitionStatus()">Apply Status Transition</button>
            </div>
          </div>
          <div class="card">
            <h3>Custody Head Summary</h3>
            <div id="custody-summary" class="muted"></div>
          </div>
        </div>
        <div class="card">
          <h3>Hash-Chained Custody Timeline</h3>
          <table>
            <thead><tr><th>Seq</th><th>UTC Timestamp</th><th>Kind</th><th>Summary</th><th>Event SHA-256</th></tr></thead>
            <tbody id="events-tbody"></tbody>
          </table>
        </div>
      </section>

      <section id="tab-entities" class="tab-panel">
        <div class="grid-2">
          <div class="card">
            <h3>Add Tracked Subject / Entity</h3>
            <div class="grid-3">
              <div>
                <label>Type</label>
                <select id="ent-type">
                  <option value="domain">domain</option>
                  <option value="ip">ip</option>
                  <option value="url">url</option>
                  <option value="hash">hash</option>
                  <option value="email">email</option>
                  <option value="handle">handle</option>
                  <option value="org">org</option>
                  <option value="person">person</option>
                  <option value="other">other</option>
                </select>
              </div>
              <div><label>Role</label><input type="text" id="ent-role" value="subject" /></div>
              <div><label>Confidence (0..1)</label><input type="number" step="0.05" min="0" max="1" id="ent-conf" value="0.9" /></div>
            </div>
            <label style="margin-top:6px;">Value (domain, IP, hash, handle, etc.)</label>
            <input type="text" id="ent-value" placeholder="suspicious.example.org" />
            <label style="margin-top:6px;">Notes</label>
            <input type="text" id="ent-notes" placeholder="Observed in certificate SAN" />
            <div style="margin-top:8px;"><button class="primary" onclick="addEntity()">Add Subject/Entity</button></div>
          </div>

          <div class="card">
            <h3>Add Investigative Task</h3>
            <div class="grid-2">
              <div><label>Assignee</label><input type="text" id="task-assignee" value="analyst" /></div>
              <div>
                <label>Priority</label>
                <select id="task-priority">
                  <option value="low">low</option>
                  <option value="medium" selected>medium</option>
                  <option value="high">high</option>
                  <option value="critical">critical</option>
                </select>
              </div>
            </div>
            <label style="margin-top:6px;">Task Title</label>
            <input type="text" id="task-title" placeholder="Verify RDAP registrant &amp; passive CT logs" />
            <div style="margin-top:8px;"><button class="primary" onclick="addTask()">Add Task</button></div>
          </div>
        </div>

        <div class="card">
          <h3>Subjects &amp; Entities</h3>
          <table>
            <thead><tr><th>ID</th><th>Type</th><th>Value</th><th>Role</th><th>Confidence</th><th>Notes</th></tr></thead>
            <tbody id="entities-tbody"></tbody>
          </table>
        </div>

        <div class="card">
          <h3>Task Checklist</h3>
          <table>
            <thead><tr><th>ID</th><th>Priority</th><th>Status</th><th>Assignee</th><th>Title</th><th>Outcome</th><th>Action</th></tr></thead>
            <tbody id="tasks-tbody"></tbody>
          </table>
        </div>

        <div class="card">
          <h3>Analyst Notes &amp; Hypotheses</h3>
          <div class="grid-3">
            <div><label>Author</label><input type="text" id="note-author" value="analyst" /></div>
            <div><label>Hypothesis ID (optional)</label><input type="text" id="note-hyp" placeholder="H-001" /></div>
            <div style="display:flex; align-items:flex-end;"><button class="primary" onclick="addNote()">Append Note</button></div>
          </div>
          <label style="margin-top:6px;">Note Text (secrets automatically redacted)</label>
          <textarea id="note-text" placeholder="Record investigative findings or pivot hypotheses..."></textarea>
          <table style="margin-top:10px;">
            <thead><tr><th>ID</th><th>Author</th><th>Hypothesis</th><th>UTC</th><th>Note</th></tr></thead>
            <tbody id="notes-tbody"></tbody>
          </table>
        </div>
      </section>

      <section id="tab-evidence" class="tab-panel">
        <div class="grid-2">
          <div class="card">
            <h3>Link In-Place Evidence (No Copy)</h3>
            <label>Evidence File Path on Disk (referenced in place, never imported into repo)</label>
            <input type="text" id="ev-path" placeholder="E:\\Captures\\sample_whois.json" />
            <div class="grid-2" style="margin-top:6px;">
              <div><label>Kind</label><input type="text" id="ev-kind" value="capture" /></div>
              <div><label>Label</label><input type="text" id="ev-label" placeholder="WHOIS snapshot" /></div>
            </div>
            <div style="margin-top:8px;"><button class="primary" onclick="addEvidence()">Link Evidence Reference</button></div>
          </div>

          <div class="card">
            <h3>Bind Cloud Vault URI</h3>
            <label>Cloud Storage URI (https://drive.google.com/..., gdrive://..., s3://..., dropbox://...)</label>
            <input type="text" id="cl-uri" placeholder="gdrive://folders/1AbCdEfGhIjKlMnOp" />
            <div class="grid-2" style="margin-top:6px;">
              <div><label>Role</label><input type="text" id="cl-role" value="evidence_vault" /></div>
              <div><label>Label</label><input type="text" id="cl-label" placeholder="Primary shared vault" /></div>
            </div>
            <div style="margin-top:8px;"><button class="primary" onclick="addCloudLink()">Bind Cloud Link (Read-Only)</button></div>
          </div>
        </div>

        <div class="card">
          <h3>Evidence Ledger</h3>
          <table>
            <thead><tr><th>Ref</th><th>Kind</th><th>Label</th><th>SHA-256</th><th>Path</th></tr></thead>
            <tbody id="evidence-tbody"></tbody>
          </table>
        </div>

        <div class="card">
          <h3>Cloud Vault Links</h3>
          <table>
            <thead><tr><th>ID</th><th>Provider</th><th>Role</th><th>Read-Only</th><th>Canonical URI</th><th>Label</th></tr></thead>
            <tbody id="clouds-tbody"></tbody>
          </table>
        </div>

        <div class="card">
          <h3>VirusTotal MCP Enrichment Plan</h3>
          <div class="row">
            <input type="text" id="enrich-extra" placeholder="Optional extra IOCs (comma-separated domains/IPs/hashes)" style="flex:1;" />
            <button class="primary" onclick="buildEnrichPlan()">Generate VT Lookup Plan</button>
          </div>
          <pre id="enrich-out" style="margin-top:10px;">(Plan VirusTotal MCP lookups from case subjects &amp; evidence)</pre>
        </div>
      </section>

      <section id="tab-export" class="tab-panel">
        <div class="grid-2">
          <div class="card">
            <h3>Export In-Source Dossier &amp; Records</h3>
            <label>Custom External Output Directory (optional, blank uses source case exports/)</label>
            <input type="text" id="exp-outdir" placeholder="" />
            <div class="row" style="margin-top:8px;">
              <label style="display:flex; align-items:center; gap:6px; text-transform:none; margin:0;">
                <input type="checkbox" id="exp-sync-records" checked style="width:auto;" /> Sync in-source <code>_records/</code> &amp; <code>_index.md</code>
              </label>
              <button class="ok" onclick="exportDossier()">Export Markdown + HTML Dossier</button>
            </div>
            <div id="exp-files" class="muted" style="margin-top:8px;"></div>
            <pre id="exp-preview" style="margin-top:10px;">(Exported Markdown dossier preview will appear here)</pre>
          </div>

          <div class="card">
            <h3>Quick Local Capture Triage (Read-Only Inspection)</h3>
            <label>Local File or Directory Path</label>
            <input type="text" id="triage-path" placeholder="E:\\Captures\\sample_eml.eml" />
            <div style="margin-top:8px;">
              <button class="primary" onclick="runTriage()">Run Passive Triage</button>
            </div>
            <pre id="triage-out" style="margin-top:10px;">(Passive triage envelope output)</pre>
          </div>
        </div>
      </section>
    </div>
  </main>
</div>

<script>
let STATE = { overview: null, sources: [], cases: [], selectedId: null, selectedSourceId: null, currentCase: null };

function esc(val) {
  const s = val === null || val === undefined ? "" : String(val);
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function flash(msg, ok=true) {
  const el = document.getElementById("flash-banner");
  el.textContent = msg;
  el.className = "banner show " + (ok ? "ok" : "err");
}

async function apiJson(url, opts={}) {
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) {
    const reason = (data && (data.message || data.reason || (data.error && data.error.message))) || ("HTTP " + res.status);
    throw new Error(reason);
  }
  return data;
}

function switchTab(tabId) {
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === tabId));
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("active", p.id === tabId));
}

function renderTopBadges(ov) {
  const t = ov.totals || {};
  document.getElementById("top-badges").innerHTML = [
    '<span class="pill accent">Sources: ' + esc(t.sources || 0) + '</span>',
    '<span class="pill accent">Cases: ' + esc(t.cases || 0) + '</span>',
    '<span class="pill">Subjects: ' + esc(t.entities || 0) + '</span>',
    '<span class="pill">Tasks: ' + esc(t.tasks || 0) + '</span>',
    '<span class="pill ok">In-Place Only (No Repo Import)</span>'
  ].join("");
}

function renderSources(sources) {
  STATE.sources = sources || [];
  document.getElementById("src-count").textContent = String(STATE.sources.length);
  const listEl = document.getElementById("src-list");
  if (!STATE.sources.length) {
    listEl.innerHTML = '<div class="muted">No external data sources connected yet.</div>';
  } else {
    listEl.innerHTML = STATE.sources.map(s => {
      const mCls = s.mode === "read_write" ? "ok" : "warn";
      const avCls = s.available ? "ok" : "err";
      return '<div class="src-item">'
        + '<div class="row" style="justify-content:space-between;">'
        + '<strong>' + esc(s.source_id) + '</strong>'
        + '<span class="row">'
        + '<span class="pill ' + mCls + '">' + esc(s.mode) + '</span>'
        + '<span class="pill ' + avCls + '">' + (s.available ? "mounted" : "missing") + '</span>'
        + '</span></div>'
        + '<div class="case-item-meta">' + esc(s.label) + ' · ' + esc(s.kind) + ' · cases: ' + esc(s.case_count) + '</div>'
        + '<div class="row" style="justify-content:space-between; margin-top:4px;">'
        + '<code>' + esc(s.location) + '</code>'
        + '<button onclick="disconnectSource(\'' + esc(s.source_id) + '\')">Detach</button>'
        + '</div></div>';
    }).join("");
  }

  const filterSel = document.getElementById("filter-source");
  const prevFilter = filterSel.value;
  filterSel.innerHTML = '<option value="">All Sources</option>' + STATE.sources.map(s =>
    '<option value="' + esc(s.source_id) + '">' + esc(s.source_id) + ' (' + esc(s.mode) + ')</option>'
  ).join("");
  filterSel.value = prevFilter;

  const newSel = document.getElementById("new-source");
  const rwSources = STATE.sources.filter(s => s.mode === "read_write");
  newSel.innerHTML = rwSources.length
    ? rwSources.map(s => '<option value="' + esc(s.source_id) + '">' + esc(s.source_id) + ' (' + esc(s.label) + ')</option>').join("")
    : '<option value="">(Connect a read_write source first)</option>';
}

function renderCaseList(rows, matchedMap=null) {
  const el = document.getElementById("case-list");
  document.getElementById("dir-count").textContent = String(rows.length);
  if (!rows.length) {
    el.innerHTML = '<div class="muted">No matching cases found.</div>';
    return;
  }
  el.innerHTML = rows.map(c => {
    const sel = (c.case_id === STATE.selectedId && (!c.source_id || c.source_id === STATE.selectedSourceId)) ? " selected" : "";
    const stCls = c.status === "active" ? "ok" : (c.status === "paused" ? "warn" : "accent");
    const matchInfo = matchedMap && matchedMap[c.source_id + ":" + c.case_id] ? (" · hits: " + matchedMap[c.source_id + ":" + c.case_id].join(", ")) : "";
    return '<button class="case-item' + sel + '" onclick="selectCase(\'' + esc(c.case_id) + '\', \'' + esc(c.source_id || "") + '\')">'
      + '<div class="case-item-title">' + esc(c.case_id) + ' <span class="pill ' + stCls + '">' + esc(c.status) + '</span> <span class="pill">' + esc(c.source_id || "") + '</span></div>'
      + '<div>' + esc(c.title) + '</div>'
      + '<div class="case-item-meta">Entities ' + esc(c.entity_count || 0) + ' · Tasks ' + esc(c.task_count || 0) + ' · Ev ' + esc(c.evidence_count || 0) + esc(matchInfo) + '</div>'
      + '</button>';
  }).join("");
}

function renderSelectedCase(env) {
  const rec = env.facets.case_record.data;
  const sid = env.source_id || STATE.selectedSourceId || "";
  const smode = env.source_mode || "read_write";
  STATE.selectedSourceId = sid;
  STATE.currentCase = rec;
  document.getElementById("no-case-view").style.display = "none";
  document.getElementById("case-workspace").style.display = "block";
  document.getElementById("ws-title").textContent = rec.case_id + " — " + rec.title;
  document.getElementById("ws-meta").textContent = "Source: " + (sid || "direct") + " (" + smode + ") | Lead: " + (rec.lead || "unassigned") + " | Tags: " + ((rec.tags || []).join(", ") || "none") + " | Summary: " + (rec.summary || "none");
  document.getElementById("ws-badges").innerHTML = [
    '<span class="pill accent">Source: ' + esc(sid || "direct") + '</span>',
    '<span class="pill ' + (smode === "read_write" ? "ok" : "warn") + '">' + esc(smode) + '</span>',
    '<span class="pill ok">' + esc(rec.status) + '</span>',
    '<span class="pill">Events: ' + esc((rec.events || []).length) + '</span>'
  ].join("");
  document.getElementById("custody-summary").innerHTML =
    '<div><strong>Head SHA-256:</strong> <code>' + esc(rec.head_sha256) + '</code></div>'
    + '<div style="margin-top:4px;"><strong>Created:</strong> ' + esc(rec.created_at_utc) + ' | <strong>Updated:</strong> ' + esc(rec.updated_at_utc) + '</div>';

  document.getElementById("events-tbody").innerHTML = (rec.events || []).slice().reverse().map(ev =>
    '<tr><td>' + esc(ev.seq) + '</td><td>' + esc(ev.timestamp_utc) + '</td><td><code>' + esc(ev.kind) + '</code></td><td>' + esc(ev.summary) + '</td><td><code>' + esc(String(ev.event_sha256 || "").slice(0, 18)) + '</code></td></tr>'
  ).join("");

  const ents = rec.entities || [];
  document.getElementById("entities-tbody").innerHTML = ents.length ? ents.map(e =>
    '<tr><td><code>' + esc(e.entity_id) + '</code></td><td><code>' + esc(e.entity_type) + '</code></td><td><code>' + esc(e.value) + '</code></td><td>' + esc(e.role) + '</td><td>' + esc(e.confidence) + '</td><td>' + esc(e.notes || "") + '</td></tr>'
  ).join("") : '<tr><td colspan="6" class="muted">No subjects recorded yet.</td></tr>';

  const tasks = rec.tasks || [];
  document.getElementById("tasks-tbody").innerHTML = tasks.length ? tasks.map(t =>
    '<tr><td><code>' + esc(t.task_id) + '</code></td><td>' + esc(t.priority) + '</td><td><span class="pill">' + esc(t.status) + '</span></td><td>' + esc(t.assignee) + '</td><td>' + esc(t.title) + '</td><td>' + esc(t.outcome || "-") + '</td>'
    + '<td><div class="row">'
    + '<button onclick="setTaskStatus(\'' + esc(t.task_id) + '\', \'in_progress\')">Start</button>'
    + '<button class="ok" onclick="setTaskStatus(\'' + esc(t.task_id) + '\', \'done\')">Done</button>'
    + '<button class="warn" onclick="setTaskStatus(\'' + esc(t.task_id) + '\', \'blocked\')">Block</button>'
    + '</div></td></tr>'
  ).join("") : '<tr><td colspan="7" class="muted">No investigative tasks recorded yet.</td></tr>';

  const notes = rec.notes || [];
  document.getElementById("notes-tbody").innerHTML = notes.length ? notes.map(n =>
    '<tr><td><code>' + esc(n.note_id) + '</code></td><td>' + esc(n.author) + '</td><td>' + esc(n.hypothesis_id || "-") + '</td><td>' + esc(n.created_at_utc) + '</td><td>' + esc(n.text) + '</td></tr>'
  ).join("") : '<tr><td colspan="5" class="muted">No notes yet.</td></tr>';

  const evs = rec.evidence || [];
  document.getElementById("evidence-tbody").innerHTML = evs.length ? evs.map(v =>
    '<tr><td><code>' + esc(v.evidence_ref) + '</code></td><td>' + esc(v.kind) + '</td><td>' + esc(v.label || "-") + '</td><td><code>' + esc(String(v.artifact_sha256 || "-").slice(0, 20)) + '</code></td><td><code>' + esc(v.path || "-") + '</code></td></tr>'
  ).join("") : '<tr><td colspan="5" class="muted">No evidence attached yet.</td></tr>';

  const cls = rec.cloud_links || [];
  document.getElementById("clouds-tbody").innerHTML = cls.length ? cls.map(cl =>
    '<tr><td><code>' + esc(cl.link_id) + '</code></td><td>' + esc(cl.provider) + '</td><td>' + esc(cl.role) + '</td><td>' + esc(cl.read_only) + '</td><td><code>' + esc(cl.canonical_uri || cl.remote_uri) + '</code></td><td>' + esc(cl.label || "-") + '</td></tr>'
  ).join("") : '<tr><td colspan="6" class="muted">No cloud links bound.</td></tr>';
}

async function refreshOverview(keepSelection=true) {
  const ov = await apiJson("/api/overview");
  STATE.overview = ov;
  STATE.cases = ov.cases || [];
  renderTopBadges(ov);
  renderSources(ov.sources || []);
  renderCaseList(STATE.cases);
  if (keepSelection && STATE.selectedId) {
    await selectCase(STATE.selectedId, STATE.selectedSourceId || "");
  } else if (!STATE.selectedId && STATE.cases.length) {
    await selectCase(STATE.cases[0].case_id, STATE.cases[0].source_id || "");
  }
}

async function connectSource() {
  try {
    const env = await apiJson("/api/sources", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        root_path: document.getElementById("src-path").value.trim(),
        source_id: document.getElementById("src-id").value.trim() || null,
        label: document.getElementById("src-label").value.trim(),
        mode: document.getElementById("src-mode").value,
        kind: document.getElementById("src-kind").value,
        create_if_missing: document.getElementById("src-create").checked
      })
    });
    const d = env.facets.data_source_connection.data;
    document.getElementById("src-path").value = "";
    flash("Connected data source " + d.source_id + " in place (" + d.mode + ")");
    await refreshOverview(false);
  } catch (err) { flash(err.message, false); }
}

async function disconnectSource(sourceId) {
  try {
    await apiJson("/api/sources/disconnect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source_id: sourceId })
    });
    if (STATE.selectedSourceId === sourceId) {
      STATE.selectedId = null;
      STATE.selectedSourceId = null;
      document.getElementById("case-workspace").style.display = "none";
      document.getElementById("no-case-view").style.display = "block";
    }
    flash("Detached source " + sourceId + " (on-disk files untouched)");
    await refreshOverview(false);
  } catch (err) { flash(err.message, false); }
}

async function selectCase(cid, sid="") {
  try {
    STATE.selectedId = cid;
    STATE.selectedSourceId = sid || null;
    renderCaseList(STATE.cases);
    const qs = sid ? ("?source=" + encodeURIComponent(sid)) : "";
    const env = await apiJson("/api/cases/" + encodeURIComponent(cid) + qs);
    renderSelectedCase(env);
  } catch (err) {
    flash(err.message, false);
  }
}

async function createNewCase() {
  try {
    const source_id = document.getElementById("new-source").value;
    const cid = document.getElementById("new-cid").value.trim();
    const title = document.getElementById("new-title").value.trim();
    const lead = document.getElementById("new-lead").value.trim();
    const tags = document.getElementById("new-tags").value.trim();
    const summary = document.getElementById("new-summary").value.trim();
    const env = await apiJson("/api/cases", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source_id: source_id || null, case_id: cid, title, lead, tags, summary })
    });
    STATE.selectedId = env.facets.case_record.data.case_id;
    STATE.selectedSourceId = env.source_id || source_id || null;
    flash("Created case " + STATE.selectedId + " inside " + (STATE.selectedSourceId || "source"));
    document.getElementById("new-cid").value = "";
    document.getElementById("new-title").value = "";
    await refreshOverview(true);
  } catch (err) { flash(err.message, false); }
}

async function runSearch() {
  try {
    const q = document.getElementById("search-query").value.trim();
    const status = document.getElementById("filter-status").value;
    const source_id = document.getElementById("filter-source").value;
    const tag = document.getElementById("filter-tag").value.trim();
    if (!q) {
      const qs = new URLSearchParams();
      if (status) qs.set("status", status);
      if (source_id) qs.set("source", source_id);
      if (tag) qs.set("tag", tag);
      const env = await apiJson("/api/cases" + (qs.toString() ? "?" + qs.toString() : ""));
      STATE.cases = env.cases || [];
      renderCaseList(STATE.cases);
      flash("Filtered " + STATE.cases.length + " cases");
      return;
    }
    const env = await apiJson("/api/cases/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: q, status: status || null, source_id: source_id || null, tag: tag || null })
    });
    const matches = env.facets.case_search.data.matches || [];
    const hitMap = {};
    matches.forEach(m => { hitMap[(m.source_id || "") + ":" + m.case_id] = m.matched_sections || []; });
    renderCaseList(matches, hitMap);
    flash("Search found " + matches.length + " matching case(s)");
  } catch (err) { flash(err.message, false); }
}

async function resetSearch() {
  document.getElementById("search-query").value = "";
  document.getElementById("filter-status").value = "";
  document.getElementById("filter-source").value = "";
  document.getElementById("filter-tag").value = "";
  await refreshOverview(true);
}

async function auditFleet(rebuild) {
  try {
    const source_id = document.getElementById("filter-source").value;
    const env = await apiJson("/api/cases/audit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rebuild_index: Boolean(rebuild), source_id: source_id || null })
    });
    const d = env.facets.case_audit.data;
    document.getElementById("audit-badge").textContent =
      "Audited " + d.total_cases + " case(s) across " + d.source_count + " source(s): " + d.valid_count + " valid, " + d.invalid_count + " invalid";
    flash("Custody audit complete (" + d.valid_count + "/" + d.total_cases + " valid)", d.invalid_count === 0);
    if (rebuild) await refreshOverview(true);
  } catch (err) { flash(err.message, false); }
}

function caseActionBody(extra={}) {
  return JSON.stringify(Object.assign({ source_id: STATE.selectedSourceId || null }, extra));
}

async function transitionStatus() {
  if (!STATE.selectedId) return;
  try {
    const status = document.getElementById("tr-status").value;
    const reason = document.getElementById("tr-reason").value.trim();
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/status", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({ status, reason })
    });
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("Case " + STATE.selectedId + " moved to " + status);
  } catch (err) { flash(err.message, false); }
}

async function addEntity() {
  if (!STATE.selectedId) return;
  try {
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/entities", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({
        entity_type: document.getElementById("ent-type").value,
        value: document.getElementById("ent-value").value.trim(),
        role: document.getElementById("ent-role").value.trim() || "subject",
        confidence: parseFloat(document.getElementById("ent-conf").value || "0.5"),
        notes: document.getElementById("ent-notes").value.trim()
      })
    });
    document.getElementById("ent-value").value = "";
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("Subject recorded in custody log");
  } catch (err) { flash(err.message, false); }
}

async function addTask() {
  if (!STATE.selectedId) return;
  try {
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({
        title: document.getElementById("task-title").value.trim(),
        assignee: document.getElementById("task-assignee").value.trim() || "analyst",
        priority: document.getElementById("task-priority").value
      })
    });
    document.getElementById("task-title").value = "";
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("Task added");
  } catch (err) { flash(err.message, false); }
}

async function setTaskStatus(taskId, status) {
  if (!STATE.selectedId) return;
  try {
    const outcome = status === "done" ? "Completed via UI" : (status === "blocked" ? "Blocked pending pivot" : "");
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/task-update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({ task_id: taskId, status, outcome })
    });
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("Task " + taskId + " marked " + status);
  } catch (err) { flash(err.message, false); }
}

async function addNote() {
  if (!STATE.selectedId) return;
  try {
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/notes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({
        note: document.getElementById("note-text").value,
        author: document.getElementById("note-author").value.trim() || "analyst",
        hypothesis_id: document.getElementById("note-hyp").value.trim() || null
      })
    });
    document.getElementById("note-text").value = "";
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("Note recorded cleanly");
  } catch (err) { flash(err.message, false); }
}

async function addEvidence() {
  if (!STATE.selectedId) return;
  try {
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/evidence", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({
        evidence_path: document.getElementById("ev-path").value.trim(),
        kind: document.getElementById("ev-kind").value.trim() || "capture",
        label: document.getElementById("ev-label").value.trim()
      })
    });
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("In-place evidence reference registered");
  } catch (err) { flash(err.message, false); }
}

async function addCloudLink() {
  if (!STATE.selectedId) return;
  try {
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/cloud-link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({
        uri: document.getElementById("cl-uri").value.trim(),
        role: document.getElementById("cl-role").value.trim() || "evidence_vault",
        label: document.getElementById("cl-label").value.trim(),
        read_only: true
      })
    });
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("Cloud vault bound (read-only)");
  } catch (err) { flash(err.message, false); }
}

async function buildEnrichPlan() {
  if (!STATE.selectedId) return;
  try {
    const rawExtra = document.getElementById("enrich-extra").value.trim();
    const extra = rawExtra ? rawExtra.split(",").map(s => s.trim()).filter(Boolean) : [];
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/enrich", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({ indicators: extra })
    });
    document.getElementById("enrich-out").textContent = JSON.stringify(env.facets.enrichment_plan.data, null, 2);
    flash("Generated VT enrichment plan (" + env.facets.enrichment_plan.data.estimated_quota_queries + " lookup(s))");
  } catch (err) { flash(err.message, false); }
}

async function exportDossier() {
  if (!STATE.selectedId) return;
  try {
    const outDir = document.getElementById("exp-outdir").value.trim();
    const syncRecords = document.getElementById("exp-sync-records").checked;
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: caseActionBody({ out_dir: outDir || null, sync_records: syncRecords })
    });
    const d = env.facets.case_dossier.data;
    document.getElementById("exp-files").textContent = "Written in place: " + ((d.written_files || []).join(", ") || "in-memory preview only");
    document.getElementById("exp-preview").textContent = d.dossier_markdown || "";
    flash("Dossier exported inside source directory");
  } catch (err) { flash(err.message, false); }
}

async function runTriage() {
  try {
    const tgt = document.getElementById("triage-path").value.trim();
    const env = await apiJson("/api/triage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: tgt })
    });
    document.getElementById("triage-out").textContent = JSON.stringify(env, null, 2);
    flash("Triage completed cleanly");
  } catch (err) { flash(err.message, false); }
}

async function runReasoning() {
  try {
    const question = document.getElementById("reason-q").value.trim();
    const rawSeeds = document.getElementById("reason-seeds").value.trim();
    const indicators = rawSeeds ? rawSeeds.split(",").map(s => s.trim()).filter(Boolean) : [];
    const source_id = document.getElementById("filter-source").value || null;
    const env = await apiJson("/api/reason", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, indicators, source_id })
    });
    const d = env.facets.cross_source_reasoning.data;
    document.getElementById("reason-details").style.display = "block";
    document.getElementById("reason-summary").textContent =
      "Evaluated " + d.source_count + " source(s) & " + d.container_count + " case/artifact node(s): "
      + d.cross_source_bridge_count + " cross-source bridge(s), " + d.cluster_count + " inferred cluster(s).";

    const brs = d.cross_source_bridges || [];
    document.getElementById("reason-bridges-tbody").innerHTML = brs.length ? brs.map(b =>
      '<tr><td><code>' + esc(b.entity_type) + '</code></td><td><code>' + esc(b.value) + '</code></td><td>' + esc((b.sources || []).join(", ")) + '</td><td><code>' + esc((b.containers || []).join(", ")) + '</code></td></tr>'
    ).join("") : '<tr><td colspan="4" class="muted">No shared bridges spanning multiple sources yet.</td></tr>';

    const clsRows = (d.clusters || []).map(c =>
      '<tr><td><span class="pill accent">' + esc(c.cluster_id) + '</span></td><td>' + esc((c.members || []).map(m => m.node_id).join(", ")) + ' (' + esc(c.source_count) + ' sources)</td></tr>'
    );
    const actRows = (d.recommended_actions || []).slice(0, 6).map(a =>
      '<tr><td><span class="pill warn">' + esc(a.priority || "next") + '</span></td><td>' + esc(a.summary) + '</td></tr>'
    );
    const combinedRows = clsRows.concat(actRows);
    document.getElementById("reason-clusters-tbody").innerHTML = combinedRows.length
      ? combinedRows.join("")
      : '<tr><td colspan="2" class="muted">No multi-source clusters or open leads detected.</td></tr>';

    document.getElementById("reason-out").textContent = (d.summary_markdown || "") + "\n\n```mermaid\n" + (d.mermaid_graph || "") + "\n```";
    flash("Cross-source reasoning complete (" + d.cross_source_bridge_count + " cross-source bridges)");
  } catch (err) { flash(err.message, false); }
}

refreshOverview(true).catch(err => flash(err.message, false));
</script>
</body>
</html>
"""


class CaseDashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler exposing the multi-source in-place OSINT Case Manager UI & APIs."""

    server_version = "OsintCaseDashboard/2.0"

    def __init__(
        self,
        *args: Any,
        harness_root: Path,
        ephemeral_sources: list[dict[str, Any]],
        records_dir: Path | None,
        sources_registry: Path | None,
        use_registry: bool,
        allow_in_repo: bool,
        **kwargs: Any,
    ) -> None:
        self.harness_root = harness_root
        self.ephemeral_sources = ephemeral_sources
        self.records_dir = records_dir
        self.sources_registry = sources_registry
        self.use_registry = use_registry
        self.allow_in_repo = allow_in_repo
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _current_sources(self) -> list[dict[str, Any]]:
        return _collect_runtime_sources(
            ephemeral_sources=self.ephemeral_sources,
            sources_registry=self.sources_registry,
            use_registry=self.use_registry,
            allow_in_repo=self.allow_in_repo,
        )

    def _filter_sources(self, source_id: str | None) -> list[dict[str, Any]]:
        sources = self._current_sources()
        if not source_id:
            return sources
        filtered = [s for s in sources if str(s["source_id"]) == source_id]
        if not filtered:
            raise TargetFailure("selection", f"Unknown data source {source_id!r}", operation="select_data_source")
        return filtered

    def _resolve_target_source_for_new_case(self, source_id: str | None) -> dict[str, Any]:
        sources = self._current_sources()
        if source_id:
            match = next((s for s in sources if str(s["source_id"]) == source_id), None)
            if match is None:
                raise TargetFailure("selection", f"Unknown data source {source_id!r}", operation="create_case")
            if match.get("mode") == "read_only":
                raise TargetFailure("access", f"Data source {source_id!r} is read_only; cannot create case inside it", operation="create_case")
            return match
        rw = [s for s in sources if s.get("mode") != "read_only"]
        if not rw:
            raise TargetFailure(
                "selection",
                "No read_write external data source connected. Connect one in the Sources panel or with source-add.",
                operation="create_case",
            )
        return rw[0]

    def _resolve_case_source(self, case_id: str, source_id: str | None = None, *, require_writable: bool = False) -> dict[str, Any]:
        cid = validate_case_id(case_id)
        sources = self._filter_sources(source_id)
        matches = [
            src
            for src in sources
            if (Path(str(src["root_path"])).resolve() / cid / "case.json").is_file()
        ]
        if not matches:
            raise TargetFailure("selection", f"Case {cid!r} not found in connected data source(s)", operation="resolve_case_source")
        if len(matches) > 1:
            ids = ", ".join(str(m["source_id"]) for m in matches)
            raise TargetFailure("conflict", f"Case {cid!r} exists in multiple sources ({ids}); specify source_id", operation="resolve_case_source")
        chosen = matches[0]
        if require_writable and chosen.get("mode") == "read_only":
            raise TargetFailure("access", f"Data source {chosen['source_id']!r} is read_only; edits are blocked", operation="resolve_case_source")
        return chosen

    def _with_source_meta(self, env: dict[str, Any], src: dict[str, Any]) -> dict[str, Any]:
        return {
            **env,
            "source_id": src["source_id"],
            "source_label": src.get("label") or src["source_id"],
            "source_mode": src.get("mode") or "read_write",
            "storage_policy": "in_place_no_import",
        }

    def _send_security_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")

    def _validate_request_security(self, *, require_json_ct: bool = False) -> tuple[int, TargetFailure] | None:
        host_hdr = (self.headers.get("Host") or "").strip()
        if not host_hdr:
            return HTTPStatus.FORBIDDEN, TargetFailure("access", "Missing Host header", operation="case_dashboard_security")
        parsed_host = urlparse(f"http://{host_hdr}").hostname or ""
        if parsed_host not in _LOOPBACK_HOSTS:
            return HTTPStatus.FORBIDDEN, TargetFailure("access", f"Refusing non-loopback Host header {host_hdr!r}", operation="case_dashboard_security")
        if require_json_ct:
            ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ct != "application/json":
                return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, TargetFailure("malformed", "POST requests require Content-Type: application/json", operation="case_dashboard_security")
            srv_port = getattr(self.server, "server_address", ("", 0))[1]
            for hdr_name in ("Origin", "Referer"):
                hdr_val = (self.headers.get(hdr_name) or "").strip()
                if not hdr_val:
                    continue
                parsed = urlparse(hdr_val)
                if (parsed.hostname or "") not in _LOOPBACK_HOSTS:
                    return HTTPStatus.FORBIDDEN, TargetFailure("access", f"Cross-origin {hdr_name} rejected: {hdr_val!r}", operation="case_dashboard_security")
                if parsed.port is not None and srv_port and parsed.port != srv_port:
                    return HTTPStatus.FORBIDDEN, TargetFailure("access", f"Cross-port {hdr_name} rejected: {hdr_val!r}", operation="case_dashboard_security")
        return None

    def _send_json(self, payload: dict[str, Any], *, status: int = HTTPStatus.OK) -> None:
        raw = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, body: str) -> None:
        raw = body.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length_hdr = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_hdr)
        except ValueError as exc:
            raise TargetFailure("malformed", "Invalid Content-Length header", operation="case_dashboard_post") from exc
        if length < 0 or length > _MAX_BODY_BYTES:
            raise TargetFailure("truncated", f"Request body exceeds {_MAX_BODY_BYTES} bytes", operation="case_dashboard_post")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TargetFailure("malformed", f"Invalid JSON request body: {exc}", operation="case_dashboard_post") from exc
        if not isinstance(obj, dict):
            raise TargetFailure("malformed", "JSON request body must be an object", operation="case_dashboard_post")
        return obj

    def _resolve_local_target(self, target: str, *, case_source_root: Path | None = None) -> Path:
        raw = str(target or "").strip()
        if not raw:
            raise TargetFailure("selection", "Provide a local capture file or directory path", operation="api_triage")
        p = Path(raw)
        if not p.is_absolute() and not p.exists():
            if case_source_root is not None:
                in_src = (case_source_root / p).resolve()
                if in_src.exists():
                    return in_src
            for src in self._current_sources():
                in_any = (Path(str(src["root_path"])).resolve() / p).resolve()
                if in_any.exists():
                    return in_any
            candidate = (self.harness_root / p).resolve()
            if candidate.exists():
                return candidate
        return p

    def do_GET(self) -> None:  # noqa: N802
        sec_err = self._validate_request_security(require_json_ct=False)
        if sec_err is not None:
            st, exc = sec_err
            self._send_json(exc.to_dict(), status=st)
            return
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            if path in {"/", "/index.html"}:
                self._send_html(render_case_dashboard_html())
                return
            if path == "/api/overview":
                self._send_json(_build_overview_payload(self.harness_root, self._current_sources(), self.records_dir))
                return
            if path == "/api/sources":
                self._send_json({
                    "schema": "osint_core.sources/1",
                    "storage_policy": "in_place_no_import",
                    "sources": _public_source_rows(self._current_sources()),
                })
                return
            if path == "/api/cases":
                status = qs.get("status", [None])[0]
                tag = qs.get("tag", [None])[0]
                source_id = qs.get("source", [None])[0]
                self._send_json(list_cases_across_sources(self._filter_sources(source_id), status=status or None, tag=tag or None, budgets=Budgets()))
                return
            if path.startswith("/api/cases/"):
                rest = path[len("/api/cases/") :]
                if rest and "/" not in rest:
                    cid = unquote(rest)
                    source_id = qs.get("source", [None])[0]
                    src = self._resolve_case_source(cid, source_id=source_id, require_writable=False)
                    env = get_case(src["root_path"], cid, budgets=Budgets())
                    self._send_json(self._with_source_meta(env, src))
                    return
            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except TargetFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)

    def do_POST(self) -> None:  # noqa: N802
        sec_err = self._validate_request_security(require_json_ct=True)
        if sec_err is not None:
            st, exc = sec_err
            self._send_json(exc.to_dict(), status=st)
            return
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
            if path == "/api/sources":
                raw_root = str(body.get("root_path") or "").strip()
                if not raw_root:
                    raise TargetFailure("selection", "Provide root_path for external data source", operation="api_sources")
                sid_opt = body.get("source_id") or None
                mode = str(body.get("mode") or "read_write").strip().lower()
                kind = str(body.get("kind") or "local_dir").strip().lower()
                label = str(body.get("label") or "")
                create_dir = bool(body.get("create_if_missing", False))
                if self.use_registry or self.sources_registry is not None:
                    self._send_json(
                        connect_data_source(
                            raw_root,
                            source_id=sid_opt,
                            label=label,
                            mode=mode,
                            kind=kind,
                            registry_path=self.sources_registry,
                            allow_in_repo=self.allow_in_repo,
                            create_if_missing=create_dir,
                            budgets=Budgets(),
                        )
                    )
                    return
                # Session-only mount mode (used when create_case_dashboard_server mounts isolated dirs without a registry)
                target = ensure_external_storage_path(raw_root, allow_in_repo=self.allow_in_repo, operation="api_sources")
                if create_dir:
                    target.mkdir(parents=True, exist_ok=True)
                elif not target.is_dir():
                    raise TargetFailure("selection", f"External data source directory does not exist: {target.name}", operation="api_sources", path=target)
                if mode not in VALID_SOURCE_MODES:
                    raise TargetFailure("selection", f"Invalid mode {mode!r}", operation="api_sources")
                if kind not in VALID_SOURCE_KINDS:
                    raise TargetFailure("selection", f"Invalid kind {kind!r}", operation="api_sources")
                mount = _normalize_mount_spec((str(sid_opt or ""), target), allow_in_repo=self.allow_in_repo)
                mount.update({"label": label or mount["label"], "mode": mode, "kind": kind})
                if any(Path(str(s["root_path"])).resolve() == target for s in self.ephemeral_sources):
                    raise TargetFailure("conflict", "Data source directory already connected", operation="api_sources")
                self.ephemeral_sources.append(mount)
                self._send_json({
                    "schema": "osint_core.envelope/1",
                    "facets": {"data_source_connection": {"data": {**mount, "copied_into_repo": False, "storage_policy": "in_place_no_import"}}},
                })
                return

            if path == "/api/sources/disconnect":
                sid = str(body.get("source_id") or "").strip().lower()
                if not sid:
                    raise TargetFailure("selection", "Provide source_id to detach", operation="api_sources_disconnect")
                if self.use_registry or self.sources_registry is not None:
                    try:
                        self._send_json(disconnect_data_source(sid, registry_path=self.sources_registry, allow_in_repo=self.allow_in_repo, budgets=Budgets()))
                        return
                    except TargetFailure:
                        pass
                before = len(self.ephemeral_sources)
                self.ephemeral_sources[:] = [s for s in self.ephemeral_sources if str(s["source_id"]).lower() != sid]
                if len(self.ephemeral_sources) == before:
                    raise TargetFailure("selection", f"Data source {sid!r} is not connected", operation="api_sources_disconnect")
                self._send_json({"schema": "osint_core.data_source_disconnect/1", "source_id": sid, "data_deleted_on_disk": False})
                return

            if path == "/api/cases":
                src = self._resolve_target_source_for_new_case(body.get("source_id") or None)
                env = create_case(
                    src["root_path"],
                    case_id=str(body.get("case_id") or ""),
                    title=str(body.get("title") or ""),
                    lead=str(body.get("lead") or ""),
                    tags=_parse_tags(body.get("tags")),
                    summary=str(body.get("summary") or ""),
                    allow_in_repo=self.allow_in_repo,
                    budgets=Budgets(),
                )
                self._send_json(self._with_source_meta(env, src))
                return

            if path == "/api/cases/search":
                self._send_json(
                    search_cases_across_sources(
                        self._filter_sources(body.get("source_id") or None),
                        str(body.get("query") or ""),
                        status=body.get("status") or None,
                        tag=body.get("tag") or None,
                        budgets=Budgets(),
                    )
                )
                return

            if path == "/api/cases/audit":
                self._send_json(
                    audit_sources(
                        self._filter_sources(body.get("source_id") or None),
                        rebuild_index=bool(body.get("rebuild_index", False)),
                        allow_in_repo=self.allow_in_repo,
                        budgets=Budgets(),
                    )
                )
                return

            if path == "/api/reason":
                raw_inds = body.get("indicators") or []
                seeds = [str(x).strip() for x in raw_inds if str(x).strip()] if isinstance(raw_inds, list) else []
                self._send_json(
                    reason_across_sources(
                        self._filter_sources(body.get("source_id") or None),
                        question=str(body.get("question") or ""),
                        seed_indicators=seeds,
                        include_loose_files=bool(body.get("include_loose_files", True)),
                        scan_case_evidence_files=bool(body.get("scan_case_evidence_files", True)),
                        budgets=Budgets(),
                    )
                )
                return

            if path == "/api/triage":
                target_path = self._resolve_local_target(str(body.get("target") or ""))
                self._send_json(triage_target(target_path, budgets=Budgets()))
                return

            if path.startswith("/api/cases/"):
                parts = [unquote(seg) for seg in path[len("/api/cases/") :].split("/") if seg]
                if len(parts) == 2:
                    cid, action = parts
                    b = Budgets()
                    sid = body.get("source_id") or None
                    readonly_action = action in {"enrich"}
                    src = self._resolve_case_source(cid, source_id=sid, require_writable=not readonly_action)
                    cdir = Path(str(src["root_path"])).resolve()

                    if action == "status":
                        env = transition_case_status(
                            cdir,
                            cid,
                            status=str(body.get("status") or ""),
                            reason=str(body.get("reason") or ""),
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return
                    if action == "notes":
                        env = add_case_note(
                            cdir,
                            cid,
                            note=str(body.get("note") or ""),
                            author=str(body.get("author") or "analyst"),
                            hypothesis_id=body.get("hypothesis_id") or None,
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return
                    if action == "evidence":
                        ev_path = body.get("evidence_path")
                        resolved_ev = str(self._resolve_local_target(str(ev_path), case_source_root=cdir)) if ev_path else None
                        env = add_case_evidence(
                            cdir,
                            cid,
                            evidence_path=resolved_ev,
                            evidence_id_ref=body.get("evidence_id_ref") or None,
                            artifact_sha256=body.get("artifact_sha256") or None,
                            kind=str(body.get("kind") or "capture"),
                            label=str(body.get("label") or ""),
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return
                    if action == "entities":
                        env = add_case_entity(
                            cdir,
                            cid,
                            entity_type=str(body.get("entity_type") or ""),
                            value=str(body.get("value") or ""),
                            role=str(body.get("role") or "subject"),
                            confidence=float(body.get("confidence", 0.5)),
                            notes=str(body.get("notes") or ""),
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return
                    if action == "tasks":
                        env = add_case_task(
                            cdir,
                            cid,
                            title=str(body.get("title") or ""),
                            assignee=str(body.get("assignee") or "analyst"),
                            priority=str(body.get("priority") or "medium"),
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return
                    if action == "task-update":
                        env = update_case_task(
                            cdir,
                            cid,
                            str(body.get("task_id") or ""),
                            status=str(body.get("status") or ""),
                            outcome=str(body.get("outcome") or ""),
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return
                    if action == "cloud-link":
                        link_cloud_to_case(
                            cdir,
                            cid,
                            uri=str(body.get("uri") or ""),
                            provider=body.get("provider") or None,
                            role=str(body.get("role") or "evidence_vault"),
                            read_only=bool(body.get("read_only", True)),
                            label=str(body.get("label") or ""),
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(get_case(cdir, cid, budgets=b), src))
                        return
                    if action == "export":
                        raw_out = body.get("out_dir")
                        out_dir = Path(str(raw_out)).resolve() if raw_out else (cdir / cid / "exports")
                        sync_rec = bool(body.get("sync_records", True))
                        target_records = (self.records_dir if self.records_dir is not None else (cdir / "_records")) if sync_rec else None
                        env = export_case_dossier(
                            cdir,
                            cid,
                            out_dir=out_dir,
                            records_dir=target_records,
                            allow_in_repo=self.allow_in_repo,
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return
                    if action == "enrich":
                        case_env = get_case(cdir, cid, budgets=b)
                        case_rec = case_env["facets"]["case_record"]["data"]
                        ioc_list: list[str] = [
                            str(ent["value"])
                            for ent in (case_rec.get("entities") or [])
                            if str(ent.get("entity_type") or "") in {"domain", "ip", "hash", "url"} and ent.get("value")
                        ]
                        raw_extra = body.get("indicators") or []
                        if isinstance(raw_extra, list):
                            ioc_list.extend(str(x).strip() for x in raw_extra if str(x).strip())
                        env = build_enrichment_plan(
                            ioc_list,
                            prefer_domain_over_url=bool(body.get("prefer_domain_over_url", True)),
                            case_id=cid,
                            budgets=b,
                        )
                        self._send_json(self._with_source_meta(env, src))
                        return

            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except TargetFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)
        except (TypeError, ValueError, KeyError) as exc:
            self._send_json(
                TargetFailure("malformed", f"Invalid request parameters: {exc}", operation="case_dashboard_post").to_dict(),
                status=HTTPStatus.BAD_REQUEST,
            )


def create_case_dashboard_server(
    harness_root: str | Path,
    *,
    cases_dir: str | Path | None = None,
    cases_dirs: Sequence[str | Path | tuple[str, str | Path]] | None = None,
    records_dir: str | Path | None = None,
    sources_registry: str | Path | None = None,
    use_registry: bool | None = None,
    allow_in_repo: bool = False,
    host: str = "127.0.0.1",
    port: int = 8767,
) -> ThreadingHTTPServer:
    """Create a loopback-confined ThreadingHTTPServer for the multi-source OSINT Case Manager UI."""
    if host not in _LOOPBACK_HOSTS:
        raise TargetFailure("access", f"Case dashboard refuses non-loopback bind host {host!r}; use 127.0.0.1", operation="create_case_dashboard_server")
    root = Path(harness_root).resolve()

    ephemeral_sources: list[dict[str, Any]] = []
    if cases_dir is not None:
        ephemeral_sources.append(_normalize_mount_spec(cases_dir, allow_in_repo=allow_in_repo))
    for spec in cases_dirs or ():
        ephemeral_sources.append(_normalize_mount_spec(spec, allow_in_repo=allow_in_repo))

    eff_use_registry = (len(ephemeral_sources) == 0 or sources_registry is not None) if use_registry is None else bool(use_registry)
    eff_registry = Path(sources_registry).resolve() if sources_registry is not None else (default_sources_registry_path() if eff_use_registry else None)
    if eff_registry is not None:
        ensure_external_storage_path(eff_registry, allow_in_repo=allow_in_repo, operation="create_case_dashboard_server")
    eff_records = ensure_external_storage_path(records_dir, allow_in_repo=allow_in_repo, operation="create_case_dashboard_server") if records_dir is not None else None

    handler_cls = partial(
        CaseDashboardHandler,
        harness_root=root,
        ephemeral_sources=ephemeral_sources,
        records_dir=eff_records,
        sources_registry=eff_registry,
        use_registry=eff_use_registry,
        allow_in_repo=allow_in_repo,
    )
    return ThreadingHTTPServer((host, port), handler_cls)


def serve_case_dashboard(
    harness_root: str | Path,
    *,
    cases_dir: str | Path | None = None,
    cases_dirs: Sequence[str | Path | tuple[str, str | Path]] | None = None,
    records_dir: str | Path | None = None,
    sources_registry: str | Path | None = None,
    use_registry: bool | None = None,
    allow_in_repo: bool = False,
    host: str = "127.0.0.1",
    port: int = 8767,
    open_browser: bool = False,
) -> None:
    """Start the local OSINT Case Manager HTTP server until interrupted."""
    srv = create_case_dashboard_server(
        harness_root,
        cases_dir=cases_dir,
        cases_dirs=cases_dirs,
        records_dir=records_dir,
        sources_registry=sources_registry,
        use_registry=use_registry,
        allow_in_repo=allow_in_repo,
        host=host,
        port=port,
    )
    actual_host, actual_port = srv.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    print(f"OSINT Case Manager Dashboard listening on {url} (Ctrl+C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
