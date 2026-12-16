"""Pure-stdlib multi-harness composition layer for ``spawned-harnesses``."""

from __future__ import annotations

from .benchmark import BENCHMARK_SCHEMA, evaluate_scenario_pack, render_benchmark_html
from .cards import CARD_SCHEMA, verify_card_parity, write_all_cards
from .catalog import build_catalog, resolve_harness_cli, route_task
from .dag_runner import RECEIPT_SCHEMA, RECIPE_SCHEMA, StepExecutor, inspect_receipt, invoke_harness_cli, run_recipe, validate_recipe
from .dashboard import DASHBOARD_SCHEMA, create_dashboard_server, render_dashboard_html
from .decision_engine import DECISION_SCHEMA, DecisionConfig, LexicalCorpus, compare_strategies_on_query, decide_landscape, load_lexical_corpus, synthesize_recipe
from .io_guard import Budgets, ComposeFailure, assert_confined_path, atomic_write_text, bounded_read_json, canonical_json, configure_utf8_streams, emit_json, guarded, sha256_hex, tokenize_term_set, tokenize_terms
from .landscape_kg import (
    LANDSCAPE_GRAPH_SCHEMA,
    WorkspaceSnapshot,
    compile_landscape_graph,
    load_workspace_snapshot,
    render_landscape_cypher,
    render_landscape_dialog,
    write_landscape_artifacts,
)
from .microkernel import MICROKERNEL_SCHEMA, ActionGateResult, GateViolation, HarnessExecutionGuidance, build_execution_guidance, evaluate_action_gate, load_all_microkernels, load_microkernel, validate_microkernel
from .ports import VALID_PORTS, extract_port_payload, ports_compatible, verify_artifact_schema, verify_envelope_checksum
from .runtime_settings import DEFAULT_SETTING_SPECS, RUNTIME_SETTINGS_SCHEMA, RuntimePolicy, SettingSpec, SettingsRegistry
from .shell_env import build_subprocess_env
from .snap_memory import SNAP_MEMORY_SCHEMA, ebbinghaus_retention, load_snap_memory, record_episode, score_chain_memory, seed_default_snap_memory

__all__ = [
    "ActionGateResult",
    "BENCHMARK_SCHEMA",
    "Budgets",
    "CARD_SCHEMA",
    "ComposeFailure",
    "DASHBOARD_SCHEMA",
    "DECISION_SCHEMA",
    "DEFAULT_SETTING_SPECS",
    "DecisionConfig",
    "GateViolation",
    "HarnessExecutionGuidance",
    "LANDSCAPE_GRAPH_SCHEMA",
    "LexicalCorpus",
    "MICROKERNEL_SCHEMA",
    "RECEIPT_SCHEMA",
    "RECIPE_SCHEMA",
    "RUNTIME_SETTINGS_SCHEMA",
    "RuntimePolicy",
    "SNAP_MEMORY_SCHEMA",
    "SettingSpec",
    "SettingsRegistry",
    "StepExecutor",
    "VALID_PORTS",
    "WorkspaceSnapshot",
    "assert_confined_path",
    "atomic_write_text",
    "bounded_read_json",
    "build_catalog",
    "build_execution_guidance",
    "build_subprocess_env",
    "canonical_json",
    "compare_strategies_on_query",
    "compile_landscape_graph",
    "configure_utf8_streams",
    "create_dashboard_server",
    "decide_landscape",
    "ebbinghaus_retention",
    "emit_json",
    "evaluate_action_gate",
    "evaluate_scenario_pack",
    "extract_port_payload",
    "guarded",
    "inspect_receipt",
    "invoke_harness_cli",
    "load_all_microkernels",
    "load_lexical_corpus",
    "load_microkernel",
    "load_snap_memory",
    "load_workspace_snapshot",
    "ports_compatible",
    "record_episode",
    "render_benchmark_html",
    "render_dashboard_html",
    "render_landscape_cypher",
    "render_landscape_dialog",
    "resolve_harness_cli",
    "route_task",
    "run_recipe",
    "score_chain_memory",
    "seed_default_snap_memory",
    "sha256_hex",
    "synthesize_recipe",
    "tokenize_term_set",
    "tokenize_terms",
    "validate_microkernel",
    "validate_recipe",
    "verify_artifact_schema",
    "verify_card_parity",
    "verify_envelope_checksum",
    "write_all_cards",
    "write_landscape_artifacts",
]
