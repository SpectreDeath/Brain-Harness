"""Pure-stdlib Interface Studio core package for ``harness-interface-studio``."""

from .envelope import make_envelope
from .gradio_audit import audit_gradio_blocks
from .io_guard import Budgets, TargetFailure, bounded_read_json, canonical_json, sha256_hex
from .pipeline import export_kg_triples, run_pipeline, verify_bundle
from .primitives import audit_ui_primitive
from .stream_guard import audit_streaming_endpoint
from .timeline_ax import compile_hyperframes_timeline, route_desktop_ax_tree

__all__ = [
    "Budgets",
    "TargetFailure",
    "audit_gradio_blocks",
    "audit_streaming_endpoint",
    "audit_ui_primitive",
    "bounded_read_json",
    "canonical_json",
    "compile_hyperframes_timeline",
    "export_kg_triples",
    "make_envelope",
    "route_desktop_ax_tree",
    "run_pipeline",
    "sha256_hex",
    "verify_bundle",
]
