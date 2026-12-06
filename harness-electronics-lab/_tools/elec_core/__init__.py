"""elec_core: Pure-Python 3.11+ stdlib electronics bench, MNA solver & PCB/BOM governance seam."""

from __future__ import annotations

from . import circflow_toolbox, circuit_sim, dashboard, device_bridge, elec_bundle, envelope, io_guard, pcb_bom_bridge, pipeline
from .io_guard import BudgetExceededError, Budgets, TargetFailure, bounded_read_json, configure_utf8_streams, emit_json, guarded

__all__ = [
    "BudgetExceededError",
    "Budgets",
    "TargetFailure",
    "bounded_read_json",
    "circflow_toolbox",
    "circuit_sim",
    "configure_utf8_streams",
    "dashboard",
    "device_bridge",
    "elec_bundle",
    "emit_json",
    "envelope",
    "guarded",
    "io_guard",
    "pcb_bom_bridge",
    "pipeline",
]
