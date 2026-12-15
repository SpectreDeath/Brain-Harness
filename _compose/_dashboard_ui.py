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

  <div class="tabs">
    <button class="tab active" data-tab="bench">1. Benchmark &amp; Ablations</button>
    <button class="tab" data-tab="microscope">2. Prompt Microscope</button>
    <button class="tab" data-tab="tests">3. Pytest Suite Runner</button>
    <button class="tab" data-tab="graph">4. Landscape Graph &amp; Cards</button>
    <button class="tab" data-tab="memory">5. Snap Memory Log</button>
    <button class="tab" data-tab="studio">6. Snap Studio &amp; Triage</button>
    <button class="tab" data-tab="approvals">7. Human Approval Inbox</button>
  </div>

  <!-- TAB 1: BENCHMARK & ABLATIONS -->
  <section id="tab-bench" class="panel active">
    <div class="card">
      <div class="row" style="justify-content: space-between;">
        <div class="row">
          <button id="btn-run-bench">Run 26-Scenario A/B/C/D Benchmark</button>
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

document.querySelectorAll('.tab').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    $('#tab-' + btn.dataset.tab).classList.add('active');
  };
});

async function loadOverview() {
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
    `<button class="${k==='all_landscape'?'':'secondary'}" onclick="runTestTarget('${esc(k)}')" title="${esc(v.description)}">${esc(v.label)}</button>`
  ).join('');
  renderGraphSVG('harness-osint');
  inspectHarness('harness-osint');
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
        <td>${pct(m.executable_recipe_validity_rate)}</td>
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
  const res = await api('/api/tests/integrity', 'POST', {});
  const expectedCount = OVERVIEW ? OVERVIEW.harness_count : res.microkernel_count;
  $('#test-badge').innerHTML = res.landscape_fresh && res.microkernel_count === expectedCount && res.card_parity_count === expectedCount
    ? `<span class="badge b-ok">${res.microkernel_count}/${expectedCount} Microkernels, ${res.card_parity_count}/${expectedCount} Card Parity &amp; KG Fresh</span>`
    : `<span class="badge b-err">Drift Detected</span>`;
  $('#test-duration').textContent = `${res.duration_ms} ms`;
  $('#test-cases-list').innerHTML = '';
  $('#test-raw-log').textContent = JSON.stringify(res, null, 2);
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
    out += `<g style="cursor:pointer;" onclick="selectGraphHarness('${esc(h.harness)}')">
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${isSel?10:6.5}" fill="${isSel?'#58a6ff':'#161b22'}" stroke="${isSel?'#fff':'#58a6ff'}" stroke-width="1.5" />
      <text x="${p.x.toFixed(1)}" y="${(p.y + (p.y < cy ? -12 : 16)).toFixed(1)}" text-anchor="middle" font-size="10" fill="${isSel?'#ffffff':'#8b949e'}">${esc(label)}</text>
    </g>`;
  }
  svg.innerHTML = out;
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
};
document.querySelectorAll('.preset').forEach(el => {
  el.onclick = () => { $('#exp-query').value = el.dataset.q; runExperiment(false); };
});

let RECIPES_CACHE = [];
function renderStudioDag(dag, captionText = '') {
  const svg = $('#studio-dag-svg');
  if (!svg) return;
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
  const d = await api('/api/triage', 'POST', { query: q });
  $('#triage-out').innerHTML = `<span class="badge b-info">${esc(d.recommendation)}</span> `
    + `Triggers: <strong>${d.ontology_triggers}/4</strong> · Top Harnesses: <span class="mono">${esc((d.top_harnesses||[]).join(' -> '))}</span>`
    + `<pre style="margin-top:8px;">${esc(JSON.stringify(d.checks, null, 2))}</pre>`;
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
  const q = await api('/api/approvals');
  APPROVAL_CACHE = q.pending || [];
  $('#approvals-list').innerHTML = APPROVAL_CACHE.length ? APPROVAL_CACHE.map((item, idx) => `
    <div class="card" style="margin:8px 0;">
      <div class="row" style="justify-content:space-between;">
        <div><strong>${esc(item.call.action_id)}</strong> <span class="badge b-warn">${esc(item.decision)}</span>
        ${item.opinion ? `<div style="margin-top:4px;">${renderIntervalBar(item.opinion, 'Belief [b,b+u]:')}</div>` : ''}
        <div class="mono muted">${esc(JSON.stringify(item.call.params))}</div></div>
        <div class="row">
          <button onclick="decideApproval(${idx}, true)">Approve</button>
          <button class="secondary" onclick="decideApproval(${idx}, false)">Deny</button>
        </div>
      </div>
    </div>`).join('') : '<div class="muted">No pending human_approval_gate calls.</div>';
  $('#approvals-history-table tbody').innerHTML = (q.decisions || []).map(d => `<tr>
    <td><strong>${esc(d.action_id)}</strong></td>
    <td><span class="badge ${d.decision==='ALLOW_APPROVED'?'b-ok':'b-err'}">${esc(d.decision)}</span></td>
    <td>${esc(d.reviewer)}</td>
    <td class="mono" style="font-size:11px;">${esc(d.action_audit_id)}</td>
    <td class="mono" style="font-size:11px;">${esc(d.decided_at_utc)}</td>
  </tr>`).join('') || '<tr><td colspan="5" class="muted">No persisted operator decisions yet.</td></tr>';
}

async function decideApproval(idx, approved) {
  const item = APPROVAL_CACHE[idx];
  if (!item) return;
  const res = await api('/api/approvals/decide', 'POST', { call: item.call, approved });
  $('#approval-receipt').textContent = JSON.stringify(res, null, 2);
  await loadApprovals();
}

$('#btn-synth-only').onclick = () => runSynthesizeStudio(false);
$('#btn-synth-run').onclick = () => runSynthesizeStudio(true);
$('#recipe-select').onchange = () => {
  const found = RECIPES_CACHE.find(r => r.recipe_id === $('#recipe-select').value);
  if (found) renderStudioDag(found.dag, found.recipe_id + ' (' + found.step_count + ' steps)');
};
$('#btn-run-triage').onclick = runTriage;
$('#btn-run-recipe').onclick = runSelectedRecipe;
$('#btn-reload-approvals').onclick = loadApprovals;

loadOverview().then(() => Promise.all([loadMemory(), loadRecipes(), loadApprovals()]));
</script>
</body>
</html>
"""
