"""Offline HTML/CSS/JS UI template for the Spawned Harnesses Dashboard."""

from __future__ import annotations


def render_dashboard_html() -> str:
    """Return the standalone offline dark-mode HTML/CSS/JS test suite dashboard."""
    return r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Spawned Harnesses — Testing &amp; Ontological Decision Lab</title>
<style>
  :root {
    --bg: #0d1117; --surface: #161b22; --surface2: #1c222b; --border: #30363d;
    --text: #e6edf3; --muted: #8b949e; --blue: #58a6ff; --green: #3fb950;
    --red: #f85149; --amber: #d29922; --purple: #bc8cff;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.45; }
  code, pre, .mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
  .wrap { max-width: 1320px; margin: 0 auto; padding: 20px 24px 60px; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 14px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 18px; }
  h1 { margin: 0; font-size: 20px; font-weight: 700; display: flex; align-items: center; gap: 10px; }
  .pills { display: flex; flex-wrap: wrap; gap: 8px; }
  .pill { font-size: 12px; padding: 4px 10px; border-radius: 999px; background: var(--surface); border: 1px solid var(--border); color: var(--muted); }
  .pill strong { color: var(--text); }
  .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }
  .tab { background: var(--surface); color: var(--muted); border: 1px solid var(--border); padding: 8px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600; transition: .15s; }
  .tab:hover { color: var(--text); border-color: var(--blue); }
  .tab.active { background: #13233a; color: var(--blue); border-color: var(--blue); }
  .panel { display: none; }
  .panel.active { display: block; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }
  .row { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 16px; }
  .grid-4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; }
  button, .btn { background: #238636; color: #fff; border: 1px solid rgba(240,246,252,.12); padding: 8px 14px; border-radius: 7px; font-size: 13px; font-weight: 600; cursor: pointer; }
  button:hover { filter: brightness(1.1); }
  button.secondary { background: var(--surface2); color: var(--text); border-color: var(--border); }
  button.blue { background: #1f6feb; }
  button.purple { background: #6e40c9; }
  button:disabled { opacity: 0.5; cursor: wait; }
  input[type="text"], input[type="number"], textarea, select {
    background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 7px; padding: 8px 10px; font-size: 13px;
  }
  input[type="text"], textarea { width: 100%; }
  label.chk { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--muted); cursor: pointer; user-select: none; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .04em; background: var(--bg); }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }
  .b-ok { background: rgba(63,185,80,.15); color: var(--green); border: 1px solid rgba(63,185,80,.4); }
  .b-err { background: rgba(248,81,73,.15); color: var(--red); border: 1px solid rgba(248,81,73,.4); }
  .b-warn { background: rgba(210,153,34,.15); color: var(--amber); border: 1px solid rgba(210,153,34,.4); }
  .b-info { background: rgba(88,166,255,.15); color: var(--blue); border: 1px solid rgba(88,166,255,.4); }
  .b-purp { background: rgba(188,140,255,.15); color: var(--purple); border: 1px solid rgba(188,140,255,.4); }
  pre { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 12px; overflow: auto; max-height: 380px; font-size: 12px; color: #c9d1d9; }
  .presets { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .preset { font-size: 12px; padding: 4px 10px; background: var(--bg); border: 1px solid var(--border); color: var(--blue); border-radius: 6px; cursor: pointer; }
  .preset:hover { border-color: var(--blue); }
  svg#kg-svg { width: 100%; height: 470px; background: var(--bg); border: 1px solid var(--border); border-radius: 8px; }
  .muted { color: var(--muted); font-size: 12px; }
  .stat-num { font-size: 24px; font-weight: 700; }
  .iv-wrap { display: inline-flex; align-items: center; gap: 8px; vertical-align: middle; }
  .iv-bar { display: inline-flex; width: 110px; height: 8px; border-radius: 999px; overflow: hidden; background: var(--bg); border: 1px solid var(--border); }
  .iv-b { background: var(--green); height: 100%; }
  .iv-u { background: var(--amber); opacity: 0.65; height: 100%; }
  .iv-d { background: var(--red); opacity: 0.55; height: 100%; }
  :focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
  .mc-ep-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 12px; margin-top: 10px; }
  .mc-ep { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 12px; }
  .mc-ep.selected { border-color: var(--blue); box-shadow: inset 0 0 0 1px var(--blue); }
  .mc-ep.disabled { opacity: 0.72; }
  .mc-msg { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; }
  .mc-msg.user { border-left: 3px solid var(--blue); }
  .mc-msg.assistant { border-left: 3px solid var(--green); }
  .mc-msg.system { border-left: 3px solid var(--amber); }
  .mc-tc { background: var(--surface2); border: 1px dashed var(--amber); border-radius: 6px; padding: 8px; margin-top: 6px; font-size: 12px; }
  .mc-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
  .mc-btn { min-height: 36px; min-width: 44px; }
  .sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); border: 0; }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { transition-duration: 0.01ms !important; animation-duration: 0.01ms !important; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Spawned Harnesses <span class="badge b-info">Testing &amp; Ontological Decision Lab</span></h1>
      <div class="muted" style="margin-top:4px;">Interactive A/B/C/D ablation benchmark, prompt microscope, pytest suite runner, Rule-37 card explorer &amp; snap memory</div>
    </div>
    <div class="pills" id="top-pills">
      <span class="pill">Loading telemetry...</span>
    </div>
  </header>

  <div class="tabs" role="tablist" aria-label="Dashboard sections">
    <button class="tab active" id="tab-btn-bench" role="tab" aria-selected="true" aria-controls="tab-bench" data-tab="bench">1. Benchmark &amp; Ablations</button>
    <button class="tab" id="tab-btn-microscope" role="tab" aria-selected="false" aria-controls="tab-microscope" data-tab="microscope">2. Prompt Microscope</button>
    <button class="tab" id="tab-btn-tests" role="tab" aria-selected="false" aria-controls="tab-tests" data-tab="tests">3. Pytest Suite Runner</button>
    <button class="tab" id="tab-btn-graph" role="tab" aria-selected="false" aria-controls="tab-graph" data-tab="graph">4. Landscape Graph &amp; Cards</button>
    <button class="tab" id="tab-btn-memory" role="tab" aria-selected="false" aria-controls="tab-memory" data-tab="memory">5. Snap Memory Log</button>
    <button class="tab" id="tab-btn-studio" role="tab" aria-selected="false" aria-controls="tab-studio" data-tab="studio">6. Snap Studio &amp; Triage</button>
    <button class="tab" id="tab-btn-approvals" role="tab" aria-selected="false" aria-controls="tab-approvals" data-tab="approvals">7. Human Approval Inbox</button>
    <button class="tab" id="tab-btn-stylometry" role="tab" aria-selected="false" aria-controls="tab-stylometry" data-tab="stylometry">8. Stylometry &amp; Veracity Lab</button>
    <button class="tab" id="tab-btn-modelchat" role="tab" aria-selected="false" aria-controls="tab-modelchat" data-tab="modelchat">9. Model Chat</button>
    <button class="tab" id="tab-btn-executor" role="tab" aria-selected="false" aria-controls="tab-executor" data-tab="executor">10. Executor</button>
  </div>

  <!-- TAB 1: BENCHMARK & ABLATIONS -->
  <section id="tab-bench" class="panel active">
    <div class="card">
      <div class="row" style="justify-content: space-between;">
        <div class="row">
          <button id="btn-run-bench">Run A/B/C/D Scenario Benchmark</button>
          <label class="chk"><input type="checkbox" id="abl-inh" /> Disable Inhibitory (<code>OUT_OF_SCOPE_FOR</code>)</label>
          <label class="chk"><input type="checkbox" id="abl-tax" /> Disable Taxonomy (<code>SUB_CAPABILITY_OF</code>)</label>
          <label class="chk"><input type="checkbox" id="abl-mem" /> Disable Snap Memory</label>
          <label class="chk">Half-Life (days): <input type="number" id="abl-hl" value="14" min="1" max="365" style="width:72px;" /></label>
        </div>
        <span class="muted" id="bench-status">Ready</span>
      </div>
      <details style="margin-top:12px;">
        <summary class="muted" style="cursor:pointer;">Optional: paste custom scenario pack JSON (leave empty to use checked-in <code>cards/benchmarks/landscape_scenarios.json</code>)</summary>
        <textarea id="custom-scenarios" rows="5" placeholder='{"schema":"compose_core.benchmark_scenarios/1","scenarios":[{"id":"custom_1","category":"boundary_trap","query":"...","expected_harnesses":["harness-osint"],"forbidden_harnesses":["harness-reverse-engineering"],"top_k":2}]}' style="margin-top:8px;"></textarea>
      </details>
    </div>

    <div class="card" id="bench-summary-card" style="display:none;">
      <h3 style="margin-top:0;">Scorecard Comparison</h3>
      <div style="overflow-x:auto;">
        <table id="bench-table">
          <thead>
            <tr>
              <th>Strategy</th><th>Top-K F1</th><th>Precision / Recall</th><th>OOS Violation Rate</th>
              <th>Bridge Recall</th><th>Valid Recipe</th><th>Mean Tokens</th><th>Latency</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <div class="card" id="bench-details-card" style="display:none;">
      <div class="row" style="justify-content:space-between; margin-bottom:10px;">
        <h3 style="margin:0;">Per-Scenario Drilldown</h3>
        <label class="chk"><input type="checkbox" id="bench-only-diff" /> Show only scenarios with errors or differences</label>
      </div>
      <div style="overflow-x:auto; max-height: 460px;">
        <table id="bench-details-table">
          <thead>
            <tr><th>ID &amp; Category</th><th>Expected</th><th><code>md_grep</code></th><th><code>md_bm25</code></th><th><code>onto_graph_decision</code></th><th><code>onto_graph_memory</code></th></tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 2: PROMPT MICROSCOPE -->
  <section id="tab-microscope" class="panel">
    <div class="card">
      <div class="row">
        <div style="flex:1; min-width:280px;">
          <input type="text" id="exp-query" value="use osint recon tools to disassemble firmware and inspect ELF binary" placeholder="Enter any goal, trap, or multi-harness workflow prompt..." />
        </div>
        <button id="btn-run-exp" class="blue">Compare All 4 Strategies</button>
        <button id="btn-run-exec" class="purple">Synthesize &amp; Execute Live Recipe</button>
      </div>
      <div class="presets">
        <span class="muted">Presets:</span>
        <span class="preset" data-q="use osint recon tools to disassemble firmware and inspect ELF binary">Boundary Trap: wrong harness OSINT + ELF</span>
        <span class="preset" data-q="audit kubernetes rbac manifests and ingest sarif into security forensics and knowledge graph">Multi-Hop: K8s -&gt; SARIF -&gt; Security -&gt; KG</span>
        <span class="preset" data-q="run osint recon exif gps geojson export into geospatial gis crs check">Multi-Hop: OSINT -&gt; GeoJSON -&gt; GIS</span>
        <span class="preset" data-q="threat intelligence and digital investigation for malware indicator triage">Taxonomy: threat intel &amp; malware IOC</span>
        <span class="preset" data-q="govern temporal memory knowledge vault shacl audit">Memory: temporal vault + SHACL</span>
        <span class="preset" data-q="run stylometry authorship attribution, invisible watermark scan, and rhetorical contradiction audit into knowledge graph">Stylometry: authorship + watermark + KG</span>
      </div>
    </div>

    <div id="exp-results" class="grid-2"></div>
    <div class="card" id="exp-recipe-card" style="display:none;">
      <div class="row" style="justify-content:space-between;">
        <h3 style="margin:0;">Synthesized Recipe &amp; Execution Receipt</h3>
        <button id="btn-save-ep" class="secondary">Record Chain to Snap Memory</button>
      </div>
      <pre id="exp-recipe-pre" style="margin-top:10px;"></pre>
    </div>
  </section>

  <!-- TAB 3: PYTEST RUNNER -->
  <section id="tab-tests" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <div class="row" id="test-buttons"></div>
        <button id="btn-integrity" class="secondary">Check Microkernels, Card Parity &amp; Graph Freshness</button>
      </div>
    </div>
    <div class="card" id="test-output-card" style="display:none;">
      <div class="row" style="justify-content:space-between; margin-bottom:10px;">
        <div id="test-badge"></div>
        <span class="muted" id="test-duration"></span>
      </div>
      <div id="test-cases-list" style="margin-bottom:10px;"></div>
      <pre id="test-raw-log"></pre>
    </div>
  </section>

  <!-- TAB 4: GRAPH & CARDS -->
  <section id="tab-graph" class="panel">
    <div class="grid-2">
      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">Interactive Harness Snap Map</h3>
          <span class="muted">Click any node to inspect microkernel, CARD.md &amp; edges</span>
        </div>
        <svg id="kg-svg" viewBox="0 0 760 470"></svg>
      </div>
      <div class="card" id="card-inspector">
        <div class="row" style="justify-content:space-between; margin-bottom:10px;">
          <h3 style="margin:0;">Harness Card &amp; Microkernel Inspector</h3>
          <select id="harness-select"></select>
        </div>
        <div id="card-detail-body" class="muted">Select a harness node on the map or dropdown.</div>
      </div>
    </div>
  </section>

  <!-- TAB 5: SNAP MEMORY -->
  <section id="tab-memory" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <h3 style="margin:0;">Episodic Snap Memory (<code>cards/snap_memory.json</code>)</h3>
        <button id="btn-reload-mem" class="secondary">Refresh Memory</button>
      </div>
      <p class="muted">Bi-temporal Ebbinghaus retention decay (<span class="mono">R = exp(-age_days / 14.0)</span>) + RRF prior over verified <span class="mono">compb:</span> runs.</p>
      <div style="overflow-x:auto;">
        <table id="mem-table">
          <thead><tr><th>Episode ID</th><th>Outcome</th><th>Harness Chain</th><th>Ports</th><th>Query</th><th>Retention</th><th>Observed UTC</th></tr></thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 6: SNAP STUDIO & TRIAGE -->
  <section id="tab-studio" class="panel">
    <div class="card">
      <h3 style="margin-top:0;">Goal -&gt; Synthesize -&gt; Run (One-Click Dynamic DAG)</h3>
      <div class="row">
        <input type="text" id="studio-goal-query" value="ingest customer records from portal hub, fuse into knowledge graph, and validate SHACL ontology" style="flex:1;" />
        <button id="btn-synth-only" class="secondary">Synthesize DAG</button>
        <button id="btn-synth-run">Synthesize &amp; Run Live</button>
        <label class="chk"><input type="checkbox" id="studio-rec-mem" checked /> Record into Snap Memory</label>
        <span class="muted" id="studio-synth-status">Ready</span>
      </div>
      <div id="studio-synth-meta" class="muted" style="margin-top:8px;">Synthesize any cross-domain goal to preview the typed port DAG and run it live.</div>
    </div>
    <div class="card">
      <div class="row" style="justify-content:space-between; margin-bottom:8px;">
        <h3 style="margin:0;">Live Typed Port DAG Visualizer</h3>
        <span class="muted" id="studio-dag-caption">Select a recipe or synthesize a goal to render the DAG.</span>
      </div>
      <div id="studio-recipe-doc" class="muted" style="margin-bottom:8px;"></div>
      <svg id="studio-dag-svg" viewBox="0 0 920 260" style="min-height:240px; width:100%; background:#0a0e14; border:1px solid var(--border); border-radius:8px;"></svg>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">5-Check Ontology Triage Filter</h3>
      <div class="row">
        <input type="text" id="triage-query" value="reconcile Acme Limited failed payments across stripe postgres and gdrive contract before refund" style="flex:1;" />
        <button id="btn-run-triage">Evaluate 5 Checks</button>
      </div>
      <div id="triage-out" class="muted" style="margin-top:10px;">Run triage to test whether plain search or a multi-harness ontology recipe is warranted.</div>
    </div>
    <div class="card">
      <div class="row" style="justify-content:space-between; margin-bottom:6px;">
        <h3 style="margin:0;">Recipe Governance &amp; Health</h3>
        <span class="muted">Freshness · Duplication Guard · Snap-Memory Promotion</span>
      </div>
      <div id="recipe-health-summary" class="muted">Loading recipe governance telemetry...</div>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">Live Multi-Harness Recipe Composer &amp; Runner</h3>
      <div class="row">
        <select id="recipe-select" style="min-width:300px;"></select>
        <button id="btn-run-recipe">Run Selected Recipe</button>
        <label class="chk"><input type="checkbox" id="recipe-rec-mem" checked /> Record into Snap Memory</label>
        <span class="muted" id="recipe-status">Ready</span>
      </div>
      <pre id="recipe-out" style="margin-top:12px;">Select a recipe and click Run Selected Recipe.</pre>
    </div>
  </section>

  <!-- TAB 7: HUMAN APPROVAL INBOX -->
  <section id="tab-approvals" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <h3 style="margin:0;">Kinetic Action Human Approval Inbox</h3>
        <button id="btn-reload-approvals" class="secondary">Refresh Inbox</button>
      </div>
      <p class="muted">High-risk <code>human_approval_gate</code> actions paused for operator sign-off before sealed <code>ALLOW_APPROVED</code> / <code>DENY</code> execution.</p>
      <div id="approvals-list"></div>
      <pre id="approval-receipt" style="margin-top:12px;">No decision submitted yet.</pre>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">Persisted Decision Audit History</h3>
      <div style="overflow-x:auto;">
        <table id="approvals-history-table">
          <thead><tr><th>Action</th><th>Decision</th><th>Reviewer</th><th>Audit ID</th><th>Decided UTC</th></tr></thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 8: STYLOMETRY & VERACITY LAB -->
  <section id="tab-stylometry" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between; margin-bottom:10px;">
        <div>
          <h3 style="margin:0;">Stylometry, Watermark &amp; Epistemic Veracity Lab</h3>
          <div class="muted">Pure-stdlib <code>harness-stylometry-forensics</code> inspector (Fingerprinting · Chi-Squared &amp; Zeta · Rolling Delta · Unicode Watermarks · NTS · Contradictions)</div>
        </div>
        <div class="row">
          <button id="btn-stylo-fixtures" class="purple">Run Fixture Pipeline (<code>stylo_manifest.json</code>)</button>
          <button id="btn-stylo-analyze" class="blue">Analyze Text</button>
          <span class="muted" id="stylo-status">Ready</span>
        </div>
      </div>
      <div class="grid-2">
        <div>
          <label class="muted" for="stylo-input-text">Suspect / Target Text</label>
          <textarea id="stylo-input-text" rows="6" style="margin-top:4px;">To be perfectly honest, the regional audit was completed on schedule.&#8203; However, I cannot confirm that the audit was not started yesterday, and the synthetic metrics remain identical.&#8203; Needless to say, the results will increase output while the results will decrease output.</textarea>
          <div class="presets">
            <span class="muted">Presets:</span>
            <span class="preset stylo-preset" data-kind="wm">Watermarked &amp; Contradictory</span>
            <span class="preset stylo-preset" data-kind="shift">Authorship Shift (Formal -&gt; Terse)</span>
          </div>
        </div>
        <div>
          <label class="muted" for="stylo-candidates-json">Optional Candidate Corpora JSON (<code>{"author": ["sample..."]}</code> for Chi-Squared, Zeta &amp; Rolling Delta)</label>
          <textarea id="stylo-candidates-json" rows="6" style="margin-top:4px; font-family:ui-monospace,monospace; font-size:12px;">{"author_mercer": ["Whereas the municipal ledger had been inspected prior to the winter audit, our archival notes preserve measured semicolons and parallel subordinators throughout the register."], "author_vance": ["Quick update from the harbor desk. Ships arrived early today. Cargo manifests look clean and drivers cleared the gate fast."]}</textarea>
        </div>
      </div>
    </div>

    <div id="stylo-results" style="display:none;">
      <div class="grid-4" id="stylo-kpi-cards" style="margin-bottom:16px;"></div>
      <div class="grid-2">
        <div class="card">
          <h3 style="margin-top:0;">Invisible Unicode &amp; Marker Highlight View</h3>
          <div id="stylo-marker-view" style="background:var(--bg); border:1px solid var(--border); border-radius:8px; padding:12px; font-size:13px; line-height:1.6; white-space:pre-wrap;"></div>
          <div id="stylo-wm-meta" class="muted" style="margin-top:8px;"></div>
        </div>
        <div class="card">
          <div class="row" style="justify-content:space-between; margin-bottom:8px;">
            <h3 style="margin:0;">Rolling Delta Distance Chart</h3>
            <span class="muted" id="stylo-rd-caption">Lower Chi-squared distance = closer match</span>
          </div>
          <svg id="stylo-rd-svg" viewBox="0 0 560 220" style="width:100%; height:220px; background:var(--bg); border:1px solid var(--border); border-radius:8px;"></svg>
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <h3 style="margin-top:0;">Author Rankings &amp; Craig Zeta Contrast</h3>
          <div id="stylo-authors-box" class="muted">No candidate corpora evaluated.</div>
        </div>
        <div class="card">
          <h3 style="margin-top:0;">Rhetorical Signals &amp; Claim Contradictions</h3>
          <div id="stylo-rhetoric-box"></div>
        </div>
      </div>
      <details class="card">
        <summary class="muted" style="cursor:pointer;">Raw <code>stylo_core</code> JSON Payload</summary>
        <pre id="stylo-raw-pre" style="margin-top:10px;"></pre>
      </details>
    </div>
  </section>

  <!-- TAB 9: MODEL CHAT BENCH -->
  <section id="tab-modelchat" class="panel" role="tabpanel" aria-labelledby="tab-btn-modelchat">
    <div class="card">
      <div class="row" style="justify-content: space-between;">
        <div>
          <h2 style="margin:0;font-size:16px;">Model Chat Test Bench <span class="badge b-info">Gateway-Routed · Non-Executing</span></h2>
          <div class="muted" style="margin-top:4px;">Model output is data, rendered as text only — no shell execution, no file writes, no patch application. Investigation material never routes to external may-train endpoints.</div>
        </div>
        <div class="row">
          <button id="mc-refresh-btn" type="button" class="secondary mc-btn">Refresh Probes</button>
          <span id="mc-status" class="badge b-info" role="status" aria-live="polite">Idle</span>
        </div>
      </div>
      <div id="mc-picker-meta" class="muted" style="margin-top:8px;">Loading declared endpoints...</div>
      <div id="mc-endpoints-grid" class="mc-ep-grid" role="region" aria-label="Declared model endpoints"></div>
      <div id="mc-refused-decls" class="muted" style="margin-top:8px;"></div>
    </div>

    <div class="card" id="mc-routing-strip" role="region" aria-label="Routing decision strip" aria-live="polite">
      <div class="row" style="justify-content: space-between;">
        <strong>Routing Decision Strip</strong>
        <span id="mc-route-badge" class="badge b-info">No send yet</span>
      </div>
      <div id="mc-route-detail" class="muted mono" style="margin-top:6px;">Picked: — · Chosen: — · Called: — · Seal: — · Expires: —</div>
      <div id="mc-route-refusal" class="muted" style="margin-top:4px;"></div>
    </div>

    <div class="card">
      <div class="grid-4" style="margin-bottom:10px;">
        <div class="mc-field">
          <label for="mc-endpoint-select">Endpoint (preference)</label>
          <select id="mc-endpoint-select" aria-label="Preferred model endpoint"></select>
        </div>
        <div class="mc-field">
          <label for="mc-model-select">Free Model Override (optional)</label>
          <select id="mc-model-select" aria-label="Free model override">
            <option value="">(endpoint default)</option>
          </select>
        </div>
        <div class="mc-field">
          <label for="mc-task-class">Task Class</label>
          <select id="mc-task-class" aria-label="Task class">
            <option value="execute">execute</option>
            <option value="triage">triage</option>
            <option value="check">check</option>
            <option value="plan">plan</option>
            <option value="hard-reasoning">hard-reasoning</option>
          </select>
        </div>
        <div class="mc-field">
          <label for="mc-data-class">Data Class</label>
          <select id="mc-data-class" aria-label="Data class">
            <option value="general">general</option>
            <option value="investigation">investigation (local only)</option>
          </select>
        </div>
      </div>
      <div class="row" style="margin-bottom:10px;">
        <div class="mc-field" style="width:120px;">
          <label for="mc-max-tokens">Max Tokens</label>
          <input id="mc-max-tokens" type="number" min="1" max="32768" value="1024" />
        </div>
        <div class="mc-field" style="width:120px;">
          <label for="mc-max-attempts">Max Attempts (1–3)</label>
          <input id="mc-max-attempts" type="number" min="1" max="3" value="1" />
        </div>
        <div class="mc-field" style="width:180px;">
          <label for="mc-task-id">Task ID (optional)</label>
          <input id="mc-task-id" type="text" placeholder="e.g. bench-smoke-1" />
        </div>
        <label class="chk" for="mc-use-history" style="margin-top:16px;">
          <input id="mc-use-history" type="checkbox" checked /> Include session history
        </label>
      </div>
      <div id="mc-transcript" role="log" aria-live="polite" aria-label="Chat transcript" style="max-height:360px;overflow:auto;margin-bottom:10px;border:1px solid var(--border);border-radius:8px;padding:10px;background:var(--surface2);">
        <div class="muted">No messages in this session yet.</div>
      </div>
      <div class="mc-field">
        <label for="mc-prompt">Composer</label>
        <textarea id="mc-prompt" rows="3" placeholder="Type a prompt for the routed model endpoint... (Ctrl+Enter to send)"></textarea>
      </div>
      <div class="row" style="margin-top:10px;justify-content:space-between;">
        <div class="row">
          <button id="mc-send-btn" type="button" class="mc-btn">Send</button>
          <button id="mc-stop-btn" type="button" class="secondary mc-btn" disabled>Stop</button>
          <button id="mc-reset-btn" type="button" class="secondary mc-btn">Reset Session</button>
        </div>
        <div class="row">
          <button id="mc-export-transcript-btn" type="button" class="blue mc-btn">Export Transcript</button>
          <button id="mc-export-checker-btn" type="button" class="purple mc-btn">Export Checker Bundle</button>
        </div>
      </div>
    </div>

    <div class="card" id="mc-ledger-card" role="region" aria-label="Acceptance ledger strip" aria-live="polite">
      <div class="row" style="justify-content: space-between;">
        <strong>Acceptance Ledger &amp; Promotion Strip</strong>
        <div class="row">
          <span id="mc-promotion-summary" class="badge b-info">Loading ledger...</span>
          <button id="mc-ledger-refresh-btn" type="button" class="secondary mc-btn">Refresh Ledger</button>
        </div>
      </div>
      <div id="mc-ledger-meta" class="muted" style="margin-top:6px;"></div>
      <div style="overflow:auto;margin-top:8px;">
        <table id="mc-ledger-table">
          <thead>
            <tr>
              <th>Run / Time</th>
              <th>Task Class</th>
              <th>Model (source)</th>
              <th>Outcome</th>
              <th>Tokens (in/out)</th>
              <th>Wall Clock</th>
              <th>Human Verdict</th>
            </tr>
          </thead>
          <tbody><tr><td colspan="7" class="muted">No ledger rows loaded yet.</td></tr></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 10: EXECUTOR AGENT LOOP -->
  <section id="tab-executor" class="panel" role="tabpanel" aria-labelledby="tab-btn-executor">
    <div class="card" role="region" aria-label="Executor endpoint picker" aria-live="polite">
      <div class="row" style="justify-content: space-between;">
        <strong>Executor Endpoint Picker (Kilo Auto Free / Local / OpenRouter)</strong>
        <div class="row">
          <span class="badge b-warn">Keys env-only; never in UI/repo/ledger</span>
          <button id="ex-refresh-btn" type="button" class="secondary mc-btn">Refresh Endpoints</button>
        </div>
      </div>
      <div id="ex-endpoints" style="margin-top:8px;" class="muted">Click Refresh Endpoints to inspect live health, may-train labels, and discovery age.</div>
    </div>

    <div class="card" role="region" aria-label="Executor task declaration">
      <div class="row" style="justify-content: space-between; margin-bottom:8px;">
        <strong>Task Declaration &amp; Bounds</strong>
        <span id="ex-status" class="badge b-info" aria-live="polite">Idle</span>
      </div>
      <div class="row" style="margin-bottom:8px;">
        <div class="mc-field" style="width:150px;">
          <label for="ex-agent">Agent</label>
          <select id="ex-agent">
            <option value="code">code (all, 12 steps)</option>
            <option value="plan">plan (primary, read-only)</option>
            <option value="ask">ask (primary, read-only)</option>
            <option value="debug">debug (all, read+suites)</option>
          </select>
        </div>
        <div class="mc-field" style="width:200px;">
          <label for="ex-endpoint">Endpoint</label>
          <select id="ex-endpoint">
            <option value="local-qwen-coder">local-qwen-coder (local)</option>
            <option value="kilo-auto-free">kilo-auto-free (may-train, unknown limits)</option>
            <option value="openrouter-free">openrouter-free (may-train, 50/day)</option>
            <option value="executor-escalation">executor-escalation (manual unconfigured)</option>
          </select>
        </div>
        <div class="mc-field" style="width:160px;">
          <label for="ex-data-class">Data Class</label>
          <select id="ex-data-class">
            <option value="general">general</option>
            <option value="investigation">investigation (local only)</option>
          </select>
        </div>
        <div class="mc-field" style="width:180px;">
          <label for="ex-model-override">Model Override (optional)</label>
          <input id="ex-model-override" type="text" placeholder="auto router default" />
        </div>
        <div class="mc-field" style="width:100px;">
          <label for="ex-max-steps">Max Steps</label>
          <input id="ex-max-steps" type="number" min="1" max="32" value="8" />
        </div>
        <div class="mc-field" style="width:130px;">
          <label for="ex-max-tokens">Max Total Tokens</label>
          <input id="ex-max-tokens" type="number" min="1" max="500000" value="64000" />
        </div>
        <div class="mc-field" style="width:110px;">
          <label for="ex-doom">Doom Threshold</label>
          <input id="ex-doom" type="number" min="2" max="10" value="3" />
        </div>
        <label class="chk" for="ex-use-history" style="margin-top:16px;">
          <input id="ex-use-history" type="checkbox" checked /> Include history
        </label>
      </div>
      <div class="mc-field">
        <label for="ex-task">Task</label>
        <textarea id="ex-task" rows="2" placeholder="Bounded task (one file/function per task; no shell; exact-unique replace)..."></textarea>
      </div>
      <div class="row" style="margin-top:10px;">
        <button id="ex-start-btn" type="button" class="mc-btn">Start Run</button>
        <button id="ex-step-btn" type="button" class="secondary mc-btn" disabled>Step Once</button>
        <button id="ex-stop-btn" type="button" class="secondary mc-btn" disabled>Stop Run</button>
      </div>
    </div>

    <div class="card" id="ex-run-card" role="region" aria-label="Executor run transcript" aria-live="polite">
      <div class="row" style="justify-content: space-between;">
        <strong>Loop Transcript, Todo State &amp; Diff Review</strong>
        <span id="ex-history-stats" class="muted">History: not run yet</span>
      </div>
      <div id="ex-approval-banner" style="margin-top:8px;"></div>
      <div id="ex-todos" style="margin-top:8px;" class="muted">Todo state: (none)</div>
      <div style="overflow:auto;margin-top:8px;">
        <table id="ex-steps-table">
          <thead>
            <tr>
              <th>Step</th>
              <th>Gateway / Endpoint</th>
              <th>Actual Model (source)</th>
              <th>Tool</th>
              <th>Outcome / Code</th>
              <th>Tokens</th>
              <th>Output (redacted, inert)</th>
            </tr>
          </thead>
          <tbody><tr><td colspan="7" class="muted">No steps recorded yet.</td></tr></tbody>
        </table>
      </div>
      <div style="margin-top:10px;">
        <strong>Git Diff Review (git-generated, inert)</strong>
        <pre id="ex-diff" style="max-height:220px;overflow:auto;background:var(--surface2);padding:8px;border:1px solid var(--border);border-radius:6px;">(no diff)</pre>
      </div>
    </div>
  </section>
</div>

<script>
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let OVERVIEW = null;
let LAST_EXP = null;

async function api(url, method = 'GET', body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.reason || res.statusText);
  return data;
}

function activateTab(btn) {
  document.querySelectorAll('.tab').forEach(b => {
    b.classList.remove('active');
    b.setAttribute('aria-selected', 'false');
    b.setAttribute('tabindex', '-1');
  });
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  btn.classList.add('active');
  btn.setAttribute('aria-selected', 'true');
  btn.setAttribute('tabindex', '0');
  const panel = $('#tab-' + btn.dataset.tab);
  if (panel) panel.classList.add('active');
  if (btn.dataset.tab === 'modelchat' && typeof mcLoadPicker === 'function' && !MC_LOADED) {
    MC_LOADED = true;
    mcLoadPicker(false);
    mcLoadLedger();
  }
}

document.querySelectorAll('.tab').forEach((btn, idx, list) => {
  btn.setAttribute('tabindex', btn.classList.contains('active') ? '0' : '-1');
  btn.onclick = () => activateTab(btn);
  btn.onkeydown = e => {
    let next = -1;
    if (e.key === 'ArrowRight') next = (idx + 1) % list.length;
    else if (e.key === 'ArrowLeft') next = (idx - 1 + list.length) % list.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = list.length - 1;
    if (next >= 0) {
      e.preventDefault();
      list[next].focus();
      activateTab(list[next]);
    }
  };
});

async function loadOverview() {
  try {
    OVERVIEW = await api('/api/overview');
    $('#top-pills').innerHTML = `
      <span class="pill">Harnesses: <strong>${OVERVIEW.harness_count}</strong></span>
      <span class="pill">Card Parity: <strong>${OVERVIEW.card_parity_count}/${OVERVIEW.harness_count}</strong></span>
      <span class="pill">Capabilities: <strong>${OVERVIEW.declared_capability_count}</strong> declared (${OVERVIEW.ontology_capability_count} ontology)</span>
      <span class="pill">Snap Edges: <strong>${OVERVIEW.snap_edge_count}</strong></span>
      <span class="pill">KG Triples: <strong>${OVERVIEW.triple_count}</strong></span>
      <span class="pill">Episodes: <strong>${OVERVIEW.episode_count}</strong></span>`;
    const sel = $('#harness-select');
    sel.innerHTML = OVERVIEW.harnesses.map(h => `<option value="${esc(h.harness)}">${esc(h.harness)} (${esc(h.domain)})</option>`).join('');
    sel.onchange = () => inspectHarness(sel.value);

    const tb = $('#test-buttons');
    tb.innerHTML = Object.entries(OVERVIEW.test_targets).map(([k, v]) =>
      `<button class="${k==='all_landscape'?'':'secondary'}" data-target="${esc(k)}" title="${esc(v.description)}">${esc(v.label)}</button>`
    ).join('');
    tb.onclick = (e) => {
      const btn = e.target.closest('button[data-target]');
      if (btn) runTestTarget(btn.dataset.target);
    };
    renderGraphSVG('harness-osint');
    inspectHarness('harness-osint');
  } catch (e) {
    $('#top-pills').innerHTML = `<span class="badge b-err">Error loading overview: ${esc(e.message)}</span>`;
  }
}

function pct(v) { return v == null ? 'n/a' : (v * 100).toFixed(1) + '%'; }
function renderIntervalBar(op, labelPrefix = '') {
  if (!op || op.b == null || op.u == null || op.d == null) return '';
  const bPct = Math.max(0, Math.min(100, op.b * 100));
  const uPct = Math.max(0, Math.min(100 - bPct, op.u * 100));
  const dPct = Math.max(0, 100 - bPct - uPct);
  const lo = (op.interval ? op.interval[0] : op.b).toFixed(2);
  const hi = (op.interval ? op.interval[1] : Math.min(1, op.b + op.u)).toFixed(2);
  return `<span class="iv-wrap" title="b=${op.b.toFixed(3)}, d=${op.d.toFixed(3)}, u=${op.u.toFixed(3)}">
    ${labelPrefix ? `<span class="muted">${esc(labelPrefix)}</span>` : ''}
    <span class="iv-bar"><span class="iv-b" style="width:${bPct.toFixed(1)}%"></span><span class="iv-u" style="width:${uPct.toFixed(1)}%"></span><span class="iv-d" style="width:${dPct.toFixed(1)}%"></span></span>
    <span class="mono" style="font-size:11px;">[${lo}, ${hi}] (u=${op.u.toFixed(2)})</span>
  </span>`;
}

async function runBenchmark() {
  $('#bench-status').textContent = 'Running scenarios...';
  $('#btn-run-bench').disabled = true;
  try {
    let customPack = null;
    const rawCustom = $('#custom-scenarios').value.trim();
    if (rawCustom) customPack = JSON.parse(rawCustom);
    const data = await api('/api/benchmark', 'POST', {
      disable_inhibitory: $('#abl-inh').checked,
      disable_taxonomy: $('#abl-tax').checked,
      disable_memory: $('#abl-mem').checked,
      half_life_days: parseFloat($('#abl-hl').value) || 14,
      custom_scenarios: customPack,
    });
    $('#bench-summary-card').style.display = 'block';
    $('#bench-details-card').style.display = 'block';
    $('#bench-status').textContent = `Evaluated ${data.scenario_count} scenarios`;
    const tbody = $('#bench-table tbody');
    tbody.innerHTML = Object.entries(data.scorecard).map(([s, m]) => {
      const oosCls = m.out_of_scope_violation_rate === 0 ? 'b-ok' : 'b-err';
      const f1Cls = m.f1 >= 0.9 ? 'b-ok' : (m.f1 >= 0.7 ? 'b-warn' : 'b-err');
      return `<tr>
        <td class="mono" style="color:var(--blue);font-weight:600;">${esc(s)}</td>
        <td><span class="badge ${f1Cls}">${pct(m.f1)}</span></td>
        <td>${pct(m.precision)} / ${pct(m.recall)}</td>
        <td><span class="badge ${oosCls}">${pct(m.out_of_scope_violation_rate)}</span></td>
        <td>${pct(m.bridge_discovery_recall)}</td>
        <td>${pct(m.static_recipe_validity_rate)}</td>
        <td><strong>${m.mean_estimated_tokens}</strong> tok</td>
        <td>${m.mean_latency_ms} ms</td>
      </tr>`;
    }).join('');
    renderBenchDetails(data);
  } catch (e) {
    $('#bench-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#btn-run-bench').disabled = false;
  }
}

function renderBenchDetails(data) {
  const byId = {};
  for (const r of data.details) {
    byId[r.scenario_id] = byId[r.scenario_id] || { id: r.scenario_id, cat: r.category, expected: r.expected, byStrat: {} };
    byId[r.scenario_id].byStrat[r.strategy] = r;
  }
  const onlyDiff = $('#bench-only-diff').checked;
  const rows = Object.values(byId).filter(item => {
    if (!onlyDiff) return true;
    return Object.values(item.byStrat).some(r => r.f1 < 1.0 || r.oos_violation > 0);
  });
  $('#bench-details-table tbody').innerHTML = rows.map(item => {
    const cell = (st) => {
      const r = item.byStrat[st];
      if (!r) return '-';
      const bad = r.oos_violation > 0;
      const badge = bad ? 'b-err' : (r.f1 === 1 ? 'b-ok' : 'b-warn');
      return `<span class="badge ${badge}">F1 ${pct(r.f1)}${bad?' OOS TRAP':''}</span><div class="mono" style="font-size:11px;margin-top:4px;">${esc(r.selected.join(', '))}</div>`;
    };
    return `<tr>
      <td><strong>${esc(item.id)}</strong><div class="muted">${esc(item.cat)}</div></td>
      <td class="mono" style="font-size:11px;color:var(--green);">${esc(item.expected.join(', '))}</td>
      <td>${cell('md_grep')}</td><td>${cell('md_bm25')}</td><td>${cell('onto_graph_decision')}</td><td>${cell('onto_graph_memory')}</td>
    </tr>`;
  }).join('');
  $('#bench-only-diff').onchange = () => renderBenchDetails(data);
}

async function runExperiment(executeLive) {
  const q = $('#exp-query').value.trim();
  if (!q) return;
  $('#btn-run-exp').disabled = true;
  $('#btn-run-exec').disabled = true;
  try {
    const data = await api('/api/experiment', 'POST', { query: q, top_k: 3, execute: executeLive });
    LAST_EXP = data;
    const strats = ['md_grep', 'md_bm25', 'onto_graph_decision', 'onto_graph_memory'];
    $('#exp-results').innerHTML = strats.map(s => {
      const r = data.full_results[s];
      const pruned = (r.pruned_harnesses || []).map(p => `<li><span class="mono">${esc(p.harness)}</span> -&gt; <span class="mono" style="color:var(--green);">${esc(p.delegate_to || 'REFUSE')}</span> (${esc(p.capability)})</li>`).join('');
      return `<div class="card">
        <div class="row" style="justify-content:space-between;margin-bottom:8px;">
          <strong class="mono" style="color:var(--blue);">${esc(s)}</strong>
          <span class="badge b-info">${r.metrics.estimated_tokens} tokens · ${r.metrics.latency_ms} ms</span>
        </div>
        <div><strong>Selected:</strong> <span class="mono">${esc((r.selected_harnesses||[]).join(' -> ') || 'none')}</span></div>
        ${r.path_opinion ? `<div style="margin-top:6px;">${renderIntervalBar(r.path_opinion, 'Path [b,b+u]:')}</div>` : ''}
        ${r.interpretation_opinion ? `<div style="margin-top:4px;">${renderIntervalBar(r.interpretation_opinion, 'Intent:')} ${r.confirm_interpretation ? '<span class="badge b-warn">Confirm Intent</span>' : '<span class="badge b-ok">Clear Intent</span>'}</div>` : ''}
        ${r.bridge_harnesses && r.bridge_harnesses.length ? `<div style="margin-top:4px;"><span class="badge b-purp">Bridges Discovered: ${esc(r.bridge_harnesses.join(', '))}</span></div>` : ''}
        ${pruned ? `<div style="margin-top:6px;"><strong style="color:var(--amber);">Inhibited / Delegated:</strong><ul style="margin:4px 0 0 18px;padding:0;font-size:12px;">${pruned}</ul></div>` : ''}
      </div>`;
    }).join('');
    const best = data.full_results.onto_graph_memory;
    const rc = $('#exp-recipe-card');
    rc.style.display = 'block';
    $('#exp-recipe-pre').textContent = JSON.stringify({
      recipe: best.recipe,
      recipe_valid: best.recipe_valid,
      execution_receipt: data.execution_receipt || null
    }, null, 2);
  } catch (e) {
    $('#exp-results').innerHTML = `<div class="card"><span class="badge b-err">Error</span> ${esc(e.message)}</div>`;
  } finally {
    $('#btn-run-exp').disabled = false;
    $('#btn-run-exec').disabled = false;
  }
}

async function runTestTarget(targetKey) {
  const card = $('#test-output-card');
  card.style.display = 'block';
  $('#test-badge').innerHTML = '<span class="badge b-warn">Running pytest...</span>';
  $('#test-raw-log').textContent = '';
  $('#test-cases-list').innerHTML = '';
  try {
    const res = await api('/api/tests/run', 'POST', { target: targetKey });
    $('#test-badge').innerHTML = res.passed
      ? `<span class="badge b-ok">PASSED (exit 0) — ${esc(res.label)}</span>`
      : `<span class="badge b-err">FAILED (exit ${res.returncode}) — ${esc(res.label)}</span>`;
    $('#test-duration').textContent = `${res.duration_ms} ms`;
    $('#test-cases-list').innerHTML = (res.cases || []).map(c =>
      `<span class="badge ${c.status==='PASSED'?'b-ok':'b-err'}" style="margin:2px;">${esc(c.test)}</span>`
    ).join('');
    $('#test-raw-log').textContent = res.output;
  } catch (e) {
    $('#test-badge').innerHTML = `<span class="badge b-err">Error: ${esc(e.message)}</span>`;
  }
}

async function runIntegrity() {
  const card = $('#test-output-card');
  card.style.display = 'block';
  try {
    const res = await api('/api/tests/integrity', 'POST', {});
    const expectedCount = OVERVIEW ? OVERVIEW.harness_count : res.microkernel_count;
    $('#test-badge').innerHTML = res.landscape_fresh && res.microkernel_count === expectedCount && res.card_parity_count === expectedCount
      ? `<span class="badge b-ok">${res.microkernel_count}/${expectedCount} Microkernels, ${res.card_parity_count}/${expectedCount} Card Parity &amp; KG Fresh</span>`
      : `<span class="badge b-err">Drift Detected</span>`;
    $('#test-duration').textContent = `${res.duration_ms} ms`;
    $('#test-cases-list').innerHTML = '';
    $('#test-raw-log').textContent = JSON.stringify(res, null, 2);
  } catch (e) {
    $('#test-badge').innerHTML = `<span class="badge b-err">Error: ${esc(e.message)}</span>`;
  }
}

function renderGraphSVG(selectedHarness) {
  const svg = $('#kg-svg');
  if (!OVERVIEW) return;
  const list = OVERVIEW.harnesses;
  const cx = 380, cy = 235, rx = 310, ry = 185;
  const pos = {};
  list.forEach((h, i) => {
    const a = (i / list.length) * Math.PI * 2 - Math.PI / 2;
    pos[h.harness] = { x: cx + rx * Math.cos(a), y: cy + ry * Math.sin(a) };
  });
  let out = '';
  for (const e of OVERVIEW.snap_edges) {
    const p1 = pos[e.from], p2 = pos[e.to];
    if (!p1 || !p2) continue;
    const active = e.from === selectedHarness || e.to === selectedHarness;
    const stroke = !active ? '#242c37' : (e.port === 'sarif/2.1.0' ? '#f85149' : (e.port === 'geojson/1' ? '#3fb950' : '#58a6ff'));
    out += `<line x1="${p1.x.toFixed(1)}" y1="${p1.y.toFixed(1)}" x2="${p2.x.toFixed(1)}" y2="${p2.y.toFixed(1)}" stroke="${stroke}" stroke-width="${active?2:1}" stroke-opacity="${active?0.9:0.45}" />`;
  }
  for (const h of list) {
    const p = pos[h.harness];
    const isSel = h.harness === selectedHarness;
    const label = h.harness.replace('harness-', '');
    out += `<g style="cursor:pointer;" data-harness="${esc(h.harness)}">
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${isSel?10:6.5}" fill="${isSel?'#58a6ff':'#161b22'}" stroke="${isSel?'#fff':'#58a6ff'}" stroke-width="1.5" />
      <text x="${p.x.toFixed(1)}" y="${(p.y + (p.y < cy ? -12 : 16)).toFixed(1)}" text-anchor="middle" font-size="10" fill="${isSel?'#ffffff':'#8b949e'}">${esc(label)}</text>
    </g>`;
  }
  svg.innerHTML = out;
  svg.onclick = (e) => {
    const g = e.target.closest('g[data-harness]');
    if (g) selectGraphHarness(g.dataset.harness);
  };
}

window.selectGraphHarness = (hname) => {
  $('#harness-select').value = hname;
  renderGraphSVG(hname);
  inspectHarness(hname);
};

async function inspectHarness(hname) {
  renderGraphSVG(hname);
  const data = await api('/api/harness/' + encodeURIComponent(hname));
  const mk = data.microkernel;
  const oos = (mk.refuse_and_delegate || []).map(r => `<li><code>${esc(r.capability)}</code> -&gt; <strong>${esc(r.target_harness || 'REFUSE')}</strong></li>`).join('');
  const snaps = (mk.snap_protocol.snap_rules || []).map(s => `<li><code>${esc(s.port)}</code> -&gt; <strong>${esc(s.target_harness)}</strong> (${esc(s.producer_cmd)} -&gt; ${esc(s.consumer_cmd)})</li>`).join('');
  $('#card-detail-body').innerHTML = `
    <div style="margin-bottom:8px;"><span class="badge b-info">${esc(mk.charter.domain)}</span> <span class="badge b-purp">${esc(mk.charter.icm_form)}</span></div>
    <p style="font-size:13px;">${esc(mk.charter.purpose)}</p>
    <p class="muted"><strong>Epistemic Stance:</strong> ${esc(mk.charter.epistemic_stance)}</p>
    <div style="font-size:12px;"><strong>Capabilities:</strong> ${(mk.capabilities||[]).map(c=>`<code>${esc(c)}</code>`).join(' · ')}</div>
    <div style="margin-top:8px;font-size:12px;"><strong>Snap Rules:</strong><ul style="margin:4px 0 0 18px;">${snaps}</ul></div>
    <div style="margin-top:8px;font-size:12px;"><strong>Refuse &amp; Delegate Boundaries:</strong><ul style="margin:4px 0 0 18px;">${oos}</ul></div>
    <details style="margin-top:10px;"><summary class="muted" style="cursor:pointer;">Raw <code>CARD.md</code></summary><pre style="margin-top:8px;">${esc(data.card_markdown)}</pre></details>`;
}

async function loadMemory() {
  const mem = await api('/api/memory');
  $('#mem-table tbody').innerHTML = (mem.episodes || []).map(ep => `<tr>
    <td class="mono" style="font-size:11px;">${esc(ep.episode_id)}</td>
    <td><span class="badge ${ep.outcome==='ok'?'b-ok':'b-err'}">${esc(ep.outcome)}</span></td>
    <td class="mono" style="font-size:11px;">${esc((ep.harness_chain||[]).join(' -> '))}</td>
    <td class="mono" style="font-size:11px;">${esc((ep.ports_used||[]).join(', '))}</td>
    <td style="font-size:12px;">${esc(ep.query)}</td>
    <td><strong>${ep.retention_weight ?? 1.0}</strong></td>
    <td class="mono" style="font-size:11px;">${esc(ep.observed_at_utc)}</td>
  </tr>`).join('');
}

$('#btn-run-bench').onclick = runBenchmark;
$('#btn-run-exp').onclick = () => runExperiment(false);
$('#btn-run-exec').onclick = () => runExperiment(true);
$('#btn-integrity').onclick = runIntegrity;
$('#btn-reload-mem').onclick = loadMemory;
$('#btn-save-ep').onclick = async () => {
  if (!LAST_EXP) return;
  try {
    const best = LAST_EXP.full_results.onto_graph_memory;
    await api('/api/memory/record', 'POST', {
      query: LAST_EXP.query,
      harness_chain: best.selected_harnesses,
      outcome: 'ok',
      receipt_id: (LAST_EXP.execution_receipt || {}).receipt_id || null,
    });
    await loadOverview();
    await loadMemory();
    alert('Episode recorded into cards/snap_memory.json');
  } catch (e) {
    alert('Error recording episode: ' + e.message);
  }
};
document.querySelectorAll('.preset').forEach(el => {
  el.onclick = () => { $('#exp-query').value = el.dataset.q; runExperiment(false); };
});

let RECIPES_CACHE = [];
function showRecipeDoc(recipe) {
  const el = $('#studio-recipe-doc');
  if (!el) return;
  const desc = (recipe && recipe.description) || '';
  const intent = (recipe && recipe.meta && recipe.meta.intent) || '';
  let html = desc ? esc(desc) : '';
  if (intent && intent !== desc) {
    html += (html ? '<br/>' : '') + '<span class="badge b-info">INTENT</span> ' + esc(intent);
  }
  el.innerHTML = html;
}
function renderStudioDag(dag, captionText = '') {
  const svg = $('#studio-dag-svg');
  if (!svg) return;
  showRecipeDoc(null);
  if (captionText) $('#studio-dag-caption').textContent = captionText;
  const nodes = (dag && dag.nodes) || [];
  const edges = (dag && dag.edges) || [];
  if (!nodes.length) {
    svg.innerHTML = '<text x="460" y="130" text-anchor="middle" fill="#8b949e" font-size="13">No steps to display.</text>';
    return;
  }
  const incoming = {};
  nodes.forEach(n => { incoming[n.id] = []; });
  edges.forEach(e => { if (incoming[e.to]) incoming[e.to].push(e.from); });
  const level = {};
  nodes.forEach(n => {
    const deps = incoming[n.id] || [];
    level[n.id] = deps.length ? Math.max(...deps.map(d => (level[d] ?? 0) + 1)) : 0;
  });
  const byLvl = {};
  nodes.forEach(n => { const l = level[n.id] || 0; (byLvl[l] = byLvl[l] || []).push(n); });
  const maxLvl = Math.max(0, ...Object.keys(byLvl).map(Number));
  const w = 920, h = 260;
  const colSpan = maxLvl > 0 ? (w - 170) / maxLvl : 0;
  const pos = {};
  Object.entries(byLvl).forEach(([lStr, group]) => {
    const l = Number(lStr);
    const x = maxLvl === 0 ? w / 2 : 85 + l * colSpan;
    const stepY = h / (group.length + 1);
    group.forEach((n, idx) => { pos[n.id] = { x, y: stepY * (idx + 1), node: n }; });
  });
  let out = '<defs><marker id="dag-arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto"><polygon points="0 0, 8 3, 0 6" fill="#58a6ff" /></marker></defs>';
  for (const e of edges) {
    const p1 = pos[e.from], p2 = pos[e.to];
    if (!p1 || !p2) continue;
    const x1 = p1.x + 64, y1 = p1.y, x2 = p2.x - 68, y2 = p2.y;
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2 - 6;
    out += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#58a6ff" stroke-width="1.6" marker-end="url(#dag-arrow)" />`;
    out += `<text x="${mx.toFixed(1)}" y="${my.toFixed(1)}" text-anchor="middle" font-size="9" fill="#d29922">${esc(e.port)}</text>`;
  }
  for (const n of nodes) {
    const p = pos[n.id];
    const stroke = n.status === 'ok' ? '#3fb950' : (n.status === 'error' ? '#f85149' : '#58a6ff');
    const shortH = n.harness.replace('harness-', '');
    out += `<g>
      <rect x="${(p.x - 64).toFixed(1)}" y="${(p.y - 22).toFixed(1)}" width="128" height="44" rx="7" fill="#161b22" stroke="${stroke}" stroke-width="1.8" />
      <text x="${p.x.toFixed(1)}" y="${(p.y - 4).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="600" fill="#e6edf3">${esc(n.id)}</text>
      <text x="${p.x.toFixed(1)}" y="${(p.y + 12).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="#8b949e">${esc(shortH)}</text>
    </g>`;
  }
  svg.innerHTML = out;
}

async function loadRecipes() {
  const data = await api('/api/recipes');
  RECIPES_CACHE = data.recipes || [];
  const fc = data.counts_by_freshness || {};
  const promos = data.promotion_candidates || [];
  if ($('#recipe-health-summary')) {
    $('#recipe-health-summary').innerHTML = `
      <div class="row">
        <span class="badge b-ok">FRESH: ${fc.FRESH || 0}</span>
        <span class="badge b-warn">AGING: ${fc.AGING || 0}</span>
        <span class="badge b-warn">STALE: ${fc.STALE || 0}</span>
        <span class="badge ${fc.BROKEN ? 'b-err' : 'b-info'}">BROKEN: ${fc.BROKEN || 0}</span>
        <span class="badge b-purp">Near-Duplicates: ${data.near_duplicate_count || 0}</span>
        <span class="badge b-info">Promotion Candidates: ${promos.length}</span>
      </div>`
      + (promos.length ? `<div style="margin-top:8px; font-size:12px;">Top unpromoted Snap Memory candidate: <code>${esc(promos[0].episode_id)}</code> (${esc((promos[0].harness_chain||[]).join(' -&gt; '))})</div>` : '');
  }
  $('#recipe-select').innerHTML = RECIPES_CACHE.map(r =>
    `<option value="${esc(r.recipe_id)}">${esc(r.recipe_id)} (${r.step_count} steps · ${esc(r.tier || 'canonical')} · ${esc(r.freshness || 'STALE')})</option>`
  ).join('');
  if (RECIPES_CACHE.length) {
    const first = RECIPES_CACHE[0];
    renderStudioDag(first.dag, first.recipe_id + ' (' + first.step_count + ' steps)');
    showRecipeDoc(first);
  }
}

async function runSynthesizeStudio(execute) {
  const q = $('#studio-goal-query').value.trim();
  if (!q) return;
  $('#studio-synth-status').textContent = execute ? 'Synthesizing & executing...' : 'Synthesizing DAG...';
  $('#btn-synth-only').disabled = true;
  $('#btn-synth-run').disabled = true;
  try {
    const res = await api('/api/studio/synthesize-run', 'POST', {
      query: q,
      execute,
      record_memory: $('#studio-rec-mem').checked,
    });
    renderStudioDag(res.dag, 'Synthesized DAG (' + (res.selected_harnesses || []).join(' -> ') + ')');
    const receiptTxt = res.execution ? (' · Receipt: ' + res.execution.receipt_id) : '';
    $('#studio-synth-status').textContent = (res.recipe_valid ? 'Valid DAG' : 'Invalid') + receiptTxt;
    const dupMatch = (res.similar_recipes || []).find(m => m.similarity >= 0.80);
    const dupHtml = dupMatch
      ? `<div style="margin-top:6px;"><span class="badge b-warn">DEDUP HINT</span> Similar to existing recipe <code>${esc(dupMatch.recipe_id)}</code> (${Math.round(dupMatch.similarity * 100)}%) — consider reusing instead of duplicating.</div>`
      : '';
    $('#studio-synth-meta').innerHTML = `<span class="badge b-info">${esc(res.triage.recommendation)}</span> `
      + `Selected: <span class="mono">${esc((res.selected_harnesses||[]).join(' -> '))}</span>`
      + (res.bridge_harnesses && res.bridge_harnesses.length ? ` · Bridges: <span class="mono">${esc(res.bridge_harnesses.join(', '))}</span>` : '')
      + (res.path_opinion ? `<div style="margin-top:6px;">${renderIntervalBar(res.path_opinion, 'DAG Path:')} · ${renderIntervalBar(res.interpretation_opinion, 'Intent:')} ${res.confirm_interpretation ? '<span class="badge b-warn">Confirm Intent</span>' : '<span class="badge b-ok">Proceed</span>'}</div>` : '')
      + dupHtml;
    $('#recipe-out').textContent = JSON.stringify(res, null, 2);
    if (execute && $('#studio-rec-mem').checked) { await loadOverview(); await loadMemory(); }
  } catch (e) {
    $('#studio-synth-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#btn-synth-only').disabled = false;
    $('#btn-synth-run').disabled = false;
  }
}

async function runTriage() {
  const q = $('#triage-query').value.trim();
  if (!q) return;
  try {
    const d = await api('/api/triage', 'POST', { query: q });
    $('#triage-out').innerHTML = `<span class="badge b-info">${esc(d.recommendation)}</span> `
      + `Triggers: <strong>${d.ontology_triggers}/4</strong> · Top Harnesses: <span class="mono">${esc((d.top_harnesses||[]).join(' -> '))}</span>`
      + `<pre style="margin-top:8px;">${esc(JSON.stringify(d.checks, null, 2))}</pre>`;
  } catch (e) {
    $('#triage-out').innerHTML = `<span class="badge b-err">Error: ${esc(e.message)}</span>`;
  }
}

async function runSelectedRecipe() {
  const rid = $('#recipe-select').value;
  if (!rid) return;
  $('#recipe-status').textContent = 'Running recipe...';
  $('#btn-run-recipe').disabled = true;
  try {
    const res = await api('/api/recipes/run', 'POST', { recipe_id: rid, record_memory: $('#recipe-rec-mem').checked });
    $('#recipe-status').textContent = 'Receipt ' + res.receipt_id;
    renderStudioDag(res.dag, rid + ' — ' + res.receipt_id);
    showRecipeDoc(RECIPES_CACHE.find(r => r.recipe_id === rid));
    $('#recipe-out').textContent = JSON.stringify(res, null, 2);
    if ($('#recipe-rec-mem').checked) { await loadOverview(); await loadMemory(); }
  } catch (e) {
    $('#recipe-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#btn-run-recipe').disabled = false;
  }
}

let APPROVAL_CACHE = [];
async function loadApprovals() {
  try {
    const q = await api('/api/approvals');
    APPROVAL_CACHE = q.pending || [];
    $('#approvals-list').innerHTML = APPROVAL_CACHE.length ? APPROVAL_CACHE.map((item, idx) => `
      <div class="card" style="margin:8px 0;">
        <div class="row" style="justify-content:space-between;">
          <div><strong>${esc(item.call.action_id)}</strong> <span class="badge b-warn">${esc(item.decision)}</span>
          ${item.opinion ? `<div style="margin-top:4px;">${renderIntervalBar(item.opinion, 'Belief [b,b+u]:')}</div>` : ''}
          <div class="mono muted">${esc(JSON.stringify(item.call.params))}</div></div>
          <div class="row">
            <button data-app-idx="${idx}" data-approved="true">Approve</button>
            <button class="secondary" data-app-idx="${idx}" data-approved="false">Deny</button>
          </div>
        </div>
      </div>`).join('') : '<div class="muted">No pending human_approval_gate calls.</div>';
    $('#approvals-list').onclick = (e) => {
      const btn = e.target.closest('button[data-app-idx]');
      if (btn) decideApproval(Number(btn.dataset.appIdx), btn.dataset.approved === 'true');
    };
    $('#approvals-history-table tbody').innerHTML = (q.decisions || []).map(d => `<tr>
      <td><strong>${esc(d.action_id)}</strong></td>
      <td><span class="badge ${d.decision==='ALLOW_APPROVED'?'b-ok':'b-err'}">${esc(d.decision)}</span></td>
      <td>${esc(d.reviewer)}</td>
      <td class="mono" style="font-size:11px;">${esc(d.action_audit_id)}</td>
      <td class="mono" style="font-size:11px;">${esc(d.decided_at_utc)}</td>
    </tr>`).join('') || '<tr><td colspan="5" class="muted">No persisted operator decisions yet.</td></tr>';
  } catch (e) {
    $('#approvals-list').innerHTML = `<span class="badge b-err">Error: ${esc(e.message)}</span>`;
  }
}

async function decideApproval(idx, approved) {
  const item = APPROVAL_CACHE[idx];
  if (!item) return;
  try {
    const res = await api('/api/approvals/decide', 'POST', { call: item.call, approved });
    $('#approval-receipt').textContent = JSON.stringify(res, null, 2);
    await loadApprovals();
  } catch (e) {
    $('#approval-receipt').textContent = 'Error: ' + e.message;
  }
}

$('#btn-synth-only').onclick = () => runSynthesizeStudio(false);
$('#btn-synth-run').onclick = () => runSynthesizeStudio(true);
$('#recipe-select').onchange = () => {
  const found = RECIPES_CACHE.find(r => r.recipe_id === $('#recipe-select').value);
  if (found) { renderStudioDag(found.dag, found.recipe_id + ' (' + found.step_count + ' steps)'); showRecipeDoc(found); }
};
$('#btn-run-triage').onclick = runTriage;
$('#btn-run-recipe').onclick = runSelectedRecipe;
$('#btn-reload-approvals').onclick = loadApprovals;

function renderHighlightedWatermarks(text) {
  let out = '';
  for (const ch of String(text || '')) {
    const cp = ch.codePointAt(0);
    if ((cp >= 0x200b && cp <= 0x200f) || (cp >= 0x202a && cp <= 0x202e) || (cp >= 0x2060 && cp <= 0x2063) || cp === 0xfeff || cp === 0x034f || cp === 0x061c || cp === 0x180e) {
      const hex = 'U+' + cp.toString(16).toUpperCase().padStart(4, '0');
      out += `<span class="badge b-err" title="Invisible Unicode Marker">${hex}</span>`;
    } else {
      out += esc(ch);
    }
  }
  return out;
}

function renderRollingDeltaChart(rd) {
  const svg = $('#stylo-rd-svg');
  if (!rd || !rd.windows || !rd.windows.length || !rd.series) {
    svg.innerHTML = '<text x="280" y="110" text-anchor="middle" fill="#8b949e" font-size="12">Supply candidate corpora and longer text for Rolling Delta windows.</text>';
    return;
  }
  const palette = ['#58a6ff', '#3fb950', '#d29922', '#bc8cff', '#f85149'];
  const authors = Object.keys(rd.series);
  const allVals = authors.flatMap(a => rd.series[a] || []);
  const maxVal = Math.max(0.1, ...allVals);
  const w = 560, h = 220, padL = 44, padR = 16, padT = 24, padB = 34;
  const plotW = w - padL - padR, plotH = h - padT - padB;
  let out = `<line x1="${padL}" y1="${padT}" x2="${padL}" y2="${h - padB}" stroke="#30363d" />`
    + `<line x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}" stroke="#30363d" />`
    + `<text x="6" y="${padT + 8}" fill="#8b949e" font-size="10">${maxVal.toFixed(2)}</text>`
    + `<text x="14" y="${h - padB}" fill="#8b949e" font-size="10">0.0</text>`;
  const nWin = rd.windows.length;
  authors.forEach((author, aIdx) => {
    const color = palette[aIdx % palette.length];
    const pts = (rd.series[author] || []).map((val, idx) => {
      const x = nWin === 1 ? padL + plotW / 2 : padL + (idx / (nWin - 1)) * plotW;
      const y = (h - padB) - (val / maxVal) * plotH;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    if (pts.length > 1) {
      out += `<polyline fill="none" stroke="${color}" stroke-width="2" points="${pts.join(' ')}" />`;
    }
    pts.forEach(pt => {
      const [px, py] = pt.split(',');
      out += `<circle cx="${px}" cy="${py}" r="3.5" fill="${color}" />`;
    });
    out += `<text x="${padL + aIdx * 125}" y="14" font-size="11" fill="${color}">● ${esc(author)}</text>`;
  });
  rd.windows.forEach((winStart, idx) => {
    const x = nWin === 1 ? padL + plotW / 2 : padL + (idx / (nWin - 1)) * plotW;
    out += `<text x="${x.toFixed(1)}" y="${h - 12}" text-anchor="middle" font-size="9.5" fill="#8b949e">w${winStart}</text>`;
  });
  svg.innerHTML = out;
  $('#stylo-rd-caption').textContent = `${nWin} window(s) · shift_detected=${Boolean(rd.shift_detected)}`;
}

function renderStylometryReport(data) {
  $('#stylo-results').style.display = 'block';
  const fp = data.fingerprint || {};
  const wm = data.watermarks || {};
  const ver = data.veracity || {};
  const ts = ver.trust_score || {};
  const rl = data.rhetoric_logic || {};
  const nts = Number(ts.nts ?? 0);
  const ntsCls = nts >= 80 ? 'b-ok' : (nts >= 50 ? 'b-warn' : 'b-err');
  const wmCls = wm.invisible_marker_count > 0 ? 'b-err' : (wm.provider_signature ? 'b-warn' : 'b-ok');
  const rlCls = (rl.contradiction_count || 0) > 0 || rl.rhetorical_anomaly_detected ? 'b-err' : 'b-ok';
  $('#stylo-kpi-cards').innerHTML = `
    <div class="card" style="margin-bottom:0;"><div class="muted">Normalized Trust Score</div><div class="stat-num">${nts.toFixed(1)}</div><span class="badge ${ntsCls}">${esc(ts.label || 'Unknown')}</span></div>
    <div class="card" style="margin-bottom:0;"><div class="muted">Watermark Signals</div><div class="stat-num">${wm.invisible_marker_count ?? 0}</div><span class="badge ${wmCls}">${esc(wm.status || 'n/a')}</span></div>
    <div class="card" style="margin-bottom:0;"><div class="muted">Lexical Fingerprint</div><div class="stat-num">${fp.token_count ?? 0} tok</div><span class="badge b-info">TTR ${fp.type_token_ratio ?? 0} · Sent ${fp.avg_sentence_length ?? 0}w</span></div>
    <div class="card" style="margin-bottom:0;"><div class="muted">Contradictions &amp; Rhetoric</div><div class="stat-num">${rl.contradiction_count ?? 0}</div><span class="badge ${rlCls}">${rl.rhetorical_anomaly_detected ? 'Anomaly Flagged' : 'Qualifiers: ' + (rl.emphatic_qualifiers_count ?? 0)}</span></div>`;

  $('#stylo-marker-view').innerHTML = renderHighlightedWatermarks(data.watermark_text || data.analyzed_text || '');
  $('#stylo-wm-meta').innerHTML = `Provider Heuristic: <strong>${esc(wm.provider_signature || 'None')}</strong> · Entropy: <strong>${(ts.components || {}).entropy ?? 'n/a'}</strong> · Burstiness: <strong>${(ts.components || {}).burstiness ?? 'n/a'}</strong>`;
  renderRollingDeltaChart(data.rolling_delta);

  const cmp = data.compare_authors;
  if (cmp && cmp.rankings && cmp.rankings.length) {
    const rows = cmp.rankings.map(r => `<tr><td><strong>${esc(r.author)}</strong></td><td class="mono">${r.chi_squared_distance}</td><td class="mono">${r.fingerprint_similarity}</td><td class="mono">${r.combined_score}</td></tr>`).join('');
    const zeta = cmp.zeta_contrast || {};
    const zA = (zeta.preferred_a || []).slice(0, 5).map(x => `<code>${esc(x.word)}</code> (+${x.zeta.toFixed(2)})`).join(' ');
    const zB = (zeta.preferred_b || []).slice(0, 5).map(x => `<code>${esc(x.word)}</code> (${x.zeta.toFixed(2)})`).join(' ');
    $('#stylo-authors-box').innerHTML = `<div>Top Match: <span class="badge b-ok">${esc(cmp.top_candidate)}</span> · Margin: <span class="mono">${cmp.confidence_margin}</span></div>
      <table style="margin-top:8px;"><thead><tr><th>Author</th><th>Chi² Dist</th><th>FP Sim</th><th>Combined</th></tr></thead><tbody>${rows}</tbody></table>
      ${zA || zB ? `<div style="margin-top:8px;font-size:12px;"><div><strong>${esc(zeta.author_a || 'A')} Zeta:</strong> ${zA || 'none'}</div><div><strong>${esc(zeta.author_b || 'B')} Zeta:</strong> ${zB || 'none'}</div></div>` : ''}`;
  } else {
    $('#stylo-authors-box').innerHTML = '<div class="muted">No candidate corpora evaluated.</div>';
  }

  const contras = (rl.contradictions || []).map(c => `<li><span class="badge b-err">${esc(c.contradiction_type)} (${c.confidence})</span> ${esc(c.claim_a)} <strong>vs</strong> ${esc(c.claim_b)}</li>`).join('');
  $('#stylo-rhetoric-box').innerHTML = `
    <div style="font-size:12px;margin-bottom:8px;">
      Emphatic Qualifiers (${rl.emphatic_qualifiers_count ?? 0}): ${(rl.emphatic_qualifiers || []).map(q => `<code>${esc(q)}</code>`).join(' ') || '<span class="muted">none</span>'}<br/>
      Non-Contracted Denials (${rl.non_contracted_denials_count ?? 0}): ${(rl.non_contracted_denials || []).map(d => `<code>${esc(d)}</code>`).join(' ') || '<span class="muted">none</span>'}
    </div>
    ${contras ? `<ul style="margin:6px 0 0 18px;font-size:12px;">${contras}</ul>` : '<div class="muted">No pairwise claim contradictions detected.</div>'}`;
  $('#stylo-raw-pre').textContent = JSON.stringify(data, null, 2);
}

async function runStylometry(mode) {
  $('#stylo-status').textContent = mode === 'fixtures' ? 'Running fixture pipeline...' : 'Analyzing text...';
  $('#btn-stylo-analyze').disabled = true;
  $('#btn-stylo-fixtures').disabled = true;
  try {
    let payload = { mode };
    if (mode === 'inline') {
      const rawCands = $('#stylo-candidates-json').value.trim();
      payload.text = $('#stylo-input-text').value;
      if (rawCands) payload.candidates = JSON.parse(rawCands);
    }
    const res = await api('/api/stylometry/analyze', 'POST', payload);
    renderStylometryReport(res);
    $('#stylo-status').textContent = res.bundle_id ? `Bundle ${res.bundle_id.slice(0, 18)}...` : 'Complete';
  } catch (e) {
    $('#stylo-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#btn-stylo-analyze').disabled = false;
    $('#btn-stylo-fixtures').disabled = false;
  }
}

$('#btn-stylo-analyze').onclick = () => runStylometry('inline');
$('#btn-stylo-fixtures').onclick = () => runStylometry('fixtures');
document.querySelectorAll('.stylo-preset').forEach(el => {
  el.onclick = () => {
    if (el.dataset.kind === 'wm') {
      $('#stylo-input-text').value = 'To be perfectly honest, the regional audit was completed on schedule.\u200b However, I cannot confirm that the audit was not started yesterday, and the synthetic metrics remain identical.\u200b Needless to say, the results will increase output while the results will decrease output.';
    } else {
      $('#stylo-input-text').value = 'Whereas the municipal ledger had been inspected prior to the winter audit, our archival notes preserve measured semicolons and parallel subordinators throughout the register. Moreover, every quarterly appendix retains tight procedural framing. Quick update from the harbor desk. Ships arrived early today. Cargo manifests look clean and drivers cleared the gate fast.';
    }
  };
});

// TAB 9: MODEL CHAT BENCH
let MC_LOADED = false;
let MC_PICKER = null;
let MC_ABORT = null;
let MC_REQ_SEQ = 0;

function mcBadgeForProbe(probe) {
  const st = (probe && probe.status) || 'unknown';
  const age = probe && probe.age_s != null ? `${probe.age_s}s` : 'n/a';
  const reason = (probe && probe.reason) || '';
  if (st === 'healthy') return { cls: 'b-ok', text: `HEALTHY (${age})` };
  if (st === 'degraded') return { cls: 'b-warn', text: `DEGRADED: ${reason || 'check'} (${age})` };
  if (st === 'unreachable') return { cls: 'b-err', text: `UNREACHABLE: ${reason || 'down'} (${age})` };
  return { cls: 'b-warn', text: `UNKNOWN: ${reason || 'unprobed'} (${age})` };
}

function mcRenderPicker(data) {
  MC_PICKER = data;
  const grid = $('#mc-endpoints-grid');
  const sel = $('#mc-endpoint-select');
  const prevSel = sel.value;
  const eps = data.endpoints || [];
  $('#mc-picker-meta').textContent = `Registry source: ${data.source || 'n/a'} · As of: ${data.as_of_utc || 'n/a'} · Decision TTL: ${data.decision_ttl_s || 'n/a'}s · Deny-all: ${Boolean(data.deny_all)}`;
  if (!eps.length) {
    grid.innerHTML = '<div class="mc-ep"><strong>No endpoints declared (deny-all)</strong><div class="muted">Picker is empty; every send will be refused until valid endpoints are declared.</div></div>';
    sel.innerHTML = '<option value="">(no endpoints — deny-all)</option>';
    return;
  }
  grid.innerHTML = eps.map(ep => {
    const b = mcBadgeForProbe(ep.probe);
    const priv = ep.may_train ? `<span class="badge b-warn">${esc(ep.privacy_label || 'external, may-train')}</span>` : '';
    const modeBadge = ep.callable ? '<span class="badge b-ok">CALLABLE</span>' : `<span class="badge b-err">NOT CALLABLE: ${esc(ep.mode || ep.mode_reason || 'disabled')}</span>`;
    let budgetHtml = '';
    if (ep.daily_budget) {
      const db = ep.daily_budget;
      if (db.status === 'known') {
        budgetHtml = `<div class="muted" style="margin-top:4px;">Daily free budget: <strong>${db.used}/${db.limit}</strong> used (${db.remaining} remaining)${db.local_adjusted ? ' · locally adjusted' : ''}</div>`;
      } else {
        budgetHtml = `<div class="muted" style="margin-top:4px;">Daily free budget: <strong>unknown</strong> (${esc(db.reason || 'unavailable')})</div>`;
      }
    }
    let discHtml = '';
    if (ep.discovered_models) {
      const dm = ep.discovered_models;
      const staleTag = dm.stale ? '<span class="badge b-warn">STALE CACHE</span>' : '<span class="badge b-ok">FRESH CACHE</span>';
      discHtml = `<div class="muted" style="margin-top:4px;">Discovered free models: ${(dm.models || []).length} ${staleTag} · age: ${dm.age_s != null ? dm.age_s + 's' : 'n/a'}${dm.error ? ' · err: ' + esc(dm.error) : ''}</div>`;
    }
    const retryHtml = ep.probe && ep.probe.retry_after_s != null ? `<div class="muted">Retry-After: ${ep.probe.retry_after_s}s</div>` : '';
    return `<div class="mc-ep${ep.callable ? '' : ' disabled'}" data-ep="${esc(ep.label)}">
      <div class="row" style="justify-content:space-between;">
        <strong>${esc(ep.label)}</strong>
        <span class="badge ${b.cls}">${esc(b.text)}</span>
      </div>
      <div class="row" style="margin-top:6px;">
        <span class="badge b-info">${esc(ep.kind)}</span>
        <span class="badge b-purp">${esc(ep.cost_class)}</span>
        ${modeBadge}
        ${priv}
      </div>
      <div class="muted" style="margin-top:6px;">Model: <code>${esc(ep.model_id || 'unset')}</code> · Context: ${ep.context_limit ?? 'n/a'} · Max tokens: ${ep.max_tokens ?? 'n/a'}</div>
      <div class="muted">Key state: ${esc(ep.key_state || 'n/a')} · Fallbacks: ${(ep.fallbacks || []).length ? esc(ep.fallbacks.join(', ')) : 'none'}</div>
      ${budgetHtml}${discHtml}${retryHtml}
      <div class="muted" style="margin-top:4px;">${esc(ep.description || '')}</div>
    </div>`;
  }).join('');
  sel.innerHTML = eps.map(ep => {
    const tag = ep.callable ? '' : ` [${ep.mode || 'not callable'}]`;
    return `<option value="${esc(ep.label)}">${esc(ep.label)} (${esc(ep.kind)}, ${esc(ep.cost_class)})${esc(tag)}</option>`;
  }).join('');
  if (prevSel && eps.some(e => e.label === prevSel)) sel.value = prevSel;
  mcSyncModelsForSelected();
  const ref = data.refused_declarations || [];
  $('#mc-refused-decls').textContent = ref.length ? `Refused declarations: ${ref.map(r => `${r.label} (${r.reason_code})`).join(', ')}` : '';
}

function mcSyncModelsForSelected() {
  const epLabel = $('#mc-endpoint-select').value;
  const modSel = $('#mc-model-select');
  modSel.innerHTML = '<option value="">(endpoint default)</option>';
  if (!MC_PICKER || !epLabel) return;
  const ep = (MC_PICKER.endpoints || []).find(e => e.label === epLabel);
  if (!ep || !ep.discovered_models) return;
  const staleSuffix = ep.discovered_models.stale ? ' [stale]' : '';
  (ep.discovered_models.models || []).forEach(m => {
    const opt = document.createElement('option');
    opt.value = m.id;
    opt.textContent = `${m.id}${m.context_length ? ' (' + m.context_length + ' ctx)' : ''}${staleSuffix}`;
    modSel.appendChild(opt);
  });
}

function mcRenderRouting(routing) {
  if (!routing) return;
  const badge = $('#mc-route-badge');
  const dec = routing.decision || 'unknown';
  if (dec === 'routed' && !routing.refusal_code) {
    badge.className = 'badge b-ok';
    badge.textContent = `ROUTED${routing.fallback_used ? ' (fallback)' : ''}`;
  } else if (routing.refusal_code === 'rate_limited') {
    badge.className = 'badge b-warn';
    badge.textContent = 'RATE LIMITED (429)';
  } else {
    badge.className = 'badge b-err';
    badge.textContent = `REFUSED / ${String(routing.refusal_code || dec).toUpperCase()}`;
  }
  $('#mc-route-detail').textContent = `Picked: ${routing.picked_endpoint || '—'} · Chosen: ${routing.chosen_endpoint || '—'} · Called: ${routing.called_endpoint || '—'} · Seal: ${routing.seal_short || '—'} · Expires: ${routing.expires_at_utc || '—'}`;
  const parts = [];
  if (routing.refusal_code) parts.push(`Refusal: ${routing.refusal_code} — ${routing.refusal_detail || ''}`);
  if ((routing.reason_codes || []).length) parts.push(`Reasons: ${routing.reason_codes.join(', ')}`);
  $('#mc-route-refusal').textContent = parts.join(' | ');
}

function mcRenderTranscript(messages, lastReply) {
  const box = $('#mc-transcript');
  if (!messages || !messages.length) {
    box.innerHTML = '<div class="muted">No messages in this session yet.</div>';
    return;
  }
  box.innerHTML = messages.map(m => {
    const role = m.role || 'system';
    const meta = [role.toUpperCase(), m.endpoint || '', m.model || '', m.at_utc || ''].filter(Boolean).join(' · ');
    return `<div class="mc-msg ${esc(role)}"><div class="muted mono">${esc(meta)}</div><pre style="margin:6px 0 0;border:none;padding:0;background:transparent;white-space:pre-wrap;">${esc(m.content || '')}</pre></div>`;
  }).join('');
  if (lastReply && lastReply.tool_calls && lastReply.tool_calls.length) {
    const tcHtml = lastReply.tool_calls.map(tc => `<div class="mc-tc"><strong>Tool call (NOT executed):</strong> <code>${esc(tc.name || 'unnamed')}</code> · valid_json=${Boolean(tc.arguments_valid_json_object)} · executed=false<pre style="margin:4px 0 0;max-height:120px;">${esc(tc.arguments || '')}</pre></div>`).join('');
    box.innerHTML += tcHtml;
  }
  box.scrollTop = box.scrollHeight;
}

async function mcLoadPicker(refresh) {
  $('#mc-status').textContent = refresh ? 'Refreshing probes...' : 'Loading endpoints...';
  try {
    const data = await api('/api/model-chat/picker' + (refresh ? '?refresh=1' : ''));
    mcRenderPicker(data);
    $('#mc-status').textContent = 'Ready';
  } catch (e) {
    $('#mc-status').textContent = 'Picker error: ' + e.message;
  }
}

async function mcSend() {
  const prompt = $('#mc-prompt').value;
  if (!prompt.trim()) {
    $('#mc-status').textContent = 'Enter a prompt first';
    return;
  }
  MC_REQ_SEQ += 1;
  const reqId = `ui-${Date.now()}-${MC_REQ_SEQ}`;
  const payload = {
    request_id: reqId,
    endpoint: $('#mc-endpoint-select').value || null,
    model_id: $('#mc-model-select').value || null,
    task_class: $('#mc-task-class').value,
    data_class: $('#mc-data-class').value,
    max_tokens: Number($('#mc-max-tokens').value || 1024),
    max_attempts: Number($('#mc-max-attempts').value || 1),
    task_id: ($('#mc-task-id').value || '').trim() || null,
    use_history: Boolean($('#mc-use-history').checked),
    prompt,
  };
  if (MC_ABORT) MC_ABORT.abort();
  MC_ABORT = new AbortController();
  $('#mc-send-btn').disabled = true;
  $('#mc-stop-btn').disabled = false;
  $('#mc-status').textContent = 'Routing & sending...';
  try {
    const res = await fetch('/api/model-chat/send', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: MC_ABORT.signal,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.reason || res.statusText);
    mcRenderRouting(data.routing);
    const run = data.run || {};
    if (run.outcome === 'rate_limited') {
      const ra = run.retry_after_s != null ? ` (retry-after ${run.retry_after_s}s)` : '';
      $('#mc-status').textContent = `Rate-limited 429${ra}`;
    } else if (run.outcome === 'completed') {
      $('#mc-status').textContent = `Completed (${run.wall_clock_s ?? 'n/a'}s, ${run.output_tokens ?? 'n/a'} out tok)`;
    } else {
      $('#mc-status').textContent = `${run.outcome || 'refused'}: ${run.refusal_code || ''}`;
    }
    const tr = await api('/api/model-chat/transcript');
    mcRenderTranscript(tr.messages || [], data.reply);
    $('#mc-prompt').value = '';
    mcLoadLedger();
  } catch (e) {
    if (e.name === 'AbortError') $('#mc-status').textContent = 'Stopped client wait (server call may still finish)';
    else $('#mc-status').textContent = 'Error: ' + e.message;
  } finally {
    $('#mc-send-btn').disabled = false;
    $('#mc-stop-btn').disabled = true;
    MC_ABORT = null;
  }
}

function mcDownloadJson(filename, obj) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

async function mcLoadLedger() {
  const tbody = $('#mc-ledger-table tbody');
  try {
    const data = await api('/api/model-chat/ledger');
    const promo = data.promotion || {};
    const overall = promo.overall || {};
    const cls = overall.eligible ? 'b-ok' : 'b-info';
    $('#mc-promotion-summary').className = `badge ${cls}`;
    $('#mc-promotion-summary').textContent = `Marked: ${overall.pass_count ?? 0}/${overall.marked_count ?? 0} pass (${overall.total_rows ?? 0} total rows) · Eligible classes: ${(promo.eligible_classes || []).length}`;
    $('#mc-ledger-meta').textContent = data.status === 'ok'
      ? `Ledger rows: ${data.row_count ?? 0} · Schema: ${data.schema || 'n/a'}`
      : `Ledger status: ${data.status || 'unavailable'} — ${data.reason || ''}`;
    const rows = (data.rows || []).slice(-20).reverse();
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="muted">No ledger rows yet.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map(r => {
      const pVal = r.pass === 'true' ? '<span class="badge b-ok">PASS</span>' : (r.pass === 'false' ? '<span class="badge b-err">FAIL</span>' : '<span class="badge b-info">UNMARKED</span>');
      const mText = r.model ? `${esc(r.model)} (${esc(r.actual_model_source || 'response')})` : `<em>absent</em> (${esc(r.actual_model_source || 'absent')})`;
      const rid = esc(r.run_id || '');
      const verdictBtns = rid ? `<button type="button" class="secondary" style="padding:2px 8px;font-size:11px;" onclick="mcSetVerdict('${rid}', true)">Pass</button> <button type="button" class="secondary" style="padding:2px 8px;font-size:11px;" onclick="mcSetVerdict('${rid}', false)">Fail</button>` : '';
      return `<tr>
        <td class="mono" style="font-size:11px;">${esc(r.run_id || '')}<br/><span class="muted">${esc(r.date || '')}</span></td>
        <td>${esc(r.task_class || '')}</td>
        <td class="mono" style="font-size:11px;">${mText}</td>
        <td>${esc(r.outcome || '')}${r.refusal_code ? ' · ' + esc(r.refusal_code) : ''}</td>
        <td class="mono">${esc(r.prompt_tokens || '—')} / ${esc(r.output_tokens || '—')}</td>
        <td class="mono">${esc(r.wall_clock_s || '—')}s</td>
        <td>${pVal} ${verdictBtns}</td>
      </tr>`;
    }).join('');
  } catch (e) {
    $('#mc-promotion-summary').textContent = 'Ledger unavailable';
    $('#mc-ledger-meta').textContent = 'Ledger endpoint not active yet or error: ' + e.message;
    tbody.innerHTML = '<tr><td colspan="7" class="muted">No ledger data available.</td></tr>';
  }
}

async function mcSetVerdict(runId, passed) {
  try {
    await api('/api/model-chat/verdict', 'POST', { run_id: runId, pass: Boolean(passed), reviewer: 'dashboard-user' });
    await mcLoadLedger();
  } catch (e) {
    $('#mc-status').textContent = 'Verdict error: ' + e.message;
  }
}

$('#mc-endpoint-select').onchange = mcSyncModelsForSelected;
$('#mc-refresh-btn').onclick = () => mcLoadPicker(true);
$('#mc-send-btn').onclick = mcSend;
$('#mc-stop-btn').onclick = () => { if (MC_ABORT) MC_ABORT.abort(); };
$('#mc-reset-btn').onclick = async () => {
  try {
    await api('/api/model-chat/reset', 'POST', {});
    mcRenderTranscript([], null);
    $('#mc-status').textContent = 'Session reset';
  } catch (e) { $('#mc-status').textContent = 'Reset error: ' + e.message; }
};
$('#mc-export-transcript-btn').onclick = async () => {
  try { mcDownloadJson('model-chat-transcript.json', await api('/api/model-chat/export-transcript', 'POST', {})); }
  catch (e) { $('#mc-status').textContent = 'Export error: ' + e.message; }
};
$('#mc-export-checker-btn').onclick = async () => {
  try { mcDownloadJson('model-chat-checker-export.json', await api('/api/model-chat/export-checker')); }
  catch (e) { $('#mc-status').textContent = 'Checker export error: ' + e.message; }
};
$('#mc-ledger-refresh-btn').onclick = mcLoadLedger;
$('#mc-prompt').onkeydown = e => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); mcSend(); }
};

// -------------------- Tab 10: Executor Agent Loop --------------------
let EX_ACTIVE_RUN_ID = null;

function exRedact(v) {
  let s = String(v ?? '');
  s = s.replace(/sk-[A-Za-z0-9_\-]{12,}/g, '[REDACTED]');
  s = s.replace(/\b(?:gh[pousr]_|xox[abp]-|AKIA|AIza)[A-Za-z0-9_\-]{12,}/g, '[REDACTED]');
  s = s.replace(/([Bb]earer\s+)\S{8,}/g, '$1[REDACTED]');
  return s;
}

function exSafe(v) {
  return esc(exRedact(v));
}

async function exLoadPicker(refresh = false) {
  const el = $('#ex-endpoints');
  try {
    const data = await api('/api/model-chat/picker' + (refresh ? '?refresh=1' : ''));
    const eps = Array.isArray(data.endpoints) ? data.endpoints : [];
    const sel = $('#ex-endpoint');
    const prev = sel.value;
    sel.innerHTML = eps.map(ep => {
      const priv = ep.may_train ? 'may-train' : (ep.kind === 'local' ? 'local' : ep.kind);
      const lim = ep.gateway_id === 'kilo' ? 'limits unknown-until-observed'
        : (ep.daily_budget && ep.daily_budget.limit != null ? `${ep.daily_budget.remaining}/${ep.daily_budget.limit} daily` : ep.mode);
      return `<option value="${esc(ep.label)}">${exSafe(ep.label)} (${exSafe(priv)}, ${exSafe(lim)})</option>`;
    }).join('');
    if (prev && eps.some(e => e.label === prev)) sel.value = prev;
    el.innerHTML = eps.map(ep => {
      const pstat = (ep.probe && ep.probe.status) || 'unknown';
      const pcls = pstat === 'healthy' ? 'b-ok' : (pstat === 'unreachable' || pstat === 'degraded' ? 'b-err' : 'b-warn');
      const trainBadge = ep.may_train ? '<span class="badge b-warn">may-train</span>' : '';
      const disc = ep.discovered_models;
      let discTxt = '';
      if (disc) {
        const ageTxt = disc.age_s != null ? `${disc.age_s}s old` : 'unfetched';
        const staleTxt = disc.stale ? ' [STALE]' : '';
        discTxt = ` | roster: ${Array.isArray(disc.models) ? disc.models.length : 0} free (${ageTxt}${staleTxt})`;
      }
      const limTxt = ep.gateway_id === 'kilo'
        ? ' | limits: unknown-until-observed'
        : (ep.daily_budget && ep.daily_budget.status === 'known'
          ? ` | daily: ${ep.daily_budget.remaining}/${ep.daily_budget.limit}`
          : (ep.kind === 'cap_metered' ? ' | manual-unconfigured' : ''));
      return `<div style="margin:4px 0;"><span class="badge ${pcls}">${exSafe(pstat)}</span> <strong>${exSafe(ep.label)}</strong> [${exSafe(ep.gateway_id || ep.kind)}] ${trainBadge}${exSafe(discTxt)}${exSafe(limTxt)}</div>`;
    }).join('') || '<div class="muted">No endpoints declared.</div>';
  } catch (e) {
    el.innerHTML = `<span class="badge b-err">picker unavailable</span> ${exSafe(e.message)}`;
  }
}

function exRenderRun(run) {
  EX_ACTIVE_RUN_ID = run.run_id || null;
  const st = $('#ex-status');
  const verdict = run.verdict || 'unknown';
  st.textContent = `${run.status || 'unknown'} | verdict: ${verdict} | absence_claimable: ${String(Boolean(run.absence_claimable))}`;
  st.className = 'badge ' + (verdict === 'complete' ? 'b-ok' : (verdict === 'blocked' || run.status === 'paused_doom_loop' ? 'b-err' : 'b-warn'));
  $('#ex-step-btn').disabled = run.status !== 'running';
  $('#ex-stop-btn').disabled = !['running', 'paused_approval', 'paused_doom_loop'].includes(run.status);

  const hp = run.history_privacy || {};
  $('#ex-history-stats').textContent =
    `History: total=${hp.total_turns ?? 0} included=${hp.included_turns ?? 0} excluded_privacy=${hp.excluded_privacy ?? 0} truncated=${hp.truncated ?? 0} reconciled=${String(hp.reconciled)}`;

  const banner = $('#ex-approval-banner');
  if (run.status === 'paused_approval' && run.pending_approval) {
    const pa = run.pending_approval;
    const hashTxt = `${(pa.pre_sha256 || '').slice(0, 12)} -> ${(pa.post_sha256 || '').slice(0, 12)}`;
    const diffPreview = pa.diff ? `<pre style="max-height:160px;overflow:auto;background:var(--surface2);padding:6px;margin-top:6px;">${exSafe(pa.diff)}</pre>` : '';
    banner.innerHTML = `<div style="padding:8px;border:1px solid var(--warn,#d97706);border-radius:6px;">
      <strong>Approval required:</strong> <code>${exSafe(pa.tool)}</code> <code>${exSafe(hashTxt)}</code>
      <button id="ex-approve-btn" type="button" class="mc-btn" style="margin-left:8px;">Approve Step</button>
      <button id="ex-reject-btn" type="button" class="secondary mc-btn" style="margin-left:4px;">Reject Step</button>
      ${diffPreview}
    </div>`;
    $('#ex-approve-btn').onclick = () => exDecide(run.run_id, pa.step_id, true, pa.pre_sha256, pa.post_sha256);
    $('#ex-reject-btn').onclick = () => exDecide(run.run_id, pa.step_id, false, pa.pre_sha256, pa.post_sha256);
  } else if (run.status === 'paused_doom_loop') {
    banner.innerHTML = `<div style="padding:8px;border:1px solid var(--err,#dc2626);border-radius:6px;"><strong>Doom-loop paused:</strong> repeated identical failing action detected. Human review required.</div>`;
  } else {
    banner.innerHTML = '';
  }

  const todos = Array.isArray(run.todos) ? run.todos : [];
  $('#ex-todos').innerHTML = todos.length
    ? 'Todo state: ' + todos.map(t => `<span class="badge b-info">[${exSafe(t.status || 'pending')}] ${exSafe(t.title || '')}</span>`).join(' ')
    : 'Todo state: (none)';

  const tbody = $('#ex-steps-table tbody');
  const steps = Array.isArray(run.steps) ? run.steps : [];
  tbody.innerHTML = steps.length ? steps.map(s => {
    const am = s.actual_model ? `${s.actual_model} (${s.actual_model_source || 'response'})` : `absent (${s.actual_model_source || 'absent'})`;
    return `<tr>
      <td>${exSafe(s.step_n)}</td>
      <td>${exSafe(s.gateway_id || '?')} / ${exSafe(s.endpoint || '')}</td>
      <td>${exSafe(am)}</td>
      <td><code>${exSafe(s.tool || '-')}</code></td>
      <td>${exSafe(s.outcome || '')}${s.refusal_code ? ' / ' + exSafe(s.refusal_code) : ''}</td>
      <td>${exSafe(s.prompt_tokens ?? 0)}/${exSafe(s.output_tokens ?? 0)}</td>
      <td><code>${exSafe(s.output_summary || '')}</code></td>
    </tr>`;
  }).join('') : '<tr><td colspan="7" class="muted">No steps recorded yet.</td></tr>';

  $('#ex-diff').textContent = exRedact(run.git_diff || '(no diff)');
}

async function exStart() {
  const payload = {
    agent: $('#ex-agent') ? $('#ex-agent').value : 'code',
    task: $('#ex-task').value,
    data_class: $('#ex-data-class').value,
    endpoint: $('#ex-endpoint').value,
    model_id: $('#ex-model-override').value.trim() || null,
    max_steps: Number($('#ex-max-steps').value),
    max_total_tokens: Number($('#ex-max-tokens').value),
    doom_loop_threshold: Number($('#ex-doom').value),
    use_history: Boolean($('#ex-use-history').checked),
  };
  $('#ex-status').textContent = 'Running...';
  try { exRenderRun(await api('/api/executor/start', 'POST', payload)); }
  catch (e) { $('#ex-status').textContent = 'Error: ' + exRedact(e.message); $('#ex-status').className = 'badge b-err'; }
}

async function exDecide(runId, stepId, approve, preSha = null, postSha = null) {
  const payload = { run_id: runId, step_id: stepId, approve: Boolean(approve), reviewer: 'dashboard-user' };
  if (preSha) payload.expected_pre_sha256 = preSha;
  if (postSha) payload.expected_post_sha256 = postSha;
  try { exRenderRun(await api('/api/executor/approve', 'POST', payload)); }
  catch (e) { $('#ex-status').textContent = 'Approve error: ' + exRedact(e.message); }
}

$('#ex-refresh-btn').onclick = () => exLoadPicker(true);
$('#ex-start-btn').onclick = exStart;
$('#ex-step-btn').onclick = async () => {
  if (!EX_ACTIVE_RUN_ID) return;
  try { exRenderRun(await api('/api/executor/step', 'POST', { run_id: EX_ACTIVE_RUN_ID })); }
  catch (e) { $('#ex-status').textContent = 'Step error: ' + exRedact(e.message); }
};
$('#ex-stop-btn').onclick = async () => {
  if (!EX_ACTIVE_RUN_ID) return;
  try { exRenderRun(await api('/api/executor/stop', 'POST', { run_id: EX_ACTIVE_RUN_ID })); }
  catch (e) { $('#ex-status').textContent = 'Stop error: ' + exRedact(e.message); }
};

loadOverview().then(() => Promise.all([loadMemory(), loadRecipes(), loadApprovals()]));
</script>
</body>
</html>
"""
