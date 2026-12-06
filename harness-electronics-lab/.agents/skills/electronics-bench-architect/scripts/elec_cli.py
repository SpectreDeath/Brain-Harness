# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for harness-electronics-lab (Circflow toolbox, MNA circuit sims, PCB/BOM DFM & video directory)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
_TRANSPORT_DIR = _HARNESS_ROOT / ".agents" / "skills" / "usb-wifi-device-bridge" / "scripts"
for _p in (_TOOLS, _TRANSPORT_DIR):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import click

from elec_core.circflow_toolbox import (
    calc_circuit_tools,
    check_logic_levels,
    check_mosfet_gate_drive,
    compare_and_cross_reference,
    decode_color_bands,
    decode_smd_code,
)
from elec_core.circuit_sim import (
    audit_schematic_erc,
    export_spice_netlist,
    simulate_em_physics,
    simulate_transient,
    solve_ac_bode,
    solve_dc_mna,
)
from elec_core.dashboard import serve_dashboard
from elec_core.device_bridge import (
    bt_rfcomm_interact,
    build_device_network_map,
    discover_wifi_devices,
    extract_smart_device_dump,
    inspect_firmware_image,
    list_agent_device_tools,
    mqtt_interact,
    pack_device_snapshot,
    render_network_map_svg,
    smart_device_call,
    webrepl_exec,
)
from elec_core.elec_bundle import export_knowledge_graph_triples, inspect_elec_bundle
from elec_core.envelope import deliver_budgeted_result
from elec_core.io_guard import Budgets, TargetFailure, bounded_read_json, configure_utf8_streams, emit_json, guarded
from elec_core.pcb_bom_bridge import audit_bom_and_dfm, query_video_resources, validate_multiview_sync
from elec_core.pipeline import run_electronics_pipeline
from host_transports import (
    ble_char_io,
    ble_gatt_inspect,
    build_live_dashboard_host_runner,
    capture_device_snapshot,
    discover_lan_neighbors,
    extract_firmware_dump,
    extract_mpremote_fs_dump,
    extract_rpi_system_dump,
    extract_serial_dump,
    run_esptool_action,
    run_mpremote_action,
    run_rpi_ssh,
    scan_bluetooth_devices,
    scan_host_usb_devices,
    serial_transact,
)


@click.group(help="Electronics engineering lab: circuit MNA simulation, ERC, Circflow calculators, PCB DFM & curated web tools.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("resources")
@click.option("--category", default=None, help="Filter by resource category.")
@click.option("--free-only", is_flag=True, default=False)
@click.option("--no-signup-only", is_flag=True, default=False)
@click.option("--query", default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_resources(category: str | None, free_only: bool, no_signup_only: bool, query: str | None, output: Path | None) -> None:
    """List websites & tools featured in the source YouTube video mapped to local elec_cli equivalents."""
    emit_json(query_video_resources(category=category, free_only=free_only, no_signup_only=no_signup_only, query=query), output)


@cli.command("smd-decode")
@click.argument("marking")
@click.option("--kind", type=click.Choice(["auto", "resistor", "capacitor", "bands"]), default="auto", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_smd_decode(marking: str, kind: str, output: Path | None) -> None:
    """Decode SMD 3/4-digit, RKM, EIA-96 resistor markings, capacitor pF codes, or comma-separated color bands."""
    if kind == "bands":
        bands = [b.strip() for b in marking.split(",") if b.strip()]
        emit_json(decode_color_bands(bands), output)
    else:
        emit_json(decode_smd_code(marking, kind=kind), output)


@cli.command("logic-check")
@click.argument("driver")
@click.argument("receiver")
@click.option("--bus", default="gpio", show_default=True, help="Interface bus: gpio, i2c, spi, uart_rx, 1wire.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_logic_check(driver: str, receiver: str, bus: str, output: Path | None) -> None:
    """Verify digital VOH/VIH/VOL/VIL margins and recommend level shifters."""
    emit_json(check_logic_levels(driver, receiver, bus=bus), output)


@cli.command("mosfet-check")
@click.argument("part")
@click.option("--v-drive", type=float, required=True, help="Gate drive voltage (e.g., 3.3, 5.0, 10.0).")
@click.option("--i-load", "i_load_a", type=float, default=1.0, show_default=True, help="Load drain current in Amps.")
@click.option("--freq-hz", type=float, default=0.0, show_default=True)
@click.option("--r-gate", type=float, default=100.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_mosfet_check(part: str, v_drive: float, i_load_a: float, freq_hz: float, r_gate: float, output: Path | None) -> None:
    """Check whether an N-channel MOSFET is safely enhanced at v_drive or stuck in the ohmic region."""
    emit_json(check_mosfet_gate_drive(part, v_drive=v_drive, i_load_a=i_load_a, f_sw_hz=freq_hz, r_gate_ohm=r_gate), output)


@cli.command("calc")
@click.argument("calc_kind", type=click.Choice(["led_resistor", "voltage_divider", "rc_filter", "trace_width", "timer_555", "battery_life"]))
@click.option("--params", "params_json", required=True, help="JSON object of calculator parameters.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_calc(calc_kind: str, params_json: str, output: Path | None) -> None:
    """Run Circflow-inspired electronics calculators (LED E24 resistor, IPC-2221 trace width, 555 timer, etc.)."""
    emit_json(calc_circuit_tools(calc_kind, json.loads(params_json)), output)


@cli.command("cross-ref")
@click.argument("query")
@click.option("--category", default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_cross_ref(query: str, category: str | None, output: Path | None) -> None:
    """Compare parameters and surface alternate/drop-in electronics components."""
    emit_json(compare_and_cross_reference(query, category=category), output)


@cli.command("erc-check")
@click.argument("circuit_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_erc_check(circuit_json: Path, output: Path | None) -> None:
    """Run BenchTwin/OpenBench Electrical Rules Check (missing GND, floating pins, LED resistor, voltage collisions)."""
    b = Budgets()
    circuit = bounded_read_json(circuit_json, b.max_bytes, operation="erc_check")
    emit_json(audit_schematic_erc(circuit, budgets=b), output)


@cli.command("sim-dc")
@click.argument("circuit_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sim_dc(circuit_json: Path, output: Path | None) -> None:
    """Run pure-stdlib DC MNA operating point solver."""
    b = Budgets()
    circuit = bounded_read_json(circuit_json, b.max_bytes, operation="sim_dc")
    emit_json(solve_dc_mna(circuit, budgets=b), output)


@cli.command("sim-ac")
@click.argument("circuit_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--probe", "probe_node", default="vout", show_default=True)
@click.option("--f-start", type=float, default=10.0, show_default=True)
@click.option("--f-stop", type=float, default=1e6, show_default=True)
@click.option("--ppd", type=int, default=10, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sim_ac(circuit_json: Path, probe_node: str, f_start: float, f_stop: float, ppd: int, output: Path | None) -> None:
    """Run Repath-Lake-style AC frequency sweep returning Bode magnitude (dB), phase & -3dB cutoff."""
    b = Budgets()
    circuit = bounded_read_json(circuit_json, b.max_bytes, operation="sim_ac")
    emit_json(solve_ac_bode(circuit, probe_node=probe_node, f_start_hz=f_start, f_stop_hz=f_stop, points_per_decade=ppd, budgets=b), output)


@cli.command("sim-transient")
@click.argument("circuit_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--probe", "probe_node", default="vout", show_default=True)
@click.option("--t-stop", type=float, default=0.002, show_default=True)
@click.option("--steps", type=int, default=200, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sim_transient(circuit_json: Path, probe_node: str, t_stop: float, steps: int, output: Path | None) -> None:
    """Run OpenBench/CRUMB-style time-domain oscilloscope transient simulation (Backward Euler MNA)."""
    b = Budgets()
    circuit = bounded_read_json(circuit_json, b.max_bytes, operation="sim_transient")
    emit_json(simulate_transient(circuit, probe_node=probe_node, t_stop_s=t_stop, steps=steps, budgets=b), output)


@cli.command("em-physics")
@click.argument("model", type=click.Choice(["faraday_induction", "transformer", "induction_motor"]))
@click.option("--params", "params_json", required=True, help="JSON object of model parameters.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_em_physics(model: str, params_json: str, output: Path | None) -> None:
    """Run Curvo Studio / LabXchange-style Faraday induction, transformer, or induction motor calculations."""
    emit_json(simulate_em_physics(model, json.loads(params_json)), output)


@cli.command("export-spice")
@click.argument("circuit_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_export_spice(circuit_json: Path, output: Path | None) -> None:
    """Export standard SPICE .cir netlist from circuit JSON."""
    b = Budgets()
    circuit = bounded_read_json(circuit_json, b.max_bytes, operation="export_spice")
    cir = export_spice_netlist(circuit, budgets=b)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(cir, encoding="utf-8")
    else:
        click.echo(cir)


@cli.command("multiview-sync")
@click.argument("views_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_multiview_sync(views_json: Path, output: Path | None) -> None:
    """Verify breadboard, schematic & PCB net synchronization (DesignElectronics check)."""
    b = Budgets()
    views = bounded_read_json(views_json, b.max_bytes, operation="multiview_sync")
    emit_json(validate_multiview_sync(views), output)


@cli.command("bom-dfm")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bom_dfm(spec_json: Path, output: Path | None) -> None:
    """Run JLCPCB DFM design-rule audit, BOM cost/stock risk & parametric 3D enclosure sizing."""
    b = Budgets()
    spec = bounded_read_json(spec_json, b.max_bytes, operation="bom_dfm")
    emit_json(audit_bom_and_dfm(spec), output)


@cli.command("inspect-bundle")
@click.argument("bundle_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--kind", default=None)
@guarded
def cmd_inspect_bundle(bundle_json: Path, kind: str | None) -> None:
    """Verify elecb:<sha256> bundle and nested ev:<sha256> envelope checksums."""
    b = Budgets()
    bnd = bounded_read_json(bundle_json, b.max_bytes, operation="inspect_bundle")
    emit_json(inspect_elec_bundle(bnd, kind=kind))


@cli.command("kg-export")
@click.argument("bundle_or_env_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_or_env_json: Path, output: Path | None) -> None:
    """Export elec_core.kg_triples/1 from a bundle or envelope."""
    b = Budgets()
    payload = bounded_read_json(bundle_or_env_json, b.max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(payload), output)


@cli.command("run-pipeline")
@click.argument("manifest_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--html", "html_out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--detail", type=click.Choice(["summary", "complete"]), default="complete", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest_json: Path, html_out: Path | None, detail: str, output: Path | None) -> None:
    """Run end-to-end passive electronics pipeline -> bundle/2 & kg_triples/1."""
    report = run_electronics_pipeline(manifest_json, html_out=html_out, budgets=Budgets())
    delivered = deliver_budgeted_result(report, detail=detail)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    emit_json(delivered, None)


@cli.command("device-tools")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_device_tools(output: Path | None) -> None:
    """List USB/Serial and Wi-Fi agent protocols and tools (pyserial, esptool, mpremote, mDNS, MQTT, REST, SSH)."""
    emit_json(list_agent_device_tools(), output)


@cli.command("usb-scan")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_usb_scan(output: Path | None) -> None:
    """Discover connected USB-Serial/COM/PnP microcontrollers (ESP32, Pico, Arduino, FTDI, ST-Link)."""
    emit_json(scan_host_usb_devices(), output)


@cli.command("serial-io")
@click.argument("port")
@click.option("--baud", "baudrate", type=int, default=115200, show_default=True)
@click.option("--write", "write_data", default="", help="Line/command to transmit (requires --confirm).")
@click.option("--lines", "read_lines", type=int, default=10, show_default=True)
@click.option("--timeout", "timeout_s", type=float, default=2.0, show_default=True)
@click.option("--confirm", is_flag=True, default=False, help="Required to transmit bytes over UART TX.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_serial_io(port: str, baudrate: int, write_data: str, read_lines: int, timeout_s: float, confirm: bool, output: Path | None) -> None:
    """Read UART telemetry lines or send a confirm-gated TX line over USB serial."""
    emit_json(serial_transact(port, baudrate=baudrate, write_data=write_data, read_lines=read_lines, timeout_s=timeout_s, confirm=confirm), output)


@cli.command("esp-info")
@click.argument("port")
@click.option("--action", type=click.Choice(["chip_id", "flash_id", "read_mac"]), default="chip_id", show_default=True)
@click.option("--baud", type=int, default=115200, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_esp_info(port: str, action: str, baud: int, output: Path | None) -> None:
    """Read-only Espressif ESP32/ESP8266 ROM bootloader inspection via esptool."""
    emit_json(run_esptool_action(port, action=action, baud=baud), output)


@cli.command("mpremote-run")
@click.argument("action", type=click.Choice(["devs", "ls", "cat", "exec", "reset"]))
@click.option("--target", default="auto", show_default=True, help="COM port or 'auto'.")
@click.option("--expr", "expr_or_path", default="", help="Remote path (ls/cat) or MicroPython snippet (exec).")
@click.option("--confirm", is_flag=True, default=False, help="Required for mutating exec/reset.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_mpremote_run(action: str, target: str, expr_or_path: str, confirm: bool, output: Path | None) -> None:
    """Inspect or run commands on MicroPython USB boards (ESP32, Pico) via mpremote."""
    emit_json(run_mpremote_action(action=action, target=target, expr_or_path=expr_or_path, confirm=confirm), output)


@cli.command("wifi-scan")
@click.option("--timeout", "timeout_s", type=float, default=1.2, show_default=True)
@click.option("--probe-host", "probe_hosts", multiple=True, help="Explicit IP/hostname to probe on common IoT ports.")
@click.option("--arp/--no-arp", default=True, show_default=True, help="Include local OS ARP neighbors in TCP port probing.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_wifi_scan(timeout_s: float, probe_hosts: tuple[str, ...], arp: bool, output: Path | None) -> None:
    """Discover Wi-Fi/LAN IoT devices via pure-stdlib mDNS, SSDP & TCP service probes."""
    hosts = list(probe_hosts)
    if arp:
        for ip in discover_lan_neighbors():
            if ip not in hosts:
                hosts.append(ip)
    emit_json(discover_wifi_devices(timeout_s=timeout_s, probe_hosts=hosts), output)


@cli.command("bt-scan")
@click.option("--timeout", "timeout_s", type=float, default=3.5, show_default=True, help="BLE advertisement scan duration in seconds.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bt_scan(timeout_s: float, output: Path | None) -> None:
    """Scan nearby Bluetooth LE advertisements (bleak) & paired Classic/SPP COM devices."""
    emit_json(scan_bluetooth_devices(timeout_s=timeout_s), output)


@cli.command("bt-gatt")
@click.argument("address")
@click.option("--read-chars", is_flag=True, default=False, help="Read all readable GATT characteristic values.")
@click.option("--timeout", "timeout_s", type=float, default=8.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bt_gatt(address: str, read_chars: bool, timeout_s: float, output: Path | None) -> None:
    """Inspect BLE GATT services & characteristics (optionally dumping all readable values)."""
    emit_json(ble_gatt_inspect(address, timeout_s=timeout_s, read_chars=read_chars), output)


@cli.command("bt-char")
@click.argument("address")
@click.argument("char_uuid")
@click.option("--write-utf8", default="", help="UTF-8 string payload to write (requires --confirm).")
@click.option("--write-hex", default="", help="Hex payload to write (requires --confirm).")
@click.option("--timeout", "timeout_s", type=float, default=8.0, show_default=True)
@click.option("--confirm", is_flag=True, default=False, help="Required before writing to a BLE GATT characteristic.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bt_char(address: str, char_uuid: str, write_utf8: str, write_hex: str, timeout_s: float, confirm: bool, output: Path | None) -> None:
    """Read or confirm-gated write a single BLE GATT characteristic."""
    is_write = bool(write_utf8 or write_hex.strip())
    emit_json(
        ble_char_io(address, char_uuid, value_utf8=write_utf8, value_hex=write_hex, write=is_write, timeout_s=timeout_s, confirm=confirm),
        output,
    )


@cli.command("bt-rfcomm")
@click.argument("address")
@click.option("--channel", type=int, default=1, show_default=True)
@click.option("--send", "send_data", default="", help="Optional UTF-8 bytes to transmit (requires --confirm).")
@click.option("--listen-s", type=float, default=1.5, show_default=True)
@click.option("--confirm", is_flag=True, default=False, help="Required to transmit data over Classic RFCOMM.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bt_rfcomm(address: str, channel: int, send_data: str, listen_s: float, confirm: bool, output: Path | None) -> None:
    """Connect to a Classic Bluetooth SPP / RFCOMM channel (listen-only by default)."""
    emit_json(bt_rfcomm_interact(address, channel=channel, send_data=send_data, listen_s=listen_s, confirm=confirm), output)


@cli.command("device-map")
@click.option("--timeout", "timeout_s", type=float, default=1.2, show_default=True)
@click.option("--probe-host", "probe_hosts", multiple=True, help="Explicit IP/hostname to include in Wi-Fi probing.")
@click.option("--arp/--no-arp", default=True, show_default=True)
@click.option("--bt/--no-bt", "include_bt", default=True, show_default=True, help="Include Bluetooth LE & paired Classic/SPP devices.")
@click.option("--demo", is_flag=True, default=False, help="Render sample multi-device USB/Bluetooth/Wi-Fi lab topology.")
@click.option("--svg", "svg_out", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write standalone dark-mode SVG topology diagram.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_device_map(timeout_s: float, probe_hosts: tuple[str, ...], arp: bool, include_bt: bool, demo: bool, svg_out: Path | None, output: Path | None) -> None:
    """Build navigable USB + Bluetooth + Wi-Fi device topology graph and optional SVG map."""
    if demo:
        nmap = build_device_network_map(demo=True)
    else:
        usb_env = scan_host_usb_devices()
        bt_env = scan_bluetooth_devices(timeout_s=max(1.0, min(timeout_s, 3.0))) if include_bt else None
        hosts = list(probe_hosts)
        if arp:
            for ip in discover_lan_neighbors():
                if ip not in hosts:
                    hosts.append(ip)
        wifi_env = discover_wifi_devices(timeout_s=timeout_s, probe_hosts=hosts)
        nmap = build_device_network_map(usb_envelope=usb_env, wifi_envelope=wifi_env, bt_envelope=bt_env)
    if svg_out is not None:
        svg_out.parent.mkdir(parents=True, exist_ok=True)
        svg_out.write_text(render_network_map_svg(nmap), encoding="utf-8")
    emit_json(nmap, output)


@cli.command("mqtt-sub")
@click.argument("host")
@click.argument("topic")
@click.option("--port", type=int, default=1883, show_default=True)
@click.option("--timeout", "timeout_s", type=float, default=2.0, show_default=True)
@click.option("--max-messages", type=int, default=10, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_mqtt_sub(host: str, topic: str, port: int, timeout_s: float, max_messages: int, output: Path | None) -> None:
    """Subscribe read-only to an MQTT v3.1.1 broker topic."""
    emit_json(mqtt_interact(host, port=port, action="subscribe", topic=topic, timeout_s=timeout_s, max_messages=max_messages), output)


@cli.command("mqtt-pub")
@click.argument("host")
@click.argument("topic")
@click.argument("payload")
@click.option("--port", type=int, default=1883, show_default=True)
@click.option("--retain", is_flag=True, default=False)
@click.option("--confirm", is_flag=True, default=False, help="Required to publish state-mutating MQTT payloads.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_mqtt_pub(host: str, topic: str, payload: str, port: int, retain: bool, confirm: bool, output: Path | None) -> None:
    """Publish a confirm-gated MQTT v3.1.1 message to an IoT broker."""
    emit_json(mqtt_interact(host, port=port, action="publish", topic=topic, payload=payload, retain=retain, confirm=confirm), output)


@cli.command("smart-device")
@click.argument("base_url")
@click.option("--adapter", type=click.Choice(["auto", "home_assistant", "wled", "shelly", "tasmota", "moonraker", "generic"]), default="auto", show_default=True)
@click.option("--endpoint", default="", help="Optional REST path override (e.g., /api/states or /json/state).")
@click.option("--method", default="GET", show_default=True)
@click.option("--payload", default=None, help="Optional JSON body for POST calls.")
@click.option("--token", "bearer_token", default=None, help="Optional Bearer token (redacted from reports).")
@click.option("--confirm", is_flag=True, default=False, help="Required for state-mutating POST/command calls.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_smart_device(base_url: str, adapter: str, endpoint: str, method: str, payload: str | None, bearer_token: str | None, confirm: bool, output: Path | None) -> None:
    """Inspect or actuate WLED, Shelly, Tasmota, Home Assistant & Klipper Moonraker REST endpoints."""
    body = json.loads(payload) if payload else None
    emit_json(smart_device_call(base_url, adapter=adapter, endpoint=endpoint, method=method, payload=body, bearer_token=bearer_token, confirm=confirm), output)


@cli.command("webrepl")
@click.argument("host")
@click.option("--port", type=int, default=8266, show_default=True)
@click.option("--password", default="", help="WebREPL password.")
@click.option("--cmd", "command", default="import sys; print(sys.platform, sys.implementation)", show_default=True)
@click.option("--confirm", is_flag=True, default=False, help="Required to execute statements on WebREPL.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_webrepl(host: str, port: int, password: str, command: str, confirm: bool, output: Path | None) -> None:
    """Execute MicroPython WebREPL commands over Wi-Fi WebSocket (:8266)."""
    emit_json(webrepl_exec(host, port=port, password=password, command=command, confirm=confirm), output)


@cli.command("rpi-exec")
@click.argument("target")
@click.option("--preset", type=click.Choice(["sysinfo", "vcgencmd", "usb", "i2c", "gpio", "services"]), default="sysinfo", show_default=True)
@click.option("--cmd", "custom_command", default="", help="Custom shell command (requires --confirm).")
@click.option("--port", type=int, default=22, show_default=True)
@click.option("--confirm", is_flag=True, default=False, help="Required for custom non-preset commands.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_rpi_exec(target: str, preset: str, custom_command: str, port: int, confirm: bool, output: Path | None) -> None:
    """Query Raspberry Pi telemetry presets or run confirm-gated SSH commands."""
    emit_json(run_rpi_ssh(target, preset=preset, custom_command=custom_command, port=port, confirm=confirm), output)


@cli.command("snapshot")
@click.option("--out-dir", type=click.Path(file_okay=False, path_type=Path), default=None, help="Directory to write snapshot_manifest.json and sections.")
@click.option("--label", default="elec-lab-snapshot", show_default=True)
@click.option("--demo", is_flag=True, default=False)
@click.option("--smart-url", default="", help="Include Smart Device REST config/state backup.")
@click.option("--smart-adapter", default="auto", show_default=True)
@click.option("--token", "bearer_token", default=None)
@click.option("--mqtt-host", default="", help="Include MQTT topic capture snapshot.")
@click.option("--mqtt-port", type=int, default=1883, show_default=True)
@click.option("--mqtt-topic", default="#", show_default=True)
@click.option("--rpi-target", default="", help="Include Raspberry Pi SSH system dump (user@host).")
@click.option("--bt-address", default="", help="Include full BLE GATT characteristic dump for this Bluetooth MAC.")
@click.option("--bt-timeout", type=float, default=3.0, show_default=True)
@click.option("--probe-host", "probe_hosts", multiple=True)
@click.option("--arp/--no-arp", default=True, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_snapshot(
    out_dir: Path | None,
    label: str,
    demo: bool,
    smart_url: str,
    smart_adapter: str,
    bearer_token: str | None,
    mqtt_host: str,
    mqtt_port: int,
    mqtt_topic: str,
    rpi_target: str,
    bt_address: str,
    bt_timeout: float,
    probe_hosts: tuple[str, ...],
    arp: bool,
    output: Path | None,
) -> None:
    """Capture a sealed hardware/network snapshot across USB, Bluetooth, Wi-Fi, Topology Map, Smart Home & Raspberry Pi."""
    res = capture_device_snapshot(
        out_dir=out_dir,
        label=label,
        demo=demo,
        smart_url=smart_url,
        smart_adapter=smart_adapter,
        bearer_token=bearer_token,
        mqtt_host=mqtt_host,
        mqtt_port=mqtt_port,
        mqtt_topic=mqtt_topic,
        rpi_target=rpi_target,
        bt_address=bt_address,
        bt_timeout_s=bt_timeout,
        probe_hosts=probe_hosts,
        auto_arp=arp,
    )
    emit_json(res, output)


@cli.command("dump-firmware")
@click.option("--port", default="", help="Serial COM/TTY port for live ESP32/ESP8266 flash read.")
@click.option("--offset", default="0x0", show_default=True, help="Flash read start offset (hex or int).")
@click.option("--size", default="0x10000", show_default=True, help="Bytes to read (max 16MiB).")
@click.option("--baud", type=int, default=115200, show_default=True)
@click.option("--out", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Output .bin path.")
@click.option("--inspect-file", "inspect_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Inspect an existing .bin dump offline.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_dump_firmware(port: str, offset: str, size: str, baud: int, out_path: Path | None, inspect_file: Path | None, output: Path | None) -> None:
    """Extract read-only ESP32/8266 flash dump via esptool or inspect an existing .bin (0xE9 headers, 0xAA50 partitions, SHA-256)."""
    if inspect_file is not None:
        emit_json(inspect_firmware_image(inspect_file, base_offset=int(offset, 0)), output)
        return
    if not port.strip():
        raise TargetFailure("selection", "Specify either --port <COM/TTY> or --inspect-file <FILE.bin>", operation="dump_firmware")
    emit_json(extract_firmware_dump(port, out_path=out_path, offset=int(offset, 0), size=int(size, 0), baud=baud), output)


@cli.command("dump-system")
@click.option("--rpi-target", default="", help="Raspberry Pi / Linux SSH user@host for multi-section system dump.")
@click.option("--mpremote-target", default="", help="MicroPython board target ('auto' or COM port) for FS extraction.")
@click.option("--bt-address", default="", help="Bluetooth LE MAC address for full GATT service & characteristic dump.")
@click.option("--smart-url", default="", help="Smart Home / WLED / Shelly / Tasmota / HA base URL for config backup.")
@click.option("--adapter", default="auto", show_default=True)
@click.option("--token", "bearer_token", default=None)
@click.option("--serial-port", default="", help="Capture bounded UART telemetry dump from COM/TTY.")
@click.option("--baud", type=int, default=115200, show_default=True)
@click.option("--lines", type=int, default=100, show_default=True)
@click.option("--write-query", default="", help="Optional query string sent before reading UART (requires --confirm).")
@click.option("--confirm", is_flag=True, default=False)
@click.option("--out-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_dump_system(
    rpi_target: str,
    mpremote_target: str,
    bt_address: str,
    smart_url: str,
    adapter: str,
    bearer_token: str | None,
    serial_port: str,
    baud: int,
    lines: int,
    write_query: str,
    confirm: bool,
    out_dir: Path | None,
    output: Path | None,
) -> None:
    """Extract read-only Raspberry Pi system dump, MicroPython FS, BLE GATT dump, Smart Home backup, or UART capture."""
    sections: dict[str, Any] = {}
    if rpi_target.strip():
        sections["rpi_system_dump"] = extract_rpi_system_dump(rpi_target.strip(), out_dir=out_dir)
    if mpremote_target.strip():
        sections["mpremote_fs_dump"] = extract_mpremote_fs_dump(target=mpremote_target.strip(), out_dir=out_dir)
    if bt_address.strip():
        sections["ble_gatt_dump"] = ble_gatt_inspect(bt_address.strip(), read_chars=True)
    if smart_url.strip():
        sections["smart_device_dump"] = extract_smart_device_dump(smart_url.strip(), adapter=adapter, bearer_token=bearer_token)
    if serial_port.strip():
        serial_out = (out_dir / "serial_capture.txt") if out_dir is not None else None
        sections["serial_dump"] = extract_serial_dump(serial_port.strip(), out_path=serial_out, baudrate=baud, read_lines=lines, write_query=write_query, confirm=confirm)
    if not sections:
        raise TargetFailure("selection", "Specify at least one target (--rpi-target, --mpremote-target, --bt-address, --smart-url, or --serial-port)", operation="dump_system")
    if len(sections) == 1 and out_dir is None:
        emit_json(next(iter(sections.values())), output)
    else:
        emit_json(pack_device_snapshot(sections, label="system-dump", out_dir=out_dir), output)


@cli.command("dashboard")
@click.option("--host", default="127.0.0.1", show_default=True, help="Loopback bind address.")
@click.option("--port", type=int, default=8766, show_default=True, help="Local TCP port.")
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open UI automatically in default browser.")
@guarded
def cmd_dashboard(host: str, port: int, open_browser: bool) -> None:
    """Launch interactive localhost Electronics Workbench & Device Control browser UI."""
    serve_dashboard(_HARNESS_ROOT, host=host, port=port, open_browser=open_browser, host_runner=build_live_dashboard_host_runner())


if __name__ == "__main__":
    cli()
