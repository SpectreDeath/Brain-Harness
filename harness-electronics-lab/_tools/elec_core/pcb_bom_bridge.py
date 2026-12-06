"""Layer 2: DesignElectronics multi-view sync, Tinkered/JLCPCB PCB DFM & enclosure checks, and Video Resource Directory."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import TargetFailure, canonical_json, sha256_hex

VIDEO_URL = "https://youtu.be/f_xyAkqJ1gE"

VIDEO_RESOURCES: tuple[dict[str, Any], ...] = (
    {
        "name": "BenchTwin",
        "timestamp": "00:18",
        "url": "https://benchtwin.com/",
        "category": "3d_lab_robotics_sim",
        "free": True,
        "no_signup": False,
        "local_equivalent": "elec_cli.py erc-check + elec_cli.py sim-transient",
        "summary": "3D electronics & robotics simulator with 9,000+ parts, circuit checks, oscilloscope, X-ray view, and 3D robot test bench.",
    },
    {
        "name": "Curvo Studio",
        "timestamp": "02:17",
        "url": "https://curvostudio.com/en",
        "category": "interactive_3d_physics",
        "free": True,
        "no_signup": True,
        "local_equivalent": "elec_cli.py em-physics (induction_motor, transformer)",
        "summary": "Free 3D interactive simulations of induction motors, generators, transformers, and semiconductors with cutaway/exploded views.",
    },
    {
        "name": "DesignElectronics",
        "timestamp": "04:07",
        "url": "https://rorretbolt.github.io/designElectronics/",
        "category": "multiview_eda_mcu",
        "free": True,
        "no_signup": True,
        "local_equivalent": "elec_cli.py multiview-sync",
        "summary": "Synchronized Breadboard, Schematic, and PCB view simulator with Arduino code editor, serial monitor, and layer controls.",
    },
    {
        "name": "JLCPCB",
        "timestamp": "05:15",
        "url": "https://jlcpcb.com/",
        "category": "pcb_fab_pcba",
        "free": False,
        "no_signup": False,
        "local_equivalent": "elec_cli.py bom-dfm",
        "summary": "Prototype PCB fab, Gerber analysis, AOI/flying probe inspection, SMT stencil, and PCBA sourcing service (video sponsor).",
    },
    {
        "name": "LabXchange",
        "timestamp": "06:11",
        "url": "https://www.labxchange.org/",
        "category": "physics_learning",
        "free": True,
        "no_signup": True,
        "local_equivalent": "elec_cli.py em-physics (faraday_induction)",
        "summary": "Interactive science/physics platform covering Faraday electromagnetic induction, basic DC circuits, and lab guides.",
    },
    {
        "name": "Altium Student Lab",
        "timestamp": "08:00",
        "url": "https://www.altium.com/in/yt/topprojects",
        "category": "ecad_training",
        "free": True,
        "no_signup": False,
        "local_equivalent": "elec_cli.py bom-dfm + elec_cli.py export-spice",
        "summary": "Professional ECAD workflows, version control, DRC rules, and student certification lab (video sponsor).",
    },
    {
        "name": "CRUMB",
        "timestamp": "08:45",
        "url": "https://crumbsim.com/",
        "category": "3d_breadboard_sim",
        "free": False,
        "no_signup": False,
        "local_equivalent": "elec_cli.py sim-dc + elec_cli.py sim-transient",
        "summary": "3D breadboard circuit simulator with Arduino Nano programming and integrated oscilloscope (CRUMB Advanced adds ESP32/RP2040/robotics).",
    },
    {
        "name": "Circflow",
        "timestamp": "10:51",
        "url": "https://circflow.com/",
        "category": "engineering_toolbox",
        "free": True,
        "no_signup": True,
        "local_equivalent": "elec_cli.py smd-decode, logic-check, mosfet-check, calc, cross-ref",
        "summary": "Browser toolbox of 69 utilities: SMD decoder, IC comparison, cross-reference finder, logic-level shifter helper, and MOSFET gate-drive checker.",
    },
    {
        "name": "Repath-Lake",
        "timestamp": "12:45",
        "url": "https://repath-lake.vercel.app/",
        "category": "schematic_waveform_sim",
        "free": True,
        "no_signup": True,
        "local_equivalent": "elec_cli.py sim-ac + elec_cli.py sim-transient",
        "summary": "Open-source schematic simulator with animated current flow, ATmega328P/Arduino .hex execution, transient and frequency response plots.",
    },
    {
        "name": "Tinkered",
        "timestamp": "14:29",
        "url": "https://www.tinkered.ai/",
        "category": "ai_circuit_to_pcb_enclosure",
        "free": False,
        "no_signup": False,
        "local_equivalent": "elec_cli.py bom-dfm + elec_cli.py multiview-sync",
        "summary": "AI-assisted 3D circuit design platform generating schematics, BOMs, PCB workflows, and custom enclosures.",
    },
    {
        "name": "OpenBench",
        "timestamp": "16:17",
        "url": "https://openbench-eta.vercel.app/",
        "category": "beginner_schematic_sim",
        "free": True,
        "no_signup": True,
        "local_equivalent": "elec_cli.py erc-check + elec_cli.py sim-dc + elec_cli.py sim-transient",
        "summary": "No-signup schematic editor and real-time waveform viewer with schematic issue warnings and probe inspection.",
    },
)


def query_video_resources(
    *,
    category: str | None = None,
    free_only: bool = False,
    no_signup_only: bool = False,
    query: str | None = None,
) -> dict[str, Any]:
    """Query curated resources from https://youtu.be/f_xyAkqJ1gE and map each to local elec_core commands."""
    cat = (category or "").strip().lower()
    q = (query or "").strip().lower()
    matched = [
        dict(item)
        for item in VIDEO_RESOURCES
        if (not cat or item["category"] == cat)
        and (not free_only or item["free"])
        and (not no_signup_only or item["no_signup"])
        and (not q or q in item["name"].lower() or q in item["summary"].lower() or q in item["local_equivalent"].lower())
    ]
    data = {"source_video": VIDEO_URL, "total_catalog": len(VIDEO_RESOURCES), "matched_count": len(matched), "resources": matched}
    return make_envelope(
        target_path=VIDEO_URL,
        detected_kind="elec_video_resources",
        facets={"video_resources": make_facet("video_resources", data, coverage=CoverageDeclaration.complete("resources"), item_count=len(matched))},
        signatures=[make_signature("pcb_bom_bridge", "video_resources", {"matched": len(matched)})],
        source_mode="offline_capture",
    )


def _extract_view_map(view_obj: Any, *, view_name: str) -> dict[str, dict[str, str]]:
    if not isinstance(view_obj, dict) or not isinstance(view_obj.get("parts"), list):
        raise TargetFailure("malformed", f"View {view_name!r} requires a 'parts' list", operation="validate_multiview_sync")
    out: dict[str, dict[str, str]] = {}
    for p in view_obj["parts"]:
        if not isinstance(p, dict) or not p.get("refdes") or not isinstance(p.get("pins"), dict):
            raise TargetFailure("malformed", f"Every part in {view_name!r} needs 'refdes' and 'pins' mapping", operation="validate_multiview_sync")
        out[str(p["refdes"])] = {str(pin): str(net) for pin, net in p["pins"].items()}
    return out


def validate_multiview_sync(views_spec: dict[str, Any]) -> dict[str, Any]:
    """DesignElectronics-style consistency check across breadboard, schematic, and PCB views."""
    bb = _extract_view_map(views_spec.get("breadboard"), view_name="breadboard")
    sch = _extract_view_map(views_spec.get("schematic"), view_name="schematic")
    pcb = _extract_view_map(views_spec.get("pcb"), view_name="pcb")

    all_refs = sorted(set(bb) | set(sch) | set(pcb))
    drifts: list[dict[str, Any]] = []
    for ref in all_refs:
        missing_in = [name for name, m in (("breadboard", bb), ("schematic", sch), ("pcb", pcb)) if ref not in m]
        if missing_in:
            drifts.append({"refdes": ref, "kind": "missing_part", "missing_views": missing_in})
            continue
        all_pins = sorted(set(bb[ref]) | set(sch[ref]) | set(pcb[ref]))
        for pin in all_pins:
            nets = {"breadboard": bb[ref].get(pin), "schematic": sch[ref].get(pin), "pcb": pcb[ref].get(pin)}
            if len(set(nets.values())) > 1:
                drifts.append({"refdes": ref, "pin": pin, "kind": "net_mismatch", "nets_by_view": nets})

    synced = len(drifts) == 0
    data = {"views_synchronized": synced, "part_count": len(all_refs), "drift_count": len(drifts), "drifts": drifts}
    raw_bytes = canonical_json(views_spec).encode("utf-8")
    return make_envelope(
        target_path=str(views_spec.get("project") or "<multiview>"),
        detected_kind="elec_multiview_sync",
        facets={"multiview_sync": make_facet("multiview_sync", data, coverage=CoverageDeclaration.complete("pcb"), item_count=len(all_refs))},
        signatures=[make_signature("pcb_bom_bridge", "multiview_sync", {"synced": synced, "drifts": len(drifts)})],
        source_mode="analytical",
        sha256=sha256_hex(raw_bytes),
        size_bytes=len(raw_bytes),
    )


def audit_bom_and_dfm(spec: dict[str, Any]) -> dict[str, Any]:
    """Audit JLCPCB-style PCB design rules, BOM cost/stock risk, and Tinkered-style 3D enclosure fit."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "PCB/BOM spec must be a JSON object", operation="audit_bom_and_dfm")
    pcb = spec.get("pcb")
    bom = spec.get("bom")
    if not isinstance(pcb, dict) or not isinstance(bom, list):
        raise TargetFailure("malformed", "Spec requires 'pcb' dict and 'bom' list", operation="audit_bom_and_dfm")

    trace_mm = float(pcb.get("min_trace_mm", 0.25))
    space_mm = float(pcb.get("min_space_mm", 0.25))
    drill_mm = float(pcb.get("min_drill_mm", 0.4))
    layers = int(pcb.get("layers", 2))
    board_x = float(pcb.get("width_mm", 50.0))
    board_y = float(pcb.get("height_mm", 40.0))
    board_thick = float(pcb.get("thickness_mm", 1.6))
    max_comp_h = float(pcb.get("max_component_height_mm", 10.0))

    dfm_violations: list[dict[str, Any]] = []
    if trace_mm < 0.127:
        dfm_violations.append({"rule": "min_trace_width", "actual": trace_mm, "limit": 0.127, "message": "Trace width below JLCPCB standard 5mil (0.127mm) capability."})
    if space_mm < 0.127:
        dfm_violations.append({"rule": "min_clearance", "actual": space_mm, "limit": 0.127, "message": "Copper clearance below standard 5mil (0.127mm) capability."})
    if drill_mm < 0.30:
        dfm_violations.append({"rule": "min_via_drill", "actual": drill_mm, "limit": 0.30, "message": "Via/pad drill below standard 0.30mm capability."})
    if layers not in (1, 2, 4, 6):
        dfm_violations.append({"rule": "layer_count", "actual": layers, "limit": "1/2/4/6", "message": f"Unsupported standard layer stack count: {layers}."})

    total_bom_usd = 0.0
    low_stock_parts: list[str] = []
    total_qty = 0
    for item in bom:
        if not isinstance(item, dict):
            continue
        qty = int(item.get("qty", 1))
        unit_usd = float(item.get("unit_usd", 0.0))
        stock = item.get("stock")
        total_qty += qty
        total_bom_usd += qty * unit_usd
        if isinstance(stock, int) and stock < qty * 20:
            low_stock_parts.append(str(item.get("part") or item.get("refdes")))

    # Parametric 3D enclosure outer sizing with 2.0mm clearance + 2.5mm wall + 1.5mm top/bottom clearance
    wall = float(spec.get("enclosure_wall_mm", 2.5))
    xy_clear = float(spec.get("enclosure_xy_clearance_mm", 2.0))
    z_clear = float(spec.get("enclosure_z_clearance_mm", 2.0))
    enclosure = {
        "outer_x_mm": round(board_x + 2.0 * (wall + xy_clear), 2),
        "outer_y_mm": round(board_y + 2.0 * (wall + xy_clear), 2),
        "outer_z_mm": round(board_thick + max_comp_h + 2.0 * wall + 2.0 * z_clear, 2),
        "mounting_boss_dia_mm": 5.5,
        "recommended_fastener": "M3 heat-set insert",
    }

    data = {
        "project": str(spec.get("project") or "pcb_project"),
        "dfm_passed": len(dfm_violations) == 0,
        "dfm_violations": dfm_violations,
        "pcb_summary": {"layers": layers, "width_mm": board_x, "height_mm": board_y, "min_trace_mm": trace_mm, "min_drill_mm": drill_mm},
        "bom_summary": {"line_items": len(bom), "total_placements": total_qty, "unit_board_bom_usd": round(total_bom_usd, 3), "low_stock_parts": sorted(low_stock_parts)},
        "enclosure_spec": enclosure,
    }
    raw_bytes = canonical_json(spec).encode("utf-8")
    return make_envelope(
        target_path=data["project"],
        detected_kind="elec_bom_dfm",
        facets={"bom_dfm": make_facet("bom_dfm", data, coverage=CoverageDeclaration.complete("bom"), item_count=len(bom))},
        signatures=[make_signature("pcb_bom_bridge", "jlcpcb_dfm_and_enclosure", {"dfm_passed": data["dfm_passed"]})],
        source_mode="analytical",
        sha256=sha256_hex(raw_bytes),
        size_bytes=len(raw_bytes),
    )
