"""Tests for _tools/elec_core pure-stdlib modules, AST guards, MNA solvers & Click CLI."""

from __future__ import annotations

import ast
import importlib.util
import json
import math
from pathlib import Path
import sys
from types import ModuleType

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
ELEC_DIR = TOOLS_DIR / "elec_core"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "electronics-bench-architect" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from elec_core import circflow_toolbox, circuit_sim, elec_bundle, pcb_bom_bridge, pipeline  # noqa: E402
from elec_core.io_guard import TargetFailure  # noqa: E402


def _load_cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location("elec_cli_test", SCRIPTS_DIR / "elec_cli.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["elec_cli_test"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_elec_core_ast_purity_and_acyclic_layering() -> None:
    forbidden = {"harness", "requests", "httpx", "aiohttp", "numpy", "scipy", "pandas", "yaml", "subprocess", "ctypes", "pickle"}
    layer_rank = {
        "io_guard": 0,
        "envelope": 0,
        "circflow_toolbox": 1,
        "circuit_sim": 1,
        "device_bridge": 1,
        "pcb_bom_bridge": 2,
        "elec_bundle": 3,
        "pipeline": 4,
        "dashboard": 5,
    }
    for py in sorted(ELEC_DIR.glob("*.py")):
        src = py.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py))
        mod_stem = py.stem
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                raise AssertionError(f"Bare except in {py.name}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                raise AssertionError(f"eval/exec call in {py.name}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden, f"{py.name} imports forbidden {top}"
            if isinstance(node, ast.ImportFrom):
                if node.module and node.module.split(".")[0] in forbidden:
                    raise AssertionError(f"{py.name} imports forbidden {node.module}")
                if node.level == 1 and node.module and mod_stem in layer_rank and node.module in layer_rank:
                    assert layer_rank[node.module] <= layer_rank[mod_stem], f"Layer cycle in {py.name} -> {node.module}"


def test_circflow_smd_logic_mosfet_and_calculators() -> None:
    # 3-digit, 4-digit, RKM, EIA-96, capacitor pF, color bands
    assert circflow_toolbox.decode_smd_code("472")["facets"]["smd_decode"]["data"]["ohms"] == 4700.0
    assert circflow_toolbox.decode_smd_code("01C")["facets"]["smd_decode"]["data"]["ohms"] == 10_000.0
    assert circflow_toolbox.decode_smd_code("4R7")["facets"]["smd_decode"]["data"]["ohms"] == 4.7
    assert circflow_toolbox.decode_smd_code("104", kind="capacitor")["facets"]["smd_decode"]["data"]["capacitance_nf"] == 100.0
    assert circflow_toolbox.decode_color_bands(["brown", "black", "red", "gold"])["facets"]["resistor_bands"]["data"]["ohms"] == 1000.0

    # Logic levels: 5V CMOS driving 3V3 CMOS I2C must warn overvoltage & recommend BSS138
    lvl = circflow_toolbox.check_logic_levels("5V_CMOS", "3V3_CMOS", bus="i2c")["facets"]["logic_compatibility"]["data"]
    assert lvl["compatible"] is False and lvl["overvoltage_risk"] is True
    assert "BSS138" in lvl["recommendation"]

    # Direct 3.3V -> 3.3V valid
    lvl_ok = circflow_toolbox.check_logic_levels("3V3_CMOS", "3V3_CMOS", bus="spi")["facets"]["logic_compatibility"]["data"]
    assert lvl_ok["compatible"] is True

    # MOSFET gate drive: IRF540N on 3.3V/5V GPIO fails; AO3400A passes at 3.3V
    marg_fet = circflow_toolbox.check_mosfet_gate_drive("IRF540N", v_drive=3.3, i_load_a=2.0)["facets"]["mosfet_gate_drive"]["data"]
    assert marg_fet["safe"] is False and marg_fet["region"] == "marginal_threshold_or_ohmic"
    ohmic_fet = circflow_toolbox.check_mosfet_gate_drive("IRF540N", v_drive=5.0, i_load_a=2.0)["facets"]["mosfet_gate_drive"]["data"]
    assert ohmic_fet["safe"] is False and ohmic_fet["region"] == "ohmic_linear_thermal_risk"
    good_fet = circflow_toolbox.check_mosfet_gate_drive("AO3400A", v_drive=3.3, i_load_a=2.0)["facets"]["mosfet_gate_drive"]["data"]
    assert good_fet["safe"] is True and good_fet["region"] == "saturated_fully_enhanced"

    # Cross reference & calculators
    xref = circflow_toolbox.compare_and_cross_reference("AMS1117")["facets"]["cross_reference"]["data"]
    assert xref["match_count"] >= 1
    led_c = circflow_toolbox.calc_circuit_tools("led_resistor", {"v_supply": 5.0, "v_forward": 2.0, "i_ma": 10.0})["facets"]["calculation"]["data"]
    assert led_c["r_e24_ohm"] == 300.0
    rc_c = circflow_toolbox.calc_circuit_tools("rc_filter", {"r_ohm": 1000.0, "c_farads": 1e-7})["facets"]["calculation"]["data"]
    assert math.isclose(rc_c["fc_hz"], 1591.549, rel_tol=1e-3)


def test_circuit_mna_bode_transient_erc_and_physics() -> None:
    rc_circuit = json.loads((HARNESS_ROOT / "fixtures" / "rc_lowpass_circuit.json").read_text(encoding="utf-8"))

    # DC voltage ~ 5V (since RLOAD = 1M vs R1 = 1k -> ~4.995V)
    dc = circuit_sim.solve_dc_mna(rc_circuit)["facets"]["dc_operating_point"]["data"]
    assert math.isclose(dc["node_voltages"]["vout"], 4.995, abs_tol=0.01)

    # AC Bode -3dB cutoff matches theoretical 1 / (2*pi*1k*100nF) = 1591.55 Hz within 5%
    ac = circuit_sim.solve_ac_bode(rc_circuit, probe_node="vout", f_start_hz=10.0, f_stop_hz=1e6, points_per_decade=20)["facets"]["ac_bode"]["data"]
    assert ac["cutoff_3db_hz"] is not None
    assert math.isclose(ac["cutoff_3db_hz"], 1591.55, rel_tol=0.05)

    # Transient RC step at t = tau = 100us reaches ~63.2% of 5V (3.16V)
    tr = circuit_sim.simulate_transient(rc_circuit, probe_node="vout", t_stop_s=0.0005, steps=500)["facets"]["transient_scope"]["data"]
    tau_sample = min(tr["samples"], key=lambda s: abs(s["t_s"] - 1e-4))
    assert math.isclose(tau_sample["v_probe"], 5.0 * (1.0 - math.exp(-1.0)), rel_tol=0.04)

    # ERC catches unprotected LED & voltage domain mismatch
    bad_erc = circuit_sim.audit_schematic_erc(json.loads((HARNESS_ROOT / "fixtures" / "led_mcu_erc_sample.json").read_text(encoding="utf-8")))["facets"]["erc_audit"]["data"]
    rules_hit = {i["rule"] for i in bad_erc["issues"]}
    assert "led_current_limit" in rules_hit and "voltage_domain_mismatch" in rules_hit

    # Missing GND refused cleanly
    with pytest.raises(TargetFailure) as gnd_exc:
        circuit_sim.solve_dc_mna({"components": [{"id": "R1", "type": "R", "n1": "a", "n2": "b", "value": 100}]})
    assert gnd_exc.value.failure_kind == "selection"

    # EM Physics & SPICE export
    motor = circuit_sim.simulate_em_physics("induction_motor", {"freq_hz": 60.0, "poles": 4, "slip": 0.04})["facets"]["em_physics"]["data"]
    assert motor["sync_rpm"] == 1800.0 and motor["rotor_rpm"] == 1728.0
    spice = circuit_sim.export_spice_netlist(rc_circuit)
    assert "R1 vin vout 1000.0" in spice and ".end" in spice


def test_multiview_dfm_resources_pipeline_and_clis(tmp_path: Path) -> None:
    # Video resources directory
    res_all = pcb_bom_bridge.query_video_resources()["facets"]["video_resources"]["data"]
    assert res_all["matched_count"] == 11
    res_free = pcb_bom_bridge.query_video_resources(free_only=True, no_signup_only=True)["facets"]["video_resources"]["data"]
    assert res_free["matched_count"] >= 5

    # Multi-view sync detects pin drift
    mv_good = json.loads((HARNESS_ROOT / "fixtures" / "multiview_sync_sample.json").read_text(encoding="utf-8"))
    assert pcb_bom_bridge.validate_multiview_sync(mv_good)["facets"]["multiview_sync"]["data"]["views_synchronized"] is True
    mv_bad = json.loads(json.dumps(mv_good))
    mv_bad["pcb"]["parts"][0]["pins"]["SDA"] = "WRONG_NET"
    assert pcb_bom_bridge.validate_multiview_sync(mv_bad)["facets"]["multiview_sync"]["data"]["views_synchronized"] is False

    # BOM & DFM check detects trace < 0.127mm
    dfm_spec = json.loads((HARNESS_ROOT / "fixtures" / "bom_dfm_sample.json").read_text(encoding="utf-8"))
    dfm_ok = pcb_bom_bridge.audit_bom_and_dfm(dfm_spec)["facets"]["bom_dfm"]["data"]
    assert dfm_ok["dfm_passed"] is True and dfm_ok["enclosure_spec"]["outer_x_mm"] > dfm_spec["pcb"]["width_mm"]
    dfm_spec["pcb"]["min_trace_mm"] = 0.08
    assert pcb_bom_bridge.audit_bom_and_dfm(dfm_spec)["facets"]["bom_dfm"]["data"]["dfm_passed"] is False

    # End-to-end pipeline + bundle tamper detection + SVG HTML brief
    html_out = tmp_path / "workbench.html"
    report = pipeline.run_electronics_pipeline(HARNESS_ROOT / "fixtures" / "elec_manifest.json", html_out=html_out)
    assert report["case_id"] == "ELEC-DEMO-001"
    assert html_out.is_file() and "<polyline" in html_out.read_text(encoding="utf-8")
    assert elec_bundle.inspect_elec_bundle(report["bundle"])["matched_count"] == report["bundle"]["envelope_count"]

    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["envelopes"][0]["provider"] = "forged"
    with pytest.raises(TargetFailure) as int_exc:
        elec_bundle.inspect_elec_bundle(tampered)
    assert int_exc.value.failure_kind == "integrity"

    # CLI smoke across core commands
    runner = CliRunner()
    cli_mod = _load_cli()
    assert runner.invoke(cli_mod.cli, ["resources", "--free-only"]).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["smd-decode", "01C"]).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["logic-check", "5V_CMOS", "3V3_CMOS", "--bus", "i2c"]).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["mosfet-check", "IRF540N", "--v-drive", "3.3"]).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["calc", "trace_width", "--params", '{"current_a": 2.0}']).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["cross-ref", "AO3400A"]).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["sim-ac", str(HARNESS_ROOT / "fixtures" / "rc_lowpass_circuit.json")]).exit_code == 0
    pipe_res = runner.invoke(cli_mod.cli, ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "elec_manifest.json"), "--detail", "summary"])
    assert pipe_res.exit_code == 0 and json.loads(pipe_res.output)["case_id"] == "ELEC-DEMO-001"
    pipe_full = runner.invoke(cli_mod.cli, ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "elec_manifest.json"), "--detail", "complete"])
    assert pipe_full.exit_code == 0
    pipe_full_json = json.loads(pipe_full.output)
    assert pipe_full_json["delivery_mode"] == "complete" and "bundle" in pipe_full_json and "kg_triples" in pipe_full_json
