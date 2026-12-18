"""Layer 4: End-to-end electronics engineering pipeline orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .circflow_toolbox import check_logic_levels, check_mosfet_gate_drive, decode_smd_code
from .circuit_sim import audit_schematic_erc, simulate_em_physics, simulate_transient, solve_ac_bode, solve_dc_mna
from .elec_bundle import export_knowledge_graph_triples, pack_elec_bundle, render_workbench_html
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .pcb_bom_bridge import audit_bom_and_dfm, query_video_resources, validate_multiview_sync

PIPELINE_SCHEMA = "elec_core.pipeline_report/1"


def run_electronics_pipeline(
    manifest_path: str | Path,
    *,
    html_out: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run passive ERC + DC/AC/Transient MNA + Circflow checks + EM physics + Multi-view + BOM/DFM -> bundle/2 & kg_triples/1."""
    b = budgets or Budgets()
    mpath = Path(manifest_path).resolve()
    manifest = bounded_read_json(mpath, b.max_bytes, operation="load_elec_manifest")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Electronics manifest must be a JSON object", operation="run_electronics_pipeline", path=mpath)

    base = mpath.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    res_env = query_video_resources()
    envelopes.append(res_env)

    circuit_rel = manifest.get("circuit")
    erc_env: dict[str, Any] = {}
    dc_env: dict[str, Any] = {}
    ac_env: dict[str, Any] = {}
    tr_env: dict[str, Any] = {}
    if circuit_rel:
        circuit = bounded_read_json(base / str(circuit_rel), b.max_bytes, operation="load_circuit")
        probe = str(manifest.get("probe_node") or "vout")
        erc_env = audit_schematic_erc(circuit, budgets=b)
        dc_env = solve_dc_mna(circuit, budgets=b)
        ac_env = solve_ac_bode(circuit, probe_node=probe, budgets=b)
        tr_env = simulate_transient(circuit, probe_node=probe, t_stop_s=float(manifest.get("t_stop_s", 0.002)), steps=int(manifest.get("steps", 200)), budgets=b)
        envelopes.extend([erc_env, dc_env, ac_env, tr_env])

    erc_sample_rel = manifest.get("erc_sample")
    erc_sample_env: dict[str, Any] = {}
    if erc_sample_rel:
        erc_sample_env = audit_schematic_erc(bounded_read_json(base / str(erc_sample_rel), b.max_bytes, operation="load_erc_sample"), budgets=b)
        envelopes.append(erc_sample_env)

    smd_env = decode_smd_code(str(manifest.get("smd_code") or "01C"))
    logic_env = check_logic_levels("5V_CMOS", "3V3_CMOS", bus="i2c")
    mosfet_env = check_mosfet_gate_drive(str(manifest.get("mosfet_part") or "AO3400A"), v_drive=float(manifest.get("v_drive", 3.3)), i_load_a=float(manifest.get("i_load_a", 1.5)))
    em_env = simulate_em_physics("induction_motor", {"freq_hz": 60.0, "poles": 4, "slip": 0.04})
    envelopes.extend([smd_env, logic_env, mosfet_env, em_env])

    mv_env: dict[str, Any] = {}
    if manifest.get("multiview"):
        mv_env = validate_multiview_sync(bounded_read_json(base / str(manifest["multiview"]), b.max_bytes, operation="load_multiview"))
        envelopes.append(mv_env)

    bom_env: dict[str, Any] = {}
    if manifest.get("bom_dfm"):
        bom_env = audit_bom_and_dfm(bounded_read_json(base / str(manifest["bom_dfm"]), b.max_bytes, operation="load_bom_dfm"))
        envelopes.append(bom_env)

    bundle = pack_elec_bundle(envelopes, case_metadata={"case_id": case_id, "manifest": mpath.name})
    kg_triples = export_knowledge_graph_triples(bundle)

    report = {
        "schema": PIPELINE_SCHEMA,
        "case_id": case_id,
        "manifest": mpath.name,
        "envelope_count": len(envelopes),
        "erc_audit": erc_env,
        "dc_operating_point": dc_env,
        "ac_bode": ac_env,
        "transient_scope": tr_env,
        "smd_decode": smd_env,
        "logic_levels": logic_env,
        "mosfet_gate_drive": mosfet_env,
        "em_physics": em_env,
        "multiview_sync": mv_env,
        "bom_dfm": bom_env,
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
    if html_out is not None:
        out_p = Path(html_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(render_workbench_html(report), encoding="utf-8")
        report["workbench_html"] = str(out_p)
    return report
