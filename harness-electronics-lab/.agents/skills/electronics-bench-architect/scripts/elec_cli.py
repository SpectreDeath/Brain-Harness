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

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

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
from elec_core.elec_bundle import export_knowledge_graph_triples, inspect_elec_bundle
from elec_core.envelope import deliver_budgeted_result
from elec_core.io_guard import Budgets, bounded_read_json, configure_utf8_streams, emit_json, guarded
from elec_core.pcb_bom_bridge import audit_bom_and_dfm, query_video_resources, validate_multiview_sync
from elec_core.pipeline import run_electronics_pipeline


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


@cli.command("dashboard")
@click.option("--host", default="127.0.0.1", show_default=True, help="Loopback bind address.")
@click.option("--port", type=int, default=8766, show_default=True, help="Local TCP port.")
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open UI automatically in default browser.")
@guarded
def cmd_dashboard(host: str, port: int, open_browser: bool) -> None:
    """Launch interactive localhost Electronics Workbench & Circflow browser UI."""
    serve_dashboard(_HARNESS_ROOT, host=host, port=port, open_browser=open_browser)


if __name__ == "__main__":
    cli()
