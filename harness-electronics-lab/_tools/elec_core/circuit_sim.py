"""Layer 1: Pure-stdlib circuit ERC, DC/AC/Transient MNA solver, EM physics & SPICE export."""

from __future__ import annotations

import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_GND_ALIASES = frozenset({"0", "GND", "VSS"})


def _norm_node(name: Any) -> str:
    clean = str(name or "").strip()
    if clean.upper() in _GND_ALIASES:
        return "GND"
    return clean


def _solve_linear_system(a_mat: list[list[Any]], b_vec: list[Any]) -> list[Any]:
    """Gaussian elimination with partial pivoting supporting both float (DC/Trans) and complex (AC) MNA."""
    n = len(b_vec)
    if n == 0:
        return []
    m = [row[:] + [b_vec[i]] for i, row in enumerate(a_mat)]

    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-15:
            raise TargetFailure("malformed", "Singular or floating circuit matrix; verify GND reference and non-shorted sources", operation="mna_solve")
        if pivot != col:
            m[col], m[pivot] = m[pivot], m[col]
        diag = m[col][col]
        for j in range(col, n + 1):
            m[col][j] = m[col][j] / diag
        for r in range(n):
            if r != col and abs(m[r][col]) > 0:
                factor = m[r][col]
                for j in range(col, n + 1):
                    m[r][j] = m[r][j] - factor * m[col][j]
    return [m[i][n] for i in range(n)]


def _parse_circuit(circuit: dict[str, Any], *, budgets: Budgets) -> tuple[list[str], list[dict[str, Any]]]:
    if not isinstance(circuit, dict):
        raise TargetFailure("malformed", "Circuit must be a JSON object", operation="parse_circuit")
    raw_comps = circuit.get("components")
    if not isinstance(raw_comps, list) or not raw_comps:
        raise TargetFailure("selection", "Circuit requires a non-empty 'components' list", operation="parse_circuit")
    if len(raw_comps) > budgets.max_components:
        raise TargetFailure("truncated", f"Component count {len(raw_comps)} exceeds max_components={budgets.max_components}", operation="parse_circuit")

    nodes_set: set[str] = set()
    comps: list[dict[str, Any]] = []
    for c in raw_comps:
        if not isinstance(c, dict) or not c.get("id") or not c.get("type"):
            raise TargetFailure("malformed", "Every component requires 'id', 'type', 'n1', 'n2'", operation="parse_circuit")
        n1 = _norm_node(c.get("n1"))
        n2 = _norm_node(c.get("n2"))
        if not n1 or not n2:
            raise TargetFailure("selection", f"Component {c['id']} has empty node name", operation="parse_circuit")
        nodes_set.update((n1, n2))
        comps.append({**c, "type": str(c["type"]).upper(), "n1": n1, "n2": n2})

    if "GND" not in nodes_set:
        raise TargetFailure("selection", "Circuit must reference ground ('GND' or '0')", operation="parse_circuit")
    non_gnd = sorted(n for n in nodes_set if n != "GND")
    if len(non_gnd) > budgets.max_nodes:
        raise TargetFailure("truncated", f"Node count {len(non_gnd)} exceeds max_nodes={budgets.max_nodes}", operation="parse_circuit")
    return non_gnd, comps


def audit_schematic_erc(circuit: dict[str, Any], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """BenchTwin / OpenBench-style Electrical Rules Check catching common wiring & GPIO hazards."""
    b = budgets or Budgets()
    issues: list[dict[str, str]] = []
    raw_comps = circuit.get("components") if isinstance(circuit, dict) else None
    if not isinstance(raw_comps, list) or not raw_comps:
        raise TargetFailure("selection", "Circuit requires a non-empty 'components' list", operation="audit_schematic_erc")

    pin_counts: dict[str, int] = {}
    v_sources: list[dict[str, Any]] = []
    resistors_by_node: dict[str, list[dict[str, Any]]] = {}

    has_gnd = False
    for c in raw_comps[: b.max_components]:
        n1 = _norm_node(c.get("n1"))
        n2 = _norm_node(c.get("n2"))
        ctype = str(c.get("type") or "").upper()
        if "GND" in (n1, n2):
            has_gnd = True
        for n in (n1, n2):
            if n != "GND":
                pin_counts[n] = pin_counts.get(n, 0) + 1
        if ctype == "V":
            v_sources.append({**c, "n1": n1, "n2": n2})
        if ctype == "R":
            resistors_by_node.setdefault(n1, []).append(c)
            resistors_by_node.setdefault(n2, []).append(c)
        if ctype == "LED":
            # Check whether either terminal lacks any series resistor & stays straight across voltage supply
            if n1 not in resistors_by_node and n2 not in resistors_by_node:
                issues.append({"severity": "warning", "rule": "led_current_limit", "component": str(c.get("id")), "message": f"LED {c.get('id')} appears to lack a current-limiting series resistor."})
        if ctype in {"R", "C", "L"} and float(c.get("value", 1.0)) <= 0:
            issues.append({"severity": "error", "rule": "non_positive_passive", "component": str(c.get("id")), "message": f"{ctype} {c.get('id')} must have a strictly positive value."})

    if not has_gnd:
        issues.append({"severity": "error", "rule": "missing_ground", "component": "circuit", "message": "Schematic lacks a GND ('0' / 'GND') reference net."})

    for node, cnt in sorted(pin_counts.items()):
        if cnt < 2:
            issues.append({"severity": "warning", "rule": "floating_single_pin_net", "component": node, "message": f"Net {node!r} has only {cnt} connection (floating pin / open net)."})

    # Check shorted or conflicting parallel voltage sources
    seen_v_pairs: dict[tuple[str, str], float] = {}
    for vs in v_sources:
        if vs["n1"] == vs["n2"]:
            issues.append({"severity": "error", "rule": "shorted_source", "component": str(vs.get("id")), "message": f"Voltage source {vs.get('id')} has identical terminals ({vs['n1']})."})
        pair = tuple(sorted((vs["n1"], vs["n2"])))
        val = float(vs.get("dc", vs.get("value", 0.0)))
        if pair in seen_v_pairs and abs(seen_v_pairs[pair] - val) > 1e-6:
            issues.append({"severity": "error", "rule": "conflicting_voltage_sources", "component": str(vs.get("id")), "message": f"Parallel voltage sources across {pair} conflict."})
        seen_v_pairs[pair] = val

    # Check GPIO logic mismatch annotations if present
    mcu_v = circuit.get("mcu_vcc")
    peri_v = circuit.get("peripheral_vcc")
    if isinstance(mcu_v, (int, float)) and isinstance(peri_v, (int, float)) and abs(float(mcu_v) - float(peri_v)) > 0.6:
        issues.append({"severity": "warning", "rule": "voltage_domain_mismatch", "component": "interface", "message": f"MCU Vcc ({mcu_v}V) differs from peripheral ({peri_v}V); verify logic-level shifting."})

    errors = [i for i in issues if i["severity"] == "error"]
    data = {"erc_passed": len(errors) == 0, "error_count": len(errors), "warning_count": len(issues) - len(errors), "issues": issues}
    raw_bytes = canonical_json(circuit).encode("utf-8")
    return make_envelope(
        target_path=str(circuit.get("name") or "<circuit>"),
        detected_kind="elec_erc_audit",
        facets={"erc_audit": make_facet("erc_audit", data, coverage=CoverageDeclaration.complete("netlist"), item_count=max(1, len(issues)))},
        signatures=[make_signature("circuit_sim", "schematic_erc", {"passed": data["erc_passed"]})],
        source_mode="analytical",
        sha256=sha256_hex(raw_bytes),
        size_bytes=len(raw_bytes),
    )


def solve_dc_mna(circuit: dict[str, Any], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Solve DC operating point via Modified Nodal Analysis (R, V, I, L=short, C=open, piecewise D/LED)."""
    b = budgets or Budgets()
    nodes, comps = _parse_circuit(circuit, budgets=b)
    n_idx = {name: idx for idx, name in enumerate(nodes)}
    v_sources = [c for c in comps if c["type"] == "V"]
    diodes = [c for c in comps if c["type"] in {"D", "LED"}]
    # Inductor acts as DC short (very small resistance) to preserve topology cleanly
    d_states = [True for _ in diodes]

    n_count = len(nodes)
    m_count = len(v_sources)
    dim = n_count + m_count

    sol: list[float] = [0.0] * dim
    for _ in range(12):
        mat = [[0.0] * dim for _ in range(dim)]
        rhs = [0.0] * dim

        def _stamp_r(na: str, nb: str, g: float) -> None:
            if na != "GND":
                ia = n_idx[na]
                mat[ia][ia] += g
                if nb != "GND":
                    mat[ia][n_idx[nb]] -= g
            if nb != "GND":
                ib = n_idx[nb]
                mat[ib][ib] += g
                if na != "GND":
                    mat[ib][n_idx[na]] -= g

        for c in comps:
            ct = c["type"]
            if ct == "R":
                val = float(c["value"])
                if val <= 0:
                    raise TargetFailure("selection", f"Resistor {c['id']} must be > 0", operation="solve_dc_mna")
                _stamp_r(c["n1"], c["n2"], 1.0 / val)
            elif ct == "L":
                _stamp_r(c["n1"], c["n2"], 1.0 / 1e-6)  # DC short
            elif ct == "I":
                ival = float(c.get("dc", c.get("value", 0.0)))
                if c["n1"] != "GND":
                    rhs[n_idx[c["n1"]]] -= ival
                if c["n2"] != "GND":
                    rhs[n_idx[c["n2"]]] += ival

        for v_i, vs in enumerate(v_sources):
            row = n_count + v_i
            if vs["n1"] != "GND":
                idx1 = n_idx[vs["n1"]]
                mat[idx1][row] += 1.0
                mat[row][idx1] += 1.0
            if vs["n2"] != "GND":
                idx2 = n_idx[vs["n2"]]
                mat[idx2][row] -= 1.0
                mat[row][idx2] -= 1.0
            rhs[row] = float(vs.get("dc", vs.get("value", 0.0)))

        for d_i, d in enumerate(diodes):
            vf = float(d.get("vf", 2.0 if d["type"] == "LED" else 0.7))
            if d_states[d_i]:
                g_on = 1.0 / 10.0
                _stamp_r(d["n1"], d["n2"], g_on)
                # Norton equivalent of Vf voltage offset in series with 10Ω
                i_off = vf * g_on
                if d["n1"] != "GND":
                    rhs[n_idx[d["n1"]]] += i_off
                if d["n2"] != "GND":
                    rhs[n_idx[d["n2"]]] -= i_off
            else:
                _stamp_r(d["n1"], d["n2"], 1e-9)

        sol = _solve_linear_system(mat, rhs)
        new_states = []
        for d in diodes:
            v1 = 0.0 if d["n1"] == "GND" else sol[n_idx[d["n1"]]]
            v2 = 0.0 if d["n2"] == "GND" else sol[n_idx[d["n2"]]]
            vf = float(d.get("vf", 2.0 if d["type"] == "LED" else 0.7))
            new_states.append((v1 - v2) >= vf)
        if new_states == d_states:
            break
        d_states = new_states

    node_voltages = {"GND": 0.0, **{name: round(sol[n_idx[name]], 6) for name in nodes}}
    branch_report: list[dict[str, Any]] = []
    warnings: list[str] = []

    for c in comps:
        v1 = node_voltages[c["n1"]]
        v2 = node_voltages[c["n2"]]
        vd = v1 - v2
        ct = c["type"]
        if ct == "R":
            cur = vd / float(c["value"])
            pwr = abs(vd * cur)
            rated = float(c.get("rated_w", 0.25))
            if pwr > rated:
                warnings.append(f"Resistor {c['id']} dissipates {pwr:.3f}W exceeding {rated}W rating.")
            branch_report.append({"id": c["id"], "type": "R", "v_drop": round(vd, 5), "current_a": round(cur, 6), "power_w": round(pwr, 6)})
        elif ct == "V":
            v_idx = v_sources.index(c)
            cur = sol[n_count + v_idx]
            branch_report.append({"id": c["id"], "type": "V", "v_drop": round(vd, 5), "current_a": round(cur, 6), "power_w": round(abs(vd * cur), 6)})
        elif ct in {"D", "LED"}:
            vf = float(c.get("vf", 2.0 if ct == "LED" else 0.7))
            conducting = vd >= vf
            cur = max(0.0, (vd - vf) / 10.0) if conducting else 0.0
            branch_report.append({"id": c["id"], "type": ct, "conducting": conducting, "v_drop": round(vd, 5), "current_a": round(cur, 6)})

    data = {"node_voltages": node_voltages, "branches": branch_report, "warnings": warnings}
    raw_bytes = canonical_json(circuit).encode("utf-8")
    return make_envelope(
        target_path=str(circuit.get("name") or "<dc_circuit>"),
        detected_kind="elec_dc_op",
        facets={"dc_operating_point": make_facet("dc_operating_point", data, coverage=CoverageDeclaration.complete("netlist"), item_count=len(node_voltages))},
        signatures=[make_signature("circuit_sim", "dc_mna", {"nodes": len(node_voltages)})],
        source_mode="simulation",
        sha256=sha256_hex(raw_bytes),
        size_bytes=len(raw_bytes),
    )


def solve_ac_bode(
    circuit: dict[str, Any],
    *,
    probe_node: str,
    f_start_hz: float = 10.0,
    f_stop_hz: float = 1e6,
    points_per_decade: int = 10,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Complex-valued MNA AC sweep producing magnitude (dB), phase (deg), and -3dB cutoff."""
    b = budgets or Budgets()
    nodes, comps = _parse_circuit(circuit, budgets=b)
    if probe_node not in nodes:
        raise TargetFailure("selection", f"Unknown probe_node {probe_node!r}; available: {nodes}", operation="solve_ac_bode")
    if f_start_hz <= 0 or f_stop_hz <= f_start_hz:
        raise TargetFailure("selection", "f_stop_hz must exceed f_start_hz > 0", operation="solve_ac_bode")

    n_decades = math.log10(f_stop_hz / f_start_hz)
    total_pts = min(b.max_freq_points, max(5, int(round(n_decades * points_per_decade)) + 1))
    freqs = [f_start_hz * ((f_stop_hz / f_start_hz) ** (i / max(1, total_pts - 1))) for i in range(total_pts)]

    n_idx = {name: idx for idx, name in enumerate(nodes)}
    v_sources = [c for c in comps if c["type"] == "V"]
    n_count = len(nodes)
    dim = n_count + len(v_sources)

    points: list[dict[str, float]] = []
    for freq in freqs:
        w = 2.0 * math.pi * freq
        mat: list[list[complex]] = [[0j] * dim for _ in range(dim)]
        rhs: list[complex] = [0j] * dim

        def _stamp_y(na: str, nb: str, y: complex) -> None:
            if na != "GND":
                ia = n_idx[na]
                mat[ia][ia] += y
                if nb != "GND":
                    mat[ia][n_idx[nb]] -= y
            if nb != "GND":
                ib = n_idx[nb]
                mat[ib][ib] += y
                if na != "GND":
                    mat[ib][n_idx[na]] -= y

        for c in comps:
            ct = c["type"]
            if ct == "R":
                _stamp_y(c["n1"], c["n2"], complex(1.0 / float(c["value"]), 0.0))
            elif ct == "C":
                _stamp_y(c["n1"], c["n2"], complex(0.0, w * float(c["value"])))
            elif ct == "L":
                xl = w * float(c["value"])
                _stamp_y(c["n1"], c["n2"], 1.0 / complex(1e-9, xl))

        for v_i, vs in enumerate(v_sources):
            row = n_count + v_i
            if vs["n1"] != "GND":
                idx1 = n_idx[vs["n1"]]
                mat[idx1][row] += 1.0
                mat[row][idx1] += 1.0
            if vs["n2"] != "GND":
                idx2 = n_idx[vs["n2"]]
                mat[idx2][row] -= 1.0
                mat[row][idx2] -= 1.0
            rhs[row] = complex(float(vs.get("ac", 1.0)), 0.0)

        sol = _solve_linear_system(mat, rhs)
        v_probe: complex = sol[n_idx[probe_node]]
        mag = max(abs(v_probe), 1e-12)
        db = 20.0 * math.log10(mag)
        phase = math.degrees(math.atan2(v_probe.imag, v_probe.real))
        points.append({"freq_hz": round(freq, 4), "mag_linear": round(mag, 6), "mag_db": round(db, 4), "phase_deg": round(phase, 3)})

    max_db = max(p["mag_db"] for p in points)
    cutoff_hz: float | None = None
    for idx in range(len(points) - 1):
        d1, d2 = points[idx]["mag_db"], points[idx + 1]["mag_db"]
        target = max_db - 3.0103
        if (d1 >= target >= d2) or (d1 <= target <= d2):
            f1, f2 = points[idx]["freq_hz"], points[idx + 1]["freq_hz"]
            frac = 0.0 if abs(d2 - d1) < 1e-9 else (target - d1) / (d2 - d1)
            cutoff_hz = round(f1 + frac * (f2 - f1), 3)
            break

    data = {"probe_node": probe_node, "max_gain_db": round(max_db, 4), "cutoff_3db_hz": cutoff_hz, "point_count": len(points), "points": points}
    raw_bytes = canonical_json(circuit).encode("utf-8")
    return make_envelope(
        target_path=str(circuit.get("name") or "<ac_circuit>"),
        detected_kind="elec_ac_bode",
        facets={"ac_bode": make_facet("ac_bode", data, coverage=CoverageDeclaration.complete("frequency"), item_count=len(points))},
        signatures=[make_signature("circuit_sim", "ac_mna", {"cutoff_3db_hz": cutoff_hz})],
        source_mode="simulation",
        sha256=sha256_hex(raw_bytes),
        size_bytes=len(raw_bytes),
    )


def simulate_transient(
    circuit: dict[str, Any],
    *,
    probe_node: str,
    t_stop_s: float = 0.005,
    steps: int = 200,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Backward-Euler MNA time-domain oscilloscope simulation for R, C, L & step/sine/pulse V sources."""
    b = budgets or Budgets()
    nodes, comps = _parse_circuit(circuit, budgets=b)
    if probe_node not in nodes:
        raise TargetFailure("selection", f"Unknown probe_node {probe_node!r}; available: {nodes}", operation="simulate_transient")
    if t_stop_s <= 0 or steps < 5 or steps > b.max_time_steps:
        raise TargetFailure("selection", f"steps must be in [5, {b.max_time_steps}] and t_stop_s > 0", operation="simulate_transient")

    n_idx = {name: idx for idx, name in enumerate(nodes)}
    v_sources = [c for c in comps if c["type"] == "V"]
    caps = [c for c in comps if c["type"] == "C"]
    inds = [c for c in comps if c["type"] == "L"]
    dt = t_stop_s / float(steps)

    # Track previous capacitor voltages & inductor currents
    v_cap_prev = [float(c.get("ic", 0.0)) for c in caps]
    i_ind_prev = [float(l_comp.get("ic", 0.0)) for l_comp in inds]

    n_count = len(nodes)
    dim = n_count + len(v_sources)

    def _eval_v_source(vs: dict[str, Any], t: float) -> float:
        wf = str(vs.get("waveform") or "step").lower()
        amp = float(vs.get("amplitude", vs.get("dc", vs.get("value", 5.0))))
        off = float(vs.get("offset", 0.0))
        if wf == "sine":
            freq = float(vs.get("freq_hz", 1000.0))
            return off + amp * math.sin(2.0 * math.pi * freq * t)
        if wf == "pulse":
            freq = float(vs.get("freq_hz", 1000.0))
            duty = float(vs.get("duty", 0.5))
            period = 1.0 / max(freq, 1e-6)
            return off + (amp if (t % period) < (duty * period) else 0.0)
        return off + amp

    samples: list[dict[str, float]] = [{"t_s": 0.0, "v_probe": 0.0}]
    for step_idx in range(1, steps + 1):
        t_cur = step_idx * dt
        mat = [[0.0] * dim for _ in range(dim)]
        rhs = [0.0] * dim

        def _stamp_g(na: str, nb: str, g: float) -> None:
            if na != "GND":
                ia = n_idx[na]
                mat[ia][ia] += g
                if nb != "GND":
                    mat[ia][n_idx[nb]] -= g
            if nb != "GND":
                ib = n_idx[nb]
                mat[ib][ib] += g
                if na != "GND":
                    mat[ib][n_idx[na]] -= g

        for c in comps:
            if c["type"] == "R":
                _stamp_g(c["n1"], c["n2"], 1.0 / float(c["value"]))
            elif c["type"] == "I":
                ival = float(c.get("dc", c.get("value", 0.0)))
                if c["n1"] != "GND":
                    rhs[n_idx[c["n1"]]] -= ival
                if c["n2"] != "GND":
                    rhs[n_idx[c["n2"]]] += ival

        for ci, cap in enumerate(caps):
            g_c = float(cap["value"]) / dt
            _stamp_g(cap["n1"], cap["n2"], g_c)
            i_hist = g_c * v_cap_prev[ci]
            if cap["n1"] != "GND":
                rhs[n_idx[cap["n1"]]] += i_hist
            if cap["n2"] != "GND":
                rhs[n_idx[cap["n2"]]] -= i_hist

        for li, ind in enumerate(inds):
            g_l = dt / max(float(ind["value"]), 1e-12)
            _stamp_g(ind["n1"], ind["n2"], g_l)
            i_hist = i_ind_prev[li]
            if ind["n1"] != "GND":
                rhs[n_idx[ind["n1"]]] -= i_hist
            if ind["n2"] != "GND":
                rhs[n_idx[ind["n2"]]] += i_hist

        for v_i, vs in enumerate(v_sources):
            row = n_count + v_i
            if vs["n1"] != "GND":
                idx1 = n_idx[vs["n1"]]
                mat[idx1][row] += 1.0
                mat[row][idx1] += 1.0
            if vs["n2"] != "GND":
                idx2 = n_idx[vs["n2"]]
                mat[idx2][row] -= 1.0
                mat[row][idx2] -= 1.0
            rhs[row] = _eval_v_source(vs, t_cur)

        sol = _solve_linear_system(mat, rhs)
        for ci, cap in enumerate(caps):
            va = 0.0 if cap["n1"] == "GND" else sol[n_idx[cap["n1"]]]
            vb = 0.0 if cap["n2"] == "GND" else sol[n_idx[cap["n2"]]]
            v_cap_prev[ci] = va - vb
        for li, ind in enumerate(inds):
            va = 0.0 if ind["n1"] == "GND" else sol[n_idx[ind["n1"]]]
            vb = 0.0 if ind["n2"] == "GND" else sol[n_idx[ind["n2"]]]
            i_ind_prev[li] = i_ind_prev[li] + (dt / max(float(ind["value"]), 1e-12)) * (va - vb)

        samples.append({"t_s": round(t_cur, 8), "v_probe": round(sol[n_idx[probe_node]], 6)})

    vals = [s["v_probe"] for s in samples]
    v_min, v_max = min(vals), max(vals)
    v_rms = math.sqrt(sum(v * v for v in vals) / len(vals))
    data = {
        "probe_node": probe_node,
        "dt_s": dt,
        "step_count": len(samples),
        "v_min": round(v_min, 6),
        "v_max": round(v_max, 6),
        "v_rms": round(v_rms, 6),
        "v_final": round(vals[-1], 6),
        "samples": samples,
    }
    raw_bytes = canonical_json(circuit).encode("utf-8")
    return make_envelope(
        target_path=str(circuit.get("name") or "<transient_circuit>"),
        detected_kind="elec_transient_scope",
        facets={"transient_scope": make_facet("transient_scope", data, coverage=CoverageDeclaration.complete("transient"), item_count=len(samples))},
        signatures=[make_signature("circuit_sim", "transient_be", {"steps": steps})],
        source_mode="simulation",
        sha256=sha256_hex(raw_bytes),
        size_bytes=len(raw_bytes),
    )


def simulate_em_physics(model: str, params: dict[str, Any]) -> dict[str, Any]:
    """Curvo Studio & LabXchange-style physics models: faraday_induction, transformer, induction_motor."""
    m = model.strip().lower()
    if m == "faraday_induction":
        turns = int(params["turns"])
        b_t = float(params["b_tesla"])
        area_m2 = float(params["area_m2"])
        dt_s = float(params["dt_s"])
        r_load = float(params.get("r_load_ohm", 10.0))
        if turns <= 0 or dt_s <= 0 or r_load <= 0:
            raise TargetFailure("selection", "turns, dt_s, and r_load_ohm must be positive", operation="simulate_em_physics")
        d_phi = b_t * area_m2
        emf = abs(-turns * (d_phi / dt_s))
        cur = emf / r_load
        res = {"flux_wb": d_phi, "induced_emf_v": round(emf, 5), "induced_current_a": round(cur, 6), "power_w": round(emf * cur, 6)}
    elif m == "transformer":
        n1 = float(params["n_primary"])
        n2 = float(params["n_secondary"])
        v1 = float(params["v_primary"])
        z_load = float(params.get("z_load_ohm", 100.0))
        eff = float(params.get("efficiency", 0.96))
        if n1 <= 0 or n2 <= 0 or z_load <= 0:
            raise TargetFailure("selection", "turns and z_load_ohm must be positive", operation="simulate_em_physics")
        ratio = n2 / n1
        v2 = v1 * ratio
        i2 = v2 / z_load
        i1 = (v2 * i2) / max(v1 * eff, 1e-9)
        z_reflected = z_load / (ratio**2)
        res = {"turns_ratio": round(ratio, 4), "v_secondary_v": round(v2, 4), "i_secondary_a": round(i2, 5), "i_primary_a": round(i1, 5), "z_reflected_ohm": round(z_reflected, 3)}
    elif m == "induction_motor":
        freq = float(params.get("freq_hz", 60.0))
        poles = int(params.get("poles", 4))
        slip = float(params.get("slip", 0.04))
        if freq <= 0 or poles < 2 or poles % 2 != 0 or not (0.0 <= slip <= 1.0):
            raise TargetFailure("selection", "Expected freq_hz > 0, even poles >= 2, slip in [0, 1]", operation="simulate_em_physics")
        n_sync = 120.0 * freq / poles
        n_rotor = n_sync * (1.0 - slip)
        f_rotor = slip * freq
        res = {"sync_rpm": round(n_sync, 2), "rotor_rpm": round(n_rotor, 2), "slip_pct": round(slip * 100.0, 2), "rotor_freq_hz": round(f_rotor, 3)}
    else:
        raise TargetFailure("selection", f"Unknown EM model {m!r}", operation="simulate_em_physics")

    return make_envelope(
        target_path=m,
        detected_kind="elec_em_physics",
        facets={"em_physics": make_facet("em_physics", {"model": m, **res}, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("circuit_sim", m, {})],
        source_mode="analytical",
    )


def export_spice_netlist(circuit: dict[str, Any], *, budgets: Budgets | None = None) -> str:
    """Emit standard SPICE .cir netlist lines compatible with LTspice/ngspice."""
    b = budgets or Budgets()
    _, comps = _parse_circuit(circuit, budgets=b)
    lines = [f"* {circuit.get('name', 'harness-electronics-lab circuit')}"]
    for c in comps:
        n1 = "0" if c["n1"] == "GND" else c["n1"]
        n2 = "0" if c["n2"] == "GND" else c["n2"]
        ct = c["type"]
        if ct in {"R", "C", "L"}:
            lines.append(f"{c['id']} {n1} {n2} {c['value']}")
        elif ct == "V":
            lines.append(f"{c['id']} {n1} {n2} DC {c.get('dc', c.get('value', 0.0))} AC {c.get('ac', 1.0)}")
        elif ct == "I":
            lines.append(f"{c['id']} {n1} {n2} DC {c.get('dc', c.get('value', 0.0))}")
        elif ct in {"D", "LED"}:
            lines.append(f"{c['id']} {n1} {n2} DMODEL")
    lines.extend([".op", ".end", ""])
    return "\n".join(lines)
