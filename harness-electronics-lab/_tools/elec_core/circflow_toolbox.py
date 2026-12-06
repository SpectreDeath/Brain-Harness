"""Layer 1: Circflow-inspired electronics toolbox — SMD/EIA-96 decoder, logic levels, MOSFET gate drive, ICs & calculators."""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import TargetFailure

# Official 96-value EIA-96 base table (codes 01..96 -> E96 1% significant digits)
EIA96_BASE: dict[int, int] = {
    1: 100, 2: 102, 3: 105, 4: 107, 5: 110, 6: 113, 7: 115, 8: 118, 9: 121, 10: 124,
    11: 127, 12: 130, 13: 133, 14: 137, 15: 140, 16: 143, 17: 147, 18: 150, 19: 154, 20: 158,
    21: 162, 22: 165, 23: 169, 24: 174, 25: 178, 26: 182, 27: 187, 28: 191, 29: 196, 30: 200,
    31: 205, 32: 210, 33: 215, 34: 221, 35: 226, 36: 232, 37: 237, 38: 243, 39: 249, 40: 255,
    41: 261, 42: 267, 43: 274, 44: 280, 45: 287, 46: 294, 47: 301, 48: 309, 49: 316, 50: 324,
    51: 332, 52: 340, 53: 348, 54: 357, 55: 365, 56: 374, 57: 383, 58: 392, 59: 402, 60: 412,
    61: 422, 62: 432, 63: 442, 64: 453, 65: 464, 66: 475, 67: 487, 68: 499, 69: 511, 70: 523,
    71: 536, 72: 549, 73: 562, 74: 576, 75: 590, 76: 604, 77: 619, 78: 634, 79: 649, 80: 665,
    81: 681, 82: 698, 83: 715, 84: 732, 85: 750, 86: 768, 87: 787, 88: 806, 89: 825, 90: 845,
    91: 866, 92: 887, 93: 909, 94: 931, 95: 953, 96: 976,
}

EIA96_MULT: dict[str, float] = {
    "Z": 0.001, "Y": 0.01, "R": 0.01, "X": 0.1, "S": 0.1,
    "A": 1.0, "B": 10.0, "H": 10.0, "C": 100.0, "D": 1000.0, "E": 10000.0, "F": 100000.0,
}

_COLOR_DIGIT = {
    "black": 0, "brown": 1, "red": 2, "orange": 3, "yellow": 4,
    "green": 5, "blue": 6, "violet": 7, "purple": 7, "grey": 8, "gray": 8, "white": 9,
}
_COLOR_MULT = {
    **{k: float(10**v) for k, v in _COLOR_DIGIT.items()},
    "gold": 0.1,
    "silver": 0.01,
}
_COLOR_TOL = {
    "brown": 1.0, "red": 2.0, "green": 0.5, "blue": 0.25, "violet": 0.1,
    "grey": 0.05, "gold": 5.0, "silver": 10.0,
}

_E24_BASE = (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1)

LOGIC_FAMILIES: dict[str, dict[str, float]] = {
    "5V_CMOS": {"vcc": 5.0, "voh_min": 4.4, "vol_max": 0.4, "vih_min": 3.5, "vil_max": 1.5, "vmax_in": 5.5},
    "5V_TTL": {"vcc": 5.0, "voh_min": 2.4, "vol_max": 0.4, "vih_min": 2.0, "vil_max": 0.8, "vmax_in": 5.5},
    "3V3_CMOS": {"vcc": 3.3, "voh_min": 2.64, "vol_max": 0.4, "vih_min": 2.31, "vil_max": 0.99, "vmax_in": 3.6},
    "3V3_LVTTL": {"vcc": 3.3, "voh_min": 2.4, "vol_max": 0.4, "vih_min": 2.0, "vil_max": 0.8, "vmax_in": 3.6},
    "2V5_CMOS": {"vcc": 2.5, "voh_min": 2.0, "vol_max": 0.4, "vih_min": 1.7, "vil_max": 0.7, "vmax_in": 2.75},
    "1V8_CMOS": {"vcc": 1.8, "voh_min": 1.35, "vol_max": 0.35, "vih_min": 1.17, "vil_max": 0.63, "vmax_in": 2.0},
}

MOSFET_DB: dict[str, dict[str, Any]] = {
    "IRF540N": {"part": "IRF540N", "package": "TO-220", "vds_max_v": 100.0, "id_max_a": 33.0, "vth_min_v": 2.0, "vth_max_v": 4.0, "vgs_full_v": 10.0, "rdson_ohm": 0.044, "qg_nc": 71.0, "logic_level": False},
    "IRLZ44N": {"part": "IRLZ44N", "package": "TO-220", "vds_max_v": 55.0, "id_max_a": 47.0, "vth_min_v": 1.0, "vth_max_v": 2.0, "vgs_full_v": 5.0, "rdson_ohm": 0.022, "qg_nc": 48.0, "logic_level": True},
    "AO3400A": {"part": "AO3400A", "package": "SOT-23", "vds_max_v": 30.0, "id_max_a": 5.7, "vth_min_v": 0.65, "vth_max_v": 1.45, "vgs_full_v": 2.5, "rdson_ohm": 0.032, "qg_nc": 10.0, "logic_level": True},
    "SI2302": {"part": "SI2302", "package": "SOT-23", "vds_max_v": 20.0, "id_max_a": 2.5, "vth_min_v": 0.45, "vth_max_v": 1.2, "vgs_full_v": 2.5, "rdson_ohm": 0.057, "qg_nc": 6.2, "logic_level": True},
    "BSS138": {"part": "BSS138", "package": "SOT-23", "vds_max_v": 50.0, "id_max_a": 0.22, "vth_min_v": 0.8, "vth_max_v": 1.5, "vgs_full_v": 4.5, "rdson_ohm": 3.5, "qg_nc": 1.4, "logic_level": True},
    "2N7000": {"part": "2N7000", "package": "TO-92", "vds_max_v": 60.0, "id_max_a": 0.2, "vth_min_v": 0.8, "vth_max_v": 3.0, "vgs_full_v": 4.5, "rdson_ohm": 5.0, "qg_nc": 1.5, "logic_level": False},
    "IRF3205": {"part": "IRF3205", "package": "TO-220", "vds_max_v": 55.0, "id_max_a": 110.0, "vth_min_v": 2.0, "vth_max_v": 4.0, "vgs_full_v": 10.0, "rdson_ohm": 0.008, "qg_nc": 146.0, "logic_level": False},
}

COMPONENT_CATALOG: list[dict[str, Any]] = [
    {"part": "IRF540N", "category": "n_mosfet", "v_max": 100.0, "i_max": 33.0, "rdson_ohm": 0.044, "vgs_drive": 10.0, "package": "TO-220", "alternates": ["IRLZ44N", "STP36NF06L"]},
    {"part": "IRLZ44N", "category": "n_mosfet", "v_max": 55.0, "i_max": 47.0, "rdson_ohm": 0.022, "vgs_drive": 5.0, "package": "TO-220", "alternates": ["IRL540N", "STP55NF06L"]},
    {"part": "AO3400A", "category": "n_mosfet", "v_max": 30.0, "i_max": 5.7, "rdson_ohm": 0.032, "vgs_drive": 2.5, "package": "SOT-23", "alternates": ["SI2302", "DMG3414U"]},
    {"part": "AMS1117-3.3", "category": "ldo", "vin_max": 15.0, "vout": 3.3, "i_max": 1.0, "dropout_v": 1.1, "iq_ua": 5000.0, "package": "SOT-223", "alternates": ["AP2112K-3.3", "TLV1117-3.3"]},
    {"part": "AP2112K-3.3", "category": "ldo", "vin_max": 6.0, "vout": 3.3, "i_max": 0.6, "dropout_v": 0.25, "iq_ua": 55.0, "package": "SOT-23-5", "alternates": ["MCP1825S-3302E", "XC6206P332MR"]},
    {"part": "MCP1700-3.3", "category": "ldo", "vin_max": 6.0, "vout": 3.3, "i_max": 0.25, "dropout_v": 0.178, "iq_ua": 1.6, "package": "SOT-23", "alternates": ["HT7333", "TPS7A0233"]},
    {"part": "LM358", "category": "opamp", "vs_min": 3.0, "vs_max": 32.0, "gbw_mhz": 1.0, "rail_to_rail": False, "channels": 2, "package": "SOIC-8", "alternates": ["MCP6002", "LMV358"]},
    {"part": "MCP6002", "category": "opamp", "vs_min": 1.8, "vs_max": 6.0, "gbw_mhz": 1.0, "rail_to_rail": True, "channels": 2, "package": "SOIC-8", "alternates": ["TLV2372", "OPA2340"]},
    {"part": "ATMEGA328P", "category": "mcu", "vcc_min": 1.8, "vcc_max": 5.5, "arch": "AVR-8", "flash_kb": 32, "gpio_max_ma": 20.0, "alternates": ["ESP32-S3", "RP2040"]},
    {"part": "ESP32-S3", "category": "mcu", "vcc_min": 3.0, "vcc_max": 3.6, "arch": "Xtensa-LX7", "flash_kb": 8192, "gpio_max_ma": 12.0, "alternates": ["RP2040", "STM32F411"]},
    {"part": "RP2040", "category": "mcu", "vcc_min": 1.8, "vcc_max": 3.3, "arch": "ARM-M0+", "flash_kb": 2048, "gpio_max_ma": 12.0, "alternates": ["ESP32-S3", "STM32G031"]},
    {"part": "BSS138", "category": "level_shifter", "channels": 1, "bidirectional": True, "speed_mhz": 2.0, "package": "SOT-23", "alternates": ["TXS0108E", "PCA9306"]},
    {"part": "TXU0104", "category": "level_shifter", "channels": 4, "bidirectional": False, "speed_mhz": 100.0, "package": "TSSOP-14", "alternates": ["SN74AXC4T774", "74LVC245"]},
]


def _format_ohms(ohms: float) -> str:
    if ohms >= 1_000_000:
        return f"{ohms / 1_000_000:.4g} MΩ"
    if ohms >= 1_000:
        return f"{ohms / 1_000:.4g} kΩ"
    return f"{ohms:.4g} Ω"


def _format_farads_from_pf(pf: float) -> str:
    if pf >= 1_000_000:
        return f"{pf / 1_000_000:.4g} µF"
    if pf >= 1_000:
        return f"{pf / 1_000:.4g} nF"
    return f"{pf:.4g} pF"


def nearest_e24(ohms: float) -> float:
    if ohms <= 0:
        return 1.0
    exp = math.floor(math.log10(ohms))
    mant = ohms / (10**exp)
    best = min(_E24_BASE, key=lambda v: abs(v - mant))
    return round(best * (10**exp), 6)


def decode_smd_code(code: str, *, kind: str = "auto") -> dict[str, Any]:
    """Decode 3-digit, 4-digit, R/K/M, EIA-96 resistor codes or 3-digit pF capacitor codes."""
    raw = str(code or "").strip().upper()
    if not raw or len(raw) > 8:
        raise TargetFailure("selection", f"Invalid SMD marking {code!r}", operation="decode_smd_code")

    eff_kind = kind.strip().lower()
    result: dict[str, Any]
    if eff_kind == "capacitor":
        if re.fullmatch(r"\d{3}", raw):
            sig = int(raw[:2])
            mult = 10 ** int(raw[2])
            pf = sig * mult
            result = {"code": raw, "component": "capacitor", "scheme": "3-digit_pF", "capacitance_pf": pf, "capacitance_nf": pf / 1_000.0, "formatted": _format_farads_from_pf(pf)}
        else:
            raise TargetFailure("selection", f"Unrecognized SMD capacitor code {raw!r}; expected 3 digits like '104'", operation="decode_smd_code")
    elif re.fullmatch(r"\d{2}[A-Z]", raw):
        base_idx = int(raw[:2])
        mult_ch = raw[2]
        if base_idx not in EIA96_BASE or mult_ch not in EIA96_MULT:
            raise TargetFailure("selection", f"Invalid EIA-96 code {raw!r}", operation="decode_smd_code")
        ohms = EIA96_BASE[base_idx] * EIA96_MULT[mult_ch]
        result = {"code": raw, "component": "resistor", "scheme": "EIA-96_1pct", "ohms": ohms, "tolerance_pct": 1.0, "formatted": _format_ohms(ohms)}
    elif re.fullmatch(r"\d*[RKM]\d+", raw):
        match = re.fullmatch(r"(\d*)([RKM])(\d+)", raw)
        assert match is not None
        scale = {"R": 1.0, "K": 1_000.0, "M": 1_000_000.0}[match.group(2)]
        num = float(f"{match.group(1) or '0'}.{match.group(3)}")
        ohms = num * scale
        result = {"code": raw, "component": "resistor", "scheme": "RKM_decimal", "ohms": ohms, "formatted": _format_ohms(ohms)}
    elif re.fullmatch(r"\d{3}", raw):
        ohms = float(int(raw[:2]) * (10 ** int(raw[2])))
        result = {"code": raw, "component": "resistor", "scheme": "3-digit_5pct", "ohms": ohms, "tolerance_pct": 5.0, "formatted": _format_ohms(ohms)}
    elif re.fullmatch(r"\d{4}", raw):
        ohms = float(int(raw[:3]) * (10 ** int(raw[3])))
        result = {"code": raw, "component": "resistor", "scheme": "4-digit_1pct", "ohms": ohms, "tolerance_pct": 1.0, "formatted": _format_ohms(ohms)}
    else:
        raise TargetFailure("selection", f"Unrecognized SMD marking {raw!r}", operation="decode_smd_code")

    return make_envelope(
        target_path=raw,
        detected_kind="elec_smd_decode",
        facets={"smd_decode": make_facet("smd_decode", result, coverage=CoverageDeclaration.complete("toolbox"), item_count=1)},
        signatures=[make_signature("circflow_toolbox", result["scheme"], {"code": raw})],
        source_mode="analytical",
    )


def decode_color_bands(bands: Sequence[str]) -> dict[str, Any]:
    """Decode 4-band or 5-band axial resistor color codes."""
    clean = [str(b).strip().lower() for b in bands if str(b).strip()]
    if len(clean) not in (4, 5):
        raise TargetFailure("selection", f"Expected 4 or 5 color bands, got {len(clean)}", operation="decode_color_bands")
    digits = clean[:2] if len(clean) == 4 else clean[:3]
    mult_c = clean[-2]
    tol_c = clean[-1]
    try:
        base_val = int("".join(str(_COLOR_DIGIT[d]) for d in digits))
        ohms = base_val * _COLOR_MULT[mult_c]
        tol = _COLOR_TOL[tol_c]
    except KeyError as exc:
        raise TargetFailure("selection", f"Unknown resistor color band {exc}", operation="decode_color_bands") from exc

    data = {"bands": clean, "ohms": ohms, "tolerance_pct": tol, "formatted": f"{_format_ohms(ohms)} ±{tol:g}%"}
    return make_envelope(
        target_path="-".join(clean),
        detected_kind="elec_color_bands",
        facets={"resistor_bands": make_facet("resistor_bands", data, coverage=CoverageDeclaration.complete("toolbox"), item_count=1)},
        signatures=[make_signature("circflow_toolbox", "resistor_color_bands", {"bands": len(clean)})],
        source_mode="analytical",
    )


def check_logic_levels(driver_family: str, receiver_family: str, *, bus: str = "gpio") -> dict[str, Any]:
    """Verify digital logic-level voltage compatibility and suggest level shifters."""
    drv_key = driver_family.strip().upper()
    rcv_key = receiver_family.strip().upper()
    bus_clean = bus.strip().lower() or "gpio"
    if drv_key not in LOGIC_FAMILIES or rcv_key not in LOGIC_FAMILIES:
        raise TargetFailure("selection", f"Unknown logic family; expected one of {sorted(LOGIC_FAMILIES)}", operation="check_logic_levels")

    drv = LOGIC_FAMILIES[drv_key]
    rcv = LOGIC_FAMILIES[rcv_key]
    nmh = round(drv["voh_min"] - rcv["vih_min"], 3)
    nml = round(rcv["vil_max"] - drv["vol_max"], 3)
    overvoltage = drv["vcc"] > rcv["vmax_in"]
    compatible = (nmh >= 0.0) and (nml >= 0.0) and (not overvoltage)

    issues: list[str] = []
    if overvoltage:
        issues.append(f"Overvoltage risk: {drv_key} ({drv['vcc']}V) exceeds {rcv_key} Vmax_in ({rcv['vmax_in']}V).")
    if nmh < 0:
        issues.append(f"HIGH-threshold failure: driver VOH_min ({drv['voh_min']}V) < receiver VIH_min ({rcv['vih_min']}V).")
    if nml < 0:
        issues.append(f"LOW-threshold failure: driver VOL_max ({drv['vol_max']}V) > receiver VIL_max ({rcv['vil_max']}V).")

    if compatible:
        rec = "Direct connection valid (add optional 100-330Ω series damping resistor on fast edges)."
    elif bus_clean in {"i2c", "1wire", "smbus"}:
        rec = "Use bidirectional open-drain MOSFET shifter (e.g., BSS138 + 4.7kΩ/10kΩ pull-ups per side) or PCA9306."
    elif overvoltage and bus_clean in {"uart_rx", "gpio"}:
        rec = "Use voltage divider (e.g., 1.8kΩ + 3.3kΩ for 5V->3.3V unidirectional) or TXU0104 / SN74LVC1T45."
    else:
        rec = "Use push-pull CMOS direction-controlled level translator (TXU0104 or SN74AXC4T774)."

    data = {
        "driver": drv_key,
        "receiver": rcv_key,
        "bus": bus_clean,
        "compatible": compatible,
        "overvoltage_risk": overvoltage,
        "nmh_v": nmh,
        "nml_v": nml,
        "issues": issues,
        "recommendation": rec,
    }
    return make_envelope(
        target_path=f"{drv_key}->{rcv_key}",
        detected_kind="elec_logic_levels",
        facets={"logic_compatibility": make_facet("logic_compatibility", data, coverage=CoverageDeclaration.complete("toolbox"), item_count=1)},
        signatures=[make_signature("circflow_toolbox", "logic_level_check", {"compatible": compatible})],
        source_mode="analytical",
    )


def check_mosfet_gate_drive(
    mosfet_name_or_spec: str | dict[str, Any],
    *,
    v_drive: float,
    i_load_a: float,
    f_sw_hz: float = 0.0,
    r_gate_ohm: float = 100.0,
) -> dict[str, Any]:
    """Check whether V_drive fully enhances an N-channel MOSFET outside the linear ohmic region."""
    if isinstance(mosfet_name_or_spec, str):
        key = mosfet_name_or_spec.strip().upper()
        if key not in MOSFET_DB:
            raise TargetFailure("selection", f"Unknown MOSFET {key!r}; known parts: {sorted(MOSFET_DB)}", operation="check_mosfet_gate_drive")
        spec = dict(MOSFET_DB[key])
    elif isinstance(mosfet_name_or_spec, dict):
        spec = dict(mosfet_name_or_spec)
    else:
        raise TargetFailure("malformed", "MOSFET spec must be a part name string or dict", operation="check_mosfet_gate_drive")

    if v_drive <= 0 or i_load_a < 0 or f_sw_hz < 0 or r_gate_ohm < 0:
        raise TargetFailure("selection", "Gate drive voltage, load current, frequency, and gate R must be non-negative", operation="check_mosfet_gate_drive")

    part = str(spec.get("part") or "CUSTOM_NFET")
    vth_min = float(spec.get("vth_min_v", 1.0))
    vth_max = float(spec.get("vth_max_v", 2.0))
    vgs_full = float(spec.get("vgs_full_v", 4.5))
    rdson = float(spec.get("rdson_ohm", 0.05))
    id_max = float(spec.get("id_max_a", 5.0))
    qg_c = float(spec.get("qg_nc", 15.0)) * 1e-9

    if v_drive < vth_min:
        region = "cutoff_wont_turn_on"
        safe = False
    elif v_drive < vth_max:
        region = "marginal_threshold_or_ohmic"
        safe = False
    elif v_drive < vgs_full:
        region = "ohmic_linear_thermal_risk"
        safe = False
    else:
        region = "saturated_fully_enhanced"
        safe = i_load_a <= id_max

    overcurrent = i_load_a > id_max
    p_cond_w = round((i_load_a**2) * rdson, 4)
    p_sw_w = round(0.5 * 12.0 * i_load_a * ((qg_c * max(r_gate_ohm, 1.0)) / max(v_drive, 0.5)) * f_sw_hz, 4) if f_sw_hz > 0 else 0.0
    p_gate_w = round(qg_c * v_drive * f_sw_hz, 6) if f_sw_hz > 0 else 0.0

    rec = "Gate drive adequate."
    if not safe:
        if overcurrent:
            rec = f"Load current {i_load_a}A exceeds {part} continuous rating {id_max}A."
        elif v_drive <= 3.6:
            rec = f"{part} requires Vgs >= {vgs_full}V for rated RDS(on); switch to AO3400A/SI2302 for 3.3V GPIO or add a gate driver."
        else:
            rec = f"{part} not fully enhanced at {v_drive}V; select a logic-level MOSFET (e.g., IRLZ44N / AO3400A) or 10-12V gate driver."

    data = {
        "part": part,
        "v_drive_v": v_drive,
        "i_load_a": i_load_a,
        "region": region,
        "safe": safe,
        "vth_max_v": vth_max,
        "vgs_full_v": vgs_full,
        "rdson_ohm": rdson,
        "conduction_loss_w": p_cond_w,
        "switching_loss_est_w": p_sw_w,
        "gate_drive_power_w": p_gate_w,
        "recommendation": rec,
    }
    return make_envelope(
        target_path=part,
        detected_kind="elec_mosfet_gate_drive",
        facets={"mosfet_gate_drive": make_facet("mosfet_gate_drive", data, coverage=CoverageDeclaration.complete("toolbox"), item_count=1)},
        signatures=[make_signature("circflow_toolbox", "mosfet_gate_drive", {"part": part, "safe": safe})],
        source_mode="analytical",
    )


def compare_and_cross_reference(query: str, *, category: str | None = None) -> dict[str, Any]:
    """Compare parameters and surface drop-in / functional alternates for components."""
    q = str(query or "").strip().lower()
    cat = (category or "").strip().lower()
    matches = [
        row
        for row in COMPONENT_CATALOG
        if (not cat or row["category"] == cat)
        and (not q or q in row["part"].lower() or q in row["category"].lower() or any(q in a.lower() for a in row["alternates"]))
    ]
    if not matches and cat:
        matches = [row for row in COMPONENT_CATALOG if row["category"] == cat]
    if not matches:
        raise TargetFailure("selection", f"No catalog matches for query={query!r}, category={category!r}", operation="compare_and_cross_reference")

    data = {"query": query, "category": category, "match_count": len(matches), "components": matches}
    return make_envelope(
        target_path=query or (category or "catalog"),
        detected_kind="elec_cross_reference",
        facets={"cross_reference": make_facet("cross_reference", data, coverage=CoverageDeclaration.complete("toolbox"), item_count=len(matches))},
        signatures=[make_signature("circflow_toolbox", "cross_reference", {"matches": len(matches)})],
        source_mode="analytical",
    )


def calc_circuit_tools(calc_kind: str, params: dict[str, Any]) -> dict[str, Any]:
    """Run Circflow-style calculators: led_resistor, voltage_divider, rc_filter, trace_width, timer_555, battery_life."""
    kind = calc_kind.strip().lower()
    if kind == "led_resistor":
        vs = float(params["v_supply"])
        vf = float(params.get("v_forward", 2.0))
        i_ma = float(params.get("i_ma", 10.0))
        if vs <= vf or i_ma <= 0:
            raise TargetFailure("selection", "v_supply must exceed v_forward and i_ma > 0", operation="calc_led_resistor")
        r_exact = (vs - vf) / (i_ma / 1000.0)
        r_e24 = nearest_e24(r_exact)
        p_w = ((vs - vf) ** 2) / r_e24
        res = {"r_exact_ohm": round(r_exact, 2), "r_e24_ohm": r_e24, "actual_ma": round(((vs - vf) / r_e24) * 1000.0, 2), "power_w": round(p_w, 4), "min_pkg_wattage": 0.25 if p_w > 0.1 else 0.125}
    elif kind == "voltage_divider":
        vin = float(params["v_in"])
        r1 = float(params["r1_ohm"])
        r2 = float(params["r2_ohm"])
        r_load = float(params["r_load_ohm"]) if params.get("r_load_ohm") else None
        if r1 <= 0 or r2 <= 0:
            raise TargetFailure("selection", "r1_ohm and r2_ohm must be positive", operation="calc_voltage_divider")
        r2_eff = (r2 * r_load) / (r2 + r_load) if r_load and r_load > 0 else r2
        v_unloaded = vin * r2 / (r1 + r2)
        v_loaded = vin * r2_eff / (r1 + r2_eff)
        res = {"v_out_unloaded": round(v_unloaded, 4), "v_out_loaded": round(v_loaded, 4), "divider_current_ma": round((vin / (r1 + r2_eff)) * 1000.0, 4)}
    elif kind == "rc_filter":
        r_ohm = float(params["r_ohm"])
        c_f = float(params["c_farads"])
        if r_ohm <= 0 or c_f <= 0:
            raise TargetFailure("selection", "r_ohm and c_farads must be positive", operation="calc_rc_filter")
        fc = 1.0 / (2.0 * math.pi * r_ohm * c_f)
        tau = r_ohm * c_f
        res = {"fc_hz": round(fc, 3), "tau_seconds": tau, "tau_ms": round(tau * 1000.0, 4)}
    elif kind == "trace_width":
        # IPC-2221 external layer trace width approximation
        current_a = float(params["current_a"])
        temp_rise_c = float(params.get("temp_rise_c", 10.0))
        oz = float(params.get("copper_oz", 1.0))
        if current_a <= 0 or temp_rise_c <= 0 or oz <= 0:
            raise TargetFailure("selection", "current_a, temp_rise_c, copper_oz must be positive", operation="calc_trace_width")
        k = 0.048  # external IPC-2221 constant
        area_mils2 = (current_a / (k * (temp_rise_c**0.44))) ** (1.0 / 0.725)
        thickness_mils = oz * 1.378
        width_mils = area_mils2 / thickness_mils
        width_mm = width_mils * 0.0254
        res = {"width_mm": round(width_mm, 3), "width_mil": round(width_mils, 2), "area_mil2": round(area_mils2, 2)}
    elif kind == "timer_555":
        r1 = float(params["r1_ohm"])
        r2 = float(params["r2_ohm"])
        c_f = float(params["c_farads"])
        if r1 <= 0 or r2 <= 0 or c_f <= 0:
            raise TargetFailure("selection", "r1, r2, and c_farads must be positive", operation="calc_timer_555")
        freq = 1.44 / ((r1 + 2.0 * r2) * c_f)
        duty = (r1 + r2) / (r1 + 2.0 * r2)
        res = {"freq_hz": round(freq, 4), "duty_cycle_pct": round(duty * 100.0, 2), "period_s": round(1.0 / freq, 6)}
    elif kind == "battery_life":
        cap_mah = float(params["capacity_mah"])
        avg_ma = float(params["avg_load_ma"])
        eff = float(params.get("efficiency", 0.85))
        if cap_mah <= 0 or avg_ma <= 0 or not (0 < eff <= 1.0):
            raise TargetFailure("selection", "Invalid battery_life parameters", operation="calc_battery_life")
        hours = (cap_mah * eff) / avg_ma
        res = {"hours": round(hours, 2), "days": round(hours / 24.0, 2)}
    else:
        raise TargetFailure("selection", f"Unknown calculator {kind!r}", operation="calc_circuit_tools")

    return make_envelope(
        target_path=kind,
        detected_kind="elec_calculator",
        facets={"calculation": make_facet("calculation", {"calc_kind": kind, **res}, coverage=CoverageDeclaration.complete("toolbox"), item_count=1)},
        signatures=[make_signature("circflow_toolbox", kind, {})],
        source_mode="analytical",
    )
