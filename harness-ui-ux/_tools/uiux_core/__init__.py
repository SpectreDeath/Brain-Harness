"""Pure-stdlib UI/UX domain core: pattern library, failing a11y gates, and declared-root inventory."""

from .a11y_gates import check_keyboard, check_reduced_motion, check_touch_targets, run_a11y_gates
from .envelope import make_envelope
from .inventory import inventory_declared_roots
from .io_guard import Budgets, TargetFailure, bounded_read_json, canonical_json, confine_path, sha256_hex
from .patterns import load_pattern_index, lookup_pattern, search_patterns
from .pipeline import export_kg_triples, run_pipeline, verify_bundle

__all__ = [
    "Budgets",
    "TargetFailure",
    "bounded_read_json",
    "canonical_json",
    "check_keyboard",
    "check_reduced_motion",
    "check_touch_targets",
    "confine_path",
    "export_kg_triples",
    "inventory_declared_roots",
    "load_pattern_index",
    "lookup_pattern",
    "make_envelope",
    "run_a11y_gates",
    "run_pipeline",
    "search_patterns",
    "sha256_hex",
    "verify_bundle",
]
