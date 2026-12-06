"""Pure-stdlib multi-harness composition layer for ``spawned-harnesses``."""

from __future__ import annotations

from .catalog import build_catalog, route_task
from .dag_runner import RECEIPT_SCHEMA, RECIPE_SCHEMA, StepExecutor, inspect_receipt, run_recipe, validate_recipe
from .io_guard import Budgets, ComposeFailure, assert_confined_path, bounded_read_json, canonical_json, configure_utf8_streams, emit_json, guarded, sha256_hex
from .ports import VALID_PORTS, extract_port_payload, ports_compatible, verify_artifact_schema, verify_envelope_checksum

__all__ = [
    "Budgets",
    "ComposeFailure",
    "RECEIPT_SCHEMA",
    "RECIPE_SCHEMA",
    "StepExecutor",
    "VALID_PORTS",
    "assert_confined_path",
    "bounded_read_json",
    "build_catalog",
    "canonical_json",
    "configure_utf8_streams",
    "emit_json",
    "extract_port_payload",
    "guarded",
    "inspect_receipt",
    "ports_compatible",
    "route_task",
    "run_recipe",
    "sha256_hex",
    "validate_recipe",
    "verify_artifact_schema",
    "verify_envelope_checksum",
]
