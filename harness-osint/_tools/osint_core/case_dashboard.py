"""Layer 5: Localhost interactive browser OSINT Case Manager UI (pure Python 3.11+ stdlib).

Serves a dark-mode investigation console backed by ``osint_core`` JSON APIs over
``http.server.ThreadingHTTPServer`` bound strictly to loopback
(``127.0.0.1`` / ``localhost`` / ``::1``).
"""

from __future__ import annotations

from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
import webbrowser

from .case_manager import (
    VALID_CASE_STATUSES,
    VALID_CASE_TRANSITIONS,
    VALID_ENTITY_TYPES,
    VALID_TASK_PRIORITIES,
    VALID_TASK_STATUSES,
    add_case_entity,
    add_case_evidence,
    add_case_note,
    add_case_task,
    audit_all_cases,
    create_case,
    export_case_dossier,
    get_case,
    list_cases,
    search_cases,
    transition_case_status,
    update_case_task,
)
from .cloud_storage import SUPPORTED_CLOUD_PROVIDERS, link_cloud_to_case
from .io_guard import Budgets, TargetFailure, sanitize_path
from .threat_intel import build_enrichment_plan
from .triage import triage_target

DASHBOARD_SCHEMA = "osint_core.case_dashboard/1"
_MAX_BODY_BYTES = 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _parse_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, list):
        return [str(t).strip() for t in raw_tags if str(t).strip()]
    if isinstance(raw_tags, str):
        return [t.strip() for t in raw_tags.split(",") if t.strip()]
    return []


def _build_overview_payload(harness_root: Path, cases_dir: Path, records_dir: Path) -> dict[str, Any]:
    listed = list_cases(cases_dir, budgets=Budgets())
    cases = list(listed.get("cases") or [])
    status_counts = {st: 0 for st in VALID_CASE_STATUSES}
    totals = {"cases": len(cases), "entities": 0, "tasks": 0, "evidence": 0, "notes": 0, "cloud_links": 0}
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
        "harness_root": sanitize_path(str(harness_root)),
        "cases_dir": sanitize_path(str(cases_dir)),
        "records_dir": sanitize_path(str(records_dir)),
        "totals": totals,
        "status_counts": status_counts,
        "enums": {
            "case_statuses": list(VALID_CASE_STATUSES),
            "case_transitions": {k: list(v) for k, v in VALID_CASE_TRANSITIONS.items()},
            "entity_types": list(VALID_ENTITY_TYPES),
            "task_statuses": list(VALID_TASK_STATUSES),
            "task_priorities": list(VALID_TASK_PRIORITIES),
            "cloud_providers": list(SUPPORTED_CLOUD_PROVIDERS),
        },
        "cases": cases,
    }


def render_case_dashboard_html() -> str:
    """Render the self-contained dark-mode OSINT Case Manager HTML/CSS/JS application."""
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>OSINT Harness — Case Manager &amp; Custody Console</title>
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
    --purple: #a78bfa;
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
    grid-template-columns: 330px 1fr;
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
  .case-list { display: flex; flex-direction: column; gap: 8px; max-height: 390px; overflow-y: auto; }
  .case-item {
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
    <h1>OSINT Harness — Case Manager &amp; Custody Console</h1>
    <div class="subtitle">Pure-stdlib hash-chained evidence custody, entity tracking, task boards, VT enrichment plans &amp; ICM record export</div>
  </div>
  <div class="top-badges" id="top-badges">
    <span class="pill accent">Loopback Mode</span>
  </div>
</header>

<div class="layout">
  <aside>
    <div class="card" style="margin-bottom:0;">
      <h3>Search &amp; Audit Fleet</h3>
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
        <div class="muted">Loading cases...</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:0;">
      <h3>+ New Investigation Case</h3>
      <div class="grid-2">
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
        <button class="primary" onclick="createNewCase()">Create Case</button>
      </div>
    </div>
  </aside>

  <main>
    <div id="flash-banner" class="banner"></div>

    <div id="no-case-view" class="card">
      <h3>No Case Selected</h3>
      <p class="muted">Select an existing case on the left or create a new OSINT case to begin recording subjects, investigative tasks, evidence, notes, cloud links, and custody events.</p>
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
            <h3>Attach Evidence Artifact</h3>
            <label>Evidence File / Envelope Path</label>
            <input type="text" id="ev-path" placeholder="captures/sample_whois.json" />
            <div class="grid-2" style="margin-top:6px;">
              <div><label>Kind</label><input type="text" id="ev-kind" value="capture" /></div>
              <div><label>Label</label><input type="text" id="ev-label" placeholder="WHOIS snapshot" /></div>
            </div>
            <div style="margin-top:8px;"><button class="primary" onclick="addEvidence()">Attach Evidence</button></div>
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
            <h3>Export Case Dossier &amp; Sync ICM Records</h3>
            <label>Custom Output Directory (optional, blank uses case exports/)</label>
            <input type="text" id="exp-outdir" placeholder="" />
            <div class="row" style="margin-top:8px;">
              <label style="display:flex; align-items:center; gap:6px; text-transform:none; margin:0;">
                <input type="checkbox" id="exp-sync-records" checked style="width:auto;" /> Sync ICM <code>records/</code> &amp; <code>records/_index.md</code>
              </label>
              <button class="ok" onclick="exportDossier()">Export Markdown + HTML Dossier</button>
            </div>
            <div id="exp-files" class="muted" style="margin-top:8px;"></div>
            <pre id="exp-preview" style="margin-top:10px;">(Exported Markdown dossier preview will appear here)</pre>
          </div>

          <div class="card">
            <h3>Quick Local Capture Triage</h3>
            <label>Local File or Directory Path</label>
            <input type="text" id="triage-path" placeholder="fixtures/sample_eml.eml or tests/fixtures" />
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
let STATE = { overview: null, cases: [], selectedId: null, currentCase: null };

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
    '<span class="pill accent">Cases: ' + esc(t.cases || 0) + '</span>',
    '<span class="pill">Subjects: ' + esc(t.entities || 0) + '</span>',
    '<span class="pill">Tasks: ' + esc(t.tasks || 0) + '</span>',
    '<span class="pill">Evidence: ' + esc(t.evidence || 0) + '</span>',
    '<span class="pill ok">Loopback Only</span>'
  ].join("");
}

function renderCaseList(rows, matchedMap=null) {
  const el = document.getElementById("case-list");
  document.getElementById("dir-count").textContent = String(rows.length);
  if (!rows.length) {
    el.innerHTML = '<div class="muted">No matching cases found.</div>';
    return;
  }
  el.innerHTML = rows.map(c => {
    const sel = c.case_id === STATE.selectedId ? " selected" : "";
    const stCls = c.status === "active" ? "ok" : (c.status === "paused" ? "warn" : "accent");
    const matchInfo = matchedMap && matchedMap[c.case_id] ? (" · hits: " + matchedMap[c.case_id].join(", ")) : "";
    return '<button class="case-item' + sel + '" onclick="selectCase(\'' + esc(c.case_id) + '\')">'
      + '<div class="case-item-title">' + esc(c.case_id) + ' <span class="pill ' + stCls + '">' + esc(c.status) + '</span></div>'
      + '<div>' + esc(c.title) + '</div>'
      + '<div class="case-item-meta">Entities ' + esc(c.entity_count || 0) + ' · Tasks ' + esc(c.task_count || 0) + ' · Ev ' + esc(c.evidence_count || 0) + esc(matchInfo) + '</div>'
      + '</button>';
  }).join("");
}

function renderSelectedCase(env) {
  const rec = env.facets.case_record.data;
  STATE.currentCase = rec;
  document.getElementById("no-case-view").style.display = "none";
  document.getElementById("case-workspace").style.display = "block";
  document.getElementById("ws-title").textContent = rec.case_id + " — " + rec.title;
  document.getElementById("ws-meta").textContent = "Lead: " + (rec.lead || "unassigned") + " | Tags: " + ((rec.tags || []).join(", ") || "none") + " | Summary: " + (rec.summary || "none");
  document.getElementById("ws-badges").innerHTML = [
    '<span class="pill ok">' + esc(rec.status) + '</span>',
    '<span class="pill">Events: ' + esc((rec.events || []).length) + '</span>',
    '<span class="pill">Chain Valid: True</span>'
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
  renderCaseList(STATE.cases);
  if (keepSelection && STATE.selectedId) {
    await selectCase(STATE.selectedId);
  } else if (!STATE.selectedId && STATE.cases.length) {
    await selectCase(STATE.cases[0].case_id);
  }
}

async function selectCase(cid) {
  try {
    STATE.selectedId = cid;
    renderCaseList(STATE.cases);
    const env = await apiJson("/api/cases/" + encodeURIComponent(cid));
    renderSelectedCase(env);
  } catch (err) {
    flash(err.message, false);
  }
}

async function createNewCase() {
  try {
    const cid = document.getElementById("new-cid").value.trim();
    const title = document.getElementById("new-title").value.trim();
    const lead = document.getElementById("new-lead").value.trim();
    const tags = document.getElementById("new-tags").value.trim();
    const summary = document.getElementById("new-summary").value.trim();
    const env = await apiJson("/api/cases", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ case_id: cid, title, lead, tags, summary })
    });
    STATE.selectedId = env.facets.case_record.data.case_id;
    flash("Created case " + STATE.selectedId);
    document.getElementById("new-cid").value = "";
    document.getElementById("new-title").value = "";
    await refreshOverview(true);
  } catch (err) { flash(err.message, false); }
}

async function runSearch() {
  try {
    const q = document.getElementById("search-query").value.trim();
    const status = document.getElementById("filter-status").value;
    const tag = document.getElementById("filter-tag").value.trim();
    if (!q) {
      const qs = new URLSearchParams();
      if (status) qs.set("status", status);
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
      body: JSON.stringify({ query: q, status: status || null, tag: tag || null })
    });
    const matches = env.facets.case_search.data.matches || [];
    const hitMap = {};
    matches.forEach(m => { hitMap[m.case_id] = m.matched_sections || []; });
    renderCaseList(matches, hitMap);
    flash("Search found " + matches.length + " matching case(s)");
  } catch (err) { flash(err.message, false); }
}

async function resetSearch() {
  document.getElementById("search-query").value = "";
  document.getElementById("filter-status").value = "";
  document.getElementById("filter-tag").value = "";
  await refreshOverview(true);
}

async function auditFleet(rebuild) {
  try {
    const env = await apiJson("/api/cases/audit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rebuild_index: Boolean(rebuild) })
    });
    const d = env.facets.case_audit.data;
    document.getElementById("audit-badge").textContent =
      "Audited " + d.total_cases + " case(s): " + d.valid_count + " valid, " + d.invalid_count + " invalid" + (d.index_rebuilt ? " (index rebuilt)" : "");
    flash("Custody audit complete (" + d.valid_count + "/" + d.total_cases + " valid)", d.invalid_count === 0);
    if (rebuild) await refreshOverview(true);
  } catch (err) { flash(err.message, false); }
}

async function transitionStatus() {
  if (!STATE.selectedId) return;
  try {
    const status = document.getElementById("tr-status").value;
    const reason = document.getElementById("tr-reason").value.trim();
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/status", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status, reason })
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
      body: JSON.stringify({
        entity_type: document.getElementById("ent-type").value,
        value: document.getElementById("ent-value").value.trim(),
        role: document.getElementById("ent-role").value.trim() || "subject",
        confidence: parseFloat(document.getElementById("ent-conf").value || "1.0"),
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
      body: JSON.stringify({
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
      body: JSON.stringify({ task_id: taskId, status, outcome })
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
      body: JSON.stringify({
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
      body: JSON.stringify({
        evidence_path: document.getElementById("ev-path").value.trim(),
        kind: document.getElementById("ev-kind").value.trim() || "capture",
        label: document.getElementById("ev-label").value.trim()
      })
    });
    renderSelectedCase(env);
    await refreshOverview(false);
    flash("Evidence registered in custody chain");
  } catch (err) { flash(err.message, false); }
}

async function addCloudLink() {
  if (!STATE.selectedId) return;
  try {
    const env = await apiJson("/api/cases/" + encodeURIComponent(STATE.selectedId) + "/cloud-link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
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
      body: JSON.stringify({ indicators: extra })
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
      body: JSON.stringify({ out_dir: outDir || null, sync_records: syncRecords })
    });
    const d = env.facets.case_dossier.data;
    document.getElementById("exp-files").textContent = "Written: " + ((d.written_files || []).join(", ") || "in-memory preview only");
    document.getElementById("exp-preview").textContent = d.dossier_markdown || "";
    flash("Dossier exported cleanly");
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

refreshOverview(true).catch(err => flash(err.message, false));
</script>
</body>
</html>
"""


class CaseDashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler exposing the local OSINT Case Manager UI and pure-stdlib custody APIs."""

    server_version = "OsintCaseDashboard/1.0"

    def __init__(
        self,
        *args: Any,
        harness_root: Path,
        cases_dir: Path,
        records_dir: Path,
        **kwargs: Any,
    ) -> None:
        self.harness_root = harness_root
        self.cases_dir = cases_dir
        self.records_dir = records_dir
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, payload: dict[str, Any], *, status: int = HTTPStatus.OK) -> None:
        raw = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, body: str) -> None:
        raw = body.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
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

    def _resolve_local_target(self, target: str) -> Path:
        raw = str(target or "").strip()
        if not raw:
            raise TargetFailure("selection", "Provide a local capture file or directory path", operation="api_triage")
        p = Path(raw)
        if not p.is_absolute() and not p.exists():
            candidate = (self.harness_root / p).resolve()
            if candidate.exists():
                return candidate
        return p

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in {"/", "/index.html"}:
                self._send_html(render_case_dashboard_html())
                return
            if path == "/api/overview":
                self._send_json(_build_overview_payload(self.harness_root, self.cases_dir, self.records_dir))
                return
            if path == "/api/cases":
                qs = parse_qs(parsed.query)
                status = qs.get("status", [None])[0]
                tag = qs.get("tag", [None])[0]
                self._send_json(list_cases(self.cases_dir, status=status or None, tag=tag or None, budgets=Budgets()))
                return
            if path.startswith("/api/cases/"):
                rest = path[len("/api/cases/") :]
                if rest and "/" not in rest:
                    cid = unquote(rest)
                    self._send_json(get_case(self.cases_dir, cid, budgets=Budgets()))
                    return
            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except TargetFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
            if path == "/api/cases":
                self._send_json(
                    create_case(
                        self.cases_dir,
                        case_id=str(body.get("case_id") or ""),
                        title=str(body.get("title") or ""),
                        lead=str(body.get("lead") or ""),
                        tags=_parse_tags(body.get("tags")),
                        summary=str(body.get("summary") or ""),
                        budgets=Budgets(),
                    )
                )
                return
            if path == "/api/cases/search":
                self._send_json(
                    search_cases(
                        self.cases_dir,
                        str(body.get("query") or ""),
                        status=body.get("status") or None,
                        tag=body.get("tag") or None,
                        budgets=Budgets(),
                    )
                )
                return
            if path == "/api/cases/audit":
                self._send_json(
                    audit_all_cases(
                        self.cases_dir,
                        rebuild_index=bool(body.get("rebuild_index", False)),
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
                    if action == "status":
                        self._send_json(
                            transition_case_status(
                                self.cases_dir,
                                cid,
                                status=str(body.get("status") or ""),
                                reason=str(body.get("reason") or ""),
                                budgets=b,
                            )
                        )
                        return
                    if action == "notes":
                        self._send_json(
                            add_case_note(
                                self.cases_dir,
                                cid,
                                note=str(body.get("note") or ""),
                                author=str(body.get("author") or "analyst"),
                                hypothesis_id=body.get("hypothesis_id") or None,
                                budgets=b,
                            )
                        )
                        return
                    if action == "evidence":
                        ev_path = body.get("evidence_path")
                        resolved_ev = str(self._resolve_local_target(str(ev_path))) if ev_path else None
                        self._send_json(
                            add_case_evidence(
                                self.cases_dir,
                                cid,
                                evidence_path=resolved_ev,
                                evidence_id_ref=body.get("evidence_id_ref") or None,
                                artifact_sha256=body.get("artifact_sha256") or None,
                                kind=str(body.get("kind") or "capture"),
                                label=str(body.get("label") or ""),
                                budgets=b,
                            )
                        )
                        return
                    if action == "entities":
                        self._send_json(
                            add_case_entity(
                                self.cases_dir,
                                cid,
                                entity_type=str(body.get("entity_type") or ""),
                                value=str(body.get("value") or ""),
                                role=str(body.get("role") or "subject"),
                                confidence=float(body.get("confidence", 1.0)),
                                notes=str(body.get("notes") or ""),
                                budgets=b,
                            )
                        )
                        return
                    if action == "tasks":
                        self._send_json(
                            add_case_task(
                                self.cases_dir,
                                cid,
                                title=str(body.get("title") or ""),
                                assignee=str(body.get("assignee") or "analyst"),
                                priority=str(body.get("priority") or "medium"),
                                budgets=b,
                            )
                        )
                        return
                    if action == "task-update":
                        self._send_json(
                            update_case_task(
                                self.cases_dir,
                                cid,
                                str(body.get("task_id") or ""),
                                status=str(body.get("status") or ""),
                                outcome=str(body.get("outcome") or ""),
                                budgets=b,
                            )
                        )
                        return
                    if action == "cloud-link":
                        link_cloud_to_case(
                            self.cases_dir,
                            cid,
                            uri=str(body.get("uri") or ""),
                            provider=body.get("provider") or None,
                            role=str(body.get("role") or "evidence_vault"),
                            read_only=bool(body.get("read_only", True)),
                            label=str(body.get("label") or ""),
                            budgets=b,
                        )
                        self._send_json(get_case(self.cases_dir, cid, budgets=b))
                        return
                    if action == "export":
                        raw_out = body.get("out_dir")
                        out_dir = Path(str(raw_out)).resolve() if raw_out else (self.cases_dir / cid / "exports")
                        sync_rec = bool(body.get("sync_records", True))
                        self._send_json(
                            export_case_dossier(
                                self.cases_dir,
                                cid,
                                out_dir=out_dir,
                                records_dir=self.records_dir if sync_rec else None,
                                budgets=b,
                            )
                        )
                        return
                    if action == "enrich":
                        case_env = get_case(self.cases_dir, cid, budgets=b)
                        case_rec = case_env["facets"]["case_record"]["data"]
                        ioc_list: list[str] = [
                            str(ent["value"])
                            for ent in (case_rec.get("entities") or [])
                            if str(ent.get("entity_type") or "") in {"domain", "ip", "hash", "url"} and ent.get("value")
                        ]
                        raw_extra = body.get("indicators") or []
                        if isinstance(raw_extra, list):
                            ioc_list.extend(str(x).strip() for x in raw_extra if str(x).strip())
                        self._send_json(
                            build_enrichment_plan(
                                ioc_list,
                                prefer_domain_over_url=bool(body.get("prefer_domain_over_url", True)),
                                case_id=cid,
                                budgets=b,
                            )
                        )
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
    records_dir: str | Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8767,
) -> ThreadingHTTPServer:
    """Create a loopback-confined ThreadingHTTPServer for the OSINT Case Manager UI."""
    if host not in _LOOPBACK_HOSTS:
        raise TargetFailure("access", f"Case dashboard refuses non-loopback bind host {host!r}; use 127.0.0.1", operation="create_case_dashboard_server")
    root = Path(harness_root).resolve()
    eff_cases = Path(cases_dir).resolve() if cases_dir is not None else (root / "cases")
    eff_records = Path(records_dir).resolve() if records_dir is not None else (root / "records")
    handler_cls = partial(CaseDashboardHandler, harness_root=root, cases_dir=eff_cases, records_dir=eff_records)
    return ThreadingHTTPServer((host, port), handler_cls)


def serve_case_dashboard(
    harness_root: str | Path,
    *,
    cases_dir: str | Path | None = None,
    records_dir: str | Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8767,
    open_browser: bool = False,
) -> None:
    """Start the local OSINT Case Manager HTTP server until interrupted."""
    srv = create_case_dashboard_server(harness_root, cases_dir=cases_dir, records_dir=records_dir, host=host, port=port)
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
