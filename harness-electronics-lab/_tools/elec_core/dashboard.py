"""Localhost interactive browser Electronics Workbench & Toolbox UI (pure Python 3.11+ stdlib).

Layer 5 interface serving an offline-capable dark-mode HTML/CSS/SVG workbench backed by JSON APIs
over ``http.server.ThreadingHTTPServer`` bound strictly to loopback (``127.0.0.1`` / ``localhost`` / ``::1``).
"""

from __future__ import annotations

from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
import webbrowser

from .circflow_toolbox import (
    COMPONENT_CATALOG,
    LOGIC_FAMILIES,
    MOSFET_DB,
    calc_circuit_tools,
    check_logic_levels,
    check_mosfet_gate_drive,
    compare_and_cross_reference,
    decode_color_bands,
    decode_smd_code,
)
from .circuit_sim import (
    audit_schematic_erc,
    export_spice_netlist,
    simulate_em_physics,
    simulate_transient,
    solve_ac_bode,
    solve_dc_mna,
)
from .device_bridge import (
    bt_rfcomm_interact,
    build_device_network_map,
    build_rpi_ssh_plan,
    discover_bluetooth_devices,
    discover_usb_devices,
    discover_wifi_devices,
    extract_smart_device_dump,
    inspect_firmware_image,
    list_agent_device_tools,
    mqtt_interact,
    pack_device_snapshot,
    smart_device_call,
    webrepl_exec,
)
from .elec_bundle import inspect_elec_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .pcb_bom_bridge import (
    VIDEO_URL,
    audit_bom_and_dfm,
    query_video_resources,
    validate_multiview_sync,
)
from .pipeline import run_electronics_pipeline

DASHBOARD_SCHEMA = "elec_core.dashboard/1"
_MAX_BODY_BYTES = 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_EXTRA_CIRCUIT_PRESETS: dict[str, dict[str, Any]] = {
    "rl_highpass": {
        "name": "RL Highpass Filter (100Ohm + 10mH, fc=1591.55Hz)",
        "probe_node": "vout",
        "t_stop_s": 0.002,
        "circuit": {
            "name": "RL Highpass Filter (100Ohm + 10mH)",
            "components": [
                {"id": "V1", "type": "V", "n1": "vin", "n2": "GND", "dc": 5.0, "ac": 1.0, "waveform": "step", "amplitude": 5.0},
                {"id": "R1", "type": "R", "n1": "vin", "n2": "vout", "value": 100.0, "rated_w": 0.25},
                {"id": "L1", "type": "L", "n1": "vout", "n2": "GND", "value": 0.01, "ic": 0.0},
            ],
        },
    },
    "rlc_bandpass": {
        "name": "RLC Damped Tank (50Ohm + 1mH + 1uF)",
        "probe_node": "vout",
        "t_stop_s": 0.001,
        "circuit": {
            "name": "RLC Damped Tank (50Ohm + 1mH + 1uF)",
            "components": [
                {"id": "V1", "type": "V", "n1": "vin", "n2": "GND", "dc": 5.0, "ac": 1.0, "waveform": "step", "amplitude": 5.0},
                {"id": "R1", "type": "R", "n1": "vin", "n2": "n_rl", "value": 50.0, "rated_w": 0.5},
                {"id": "L1", "type": "L", "n1": "n_rl", "n2": "vout", "value": 0.001, "ic": 0.0},
                {"id": "C1", "type": "C", "n1": "vout", "n2": "GND", "value": 1e-6, "ic": 0.0},
                {"id": "R2", "type": "R", "n1": "vout", "n2": "GND", "value": 1000.0, "rated_w": 0.25},
            ],
        },
    },
}


def _safe_load_fixture(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return bounded_read_json(path, Budgets().max_bytes, operation="load_dashboard_fixture")


def _build_overview_payload(harness_root: Path) -> dict[str, Any]:
    fix_dir = harness_root / "fixtures"
    rc_preset = _safe_load_fixture(fix_dir / "rc_lowpass_circuit.json")
    led_erc_preset = _safe_load_fixture(fix_dir / "led_mcu_erc_sample.json")
    mv_preset = _safe_load_fixture(fix_dir / "multiview_sync_sample.json")
    bom_preset = _safe_load_fixture(fix_dir / "bom_dfm_sample.json")
    res_env = query_video_resources()
    res_data = res_env["facets"]["video_resources"]["data"]

    presets: dict[str, Any] = {}
    if rc_preset:
        presets["rc_lowpass"] = {
            "name": str(rc_preset.get("name") or "RC Lowpass Filter"),
            "probe_node": "vout",
            "t_stop_s": 0.002,
            "circuit": rc_preset,
        }
    presets.update(_EXTRA_CIRCUIT_PRESETS)
    if led_erc_preset:
        presets["led_erc_trap"] = {
            "name": str(led_erc_preset.get("name") or "LED + 3.3V ERC Trap"),
            "probe_node": "vcc5",
            "t_stop_s": 0.002,
            "circuit": led_erc_preset,
        }

    return {
        "schema": DASHBOARD_SCHEMA,
        "harness": "harness-electronics-lab",
        "video_url": VIDEO_URL,
        "resource_count": res_data["matched_count"],
        "logic_families": sorted(LOGIC_FAMILIES.keys()),
        "mosfet_parts": sorted(MOSFET_DB.keys()),
        "catalog_categories": sorted({str(row["category"]) for row in COMPONENT_CATALOG}),
        "circuit_presets": presets,
        "multiview_sample": mv_preset,
        "bom_dfm_sample": bom_preset,
    }


def _run_simulation_bundle(body: dict[str, Any]) -> dict[str, Any]:
    circuit = body.get("circuit")
    if not isinstance(circuit, dict):
        raise TargetFailure("malformed", "Request field 'circuit' must be a JSON object", operation="api_simulate")

    probe_node = str(body.get("probe_node") or "vout").strip()
    f_start = float(body.get("f_start", 10.0))
    f_stop = float(body.get("f_stop", 1_000_000.0))
    ppd = int(body.get("ppd", 10))
    t_stop_s = float(body.get("t_stop_s", 0.002))
    steps = int(body.get("steps", 160))

    b = Budgets()
    erc_env = audit_schematic_erc(circuit, budgets=b)
    erc_data = erc_env["facets"]["erc_audit"]["data"]

    dc_env: dict[str, Any] | None = None
    ac_env: dict[str, Any] | None = None
    tr_env: dict[str, Any] | None = None
    solver_errors: dict[str, str] = {}

    for key, fn in (
        ("dc", lambda: solve_dc_mna(circuit, budgets=b)),
        ("ac", lambda: solve_ac_bode(circuit, probe_node=probe_node, f_start_hz=f_start, f_stop_hz=f_stop, points_per_decade=ppd, budgets=b)),
        ("transient", lambda: simulate_transient(circuit, probe_node=probe_node, t_stop_s=t_stop_s, steps=steps, budgets=b)),
    ):
        try:
            env = fn()
            if key == "dc":
                dc_env = env
            elif key == "ac":
                ac_env = env
            else:
                tr_env = env
        except TargetFailure as exc:
            solver_errors[key] = exc.reason

    return {
        "schema": "elec_core.workbench_simulation/1",
        "probe_node": probe_node,
        "erc_passed": erc_data["erc_passed"],
        "erc": erc_env,
        "dc": dc_env,
        "ac": ac_env,
        "transient": tr_env,
        "solver_errors": solver_errors,
    }


def render_dashboard_html() -> str:
    """Return the standalone offline dark-mode HTML/CSS/SVG Electronics Workbench UI."""
    return r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Electronics Lab — Interactive Circuit, Circflow &amp; PCB Workbench</title>
<style>
  :root {
    --bg: #0d1117; --surface: #161b22; --surface2: #1c222b; --border: #30363d;
    --text: #e6edf3; --muted: #8b949e; --blue: #58a6ff; --green: #3fb950;
    --red: #f85149; --amber: #d29922; --purple: #bc8cff; --cyan: #39c5cf;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.45; }
  code, pre, textarea.mono, .mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
  .wrap { max-width: 1360px; margin: 0 auto; padding: 20px 24px 60px; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 14px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 18px; }
  h1 { margin: 0; font-size: 20px; font-weight: 700; display: flex; align-items: center; gap: 10px; }
  h3 { margin: 0 0 10px; font-size: 15px; }
  .pills { display: flex; flex-wrap: wrap; gap: 8px; }
  .pill { font-size: 12px; padding: 4px 10px; border-radius: 999px; background: var(--surface); border: 1px solid var(--border); color: var(--muted); text-decoration: none; }
  .pill strong { color: var(--text); }
  .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }
  .tab { background: var(--surface); color: var(--muted); border: 1px solid var(--border); padding: 8px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600; transition: .15s; }
  .tab:hover { color: var(--text); border-color: var(--blue); }
  .tab.active { background: #13233a; color: var(--blue); border-color: var(--blue); }
  .panel { display: none; }
  .panel.active { display: block; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }
  .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 16px; }
  .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }
  .grid-4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; }
  button { background: #238636; color: #fff; border: 1px solid rgba(240,246,252,.12); padding: 8px 14px; border-radius: 7px; font-size: 13px; font-weight: 600; cursor: pointer; }
  button:hover { filter: brightness(1.12); }
  button.secondary { background: var(--surface2); color: var(--text); border-color: var(--border); }
  button.blue { background: #1f6feb; }
  button.amber { background: #9e6a03; }
  button:disabled { opacity: 0.5; cursor: wait; }
  label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }
  input[type="text"], input[type="number"], textarea, select {
    background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 7px; padding: 8px 10px; font-size: 13px; width: 100%;
  }
  input[type="checkbox"] { width: auto; }
  label.chk { display: inline-flex; align-items: center; gap: 6px; margin: 0; cursor: pointer; }
  .badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; }
  .b-ok { background: rgba(63,185,80,.15); color: var(--green); border: 1px solid rgba(63,185,80,.4); }
  .b-err { background: rgba(248,81,73,.15); color: var(--red); border: 1px solid rgba(248,81,73,.4); }
  .b-warn { background: rgba(210,153,34,.15); color: var(--amber); border: 1px solid rgba(210,153,34,.4); }
  .b-info { background: rgba(88,166,255,.15); color: var(--blue); border: 1px solid rgba(88,166,255,.4); }
  .b-purp { background: rgba(188,140,255,.15); color: var(--purple); border: 1px solid rgba(188,140,255,.4); }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; background: var(--bg); }
  pre { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 12px; overflow: auto; max-height: 290px; font-size: 12px; color: #c9d1d9; margin: 0; }
  svg.plot { width: 100%; height: 220px; background: var(--bg); border: 1px solid var(--border); border-radius: 8px; display: block; }
  .muted { color: var(--muted); font-size: 12px; }
  .stat { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
  .stat-val { font-size: 20px; font-weight: 700; margin-top: 2px; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .chip { padding: 4px 9px; border-radius: 6px; font-size: 12px; background: var(--bg); border: 1px solid var(--border); cursor: pointer; color: var(--blue); }
  .chip:hover { border-color: var(--blue); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Electronics Lab <span class="badge b-info">harness-electronics-lab UI</span></h1>
      <div class="muted" style="margin-top:4px;">Pure-stdlib MNA Circuit Simulator, Circflow Toolbox, EM Physics, Multi-View &amp; JLCPCB DFM Workbench</div>
    </div>
    <div class="pills" id="top-pills">
      <span class="pill">Loading workbench...</span>
    </div>
  </header>

  <nav class="tabs">
    <button class="tab active" data-tab="sim">Circuit Sim &amp; Oscilloscope</button>
    <button class="tab" data-tab="toolbox">Circflow Toolbox</button>
    <button class="tab" data-tab="physics">EM Physics &amp; Motors</button>
    <button class="tab" data-tab="pcb">Multi-View, PCB DFM &amp; Bundle</button>
    <button class="tab" data-tab="devices">USB, Bluetooth &amp; Wi-Fi Devices</button>
    <button class="tab" data-tab="resources">11 Video Resources</button>
  </nav>

  <!-- TAB 1: CIRCUIT SIMULATOR & OSCILLOSCOPE -->
  <section id="tab-sim" class="panel active">
    <div class="grid-2">
      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:10px;">
          <h3 style="margin:0;">Netlist &amp; Solver Controls</h3>
          <select id="sim-preset" style="width:auto; min-width:230px;"></select>
        </div>
        <textarea id="sim-json" class="mono" rows="11"></textarea>
        <div class="grid-4" style="margin-top:10px;">
          <div><label>Probe Node</label><input type="text" id="sim-probe" value="vout" /></div>
          <div><label>Transient Stop (s)</label><input type="number" id="sim-tstop" value="0.002" step="0.0005" /></div>
          <div><label>Scope Steps</label><input type="number" id="sim-steps" value="160" min="10" max="1000" /></div>
          <div><label>AC Stop (Hz)</label><input type="number" id="sim-fstop" value="1000000" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="btn-sim-run" class="blue" onclick="runSimulation()">Run ERC + DC / AC / Transient</button>
          <button class="secondary" onclick="exportSpice()">Export SPICE .cir</button>
          <span id="sim-erc-badge"></span>
        </div>
        <div id="sim-erc-issues" style="margin-top:10px;"></div>
      </div>

      <div class="card">
        <h3>DC Operating Point &amp; SPICE Netlist</h3>
        <div id="sim-dc-table" class="muted">Run simulation to inspect node voltages &amp; diode conduction.</div>
        <div style="margin-top:12px;">
          <label>SPICE Netlist (.cir)</label>
          <pre id="sim-spice">(Click "Export SPICE .cir" to generate)</pre>
        </div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">Transient Oscilloscope (Backward-Euler MNA)</h3>
          <span class="muted mono" id="scope-metrics">-</span>
        </div>
        <svg id="scope-svg" class="plot" viewBox="0 0 600 220"></svg>
      </div>
      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">AC Bode Response (Magnitude dB &amp; Phase)</h3>
          <span class="muted mono" id="bode-metrics">-</span>
        </div>
        <svg id="bode-svg" class="plot" viewBox="0 0 600 220"></svg>
      </div>
    </div>
  </section>

  <!-- TAB 2: CIRCFLOW HARDWARE TOOLBOX -->
  <section id="tab-toolbox" class="panel">
    <div class="grid-2">
      <div class="card">
        <h3>SMD &amp; Resistor Color-Band Decoder</h3>
        <div class="row">
          <div style="flex:2;"><label>Marking / Bands</label><input type="text" id="smd-input" value="01C" /></div>
          <div style="flex:1;"><label>Mode</label>
            <select id="smd-kind">
              <option value="auto">Auto (EIA-96/SMD)</option>
              <option value="resistor">Resistor Only</option>
              <option value="capacitor">Capacitor pF</option>
              <option value="bands">Color Bands (CSV)</option>
            </select>
          </div>
        </div>
        <div class="chips">
          <span class="chip" onclick="setSmd('01C','auto')">01C (10k 1%)</span>
          <span class="chip" onclick="setSmd('472','auto')">472 (4.7k)</span>
          <span class="chip" onclick="setSmd('4R7','auto')">4R7 (4.7 Ohm)</span>
          <span class="chip" onclick="setSmd('104','capacitor')">104 Cap (100nF)</span>
          <span class="chip" onclick="setSmd('brown,black,red,gold','bands')">Brown-Black-Red-Gold</span>
        </div>
        <div style="margin-top:10px;"><button onclick="runSmdDecode()">Decode Marking</button></div>
        <div id="smd-out" style="margin-top:10px;"></div>
      </div>

      <div class="card">
        <h3>Logic-Level Shifter &amp; Margin Checker</h3>
        <div class="grid-3">
          <div><label>Driver</label><select id="lvl-drv"></select></div>
          <div><label>Receiver</label><select id="lvl-rcv"></select></div>
          <div><label>Bus</label>
            <select id="lvl-bus"><option value="i2c">I2C</option><option value="spi">SPI</option><option value="gpio">GPIO</option><option value="uart_rx">UART RX</option><option value="1wire">1-Wire</option></select>
          </div>
        </div>
        <div style="margin-top:10px;"><button class="blue" onclick="runLogicCheck()">Verify Noise Margins</button></div>
        <div id="lvl-out" style="margin-top:10px;"></div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h3>MOSFET Gate-Drive &amp; Thermal Safety</h3>
        <div class="grid-3">
          <div><label>MOSFET Part</label><select id="fet-part"></select></div>
          <div><label>Gate Drive: <strong id="fet-v-lbl">3.3</strong> V</label>
            <input type="range" id="fet-v" min="1.5" max="12.0" step="0.1" value="3.3" oninput="$('#fet-v-lbl').textContent=this.value" />
          </div>
          <div><label>Load Current (A)</label><input type="number" id="fet-i" value="2.0" step="0.1" /></div>
        </div>
        <div class="row" style="margin-top:10px;">
          <button class="blue" onclick="runMosfetCheck()">Analyze Gate Drive</button>
          <span class="muted">Try IRF540N @ 3.3V vs AO3400A @ 3.3V</span>
        </div>
        <div id="fet-out" style="margin-top:10px;"></div>
      </div>

      <div class="card">
        <h3>Circflow Circuit Calculators</h3>
        <div class="row">
          <div style="flex:1;"><label>Calculator</label>
            <select id="calc-kind" onchange="loadCalcDefaults()">
              <option value="led_resistor">LED Current-Limiting Resistor (E24)</option>
              <option value="trace_width">PCB Trace Width (IPC-2221)</option>
              <option value="rc_filter">RC Filter Cutoff (-3dB)</option>
              <option value="voltage_divider">Voltage Divider (Loaded)</option>
              <option value="timer_555">555 Astable Timer</option>
              <option value="battery_life">Battery Runtime</option>
            </select>
          </div>
        </div>
        <div style="margin-top:8px;"><label>Parameters JSON</label><textarea id="calc-params" class="mono" rows="3"></textarea></div>
        <div style="margin-top:8px;"><button onclick="runCalc()">Compute</button></div>
        <div id="calc-out" style="margin-top:10px;"></div>
      </div>
    </div>

    <div class="card">
      <h3>Component Cross-Reference Lookup</h3>
      <div class="row" style="margin-bottom:10px;">
        <div style="flex:2;"><input type="text" id="xref-q" placeholder="Search part or family (e.g., AO3400A, AMS1117, LM358, ESP32)..." value="AMS1117" /></div>
        <button class="blue" onclick="runCrossRef()">Find Alternates</button>
      </div>
      <div id="xref-out"></div>
    </div>
  </section>

  <!-- TAB 3: EM PHYSICS & MOTORS -->
  <section id="tab-physics" class="panel">
    <div class="grid-3">
      <div class="card">
        <h3>Induction Motor (Curvo Studio Model)</h3>
        <label>Line Frequency (Hz)</label><input type="number" id="mot-freq" value="60" />
        <label style="margin-top:6px;">Stator Poles (even)</label><input type="number" id="mot-poles" value="4" step="2" />
        <label style="margin-top:6px;">Slip (0..1)</label><input type="number" id="mot-slip" value="0.04" step="0.01" />
        <div style="margin-top:10px;"><button class="blue" onclick="runEm('induction_motor',{freq_hz:+$('#mot-freq').value,poles:+$('#mot-poles').value,slip:+$('#mot-slip').value},'#mot-out')">Simulate Motor</button></div>
        <div id="mot-out" style="margin-top:10px;"></div>
      </div>

      <div class="card">
        <h3>Transformer Impedance &amp; Turns</h3>
        <label>Primary Turns (N1)</label><input type="number" id="tx-n1" value="120" />
        <label style="margin-top:6px;">Secondary Turns (N2)</label><input type="number" id="tx-n2" value="12" />
        <label style="margin-top:6px;">Primary Voltage (V)</label><input type="number" id="tx-v1" value="120" />
        <label style="margin-top:6px;">Secondary Load (Ohm)</label><input type="number" id="tx-z" value="12" />
        <div style="margin-top:10px;"><button class="blue" onclick="runEm('transformer',{n_primary:+$('#tx-n1').value,n_secondary:+$('#tx-n2').value,v_primary:+$('#tx-v1').value,z_load_ohm:+$('#tx-z').value},'#tx-out')">Solve Transformer</button></div>
        <div id="tx-out" style="margin-top:10px;"></div>
      </div>

      <div class="card">
        <h3>Faraday Electromagnetic Induction</h3>
        <label>Coil Turns</label><input type="number" id="far-turns" value="50" />
        <label style="margin-top:6px;">Flux Density B (Tesla)</label><input type="number" id="far-b" value="0.4" step="0.05" />
        <label style="margin-top:6px;">Loop Area (m^2)</label><input type="number" id="far-a" value="0.02" step="0.005" />
        <label style="margin-top:6px;">Sweep dt (s)</label><input type="number" id="far-dt" value="0.1" step="0.02" />
        <div style="margin-top:10px;"><button class="blue" onclick="runEm('faraday_induction',{turns:+$('#far-turns').value,b_tesla:+$('#far-b').value,area_m2:+$('#far-a').value,dt_s:+$('#far-dt').value,r_load_ohm:10},'#far-out')">Compute EMF</button></div>
        <div id="far-out" style="margin-top:10px;"></div>
      </div>
    </div>
  </section>

  <!-- TAB 4: MULTI-VIEW SYNC, PCB DFM & PIPELINE -->
  <section id="tab-pcb" class="panel">
    <div class="grid-2">
      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">Multi-View EDA Net Parity (DesignElectronics)</h3>
          <div class="row">
            <button class="amber" onclick="injectDrift()">Inject Pin Drift</button>
            <button class="blue" onclick="runMultiView()">Check Parity</button>
          </div>
        </div>
        <textarea id="mv-json" class="mono" rows="10"></textarea>
        <div id="mv-out" style="margin-top:10px;"></div>
      </div>

      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">JLCPCB DFM, BOM Cost &amp; 3D Enclosure Sizing</h3>
          <button class="blue" onclick="runBomDfm()">Audit DFM + Enclosure</button>
        </div>
        <textarea id="dfm-json" class="mono" rows="10"></textarea>
        <div id="dfm-out" style="margin-top:10px;"></div>
      </div>
    </div>

    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <div>
          <h3 style="margin:0;">End-to-End Provenance Pipeline &amp; <code>elecb:&lt;sha256&gt;</code> Bundle Verification</h3>
          <div class="muted">Runs <code>fixtures/elec_manifest.json</code> through ERC + MNA + Circflow + EM + Multi-View + DFM and verifies every envelope hash.</div>
        </div>
        <button id="btn-pipeline" onclick="runFullPipeline()">Run Pipeline &amp; Verify Bundle</button>
      </div>
      <div id="pipeline-out" style="margin-top:12px;"></div>
    </div>
  </section>

  <!-- TAB 5: USB & WIFI DEVICES -->
  <section id="tab-devices" class="panel">
    <div class="card">
      <div class="row" style="justify-content:space-between; margin-bottom:10px;">
        <div>
          <h3 style="margin:0;">Interactive Device Network Map &amp; Navigator</h3>
          <div class="muted">Unified topology across USB/Serial controllers and Wi-Fi/LAN devices. Click any node to inspect and jump directly to its control panel.</div>
        </div>
        <div class="row">
          <span id="netmap-stats" class="badge b-info">Not scanned yet</span>
          <button class="blue" onclick="refreshNetworkMap(false)">Scan All &amp; Map Network</button>
          <button class="secondary" onclick="refreshNetworkMap(true)">Preview Demo Lab Topology</button>
        </div>
      </div>
      <div class="grid-2" style="grid-template-columns: 1.55fr 1fr;">
        <div>
          <svg id="netmap-svg" class="plot" style="height:390px;" viewBox="0 0 880 390"></svg>
          <div class="row muted" style="margin-top:8px; font-size:11px;">
            <span class="badge b-info">Hub</span>
            <span class="badge b-ok">Wi-Fi / LAN</span>
            <span class="badge" style="background:rgba(57,197,207,.15);color:var(--cyan);border:1px solid rgba(57,197,207,.4);">USB / Serial</span>
            <span class="badge" style="background:rgba(240,136,62,.15);color:#f0883e;border:1px solid rgba(240,136,62,.4);">Bluetooth (BLE / SPP)</span>
            <span class="badge b-purp">Protocol Link (MQTT / BLE Proxy)</span>
          </div>
        </div>
        <div class="stat" id="netmap-inspector" style="min-height:390px; overflow:auto;">
          <div class="muted">Click any device circle on the topology map to view details and one-click navigation controls.</div>
        </div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card" id="card-usb-panel">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">USB / Serial Hardware &amp; Microcontrollers</h3>
          <button class="blue" onclick="scanUsb()">Scan USB &amp; COM Ports</button>
        </div>
        <div id="usb-list" class="muted">Click Scan USB &amp; COM Ports to detect ESP32 (CP210x/CH340/USB-JTAG), RP2040 Pico, Arduino, FTDI &amp; ST-Link bridges.</div>
        <hr style="border:none; border-top:1px solid var(--border); margin:12px 0;" />
        <h3>Serial UART Terminal / esptool / mpremote</h3>
        <div class="grid-3">
          <div><label>Port</label><input type="text" id="usb-port" placeholder="COM3 or /dev/ttyUSB0" /></div>
          <div><label>Baud</label><input type="number" id="usb-baud" value="115200" /></div>
          <div><label>TX Line / Expr</label><input type="text" id="usb-tx" placeholder="AT or print(1+1)" /></div>
        </div>
        <div class="row" style="margin-top:8px;">
          <label class="chk"><input type="checkbox" id="usb-confirm" /> Arm Writes (--confirm)</label>
          <button class="secondary" onclick="runSerialIo()">Serial Read/Send</button>
          <button class="secondary" onclick="runEsptool('chip_id')">esptool chip_id</button>
          <button class="secondary" onclick="runMpremote('devs')">mpremote devs</button>
          <button class="secondary" onclick="runMpremote('ls')">mpremote ls</button>
        </div>
        <pre id="usb-io-out" style="margin-top:10px;">(Ready for USB serial, esptool &amp; mpremote output)</pre>
      </div>

      <div class="card" id="card-wifi-panel">
        <div class="row" style="justify-content:space-between; margin-bottom:8px;">
          <h3 style="margin:0;">Wi-Fi LAN Discovery (mDNS + SSDP + TCP)</h3>
          <button class="blue" onclick="scanWifi()">Scan Wi-Fi / LAN</button>
        </div>
        <div class="row" style="margin-bottom:8px;">
          <div style="flex:2;"><label>Probe Extra Host(s) (comma-separated IPs)</label><input type="text" id="wifi-hosts" placeholder="192.168.1.50, raspberrypi.local" /></div>
          <label class="chk"><input type="checkbox" id="wifi-arp" checked /> Scan ARP Neighbors</label>
        </div>
        <div id="wifi-list" class="muted">Discovers _esphome._tcp, _http._tcp, _ssh._tcp, _mqtt._tcp, _matter._tcp, SSDP/UPnP gateways &amp; open IoT ports.</div>
      </div>
    </div>

    <div class="grid-3">
      <div class="card" id="card-smart-panel">
        <h3>Smart Home REST Bridge</h3>
        <label>Device Base URL</label><input type="text" id="sd-url" placeholder="http://192.168.1.40" />
        <div class="grid-2" style="margin-top:6px;">
          <div><label>Adapter</label>
            <select id="sd-adapter"><option value="auto">Auto Detect</option><option value="wled">WLED</option><option value="shelly">Shelly Gen2</option><option value="tasmota">Tasmota</option><option value="home_assistant">Home Assistant</option><option value="moonraker">Klipper Moonraker</option><option value="generic">Generic REST</option></select>
          </div>
          <div><label>Method</label><select id="sd-meth"><option value="GET">GET</option><option value="POST">POST</option></select></div>
        </div>
        <label style="margin-top:6px;">Endpoint (optional)</label><input type="text" id="sd-ep" placeholder="/json/info or /api/states" />
        <label style="margin-top:6px;">Bearer Token (optional, redacted)</label><input type="text" id="sd-tok" placeholder="HA long-lived token" />
        <div class="row" style="margin-top:8px;">
          <label class="chk"><input type="checkbox" id="sd-confirm" /> Arm State Mutation</label>
          <button class="blue" onclick="probeSmartDevice()">Query Device</button>
        </div>
        <pre id="sd-out" style="margin-top:10px;">(Smart device REST response)</pre>
      </div>

      <div class="card" id="card-mqtt-panel">
        <div class="grid-2">
          <div><label>Host / Broker IP</label><input type="text" id="mqtt-host" placeholder="192.168.1.10" /></div>
          <div><label>Port</label><input type="number" id="mqtt-port" value="1883" /></div>
        </div>
        <div class="grid-2" style="margin-top:6px;">
          <div><label>Topic</label><input type="text" id="mqtt-topic" value="#" /></div>
          <div><label>Payload / Cmd</label><input type="text" id="mqtt-msg" placeholder='{"state":"ON"} or print("hi")' /></div>
        </div>
        <div class="row" style="margin-top:8px;">
          <label class="chk"><input type="checkbox" id="mqtt-confirm" /> Arm Publish/Exec</label>
          <button class="secondary" onclick="runMqtt('subscribe')">MQTT Sub</button>
          <button class="amber" onclick="runMqtt('publish')">MQTT Pub</button>
          <button class="secondary" onclick="runWebrepl()">WebREPL (:8266)</button>
        </div>
        <pre id="mqtt-out" style="margin-top:10px;">(MQTT / WebREPL output)</pre>
      </div>

      <div class="card" id="card-rpi-panel">
        <h3>Raspberry Pi / Linux SBC SSH</h3>
        <div class="grid-2">
          <div><label>Target (user@host)</label><input type="text" id="rpi-target" placeholder="pi@raspberrypi.local" /></div>
          <div><label>Read-Only Preset</label>
            <select id="rpi-preset"><option value="sysinfo">sysinfo</option><option value="vcgencmd">vcgencmd (Temp/Throttle)</option><option value="usb">usb (lsusb + tty)</option><option value="i2c">i2c (i2cdetect)</option><option value="gpio">gpio (Pin State)</option><option value="services">services (Running)</option></select>
          </div>
        </div>
        <label style="margin-top:6px;">Custom Shell Command (optional)</label><input type="text" id="rpi-cmd" placeholder="Leave blank for safe read-only preset" />
        <div class="row" style="margin-top:8px;">
          <label class="chk"><input type="checkbox" id="rpi-confirm" /> Arm Custom Shell</label>
          <button class="blue" onclick="runRpiSsh()">Run SSH Telemetry</button>
        </div>
        <pre id="rpi-out" style="margin-top:10px;">(Raspberry Pi SSH telemetry)</pre>
      </div>
    </div>

    <div class="card" id="card-bt-panel">
      <div class="row" style="justify-content:space-between; margin-bottom:8px;">
        <div>
          <h3 style="margin:0;">Bluetooth LE &amp; Classic SPP (<code>bleak</code> WinRT GATT + <code>AF_BLUETOOTH</code> RFCOMM)</h3>
          <div class="muted">Scans nearby BLE advertisements (RSSI, Manufacturer Company ID, Service UUIDs), paired Windows BT / SPP COM ports, full GATT characteristic dumps &amp; guarded RFCOMM/GATT writes.</div>
        </div>
        <button class="blue" onclick="scanBluetooth()">Scan BLE &amp; Paired BT</button>
      </div>
      <div id="bt-list" class="muted" style="margin-bottom:10px;">Click Scan BLE &amp; Paired BT to enumerate nearby BLE peripherals and paired Classic/SPP devices.</div>
      <div class="grid-4">
        <div><label>BT Address (MAC)</label><input type="text" id="bt-addr" placeholder="AA:BB:CC:11:22:33" /></div>
        <div><label>GATT Char UUID</label><input type="text" id="bt-char" value="2a00" placeholder="2a00 or 6e400003-..." /></div>
        <div><label>Value UTF-8 / RFCOMM TX</label><input type="text" id="bt-val" placeholder="Hello or hex below" /></div>
        <div><label>Value Hex / RFCOMM Ch</label><div class="row"><input type="text" id="bt-hex" placeholder="deadbeef (optional)" style="flex:2;" /><input type="number" id="bt-rfcomm-ch" value="1" min="1" max="30" style="width:68px;" /></div></div>
      </div>
      <div class="row" style="margin-top:8px;">
        <label class="chk"><input type="checkbox" id="bt-confirm" /> Arm BT Write (--confirm)</label>
        <button class="secondary" onclick="runBtGatt(false)">Inspect GATT</button>
        <button class="secondary" onclick="runBtGatt(true)">Dump All GATT Chars</button>
        <button class="secondary" onclick="runBtChar(false)">Read Char</button>
        <button class="amber" onclick="runBtChar(true)">Write Char</button>
        <button class="secondary" onclick="runBtRfcomm()">RFCOMM SPP</button>
      </div>
      <pre id="bt-out" style="margin-top:10px;">(Ready for bleak BLE scan, GATT service tree, characteristic I/O &amp; Classic RFCOMM SPP)</pre>
    </div>

    <div class="card" id="card-extract-panel">
      <div class="row" style="justify-content:space-between; margin-bottom:8px;">
        <div>
          <h3 style="margin:0;">Data Extraction: Snapshots, System Dumps &amp; Firmware Dumps</h3>
          <div class="muted">Extract sealed <code>snap:&lt;sha256&gt;</code> snapshots, ESP32/ESP8266 flash binaries (<code>0xE9</code>/<code>0xAA50</code> inspection), MicroPython filesystems, BLE GATT dumps, Raspberry Pi SSH system dumps &amp; Smart Home configs.</div>
        </div>
        <button class="blue" onclick="runExtraction()">Run Extraction &amp; Seal</button>
      </div>
      <div class="grid-4">
        <div>
          <label>Extraction Mode</label>
          <select id="ext-mode">
            <option value="workbench_snapshot">Workbench &amp; Bus Snapshot</option>
            <option value="firmware_dump">ESP32/8266 Flash Firmware Dump</option>
            <option value="firmware_inspect">Inspect Local .bin Firmware Dump</option>
            <option value="mpremote_fs_dump">MicroPython FS Dump (mpremote)</option>
            <option value="ble_gatt_dump">BLE GATT Full Characteristic Dump (bleak)</option>
            <option value="rpi_system_dump">Raspberry Pi System Dump (SSH)</option>
            <option value="smart_device_dump">Smart Home REST Config Backup</option>
            <option value="mqtt_snapshot">MQTT Retained/Topic Snapshot</option>
            <option value="serial_dump">Serial UART Telemetry Capture</option>
          </select>
        </div>
        <div><label>Target (COM / BT MAC / IP / URL / .bin)</label><input type="text" id="ext-target" placeholder="e.g. COM4, AA:BB:CC:11:22:33, pi@raspberrypi.local" /></div>
        <div><label>Flash Offset / Size (or Extra)</label><input type="text" id="ext-range" value="0x0:0x10000" placeholder="0x0:0x10000" /></div>
        <div><label>Save Dir / File (optional)</label><input type="text" id="ext-save" placeholder="snapshots/bench_capture" /></div>
      </div>
      <pre id="ext-pre" style="margin-top:10px;">(Select an extraction mode or click Dump/Backup on a node in the Network Map above)</pre>
    </div>

    <div class="card">
      <h3>Agent Hardware &amp; IoT Protocol Stack Reference</h3>
      <div id="dev-tools-table">Loading tools catalog...</div>
    </div>
  </section>

  <!-- TAB 6: 11 VIDEO RESOURCES -->
  <section id="tab-resources" class="panel">
    <div class="card">
      <div class="row">
        <div style="flex:2;"><input type="text" id="res-q" placeholder="Filter tools, e.g. 3D, Arduino, BOM, MOSFET..." oninput="loadResources()" /></div>
        <label class="chk"><input type="checkbox" id="res-free" onchange="loadResources()" /> Free Only</label>
        <label class="chk"><input type="checkbox" id="res-nosig" onchange="loadResources()" /> No Signup Only</label>
      </div>
    </div>
    <div class="grid-3" id="res-grid"></div>
  </section>
</div>

<script>
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let OVERVIEW = null;
let NETMAP = null;
let SELECTED_NODE_ID = null;

const CALC_DEFAULTS = {
  led_resistor: {v_supply: 5.0, v_forward: 2.0, i_ma: 10.0},
  trace_width: {current_a: 2.0, temp_rise_c: 10.0, copper_oz: 1.0},
  rc_filter: {r_ohm: 1000.0, c_farads: 1e-7},
  voltage_divider: {v_in: 12.0, r1_ohm: 10000.0, r2_ohm: 4700.0, r_load_ohm: 100000.0},
  timer_555: {r1_ohm: 1000.0, r2_ohm: 10000.0, c_farads: 1e-6},
  battery_life: {capacity_mah: 2000.0, avg_load_ma: 45.0, efficiency: 0.85},
};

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

function switchTab(name) {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.panel').forEach(p => p.classList.toggle('active', p.id === 'tab-' + name));
}
document.querySelectorAll('.tab').forEach(b => b.onclick = () => switchTab(b.dataset.tab));

function plotSvg(svgEl, xs, ys, stroke, xLabel, yLabel) {
  const w = 600, h = 220, padL = 48, padR = 16, padT = 18, padB = 30;
  if (!xs.length || xs.length !== ys.length) {
    svgEl.innerHTML = `<text x="300" y="110" fill="#8b949e" font-size="13" text-anchor="middle">No waveform data</text>`;
    return;
  }
  const xmin = Math.min(...xs), xmax = Math.max(...xs);
  let ymin = Math.min(...ys), ymax = Math.max(...ys);
  if (Math.abs(ymax - ymin) < 1e-9) { ymin -= 1; ymax += 1; }
  const dx = (xmax - xmin) || 1, dy = (ymax - ymin) || 1;
  const pts = xs.map((x, i) => {
    const px = padL + ((x - xmin) / dx) * (w - padL - padR);
    const py = (h - padB) - ((ys[i] - ymin) / dy) * (h - padT - padB);
    return `${px.toFixed(1)},${py.toFixed(1)}`;
  }).join(' ');
  svgEl.innerHTML = `
    <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${h-padB}" stroke="#30363d" />
    <line x1="${padL}" y1="${h-padB}" x2="${w-padR}" y2="${h-padB}" stroke="#30363d" />
    <line x1="${padL}" y1="${(padT+h-padB)/2}" x2="${w-padR}" y2="${(padT+h-padB)/2}" stroke="#21262d" stroke-dasharray="4 4" />
    <text x="${padL-6}" y="${padT+8}" fill="#8b949e" font-size="10" text-anchor="end">${ymax.toFixed(2)}</text>
    <text x="${padL-6}" y="${h-padB}" fill="#8b949e" font-size="10" text-anchor="end">${ymin.toFixed(2)}</text>
    <text x="${w/2}" y="${h-8}" fill="#8b949e" font-size="10" text-anchor="middle">${esc(xLabel)}</text>
    <text x="${padL+6}" y="${padT+10}" fill="${stroke}" font-size="10">${esc(yLabel)}</text>
    <polyline fill="none" stroke="${stroke}" stroke-width="2.2" points="${pts}" />`;
}

async function init() {
  OVERVIEW = await api('/api/overview');
  $('#top-pills').innerHTML = `
    <span class="pill">Resources: <strong>${OVERVIEW.resource_count}</strong></span>
    <span class="pill">Logic Families: <strong>${OVERVIEW.logic_families.length}</strong></span>
    <span class="pill">MOSFET Models: <strong>${OVERVIEW.mosfet_parts.length}</strong></span>
    <a class="pill" href="${esc(OVERVIEW.video_url)}" target="_blank">Source Video ↗</a>`;

  const pSel = $('#sim-preset');
  pSel.innerHTML = Object.entries(OVERVIEW.circuit_presets).map(([k, v]) => `<option value="${esc(k)}">${esc(v.name)}</option>`).join('');
  pSel.onchange = () => loadPreset(pSel.value);
  loadPreset('rc_lowpass');

  $('#lvl-drv').innerHTML = OVERVIEW.logic_families.map(f => `<option value="${esc(f)}"${f==='5V_CMOS'?' selected':''}>${esc(f)}</option>`).join('');
  $('#lvl-rcv').innerHTML = OVERVIEW.logic_families.map(f => `<option value="${esc(f)}"${f==='3V3_CMOS'?' selected':''}>${esc(f)}</option>`).join('');
  $('#fet-part').innerHTML = OVERVIEW.mosfet_parts.map(p => `<option value="${esc(p)}"${p==='IRF540N'?' selected':''}>${esc(p)}</option>`).join('');

  if (OVERVIEW.multiview_sample) $('#mv-json').value = JSON.stringify(OVERVIEW.multiview_sample, null, 2);
  if (OVERVIEW.bom_dfm_sample) $('#dfm-json').value = JSON.stringify(OVERVIEW.bom_dfm_sample, null, 2);
  loadCalcDefaults();

  await Promise.all([runSimulation(), runSmdDecode(), runLogicCheck(), runMosfetCheck(), runCalc(), runCrossRef(), loadResources(), runMultiView(), runBomDfm(), loadDeviceTools(), refreshNetworkMap(false)]);
}

function loadPreset(key) {
  const p = OVERVIEW.circuit_presets[key];
  if (!p) return;
  $('#sim-json').value = JSON.stringify(p.circuit, null, 2);
  $('#sim-probe').value = p.probe_node || 'vout';
  $('#sim-tstop').value = p.t_stop_s || 0.002;
}

async function runSimulation() {
  try {
    const circuit = JSON.parse($('#sim-json').value);
    const data = await api('/api/simulate', 'POST', {
      circuit,
      probe_node: $('#sim-probe').value.trim(),
      t_stop_s: +$('#sim-tstop').value,
      steps: +$('#sim-steps').value,
      f_stop: +$('#sim-fstop').value,
    });
    const erc = data.erc.facets.erc_audit.data;
    const issues = erc.issues || [];
    $('#sim-erc-badge').innerHTML = !erc.erc_passed
      ? `<span class="badge b-err">ERC FAILED (${erc.error_count} errors)</span>`
      : (erc.warning_count > 0
          ? `<span class="badge b-warn">ERC PASS WITH ${erc.warning_count} WARNINGS</span>`
          : `<span class="badge b-ok">ERC PASSED (0 issues)</span>`);
    $('#sim-erc-issues').innerHTML = issues.length
      ? issues.map(i => `<div class="stat" style="margin-bottom:6px;"><span class="badge ${i.severity==='error'?'b-err':'b-warn'}">${esc(i.rule)}</span> ${esc(i.message)}</div>`).join('')
      : '<div class="muted">Zero ERC electrical rule warnings.</div>';

    if (data.dc) {
      const dc = data.dc.facets.dc_operating_point.data;
      const rows = Object.entries(dc.node_voltages).map(([n, v]) => `<tr><td class="mono">${esc(n)}</td><td class="mono"><strong>${v} V</strong></td></tr>`).join('');
      $('#sim-dc-table').innerHTML = `<table><thead><tr><th>Node</th><th>DC Voltage</th></tr></thead><tbody>${rows}</tbody></table>`;
    } else {
      $('#sim-dc-table').innerHTML = `<span class="badge b-warn">${esc(data.solver_errors.dc || 'DC unavailable')}</span>`;
    }

    if (data.transient) {
      const tr = data.transient.facets.transient_scope.data;
      $('#scope-metrics').textContent = `min=${tr.v_min}V | max=${tr.v_max}V | rms=${tr.v_rms}V | final=${tr.v_final}V`;
      plotSvg($('#scope-svg'), tr.samples.map(s => s.t_s * 1000), tr.samples.map(s => s.v_probe), '#3fb950', 'Time (ms)', `V(${tr.probe_node})`);
    } else {
      $('#scope-metrics').textContent = data.solver_errors.transient || 'unavailable';
      plotSvg($('#scope-svg'), [], [], '#3fb950', '', '');
    }

    if (data.ac) {
      const ac = data.ac.facets.ac_bode.data;
      $('#bode-metrics').textContent = `fc(-3dB)=${ac.cutoff_3db_hz ?? 'none'} Hz | max=${ac.max_gain_db} dB`;
      plotSvg($('#bode-svg'), ac.points.map((_, i) => i), ac.points.map(p => p.mag_db), '#58a6ff', `Log Frequency (${ac.points[0].freq_hz} Hz -> ${ac.points[ac.points.length-1].freq_hz} Hz)`, 'Gain (dB)');
    } else {
      $('#bode-metrics').textContent = data.solver_errors.ac || 'unavailable';
      plotSvg($('#bode-svg'), [], [], '#58a6ff', '', '');
    }
  } catch (e) {
    $('#sim-erc-badge').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`;
  }
}

async function exportSpice() {
  try {
    const res = await api('/api/spice', 'POST', { circuit: JSON.parse($('#sim-json').value) });
    $('#sim-spice').textContent = res.spice;
  } catch (e) {
    $('#sim-spice').textContent = 'Error: ' + e.message;
  }
}

function setSmd(code, kind) { $('#smd-input').value = code; $('#smd-kind').value = kind; runSmdDecode(); }
async function runSmdDecode() {
  try {
    const res = await api('/api/smd-decode', 'POST', { marking: $('#smd-input').value, kind: $('#smd-kind').value });
    const f = res.facets.smd_decode || res.facets.resistor_bands;
    const d = f.data;
    $('#smd-out').innerHTML = `<div class="stat"><span class="badge b-ok">${esc(d.scheme)}</span> <strong style="font-size:18px; margin-left:6px;">${esc(d.formatted)}</strong> <span class="muted">(${esc(JSON.stringify(d))})</span></div>`;
  } catch (e) { $('#smd-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

async function runLogicCheck() {
  try {
    const res = await api('/api/logic-check', 'POST', { driver: $('#lvl-drv').value, receiver: $('#lvl-rcv').value, bus: $('#lvl-bus').value });
    const d = res.facets.logic_compatibility.data;
    const cls = d.compatible ? 'b-ok' : 'b-err';
    $('#lvl-out').innerHTML = `<div class="stat"><span class="badge ${cls}">${d.compatible?'COMPATIBLE':'INCOMPATIBLE'}</span> <strong style="margin-left:6px;">NMH=${d.nmh_v}V | NML=${d.nml_v}V</strong><div style="margin-top:6px;">${esc(d.recommendation)}</div></div>`;
  } catch (e) { $('#lvl-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

async function runMosfetCheck() {
  try {
    const res = await api('/api/mosfet-check', 'POST', { part: $('#fet-part').value, v_drive: +$('#fet-v').value, i_load_a: +$('#fet-i').value });
    const d = res.facets.mosfet_gate_drive.data;
    const cls = d.safe ? 'b-ok' : 'b-err';
    $('#fet-out').innerHTML = `<div class="stat"><span class="badge ${cls}">${esc(d.region)}</span> <strong style="margin-left:6px;">P_cond=${d.conduction_loss_w} W</strong><div style="margin-top:6px;">${esc(d.recommendation)}</div></div>`;
  } catch (e) { $('#fet-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

function loadCalcDefaults() { $('#calc-params').value = JSON.stringify(CALC_DEFAULTS[$('#calc-kind').value], null, 2); }
async function runCalc() {
  try {
    const res = await api('/api/calc', 'POST', { calc_kind: $('#calc-kind').value, params: JSON.parse($('#calc-params').value) });
    $('#calc-out').innerHTML = `<pre>${esc(JSON.stringify(res.facets.calculation.data, null, 2))}</pre>`;
  } catch (e) { $('#calc-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

async function runCrossRef() {
  try {
    const res = await api('/api/cross-ref', 'POST', { query: $('#xref-q').value });
    const list = res.facets.cross_reference.data.components;
    $('#xref-out').innerHTML = `<table><thead><tr><th>Part</th><th>Category</th><th>Package</th><th>Alternates</th><th>Key Ratings</th></tr></thead><tbody>`
      + list.map(c => `<tr><td class="mono"><strong>${esc(c.part)}</strong></td><td>${esc(c.category)}</td><td>${esc(c.package||'-')}</td><td class="mono">${esc((c.alternates||[]).join(', '))}</td><td class="mono">${esc(JSON.stringify(c))}</td></tr>`).join('')
      + `</tbody></table>`;
  } catch (e) { $('#xref-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

async function runEm(model, params, targetSel) {
  try {
    const res = await api('/api/em-physics', 'POST', { model, params });
    $(targetSel).innerHTML = `<pre>${esc(JSON.stringify(res.facets.em_physics.data, null, 2))}</pre>`;
  } catch (e) { $(targetSel).innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

function injectDrift() {
  try {
    const d = JSON.parse($('#mv-json').value);
    d.pcb.parts[0].pins.SDA = d.pcb.parts[0].pins.SDA === 'WRONG_NET' ? 'I2C_SDA' : 'WRONG_NET';
    $('#mv-json').value = JSON.stringify(d, null, 2);
    runMultiView();
  } catch (e) {}
}
async function runMultiView() {
  try {
    const res = await api('/api/multiview-sync', 'POST', { views: JSON.parse($('#mv-json').value) });
    const d = res.facets.multiview_sync.data;
    $('#mv-out').innerHTML = `<span class="badge ${d.views_synchronized?'b-ok':'b-err'}">${d.views_synchronized?'SYNCHRONIZED':'NET DRIFT DETECTED'}</span> <pre style="margin-top:8px;">${esc(JSON.stringify(d, null, 2))}</pre>`;
  } catch (e) { $('#mv-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

async function runBomDfm() {
  try {
    const res = await api('/api/bom-dfm', 'POST', { spec: JSON.parse($('#dfm-json').value) });
    const d = res.facets.bom_dfm.data;
    const enc = d.enclosure_spec;
    $('#dfm-out').innerHTML = `<span class="badge ${d.dfm_passed?'b-ok':'b-err'}">${d.dfm_passed?'JLCPCB DFM PASS':'DFM VIOLATION'}</span>
      <span class="badge b-info">Unit BOM $${d.bom_summary.unit_board_bom_usd}</span>
      <span class="badge b-purp">Enclosure ${enc.outer_x_mm} x ${enc.outer_y_mm} x ${enc.outer_z_mm} mm</span>
      <pre style="margin-top:8px;">${esc(JSON.stringify(d, null, 2))}</pre>`;
  } catch (e) { $('#dfm-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

async function runFullPipeline() {
  $('#btn-pipeline').disabled = true;
  try {
    const res = await api('/api/pipeline', 'POST', {});
    $('#pipeline-out').innerHTML = `<div class="stat"><span class="badge b-ok">VERIFIED ${esc(res.bundle_id)}</span> <strong style="margin-left:8px;">Envelopes: ${res.envelope_count} | KG Triples: ${res.kg_triple_count}</strong></div><pre style="margin-top:8px;">${esc(JSON.stringify(res, null, 2))}</pre>`;
  } catch (e) { $('#pipeline-out').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
  finally { $('#btn-pipeline').disabled = false; }
}

async function loadResources() {
  const qs = new URLSearchParams();
  const q = $('#res-q').value.trim();
  if (q) qs.set('q', q);
  if ($('#res-free').checked) qs.set('free_only', '1');
  if ($('#res-nosig').checked) qs.set('no_signup_only', '1');
  const res = await api('/api/resources?' + qs.toString());
  const list = res.facets.video_resources.data.resources || [];
  $('#res-grid').innerHTML = list.map(r => `
    <div class="card">
      <div class="row" style="justify-content:space-between; margin-bottom:6px;">
        <strong>${esc(r.name)}</strong>
        <span class="badge b-info">${esc(r.timestamp)}</span>
      </div>
      <div class="muted" style="margin-bottom:8px;">${esc(r.summary)}</div>
      <div class="row" style="margin-bottom:8px;">
        <span class="badge ${r.free?'b-ok':'b-warn'}">${r.free?'Free':'Paid/Service'}</span>
        <span class="badge ${r.no_signup?'b-ok':'b-purp'}">${r.no_signup?'No Signup':'Account'}</span>
      </div>
      <div class="mono" style="font-size:11px; color:var(--cyan); margin-bottom:8px;">${esc(r.local_equivalent)}</div>
      <a href="${esc(r.url)}" target="_blank" style="color:var(--blue); font-size:12px;">Open Website ↗</a>
    </div>`).join('');
}

async function loadDeviceTools() {
  const res = await api('/api/device-tools');
  const rows = res.facets.device_tools.data.tools || [];
  $('#dev-tools-table').innerHTML = `<table><thead><tr><th>Tool / Protocol</th><th>Transport</th><th>Agent Role</th><th>Target Devices</th></tr></thead><tbody>`
    + rows.map(t => `<tr><td class="mono"><strong>${esc(t.name)}</strong></td><td><span class="badge b-info">${esc(t.transport)}</span></td><td>${esc(t.role)}</td><td class="muted">${esc((t.targets||[]).join(', '))}</td></tr>`).join('')
    + `</tbody></table>`;
}

async function refreshNetworkMap(demoMode) {
  try {
    const hosts = ($('#wifi-hosts')?.value || '').split(',').map(s => s.trim()).filter(Boolean);
    const res = await api('/api/network-map', 'POST', {
      demo: !!demoMode,
      probe_hosts: hosts,
      auto_arp: $('#wifi-arp') ? $('#wifi-arp').checked : true,
      timeout_s: demoMode ? 0.1 : 0.7,
    });
    NETMAP = res.network_map.facets.network_map.data;
    if (res.usb) renderUsbList(res.usb.facets.usb_devices.data);
    if (res.bluetooth) renderBtList(res.bluetooth.facets.bluetooth_devices.data);
    if (res.wifi) renderWifiList(res.wifi.facets.wifi_devices.data);
    $('#netmap-stats').innerHTML = `${NETMAP.demo ? 'DEMO' : 'LIVE'} · USB: ${NETMAP.usb_count} · BT: ${NETMAP.bt_count ?? 0} · Wi-Fi: ${NETMAP.wifi_count} · Links: ${NETMAP.edge_count}`;
    renderNetworkMapSvg(SELECTED_NODE_ID || (NETMAP.nodes.find(n => n.kind === 'device')?.id || 'host:workstation'));
  } catch (e) {
    $('#netmap-stats').textContent = 'Map error: ' + e.message;
  }
}

function renderNetworkMapSvg(selectedId) {
  if (!NETMAP) return;
  SELECTED_NODE_ID = selectedId;
  const svg = $('#netmap-svg');
  const W = 880, H = 390;
  const nodes = NETMAP.nodes || [];
  const edges = NETMAP.edges || [];
  const usbDevs = nodes.filter(n => n.kind === 'device' && n.transport === 'usb');
  const btDevs = nodes.filter(n => n.kind === 'device' && n.transport === 'bluetooth');
  const wifiDevs = nodes.filter(n => n.kind === 'device' && n.transport === 'wifi');

  const pos = {
    'host:workstation': [W * 0.50, H * 0.50],
    'bus:usb_serial': [W * 0.30, H * 0.28],
    'bus:bluetooth': [W * 0.30, H * 0.72],
    'bus:wifi_lan': [W * 0.70, H * 0.50],
  };
  const placeBand = (arr, x, yMin, yMax) => {
    const n = Math.max(1, arr.length);
    const span = Math.max(36, yMax - yMin);
    arr.forEach((item, i) => {
      pos[item.id] = [x, n === 1 ? (yMin + yMax) * 0.5 : yMin + (i / (n - 1)) * span];
    });
  };
  placeBand(usbDevs, W * 0.12, 34, H * 0.45);
  placeBand(btDevs, W * 0.12, H * 0.57, H - 36);
  placeBand(wifiDevs, W * 0.86, 42, H - 42);

  let out = '';
  for (const e of edges) {
    const a = pos[e.from], b = pos[e.to];
    if (!a || !b) continue;
    const isActive = selectedId && (e.from === selectedId || e.to === selectedId);
    const stroke = e.kind === 'usb' ? '#39c5cf' : (e.kind === 'bluetooth' ? '#f0883e' : (e.kind === 'wifi' ? '#3fb950' : (e.kind === 'protocol' ? '#bc8cff' : '#58a6ff')));
    const dash = e.kind === 'protocol' ? 'stroke-dasharray="5 4"' : '';
    out += `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="${stroke}" stroke-width="${isActive ? 2.8 : 1.6}" opacity="${isActive ? 0.98 : 0.5}" ${dash} />`;
    if (isActive && e.label) {
      out += `<text x="${(a[0]+b[0])/2}" y="${(a[1]+b[1])/2 - 5}" fill="${stroke}" font-size="9.5" font-family="Consolas,monospace" text-anchor="middle">${esc(e.label)}</text>`;
    }
  }
  for (const n of nodes) {
    const p = pos[n.id];
    if (!p) continue;
    const isSel = n.id === selectedId;
    const fill = n.kind === 'hub' ? '#1f6feb' : (n.kind === 'bus' ? '#1c222b' : (n.transport === 'usb' ? '#0d3a42' : (n.transport === 'bluetooth' ? '#3d230d' : '#123426')));
    const stroke = n.kind === 'hub' ? '#58a6ff' : (n.kind === 'bus' ? '#8b949e' : (n.transport === 'usb' ? '#39c5cf' : (n.transport === 'bluetooth' ? '#f0883e' : '#3fb950')));
    const r = n.kind === 'hub' ? 21 : (n.kind === 'bus' ? 15 : (isSel ? 15 : 12));
    const lbl = (n.label || n.id).slice(0, 26);
    const sub = (n.subtitle || '').slice(0, 30);
    out += `<g style="cursor:pointer;" onclick="selectMapNode('${esc(n.id)}')">`
      + (isSel ? `<circle cx="${p[0]}" cy="${p[1]}" r="${r + 5}" fill="none" stroke="#d29922" stroke-width="2" stroke-dasharray="3 2" />` : '')
      + `<circle cx="${p[0]}" cy="${p[1]}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width="2" />`
      + `<text x="${p[0]}" y="${p[1] + r + 13}" fill="#e6edf3" font-size="11" text-anchor="middle" font-weight="${isSel ? '700' : '500'}">${esc(lbl)}</text>`
      + `<text x="${p[0]}" y="${p[1] + r + 24}" fill="#8b949e" font-size="9.5" class="mono" text-anchor="middle">${esc(sub)}</text>`
      + `</g>`;
  }
  svg.innerHTML = out;
  inspectMapNode(selectedId);
}

function selectMapNode(nid) {
  renderNetworkMapSvg(nid);
}

function inspectMapNode(nid) {
  if (!NETMAP) return;
  const node = NETMAP.nodes.find(n => n.id === nid) || NETMAP.nodes[0];
  if (!node) return;
  const acts = (node.nav_actions || []).map((a, idx) => {
    if (a.url) {
      return `<a class="chip" href="${esc(a.url)}" target="_blank" style="text-decoration:none;">${esc(a.label)} ↗</a>`;
    }
    return `<button class="secondary" style="font-size:12px;padding:5px 10px;" onclick="navigateMapAction('${esc(node.id)}', ${idx})">${esc(a.label)}</button>`;
  }).join('');
  const emptyHint = (NETMAP.usb_count + (NETMAP.bt_count || 0) + NETMAP.wifi_count === 0)
    ? `<div style="margin-top:10px;"><span class="badge b-warn">0 live devices found on local buses</span><div class="muted" style="margin-top:6px;">Plug in an ESP32/Pico or click <strong>Preview Demo Lab Topology</strong> to test clickable navigation across sample devices.</div></div>`
    : '';
  $('#netmap-inspector').innerHTML = `
    <div class="row" style="justify-content:space-between; margin-bottom:6px;">
      <strong>${esc(node.label)}</strong>
      <span class="badge b-info">${esc(node.role || node.kind)}</span>
    </div>
    <div class="muted mono" style="margin-bottom:8px;">${esc(node.subtitle || node.id)}</div>
    <div style="margin-bottom:8px;">
      <label>Quick Navigate &amp; Interact</label>
      <div class="row" style="margin-top:4px;">${acts || '<span class="muted">Select a connected device node on the left or right wing.</span>'}</div>
    </div>
    ${emptyHint}
    <details style="margin-top:8px;" open>
      <summary class="muted" style="cursor:pointer;">Node Metadata</summary>
      <pre style="margin-top:6px; max-height:175px;">${esc(JSON.stringify(node.details || node, null, 2))}</pre>
    </details>`;
}

function flashCard(sel) {
  const el = $(sel);
  if (!el) return;
  el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  const prev = el.style.borderColor;
  el.style.borderColor = 'var(--amber)';
  setTimeout(() => { el.style.borderColor = prev || ''; }, 1600);
}

function navigateMapAction(nid, idx) {
  const node = (NETMAP?.nodes || []).find(n => n.id === nid);
  const act = node?.nav_actions?.[idx];
  if (!act) return;
  const p = act.params || {};
  if (act.id === 'serial_io') {
    $('#usb-port').value = p.port || '';
    if (p.baud) $('#usb-baud').value = p.baud;
    flashCard('#card-usb-panel');
    runSerialIo();
  } else if (act.id === 'esptool_chip') {
    $('#usb-port').value = p.port || '';
    if (p.baud) $('#usb-baud').value = p.baud;
    flashCard('#card-usb-panel');
    runEsptool(p.action || 'chip_id');
  } else if (act.id === 'mpremote_ls') {
    $('#usb-port').value = p.target || 'auto';
    flashCard('#card-usb-panel');
    runMpremote(p.action || 'ls');
  } else if (act.id === 'rpi_ssh') {
    $('#rpi-target').value = p.target || '';
    $('#rpi-preset').value = p.preset || 'vcgencmd';
    $('#rpi-cmd').value = '';
    flashCard('#card-rpi-panel');
    runRpiSsh();
  } else if (act.id === 'smart_device') {
    $('#sd-url').value = p.base_url || '';
    $('#sd-adapter').value = p.adapter || 'auto';
    $('#sd-meth').value = p.method || 'GET';
    flashCard('#card-smart-panel');
    probeSmartDevice();
  } else if (act.id === 'mqtt_sub') {
    $('#mqtt-host').value = p.host || '';
    $('#mqtt-port').value = p.port || 1883;
    $('#mqtt-topic').value = p.topic || '#';
    flashCard('#card-mqtt-panel');
    runMqtt('subscribe');
  } else if (act.id === 'webrepl') {
    $('#mqtt-host').value = p.host || '';
    $('#mqtt-msg').value = p.command || 'import sys; print(sys.platform)';
    flashCard('#card-mqtt-panel');
    runWebrepl();
  } else if (act.id === 'probe_host') {
    $('#wifi-hosts').value = p.probe_host || '';
    flashCard('#card-wifi-panel');
    scanWifi();
  } else if (act.id === 'bt_gatt') {
    $('#bt-addr').value = p.address || '';
    flashCard('#card-bt-panel');
    runBtGatt(!!p.read_chars);
  } else if (act.id === 'bt_char_read') {
    $('#bt-addr').value = p.address || '';
    if (p.char_uuid) $('#bt-char').value = p.char_uuid;
    flashCard('#card-bt-panel');
    runBtChar(false);
  } else if (act.id === 'bt_rfcomm') {
    $('#bt-addr').value = p.address || '';
    if (p.channel) $('#bt-rfcomm-ch').value = p.channel;
    flashCard('#card-bt-panel');
    runBtRfcomm();
  } else if (act.id === 'extract_dump') {
    $('#ext-mode').value = p.mode || 'workbench_snapshot';
    $('#ext-target').value = p.port || p.target || p.bt_address || p.rpi_target || p.base_url || p.mqtt_host || '';
    flashCard('#card-extract-panel');
    if (p.mode === 'smart_device_dump' || p.mode === 'mqtt_snapshot' || p.mode === 'workbench_snapshot' || p.mode === 'ble_gatt_dump') {
      runExtraction();
    }
  }
}

function renderUsbList(d) {
  if (!d.devices.length) {
    $('#usb-list').innerHTML = `<span class="badge b-warn">0 USB Serial/MCU devices currently detected (${esc(d.platform)})</span>`;
    return;
  }
  $('#usb-list').innerHTML = `<table><thead><tr><th>Port</th><th>Chip / Family</th><th>Friendly Name</th><th>Recommended Tools</th></tr></thead><tbody>`
    + d.devices.map(dev => `<tr><td class="mono"><a href="#" onclick="$('#usb-port').value='${esc(dev.port)}';return false;" style="color:var(--blue);">${esc(dev.port)}</a></td><td><span class="badge b-ok">${esc(dev.chip)}</span><div class="muted mono">${esc(dev.vid)}:${esc(dev.pid)}</div></td><td>${esc(dev.friendly_name)}</td><td class="mono">${esc((dev.tools||[]).join(', '))}</td></tr>`).join('')
    + `</tbody></table>`;
}

function renderWifiList(d) {
  if (!d.devices.length) {
    $('#wifi-list').innerHTML = `<span class="badge b-warn">No mDNS/SSDP/TCP IoT responders replied (${(d.probed_hosts||[]).length} unicast hosts checked)</span>`;
    return;
  }
  $('#wifi-list').innerHTML = `<table><thead><tr><th>IP</th><th>Hostname</th><th>Sources</th><th>Ports &amp; Services</th></tr></thead><tbody>`
    + d.devices.map(dev => `<tr><td class="mono"><strong>${esc(dev.ip)}</strong></td><td>${esc(dev.hostname)}</td><td class="mono">${esc((dev.discovery_sources||[]).join(', '))}</td><td class="muted">${esc((dev.services||[]).join(' | '))}</td></tr>`).join('')
    + `</tbody></table>`;
}

async function scanUsb() {
  const res = await api('/api/usb-scan', 'POST', {});
  renderUsbList(res.facets.usb_devices.data);
  await refreshNetworkMap(false);
}

async function runSerialIo() {
  try {
    const res = await api('/api/serial-io', 'POST', {port: $('#usb-port').value, baudrate: +$('#usb-baud').value, write_data: $('#usb-tx').value, confirm: $('#usb-confirm').checked});
    $('#usb-io-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#usb-io-out').textContent = 'Error: ' + e.message; }
}

async function runEsptool(action) {
  try {
    const res = await api('/api/esptool', 'POST', {port: $('#usb-port').value, action, baud: +$('#usb-baud').value});
    $('#usb-io-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#usb-io-out').textContent = 'Error: ' + e.message; }
}

async function runMpremote(action) {
  try {
    const res = await api('/api/mpremote', 'POST', {action, target: $('#usb-port').value || 'auto', expr_or_path: $('#usb-tx').value, confirm: $('#usb-confirm').checked});
    $('#usb-io-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#usb-io-out').textContent = 'Error: ' + e.message; }
}

async function scanWifi() {
  try {
    const hosts = $('#wifi-hosts').value.split(',').map(s => s.trim()).filter(Boolean);
    const res = await api('/api/wifi-scan', 'POST', {probe_hosts: hosts, auto_arp: $('#wifi-arp').checked, timeout_s: 1.2});
    renderWifiList(res.facets.wifi_devices.data);
    await refreshNetworkMap(false);
  } catch (e) { $('#wifi-list').innerHTML = `<span class="badge b-err">${esc(e.message)}</span>`; }
}

function renderBtList(d) {
  if (!d || !d.devices.length) {
    $('#bt-list').innerHTML = `<span class="badge b-warn">0 Bluetooth Classic / BLE peripherals found (bleak=${!!d?.bleak_available})</span>`;
    return;
  }
  $('#bt-list').innerHTML = `<table><thead><tr><th>Name &amp; Kind</th><th>MAC Address</th><th>Vendor / Family</th><th>Signal &amp; Services</th></tr></thead><tbody>`
    + d.devices.map(dev => `<tr><td><strong>${esc(dev.name)}</strong><div><span class="badge b-info">${esc(dev.kind||'ble')}</span></div></td><td class="mono"><a href="#" onclick="$('#bt-addr').value='${esc(dev.address)}';return false;" style="color:var(--blue);">${esc(dev.address)}</a></td><td>${esc(dev.vendor||'-')}<div class="muted mono">${esc(dev.family||'')}</div></td><td class="muted">${dev.rssi!=null?esc(dev.rssi)+' dBm | ':''}${dev.spp_port?esc(dev.spp_port)+' | ':''}${esc((dev.resolved_services||dev.service_uuids||[]).slice(0,4).join(', ')||'-')}</td></tr>`).join('')
    + `</tbody></table>`;
}

async function scanBluetooth() {
  try {
    const res = await api('/api/bt-scan', 'POST', {timeout_s: 3.5});
    renderBtList(res.facets.bluetooth_devices.data);
    await refreshNetworkMap(false);
  } catch (e) { $('#bt-out').textContent = 'Error: ' + e.message; }
}

async function runBtGatt(readChars) {
  try {
    const res = await api('/api/bt-gatt', 'POST', {address: $('#bt-addr').value, read_chars: !!readChars, timeout_s: 8.0});
    $('#bt-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#bt-out').textContent = 'Error: ' + e.message; }
}

async function runBtChar(isWrite) {
  try {
    const res = await api('/api/bt-char', 'POST', {
      address: $('#bt-addr').value,
      char_uuid: $('#bt-char').value,
      value_utf8: $('#bt-val').value,
      value_hex: $('#bt-hex').value,
      write: !!isWrite,
      confirm: $('#bt-confirm').checked,
    });
    $('#bt-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#bt-out').textContent = 'Error: ' + e.message; }
}

async function runBtRfcomm() {
  try {
    const res = await api('/api/bt-rfcomm', 'POST', {
      address: $('#bt-addr').value,
      channel: +($('#bt-rfcomm-ch').value || 1),
      send_data: $('#bt-val').value,
      confirm: $('#bt-confirm').checked,
    });
    $('#bt-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#bt-out').textContent = 'Error: ' + e.message; }
}

async function probeSmartDevice() {
  try {
    const res = await api('/api/smart-device', 'POST', {base_url: $('#sd-url').value, adapter: $('#sd-adapter').value, method: $('#sd-meth').value, endpoint: $('#sd-ep').value, bearer_token: $('#sd-tok').value || null, confirm: $('#sd-confirm').checked});
    $('#sd-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#sd-out').textContent = 'Error: ' + e.message; }
}

async function runMqtt(action) {
  try {
    const res = await api('/api/mqtt', 'POST', {host: $('#mqtt-host').value, port: +$('#mqtt-port').value, action, topic: $('#mqtt-topic').value, payload: $('#mqtt-msg').value, confirm: $('#mqtt-confirm').checked});
    $('#mqtt-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#mqtt-out').textContent = 'Error: ' + e.message; }
}

async function runWebrepl() {
  try {
    const res = await api('/api/webrepl', 'POST', {host: $('#mqtt-host').value, command: $('#mqtt-msg').value || 'import sys; print(sys.platform)', confirm: $('#mqtt-confirm').checked});
    $('#mqtt-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#mqtt-out').textContent = 'Error: ' + e.message; }
}

async function runRpiSsh() {
  try {
    const res = await api('/api/rpi-ssh', 'POST', {target: $('#rpi-target').value, preset: $('#rpi-preset').value, custom_command: $('#rpi-cmd').value, confirm: $('#rpi-confirm').checked});
    $('#rpi-out').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#rpi-out').textContent = 'Error: ' + e.message; }
}

async function runExtraction() {
  try {
    const rng = ($('#ext-range').value || '0x0:0x10000').split(':');
    const mode = $('#ext-mode').value;
    const tgt = $('#ext-target').value.trim();
    const res = await api('/api/extract', 'POST', {
      mode,
      target: tgt,
      offset: rng[0] || '0x0',
      size: rng[1] || '0x10000',
      save_path: $('#ext-save').value.trim() || null,
      baud: +($('#usb-baud')?.value || 115200),
      timeout_s: 1.5,
    });
    $('#ext-pre').textContent = JSON.stringify(res, null, 2);
  } catch (e) { $('#ext-pre').textContent = 'Error: ' + e.message; }
}

init();
</script>
</body>
</html>
"""


class ElecDashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler exposing the offline Electronics Workbench UI and pure-stdlib solver APIs."""

    server_version = "ElecWorkbenchDashboard/1.0"

    def __init__(self, *args: Any, harness_root: Path, host_runner: dict[str, Any] | None = None, **kwargs: Any) -> None:
        self.harness_root = harness_root
        self.host_runner = host_runner or {}
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_security_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")

    def _validate_request_security(self, *, require_json_ct: bool = False) -> tuple[int, TargetFailure] | None:
        host_hdr = (self.headers.get("Host") or "").strip()
        if not host_hdr:
            return HTTPStatus.FORBIDDEN, TargetFailure("access", "Missing Host header", operation="dashboard_security")
        parsed_host = urlparse(f"http://{host_hdr}").hostname or ""
        if parsed_host not in _LOOPBACK_HOSTS:
            return HTTPStatus.FORBIDDEN, TargetFailure("access", f"Refusing non-loopback Host header {host_hdr!r}", operation="dashboard_security")
        if require_json_ct:
            ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ct != "application/json":
                return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, TargetFailure("malformed", "POST requests require Content-Type: application/json", operation="dashboard_security")
            srv_port = getattr(self.server, "server_address", ("", 0))[1]
            for hdr_name in ("Origin", "Referer"):
                hdr_val = (self.headers.get(hdr_name) or "").strip()
                if not hdr_val:
                    continue
                parsed = urlparse(hdr_val)
                if (parsed.hostname or "") not in _LOOPBACK_HOSTS:
                    return HTTPStatus.FORBIDDEN, TargetFailure("access", f"Cross-origin {hdr_name} rejected: {hdr_val!r}", operation="dashboard_security")
                if parsed.port is not None and srv_port and parsed.port != srv_port:
                    return HTTPStatus.FORBIDDEN, TargetFailure("access", f"Cross-port {hdr_name} rejected: {hdr_val!r}", operation="dashboard_security")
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
            raise TargetFailure("malformed", "Invalid Content-Length header", operation="dashboard_post") from exc
        if length < 0 or length > _MAX_BODY_BYTES:
            raise TargetFailure("truncated", f"Request body exceeds {_MAX_BODY_BYTES} bytes", operation="dashboard_post")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TargetFailure("malformed", f"Invalid JSON request body: {exc}", operation="dashboard_post") from exc
        if not isinstance(obj, dict):
            raise TargetFailure("malformed", "JSON request body must be an object", operation="dashboard_post")
        return obj

    def do_GET(self) -> None:  # noqa: N802
        sec_err = self._validate_request_security(require_json_ct=False)
        if sec_err is not None:
            st, exc = sec_err
            self._send_json(exc.to_dict(), status=st)
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in {"/", "/index.html"}:
                self._send_html(render_dashboard_html())
                return
            if path == "/api/overview":
                self._send_json(_build_overview_payload(self.harness_root))
                return
            if path == "/api/resources":
                qs = parse_qs(parsed.query)
                category = qs.get("category", [None])[0]
                free_only = qs.get("free_only", ["0"])[0] in {"1", "true", "yes"}
                no_signup_only = qs.get("no_signup_only", ["0"])[0] in {"1", "true", "yes"}
                query = qs.get("q", [None])[0]
                self._send_json(query_video_resources(category=category, free_only=free_only, no_signup_only=no_signup_only, query=query))
                return
            if path == "/api/device-tools":
                self._send_json(list_agent_device_tools())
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
            if path == "/api/simulate":
                self._send_json(_run_simulation_bundle(body))
                return
            if path == "/api/spice":
                circuit = body.get("circuit")
                if not isinstance(circuit, dict):
                    raise TargetFailure("malformed", "Request field 'circuit' must be a JSON object", operation="api_spice")
                self._send_json({"schema": "elec_core.spice/1", "spice": export_spice_netlist(circuit)})
                return
            if path == "/api/smd-decode":
                marking = body.get("marking")
                kind = str(body.get("kind") or "auto").strip().lower()
                if kind == "bands":
                    bands = marking if isinstance(marking, list) else [b.strip() for b in str(marking or "").split(",") if b.strip()]
                    self._send_json(decode_color_bands(bands))
                else:
                    self._send_json(decode_smd_code(str(marking or ""), kind=kind))
                return
            if path == "/api/logic-check":
                self._send_json(check_logic_levels(str(body.get("driver") or ""), str(body.get("receiver") or ""), bus=str(body.get("bus") or "gpio")))
                return
            if path == "/api/mosfet-check":
                self._send_json(
                    check_mosfet_gate_drive(
                        body.get("part") or "",
                        v_drive=float(body.get("v_drive", 3.3)),
                        i_load_a=float(body.get("i_load_a", 1.0)),
                        f_sw_hz=float(body.get("freq_hz", 0.0)),
                        r_gate_ohm=float(body.get("r_gate_ohm", 100.0)),
                    )
                )
                return
            if path == "/api/calc":
                params = body.get("params")
                if not isinstance(params, dict):
                    raise TargetFailure("malformed", "Request field 'params' must be a JSON object", operation="api_calc")
                self._send_json(calc_circuit_tools(str(body.get("calc_kind") or ""), params))
                return
            if path == "/api/cross-ref":
                self._send_json(compare_and_cross_reference(str(body.get("query") or ""), category=body.get("category")))
                return
            if path == "/api/em-physics":
                params = body.get("params")
                if not isinstance(params, dict):
                    raise TargetFailure("malformed", "Request field 'params' must be a JSON object", operation="api_em_physics")
                self._send_json(simulate_em_physics(str(body.get("model") or ""), params))
                return
            if path == "/api/multiview-sync":
                views = body.get("views")
                if not isinstance(views, dict):
                    raise TargetFailure("malformed", "Request field 'views' must be a JSON object", operation="api_multiview_sync")
                self._send_json(validate_multiview_sync(views))
                return
            if path == "/api/bom-dfm":
                spec = body.get("spec")
                if not isinstance(spec, dict):
                    raise TargetFailure("malformed", "Request field 'spec' must be a JSON object", operation="api_bom_dfm")
                self._send_json(audit_bom_and_dfm(spec))
                return
            if path == "/api/pipeline":
                report = run_electronics_pipeline(self.harness_root / "fixtures" / "elec_manifest.json", budgets=Budgets())
                inspected = inspect_elec_bundle(report["bundle"])
                self._send_json({
                    "schema": "elec_core.dashboard_pipeline_run/1",
                    "case_id": report["case_id"],
                    "bundle_id": inspected["bundle_id"],
                    "envelope_count": inspected["envelope_count"],
                    "matched_count": inspected["matched_count"],
                    "kg_triple_count": report["kg_triples"]["triple_count"],
                    "erc_passed": report["erc_audit"]["facets"]["erc_audit"]["data"]["erc_passed"],
                    "dfm_passed": report["bom_dfm"]["facets"]["bom_dfm"]["data"]["dfm_passed"],
                })
                return
            if path == "/api/usb-scan":
                fn = self.host_runner.get("usb_scan")
                self._send_json(fn() if callable(fn) else discover_usb_devices())
                return
            if path == "/api/wifi-scan":
                hosts = list(body.get("probe_hosts") or ())
                arp_fn = self.host_runner.get("discover_lan_hosts")
                if bool(body.get("auto_arp", True)) and callable(arp_fn):
                    for h in arp_fn():
                        if h not in hosts:
                            hosts.append(h)
                self._send_json(discover_wifi_devices(timeout_s=float(body.get("timeout_s", 1.2)), probe_hosts=hosts))
                return
            if path == "/api/network-map":
                if bool(body.get("demo", False)):
                    nmap = build_device_network_map(demo=True)
                    self._send_json({"schema": "elec_core.dashboard_network_map/1", "network_map": nmap, "usb": None, "bluetooth": None, "wifi": None})
                    return
                usb_fn = self.host_runner.get("usb_scan")
                usb_env = usb_fn() if callable(usb_fn) else discover_usb_devices()
                bt_fn = self.host_runner.get("bt_scan")
                bt_env = bt_fn(timeout_s=float(body.get("bt_timeout_s", 2.0))) if callable(bt_fn) else discover_bluetooth_devices()
                hosts = list(body.get("probe_hosts") or ())
                arp_fn = self.host_runner.get("discover_lan_hosts")
                if bool(body.get("auto_arp", True)) and callable(arp_fn):
                    for h in arp_fn():
                        if h not in hosts:
                            hosts.append(h)
                wifi_env = discover_wifi_devices(timeout_s=float(body.get("timeout_s", 0.9)), probe_hosts=hosts)
                nmap = build_device_network_map(usb_envelope=usb_env, wifi_envelope=wifi_env, bt_envelope=bt_env)
                self._send_json({"schema": "elec_core.dashboard_network_map/1", "network_map": nmap, "usb": usb_env, "bluetooth": bt_env, "wifi": wifi_env})
                return
            if path == "/api/bt-scan":
                bt_fn = self.host_runner.get("bt_scan")
                env = bt_fn(timeout_s=float(body.get("timeout_s", 3.5))) if callable(bt_fn) else discover_bluetooth_devices()
                self._send_json(env)
                return
            if path == "/api/bt-gatt":
                fn = self.host_runner.get("bt_gatt")
                if not callable(fn):
                    raise TargetFailure("access", "Live BLE GATT inspection requires running via elec_cli.py dashboard or elec_cli.py bt-gatt", operation="api_bt_gatt")
                self._send_json(fn(str(body.get("address") or ""), timeout_s=float(body.get("timeout_s", 8.0)), read_chars=bool(body.get("read_chars", False))))
                return
            if path == "/api/bt-char":
                fn = self.host_runner.get("bt_char_io")
                if not callable(fn):
                    raise TargetFailure("access", "Live BLE characteristic read/write requires running via elec_cli.py dashboard or elec_cli.py bt-char", operation="api_bt_char")
                self._send_json(
                    fn(
                        str(body.get("address") or ""),
                        str(body.get("char_uuid") or ""),
                        value_utf8=str(body.get("value_utf8") or ""),
                        value_hex=str(body.get("value_hex") or ""),
                        write=bool(body.get("write", False)),
                        timeout_s=float(body.get("timeout_s", 8.0)),
                        confirm=bool(body.get("confirm", False)),
                    )
                )
                return
            if path == "/api/bt-rfcomm":
                fn = self.host_runner.get("bt_rfcomm") or bt_rfcomm_interact
                self._send_json(
                    fn(
                        str(body.get("address") or ""),
                        channel=int(body.get("channel", 1)),
                        send_data=str(body.get("send_data") or ""),
                        listen_s=float(body.get("listen_s", 1.5)),
                        confirm=bool(body.get("confirm", False)),
                    )
                )
                return
            if path == "/api/serial-io":
                fn = self.host_runner.get("serial_io")
                if not callable(fn):
                    raise TargetFailure("access", "Live Serial I/O requires running via elec_cli.py dashboard or elec_cli.py serial-io", operation="api_serial_io")
                self._send_json(
                    fn(
                        str(body.get("port") or ""),
                        baudrate=int(body.get("baudrate", 115200)),
                        write_data=str(body.get("write_data") or ""),
                        read_lines=int(body.get("read_lines", 10)),
                        confirm=bool(body.get("confirm", False)),
                    )
                )
                return
            if path == "/api/esptool":
                fn = self.host_runner.get("esptool")
                if not callable(fn):
                    raise TargetFailure("access", "Live esptool requires running via elec_cli.py dashboard or elec_cli.py esp-info", operation="api_esptool")
                self._send_json(fn(str(body.get("port") or ""), action=str(body.get("action") or "chip_id"), baud=int(body.get("baud", 115200))))
                return
            if path == "/api/mpremote":
                fn = self.host_runner.get("mpremote")
                if not callable(fn):
                    raise TargetFailure("access", "Live mpremote requires running via elec_cli.py dashboard or elec_cli.py mpremote-run", operation="api_mpremote")
                self._send_json(
                    fn(
                        action=str(body.get("action") or "devs"),
                        target=str(body.get("target") or "auto"),
                        expr_or_path=str(body.get("expr_or_path") or ""),
                        confirm=bool(body.get("confirm", False)),
                    )
                )
                return
            if path == "/api/mqtt":
                self._send_json(
                    mqtt_interact(
                        str(body.get("host") or ""),
                        port=int(body.get("port", 1883)),
                        action=str(body.get("action") or "subscribe"),
                        topic=str(body.get("topic") or "#"),
                        payload=str(body.get("payload") or ""),
                        timeout_s=float(body.get("timeout_s", 1.5)),
                        confirm=bool(body.get("confirm", False)),
                    )
                )
                return
            if path == "/api/smart-device":
                self._send_json(
                    smart_device_call(
                        str(body.get("base_url") or ""),
                        adapter=str(body.get("adapter") or "auto"),
                        endpoint=str(body.get("endpoint") or ""),
                        method=str(body.get("method") or "GET"),
                        payload=body.get("payload"),
                        bearer_token=body.get("bearer_token"),
                        confirm=bool(body.get("confirm", False)),
                    )
                )
                return
            if path == "/api/webrepl":
                self._send_json(
                    webrepl_exec(
                        str(body.get("host") or ""),
                        port=int(body.get("port", 8266)),
                        password=str(body.get("password") or ""),
                        command=str(body.get("command") or "import sys; print(sys.platform)"),
                        confirm=bool(body.get("confirm", False)),
                    )
                )
                return
            if path == "/api/rpi-ssh":
                fn = self.host_runner.get("rpi_ssh")
                if callable(fn):
                    self._send_json(
                        fn(
                            str(body.get("target") or ""),
                            preset=str(body.get("preset") or "sysinfo"),
                            custom_command=str(body.get("custom_command") or ""),
                            confirm=bool(body.get("confirm", False)),
                        )
                    )
                else:
                    plan = build_rpi_ssh_plan(
                        str(body.get("target") or ""),
                        preset=str(body.get("preset") or "sysinfo"),
                        custom_command=str(body.get("custom_command") or ""),
                    )
                    self._send_json({"executed": False, "plan": plan, "note": "Run via elec_cli.py dashboard or rpi-exec for live SSH execution"})
                return
            if path == "/api/extract":
                mode = str(body.get("mode") or "workbench_snapshot").strip().lower()
                tgt = str(body.get("target") or "").strip()
                save_path = body.get("save_path")
                if mode == "workbench_snapshot":
                    snap_fn = self.host_runner.get("capture_snapshot")
                    if callable(snap_fn):
                        self._send_json(snap_fn(out_dir=save_path, demo=bool(body.get("demo", False)), probe_hosts=list(body.get("probe_hosts") or ()), auto_arp=bool(body.get("auto_arp", True))))
                    else:
                        usb_env = discover_usb_devices()
                        bt_env = discover_bluetooth_devices()
                        wifi_env = discover_wifi_devices(timeout_s=float(body.get("timeout_s", 0.5)), probe_hosts=list(body.get("probe_hosts") or ()))
                        nmap = build_device_network_map(usb_envelope=usb_env, wifi_envelope=wifi_env, bt_envelope=bt_env, demo=bool(body.get("demo", False)))
                        self._send_json(pack_device_snapshot({"usb_devices": usb_env, "bluetooth_devices": bt_env, "wifi_devices": wifi_env, "network_map": nmap}, out_dir=save_path))
                    return
                if mode == "ble_gatt_dump":
                    fn = self.host_runner.get("bt_gatt")
                    if not callable(fn):
                        raise TargetFailure("access", "Live BLE GATT dump requires running via elec_cli.py dashboard or dump-system", operation="api_extract")
                    self._send_json(fn(tgt, read_chars=True, timeout_s=float(body.get("timeout_s", 10.0))))
                    return
                if mode == "firmware_inspect":
                    if not tgt:
                        raise TargetFailure("selection", "Provide a local .bin file path in Target", operation="api_extract")
                    self._send_json(inspect_firmware_image(tgt))
                    return
                if mode == "firmware_dump":
                    fn = self.host_runner.get("extract_firmware")
                    if not callable(fn):
                        raise TargetFailure("access", "Live flash dump requires running via elec_cli.py dashboard or dump-firmware", operation="api_extract")
                    off = int(str(body.get("offset") or "0x0"), 0)
                    sz = int(str(body.get("size") or "0x10000"), 0)
                    self._send_json(fn(tgt, out_path=save_path, offset=off, size=sz, baud=int(body.get("baud", 115200))))
                    return
                if mode == "mpremote_fs_dump":
                    fn = self.host_runner.get("extract_mpremote")
                    if not callable(fn):
                        raise TargetFailure("access", "Live MicroPython FS dump requires running via elec_cli.py dashboard or dump-system", operation="api_extract")
                    self._send_json(fn(target=tgt or "auto", out_dir=save_path))
                    return
                if mode == "rpi_system_dump":
                    fn = self.host_runner.get("extract_rpi_system")
                    if not callable(fn):
                        raise TargetFailure("access", "Live RPi SSH dump requires running via elec_cli.py dashboard or dump-system", operation="api_extract")
                    self._send_json(fn(tgt, out_dir=save_path))
                    return
                if mode == "smart_device_dump":
                    self._send_json(extract_smart_device_dump(tgt, adapter=str(body.get("adapter") or "auto"), bearer_token=body.get("bearer_token")))
                    return
                if mode == "mqtt_snapshot":
                    self._send_json(mqtt_interact(tgt, port=int(body.get("port", 1883)), action="subscribe", topic=str(body.get("topic") or "#"), timeout_s=float(body.get("timeout_s", 1.5))))
                    return
                if mode == "serial_dump":
                    fn = self.host_runner.get("extract_serial")
                    if not callable(fn):
                        raise TargetFailure("access", "Live Serial dump requires running via elec_cli.py dashboard or dump-system", operation="api_extract")
                    self._send_json(fn(tgt, out_path=save_path, baudrate=int(body.get("baud", 115200)), read_lines=int(body.get("lines", 100))))
                    return
                raise TargetFailure("selection", f"Unknown extraction mode {mode!r}", operation="api_extract")
            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except TargetFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)
        except (TypeError, ValueError, KeyError) as exc:
            self._send_json(TargetFailure("malformed", f"Invalid request parameters: {exc}", operation="dashboard_post").to_dict(), status=HTTPStatus.BAD_REQUEST)


def create_dashboard_server(
    harness_root: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8766,
    host_runner: dict[str, Any] | None = None,
) -> ThreadingHTTPServer:
    """Create a loopback-confined ThreadingHTTPServer for the Electronics Workbench UI."""
    if host not in _LOOPBACK_HOSTS:
        raise TargetFailure("access", f"Dashboard refuses non-loopback bind host {host!r}; use 127.0.0.1", operation="create_dashboard_server")
    root = Path(harness_root).resolve()
    handler_cls = partial(ElecDashboardHandler, harness_root=root, host_runner=host_runner)
    return ThreadingHTTPServer((host, port), handler_cls)


def serve_dashboard(
    harness_root: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8766,
    open_browser: bool = False,
    host_runner: dict[str, Any] | None = None,
) -> None:
    """Start the local Electronics Workbench HTTP server until interrupted."""
    srv = create_dashboard_server(harness_root, host=host, port=port, host_runner=host_runner)
    actual_host, actual_port = srv.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    print(f"Electronics Workbench Dashboard listening on {url} (Ctrl+C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
