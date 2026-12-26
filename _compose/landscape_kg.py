"""Ontological Knowledge Graph compiler for the spawned-harness landscape (pure stdlib).

Produces:
- ``cards/landscape_graph.json`` (compatible with ``kg_triples/1`` and ``decision_engine.py``)
- ``cards/landscape.dialog`` (clean ``.dialog`` facts for ``harness-ontology-spider``)
- ``cards/landscape_graph.cypher`` (idempotent Neo4j Cypher mirroring ``Brain Harness/.harness/graph/``)
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from .cards import extract_cli_commands
from .catalog import build_catalog
from .io_guard import Budgets, atomic_write_json, atomic_write_text, bounded_read_json, canonical_json, sha256_hex
from .microkernel import load_all_microkernels
from .snap_memory import SNAP_MEMORY_SCHEMA, load_snap_memory

LANDSCAPE_GRAPH_SCHEMA = "compose_core.landscape_graph/1"


def load_recipes_dir(recipes_dir: Path, *, max_bytes: int | None = None) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Load all ``recipes/*.json`` files once, indexed by ``recipe_id``."""
    loaded: dict[str, tuple[Path, dict[str, Any]]] = {}
    if recipes_dir.is_symlink() or not recipes_dir.is_dir():
        return loaded
    rdir_resolved = recipes_dir.resolve()
    limit = max_bytes if max_bytes is not None else Budgets().max_bytes
    for rf in sorted(recipes_dir.glob("*.json")):
        if rf.is_symlink() or not rf.resolve().is_relative_to(rdir_resolved):
            continue
        doc = bounded_read_json(rf, limit, operation="load_recipes_dir")
        rid = str(doc.get("recipe_id") or rf.stem) if isinstance(doc, dict) else rf.stem
        loaded[rid] = (rf, doc)
    return loaded


@dataclass(frozen=True, slots=True)
class WorkspaceSnapshot:
    """Authoritative single-pass snapshot of microkernels, catalog, graph, memory & optional recipes."""

    root: Path
    microkernels: dict[str, dict[str, Any]]
    catalog: dict[str, Any]
    graph: dict[str, Any]
    memory: dict[str, Any]
    recipes: dict[str, tuple[Path, dict[str, Any]]] | None = None

# Capability taxonomy: child_capability -> (parent_concept, aliases)
CAPABILITY_ONTOLOGY: dict[str, tuple[str, tuple[str, ...]]] = {
    # Security / RE / Cloud / OSINT cluster
    "virustotal_enrichment": ("threat_intel", ("vt", "virustotal", "malware hash", "indicator reputation", "vtai")),
    "ioc_enrichment_planning": ("threat_intel", ("ioc", "threat intel", "indicator enrichment", "hash lookup")),
    "rdap_dns_ct_recon": ("osint_investigation", ("rdap", "whois", "dns", "doh", "crt.sh", "certificate transparency")),
    "media_exif_metadata": ("osint_investigation", ("exif", "gps", "jpeg", "png", "pdf metadata")),
    "case_custody_management": ("osint_investigation", ("case management", "case custody", "investigation ledger", "case-create", "workspace-init", "workspace init", "scaffold workspace")),
    "cloud_storage_linking": ("osint_investigation", ("gdrive", "google drive", "dropbox", "onedrive", "s3", "gcs", "cloud folder")),
    "osint_triage": ("osint_investigation", ("osint", "open source intelligence", "passive recon")),
    "ach_hypothesis_matrix": ("epistemic_analysis", ("ach", "competing hypotheses")),
    "independence_aware_corroboration": ("epistemic_analysis", ("corroboration", "independent sources", "syndication collapse", "subjective logic", "corroborate claim")),
    "isnad_lineage_export": ("epistemic_analysis", ("isnad", "claim lineage")),
    "geojson_export": ("spatial_intelligence", ("geojson", "coordinates", "gps export")),
    "binary_disassembly": ("reverse_engineering", ("disassembly", "disassemble", "reverse engineer", "firmware", "kernel driver")),
    "elf_pe_wasm_triage": ("reverse_engineering", ("elf", "pe", "apk", "wasm", "executable binary")),
    "entropy_and_strings": ("reverse_engineering", ("binary entropy", "ascii strings", "utf-16")),
    "yara_scan": ("reverse_engineering", ("yara", "malware signature")),
    "rol_reconstruction_proofs": ("reverse_engineering", ("reconstruction obligation", "rol", "canonical evidence")),
    "sarif_export": ("security_interchange", ("sarif export", "export sarif", "sarif/2.1.0")),
    "sarif_ingestion": ("security_forensics", ("ingest sarif", "sarif", "sarif correlation", "sarif aggregation")),
    "commit_diff_sast": ("security_forensics", ("commit diff", "sast", "patch security", "mantis")),
    "ast_taint_scan": ("security_forensics", ("taint", "ast vulnerability", "code injection", "sql injection", "xss")),
    "passive_network_diagnostics": ("security_forensics", ("network snapshot", "net diagnose")),
    "subnet_analysis": ("security_forensics", ("subnet", "cidr")),
    "redteam_eval": ("security_forensics", ("redteam", "adversarial eval")),
    "k8s_manifest_audit": ("infrastructure_security", ("kubernetes", "k8s", "manifest", "pod")),
    "k8s_rbac_audit": ("infrastructure_security", ("rbac", "clusterrole", "least privilege")),
    "live_drift_diff": ("infrastructure_security", ("desired vs live", "cluster drift")),
    "prometheus_slo_check": ("infrastructure_security", ("prometheus", "slo", "metrics")),
    "geojson_validation": ("spatial_intelligence", ("audit geojson", "featurecollection")),
    "crs_projection_audit": ("spatial_intelligence", ("crs", "epsg", "mercator", "projection", "reprojection")),
    "gis_engine_routing": ("spatial_intelligence", ("gis engine", "spatial routing", "14 gis")),
    "hazard_simulation": ("spatial_intelligence", ("hazard", "flood", "heatmap", "spatial grid")),
    "telemetry_spatial_resolution": ("spatial_intelligence", ("ads-b", "ais", "telemetry", "track", "haversine")),
    # Knowledge / Ontology / Memory / Literature cluster
    "kg_triple_fusion": ("knowledge_engineering", ("knowledge graph", "fuse triples", "knowledge graph fusion", "graph merge", "property triples", "fusion")),
    "gruber_ontology_validation": ("knowledge_engineering", ("gruber", "ontology design", "conceptual model")),
    "cypher_linting": ("knowledge_engineering", ("neo4j", "cypher", "unwind", "property graph")),
    "sql_cte_verification": ("knowledge_engineering", ("sql cte", "recursive cte", "hierarchy query")),
    "property_graph_ingestion": ("knowledge_engineering", ("graph etl", "ingest triples")),
    "formal_dialog_closure": ("ontology_reasoning", ("dialog", "prolog", "transitive closure", "closed-world", "bridge-aliases", "alias bridge", "same_as", "undirected")),
    "shacl_policy_filtering": ("ontology_reasoning", ("shacl", "shacl-af", "policy filter")),
    "laya_entropy_ranking": ("ontology_reasoning", ("laya", "attribute entropy")),
    "provo_explainability": ("ontology_reasoning", ("prov-o", "explainability", "audit trail")),
    "bitemporal_as_of_query": ("ontology_reasoning", ("as_of", "bitemporal query", "temporal closure")),
    "cycle_safe_subclass_check": ("ontology_reasoning", ("subclassof", "cycle check", "dag closure")),
    "ebbinghaus_memory_decay": ("memory_governance", ("ebbinghaus", "decay", "forgetting curve", "retention", "temporal memory")),
    "minhash_lsh_dedup": ("memory_governance", ("minhash", "lsh", "entity dedup", "fuzzy dedup")),
    "rrf_mmr_reranking": ("memory_governance", ("rrf", "mmr", "reciprocal rank")),
    "okf_bm25_scoping": ("memory_governance", ("okf", "bm25", "working memory")),
    "epistemic_promotion": ("memory_governance", ("promotion gate", "8-state lifecycle")),
    "brain_artifact_mining": ("memory_governance", ("brain artifacts", "foreign brain")),
    "temp_sandbox_salvage": ("memory_governance", ("temp salvage", "pytest sandbox", "ephemeral artifacts")),
    "timeline_reconstruction": ("memory_governance", ("timeline", "execution trace")),
    "questio_dialectical_gate": ("epistemic_analysis", ("questio", "aquinas", "objections")),
    "verbatim_quote_verification": ("knowledge_distillation", ("verbatim quotes", "quote check", "repo distiller")),
    "trajectory_harvesting": ("knowledge_distillation", ("conversation trajectory", "harvest trajectory")),
    "knowledge_item_staging": ("knowledge_distillation", ("knowledge item", "stage ki", "dual-file ki")),
    "isnad_source_anchoring": ("epistemic_analysis", ("source anchor", "isnad chain")),
    "book_chapter_distillation": ("knowledge_distillation", ("book", "textbook", "chapter", "non-fiction", "paper")),
    "vtt_transcript_mining": ("knowledge_distillation", ("vtt", "lecture", "video transcript", "captions")),
    "dual_lens_analysis": ("knowledge_distillation", ("dual lens", "textual vs conceptual")),
    "tfidf_concept_linking": ("knowledge_distillation", ("tf-idf", "concept links")),
    "isnad_vault_verification": ("knowledge_distillation", ("vault verification", "book citation")),
    # Architecture / Kernel / Context / Agents / Data / Docs
    "ast_hotspot_scan": ("architecture_analysis", ("hotspot", "god object", "fanout", "large module")),
    "dependency_dag_mapping": ("architecture_analysis", ("dependency dag", "import cycle", "coupling")),
    "monolith_split_planning": ("architecture_analysis", ("split plan", "strangler", "refactor monolith")),
    "deep_module_seams": ("architecture_analysis", ("deep module", "ousterhout", "seam")),
    "blast_radius_analysis": ("architecture_analysis", ("blast radius", "impact analysis")),
    "ast_doc_sync": ("documentation_engineering", ("ast doc sync", "symbol drift", "symbol parity", "doc parity", "docs parity", "documentation parity", "code documentation")),
    "diataxis_lint": ("documentation_engineering", ("diataxis", "tutorial", "explanation", "reference")),
    "openapi_validation": ("documentation_engineering", ("openapi", "mdx", "api spec")),
    "diagram_topology_check": ("documentation_engineering", ("diagram", "mermaid", "architecture diagram")),
    "doc_link_audit": ("documentation_engineering", ("broken link", "markdown links")),
    "prompt_budget_audit": ("context_engineering", ("agents.md bloat", "rule 11", "line budget", "prompt budget")),
    "token_compression": ("context_engineering", ("compress log", "token compression", "reduce tokens")),
    "bloat_detection": ("context_engineering", ("context bloat", "context rot")),
    "link_collision_scan": ("context_engineering", ("rule collision", "contradictory instruction")),
    "smartcrusher_pruning": ("context_engineering", ("smartcrusher", "headroom", "middle-out")),
    "data_contract_validation": ("data_engineering", ("data contract", "schema validation", "column contract", "contract drift", "diff-contracts", "contract types", "data typing")),
    "tabular_profiling": ("data_engineering", ("csv", "tsv", "profile dataset", "golden record", "infer-schema", "schema inference", "infer schema", "logical types")),
    "medallion_pipeline": ("data_engineering", ("medallion", "bronze", "silver", "gold", "lakehouse")),
    "sql_dag_verification": ("data_engineering", ("garf", "sql dag", "lineage query")),
    "pii_column_detection": ("data_engineering", ("pii", "personal data column", "privacy audit")),
    "servicekey_dag_audit": ("kernel_engineering", ("servicekey", "ioc", "provides", "requires")),
    "ast_mirror_parity": ("kernel_engineering", ("mirror parity", "doc mirror")),
    "dataclass_rule12_audit": ("kernel_engineering", ("rule 12", "slotted", "frozen dataclass", "type hygiene", "python ast", "audit-types", "type annotation", "any leak", "type ignore")),
    "shift_left_security_scan": ("kernel_engineering", ("shift-left", "pre-commit security", "driver facet")),
    "plugin_contract_verification": ("kernel_engineering", ("harnessplugin", "plugin contract")),
    "four_axis_repo_audit": ("plugin_engineering", ("4-axis", "four-axis", "external repo audit")),
    "plugin_scaffolding_validation": ("plugin_engineering", ("plugin forge", "scaffold plugin", "manifest check")),
    "zero_fork_config_check": ("plugin_engineering", ("zero-fork", "zero fork", "bridge wrapper")),
    "bridge_pruning": ("plugin_engineering", ("prune bridge", "adapter trim")),
    "reliability_calibration": ("agent_reliability", ("reliability", "calibration", "t0-t4")),
    "uncertainty_auditing": ("agent_reliability", ("uncertainty", "entropy bound", "logprobs")),
    "paired_ttest_eval": ("agent_reliability", ("paired t-test", "statistical significance", "p-value")),
    "ece_brier_scoring": ("agent_reliability", ("ece", "brier score", "confidence error")),
    "agent_release_gates": ("agent_reliability", ("release gate", "five levels")),
    "session_tree_audit": ("agent_runtime", ("session tree", "jsonl session", "pi harness")),
    "permission_tier_check": ("agent_runtime", ("4-tier permission", "tool permission", "shim")),
    "symlink_sandbox_guard": ("agent_runtime", ("symlink escape", "workspace jail", "path confinement")),
    "antagonistic_review_gate": ("agent_runtime", ("elephant-goldfish", "antagonistic review")),
    "shim_command_precedence": ("agent_runtime", ("command precedence", "deterministic routing")),
    "isolated_task_workspace": ("agent_runtime", ("isolated workspace", "task workspace", "workspace snapshot", "workspace restore", "workspace promote", "isolation then sync")),
    "untrusted_output_shield": ("agent_runtime", ("injection shield", "prompt injection", "untrusted output", "untrusted envelope", "data not instructions")),
    "blood_effects_gate": ("agent_runtime", ("blood effects", "effect checker", "needs fails", "provide fake", "property test gate", "replay token", "shrinking")),
    "negative_control_evidence": ("agent_runtime", ("negative control", "negative-control", "discriminating control", "manufactured verification", "always-pass checker")),
    "step_budget_governor": ("agent_runtime", ("step budget", "step-budget", "wrap up", "wrap_up", "graceful termination", "tool stripping", "budget_exhausted")),
    "operator_steering_inbox": ("agent_runtime", ("steering inbox", "operator steering", "steering message", "boundary delivery", "steering_policy_conflict", "terminated_by_operator")),
    "policy_compile_canonical_hash": ("agent_runtime", ("policy compile", "canonical hash", "policy drift", "surface policy", "polc:", "policy_consistent")),
    "capability_contracts_scorecards": ("agent_runtime", ("capability contract", "capability contracts", "scorecard", "held out scorecard", "capc:", "caps:", "capability scorecard gate")),
    "time_window_bounds": ("agent_runtime", ("time window", "time-window", "blackout window", "resume_at", "unrestricted_by_shape", "twb:", "twd:", "twp:")),
    "fleet_scope_score": ("agent_runtime", ("fleet scope", "scopebench", "scope adherence", "non_discriminating", "unmeasured share", "fsco:", "fscp:", "fleet_adherent")),
    "compass_evolution": ("agent_evolution", ("harnesscompass", "r3", "evolutionary loop")),
    "five_part_diagnostics": ("agent_evolution", ("5-part diagnostic", "harness diagnostic")),
    "endogenous_reflection": ("agent_evolution", ("reflection", "trajectory diagnosis")),
    "pareto_candidate_scoring": ("agent_evolution", ("pareto", "multi-objective tradeoff")),
    "wilson_skill_assurance": ("meta_skills", ("wilson", "pass^k", "binomial interval", "skill assurance")),
    "skill_md_linting": ("meta_skills", ("skill.md", "skill lint")),
    "card_md_validation": ("meta_skills", ("card.md", "rule 37")),
    "skill_scaffolding_dryrun": ("meta_skills", ("scaffold skill", "new skill")),
    "uplift_evaluation": ("meta_skills", ("skill uplift", "eval assurance")),
    "corpus_to_skill_compiler": ("meta_skills", ("corpus to skill", "corpus compiler", "skill proposal")),
    "worktree_swarm_consensus": ("swarm_orchestration", ("worktree swarm", "orca", "multi-agent swarm")),
    "serial_turn_scheduling": ("swarm_orchestration", ("serial queue", "turn schedule", "multi-bot")),
    "borda_payoff_voting": ("swarm_orchestration", ("borda", "consensus voting", "payoff matrix")),
    "ann_textual_backprop": ("swarm_orchestration", ("textual backprop", "ann backprop")),
    "byzantine_fault_tolerance": ("swarm_orchestration", ("byzantine", "fault tolerance", "consensus")),
    "circuit_mna_simulation": ("electronics_engineering", ("circuit simulation", "mna", "bode plot", "transient", "rc lowpass", "spice")),
    "schematic_erc_check": ("electronics_engineering", ("erc", "electrical rules check", "floating pin", "led resistor", "schematic check")),
    "smd_eia96_decoding": ("electronics_engineering", ("eia-96", "eia96", "smd resistor", "resistor color band", "capacitor code")),
    "logic_level_shifter_check": ("electronics_engineering", ("logic level", "jedec", "3.3v", "5v", "level shifter", "cmos margin")),
    "mosfet_gate_drive_check": ("electronics_engineering", ("mosfet", "gate drive", "vgs", "rds_on", "ohmic region")),
    "component_cross_reference": ("electronics_engineering", ("ic cross reference", "component lookup", "pinout", "timer ic")),
    "em_physics_motor_sim": ("electronics_engineering", ("electromagnetics", "inductor", "motor torque", "back emf", "capacitor charge")),
    "pcb_dfm_bom_audit": ("electronics_engineering", ("pcb dfm", "jlcpcb", "bom", "trace width", "ipc-2221", "enclosure")),
    "multiview_eda_sync": ("electronics_engineering", ("multiview", "3d view", "schematic to pcb", "netlist sync")),
    "electronics_video_resources": ("electronics_engineering", ("electronics websites", "benchtwin", "curvo studio", "circflow", "crumb")),
    "usb_serial_device_bridge": ("electronics_engineering", ("usb", "serial", "com port", "esp32", "esptool", "mpremote", "uart", "rp2040", "pico")),
    "bluetooth_ble_gatt_bridge": ("electronics_engineering", ("bluetooth", "ble", "gatt", "bleak", "rfcomm", "spp", "beacon")),
    "wifi_iot_mqtt_rpi_bridge": ("electronics_engineering", ("raspberry pi", "mdns", "ssdp", "mqtt", "home assistant", "wled", "shelly", "tasmota", "webrepl", "device map", "network map")),
    "device_snapshot_extraction": ("electronics_engineering", ("snapshot", "system dump", "firmware dump", "flash dump", "extract data", "smart device backup", "mpremote fs")),
    "neural_backprop_calculus": ("ml_engineering", ("mlp", "backprop", "gradient check", "finite difference", "xavier", "neural network")),
    "sparse_topk_optimization": ("ml_engineering", ("topk", "deepselect", "sparse attention", "denormal", "kernel dispatch")),
    "survival_censoring_analysis": ("ml_engineering", ("survival analysis", "kaplan-meier", "log-rank", "right censored", "cox ph")),
    "dataset_shard_planning": ("ml_engineering", ("dataset shards", "parquet", "arrow", "zero-leakage", "train val test split")),
    "compute_model_sizing": ("ml_engineering", ("vram", "kv cache", "model sizing", "thinking budget", "bf16", "quantization")),
    "ml_bundle_kg_projection": ("ml_engineering", ("mlops bundle", "ml triples", "ml pipeline")),
    "ui_primitive_aria_audit": ("interface_engineering", ("headless primitive", "wai-aria", "ssr isolation", "rtl parity", "controlled default")),
    "webmcp_bridge_guard": ("interface_engineering", ("webmcp", "data-agent-secret", "data-agent-hidden", "data-agent-confirm")),
    "gradio_dag_validation": ("interface_engineering", ("gradio blocks", "reactive dag", "session state", "concurrency queue")),
    "streaming_sse_cors_audit": ("interface_engineering", ("sse stream", "cors preflight", "vercel edge", "gemini streaming", "abort controller")),
    "hyperframes_timeline_compiler": ("interface_engineering", ("hyperframes", "gsap", "video timeline", "16:9 storyboard", "motion graphics")),
    "desktop_ax_tree_routing": ("interface_engineering", ("desktop accessibility", "ax tree", "qualified ref", "agent-desktop")),
    "ui_pattern_reference_lookup": ("ui_ux_design_systems", ("ui pattern", "interaction pattern", "pattern library", "pattern guidance", "open-ui")),
    "a11y_touch_target_gate": ("ui_ux_design_systems", ("touch target", "hit area", "24px", "44px", "wcag 2.5.8")),
    "a11y_keyboard_gate": ("ui_ux_design_systems", ("keyboard navigation", "focus trap", "positive tabindex", "focus-visible", "escape exit")),
    "a11y_reduced_motion_gate": ("ui_ux_design_systems", ("reduced motion", "prefers-reduced-motion", "flash rate", "motion gate")),
    "design_token_inventory": ("ui_ux_design_systems", ("design token", "css custom property", "dtcg", "token inventory")),
    "component_inventory_in_place": ("ui_ux_design_systems", ("component inventory", "declared root", "ui inventory")),
    "local_and_cloud_storage_portal": ("portal_connectors", ("local storage", "cloud storage", "s3", "gcs", "azure blob", "google drive", "sharepoint", "dropbox", "data silo")),
    "sqlite_readonly_sql_portal": ("portal_connectors", ("sqlite", "readonly sql", "sql query", "database connector")),
    "database_and_silo_connector_audit": ("portal_connectors", ("postgres", "mysql", "snowflake", "bigquery", "duckdb", "mongodb", "data source connector", "portal hub")),
    "mcp_server_gateway_bridge": ("portal_connectors", ("mcp", "model context protocol", "json-rpc", "mcp server", "sidecar", "gateway dispatcher")),
    "acp_a2a_agent_handoff": ("portal_connectors", ("acp", "a2a", "agent to agent", "agent card", "agent handoff", "agent communication protocol")),
    "portal_registry_and_kg_projection": ("portal_connectors", ("portal registry", "portal-hub", "universal connector")),
    "semantic_answerability_gate": ("ontology_reasoning", ("check answerable", "answerable", "unanswerable", "hallucinated sql guard")),
    "certified_metric_governance": ("ontology_reasoning", ("certified metric", "metric definition", "semantic owner", "schema drift", "minimum viable ontology")),
    "kinetic_typed_action_gate": ("portal_connectors", ("kinetic action", "typed action", "human approval gate", "undo gate", "no raw write sql")),
    "mcp_acp_transport_audit": ("portal_connectors", ("mcp audit", "acp audit", "http fetch audit", "graphql audit", "transport spec")),
    "linguistic_fingerprinting": ("linguistic_forensics", ("linguistic fingerprint", "mendenhall", "punctuation profile", "type-token ratio", "syntactic cadence")),
    "authorship_attribution_stylometry": ("linguistic_forensics", ("stylometry", "authorship attribution", "kilgariff", "chi-squared", "craig zeta", "zeta contrast")),
    "rolling_delta_shift_detection": ("linguistic_forensics", ("rolling delta", "ghostwriting", "authorship shift", "stylistic volatility")),
    "impostors_authorship_verification": ("linguistic_forensics", ("impostors method", "authorship verification", "mfw bootstrap")),
    "statistical_watermark_decoding": ("linguistic_forensics", ("watermark", "zero-width", "invisible unicode", "z-score watermark", "stetho")),
    "epistemic_veracity_scoring": ("linguistic_forensics", ("normalized trust score", "nts", "burstiness", "shannon entropy", "synthetic source", "sda")),
    "rhetorical_contradiction_audit": ("linguistic_forensics", ("rhetorical anomaly", "emphatic qualifiers", "non-contracted denials", "claim contradiction", "logic auditor")),
    "statistical_eda_profiling": ("data_analysis_and_visualization", ("eda", "exploratory data analysis", "descriptive statistics", "quantiles", "iqr outliers", "histogram binning")),
    "correlation_and_regression": ("data_analysis_and_visualization", ("pearson correlation", "spearman", "linear regression", "ols trendline", "fisher ci")),
    "categorical_chi_square_testing": ("data_analysis_and_visualization", ("chi-square", "cramers v", "contingency table", "hypothesis test")),
    "svg_chart_rendering": ("data_analysis_and_visualization", ("svg chart", "scatter plot", "bar chart", "correlation heatmap", "line chart")),
    "vega_lite_spec_generation": ("data_analysis_and_visualization", ("vega-lite", "vega lite", "declarative chart spec")),
    "offline_html_viz_reporting": ("data_analysis_and_visualization", ("html chart report", "visual analytics", "eda report")),
    "strict_retry_error_taxonomy": ("agent_reliability", ("retry taxonomy", "error classification", "strict retry", "transient error")),
    "fail_closed_safety_refusal": ("agent_reliability", ("fail closed", "safety refusal", "refusal gate", "halt unsafe")),
    "content_addressed_prefix_calltrace": ("context_engineering", ("prefix calltrace", "content addressed", "prompt cache", "calltrace")),
    "transactional_transcript_last_good": ("context_engineering", ("transactional transcript", "last good", "rollback transcript")),
    "overflow_only_compaction": ("context_engineering", ("overflow compaction", "context overflow", "token budget compaction")),
    "session_local_mcp_fail_closed": ("portal_connectors", ("session local mcp", "fail closed mcp", "mcp session")),
    "external_mcp_gateway_port": ("portal_connectors", ("mcp_gateway/1", "external mcp gateway", "bind-mcp", "kuku-remote")),
    "typed_api_surface_discovery": ("portal_connectors", ("api surface", "openapi", "html forms", "typed ports", "undeclared endpoint", "discover-api")),
    "quota_aware_model_gateway": ("portal_connectors", ("model gateway", "quota aware", "looped model", "route-model", "routing decision")),
    "lazy_mcp_cli_manifest": ("portal_connectors", ("lazy mcp", "cli manifest", "mcp tool discovery")),
    "subprocess_env_scrubbing": ("portal_connectors", ("env scrubbing", "scrub environment", "subprocess isolation")),
    "tempfile_user_lifecycle_hooks": ("agent_runtime", ("lifecycle hooks", "tempfile hooks", "user hooks")),
    "private_git_alternates_snapshots": ("agent_runtime", ("git alternates", "private snapshots", "isolated snapshot")),
    "repo_instruction_trust_gate": ("agent_runtime", ("instruction trust", "trust gate", "repo instructions")),
    "external_alternates_rollback_safety": ("agent_evolution", ("alternates rollback", "rollback safety", "external alternates")),
    "grove_revision_gate": ("agent_evolution", ("grove", "lesson record", "tool instruction revision", "confidence interval gate", "rollback revision")),
    "patchbay_session_graph": ("agent_runtime", ("patchbay", "session graph", "repeated work", "replay scrub", "approval-wait")),
    "fleet_budget_ledger": ("agent_runtime", ("budget ledger", "fleet budget", "cap_pct", "debit binding", "over-budget", "spend coverage")),
    "evidence_change_packet": ("agent_runtime", ("change packet", "evidence packet", "packet seal", "coverage honesty", "overclaim")),
    "destructive_command_guard": ("agent_runtime", ("destructive command", "command guard", "force-push", "reset --hard", "approval token", "obfuscated destructive")),
    "webxtract_html_extraction": ("knowledge_distillation", ("webxtract", "html extraction", "offline html", "clean text", "html.parser")),
    "spannercg_code_graph": ("architecture", ("spannercg", "code graph", "who calls", "what imports", "incremental re-index", "cdc-lite")),
    "governed_memory_promotion": ("memory_and_epistemics", ("memory promotion", "promotion gate", "provenance expiry contradiction", "demotion", "rollback")),
}

PARENT_DOMAINS: dict[str, tuple[str, ...]] = {
    "data_analysis_and_visualization": ("software_engineering", ("data analysis", "data visualization", "exploratory statistics", "charting")),
    "threat_intel": ("security_investigation", ("threat intelligence", "malware analysis", "ioc enrichment")),
    "osint_investigation": ("security_investigation", ("public records", "digital investigation", "attribution")),
    "linguistic_forensics": ("security_investigation", ("stylometry", "authorship attribution", "linguistic forensics", "watermark detection", "rhetorical audit")),
    "reverse_engineering": ("security_investigation", ("static binary analysis", "malware reverse engineering")),
    "security_forensics": ("security_investigation", ("application security", "vulnerability triage", "forensics")),
    "infrastructure_security": ("security_investigation", ("cloud security", "cluster security", "container posture")),
    "security_interchange": ("security_investigation", ("security reporting", "standardized findings")),
    "spatial_intelligence": ("geospatial_reasoning", ("geospatial", "location analytics", "mapping")),
    "knowledge_engineering": ("knowledge_reasoning", ("graph database", "semantic fusion", "ontology engineering")),
    "ontology_reasoning": ("knowledge_reasoning", ("formal logic", "symbolic reasoning", "policy governance")),
    "epistemic_analysis": ("knowledge_reasoning", ("evidence evaluation", "lineage", "hypothesis testing")),
    "memory_governance": ("knowledge_reasoning", ("agent memory", "temporal retrieval", "experience store")),
    "knowledge_distillation": ("knowledge_reasoning", ("corpus extraction", "knowledge synthesis")),
    "architecture_analysis": ("software_engineering", ("software architecture", "modularity", "code structure")),
    "documentation_engineering": ("software_engineering", ("developer docs", "technical documentation")),
    "context_engineering": ("software_engineering", ("token optimization", "prompt efficiency")),
    "data_engineering": ("software_engineering", ("analytics engineering", "lakehouse etl", "tabular analytics")),
    "kernel_engineering": ("software_engineering", ("microkernel", "ioc", "plugin contracts")),
    "plugin_engineering": ("software_engineering", ("plugin authoring", "repository bridging")),
    "agent_reliability": ("agent_governance", ("evaluation", "benchmarking", "reliability")),
    "agent_runtime": ("agent_governance", ("runtime sandbox", "guardrails", "execution governance")),
    "agent_evolution": ("agent_governance", ("self-improvement", "harness optimization")),
    "meta_skills": ("agent_governance", ("skill engineering", "skill quality")),
    "swarm_orchestration": ("agent_governance", ("multi-agent coordination", "swarm consensus")),
    "electronics_engineering": ("engineering_simulation", ("electronics engineering", "circuit simulation", "pcb dfm", "hardware design")),
    "ml_engineering": ("machine_learning", ("machine learning", "neural calculus", "survival modeling", "model sizing")),
    "interface_engineering": ("ui_and_multimodal", ("ui primitives", "interactive interfaces", "streaming ui", "accessibility")),
    "ui_ux_design_systems": ("ui_and_multimodal", ("ui patterns", "design systems", "design tokens", "touch targets", "reduced motion")),
    "portal_connectors": ("integration_and_io", ("portal hub", "data connectors", "mcp", "acp", "a2a", "databases", "cloud storage", "data silos")),
}


def _dialog_atom(text: str) -> str:
    return text.lower().replace("-", "_").replace("/", "_").replace(":", "_").replace(".", "_")


def compile_landscape_graph(
    workspace_root: str | Path,
    *,
    catalog: dict[str, Any] | None = None,
    microkernels: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compile all microkernels, port contracts, taxonomy, and recipes into a typed graph."""
    root = Path(workspace_root).resolve()
    catalog = catalog if catalog is not None else build_catalog(root)
    microkernels = microkernels if microkernels is not None else load_all_microkernels(root)
    cat_by_name = {h["harness"]: h for h in catalog["harnesses"]}

    triples: list[dict[str, Any]] = []
    cap_nodes: dict[str, dict[str, Any]] = {}
    harness_nodes: dict[str, dict[str, Any]] = {}
    snap_edges: list[dict[str, Any]] = []
    delegations: list[dict[str, Any]] = []
    out_of_scope: list[dict[str, Any]] = []
    taxonomy_edges: list[dict[str, str]] = []

    # 1. Populate ontology taxonomy nodes & SUB_CAPABILITY_OF edges
    for parent, (grandparent, aliases) in sorted(PARENT_DOMAINS.items()):
        cap_nodes[parent] = {"id": parent, "parent": grandparent, "aliases": list(aliases)}
        taxonomy_edges.append({"child": parent, "parent": grandparent})
        triples.append({
            "subject": f"cap:{parent}",
            "predicate": "SUB_CAPABILITY_OF",
            "object": f"cap:{grandparent}",
            "provenance": "comp:capability_ontology",
            "inferred": False,
        })
        if grandparent not in cap_nodes:
            cap_nodes[grandparent] = {"id": grandparent, "parent": None, "aliases": [grandparent.replace("_", " ")]}

    for cap_id, (parent, aliases) in sorted(CAPABILITY_ONTOLOGY.items()):
        cap_nodes[cap_id] = {"id": cap_id, "parent": parent, "aliases": list(aliases)}
        taxonomy_edges.append({"child": cap_id, "parent": parent})
        triples.append({
            "subject": f"cap:{cap_id}",
            "predicate": "SUB_CAPABILITY_OF",
            "object": f"cap:{parent}",
            "provenance": "comp:capability_ontology",
            "inferred": False,
        })

    # 2. Populate harnesses, capabilities, ports, CLI tools, snap edges & inhibitory boundaries
    for hname in sorted(microkernels):
        mk = microkernels[hname]
        c_entry = cat_by_name[hname]
        prov = f"comp:microkernel:{hname}"
        cli_cmds = extract_cli_commands(root / hname / c_entry["cli"])

        node_obj: dict[str, Any] = {
            "harness": hname,
            "domain": mk["charter"]["domain"],
            "icm_form": mk["charter"]["icm_form"],
            "purpose": mk["charter"]["purpose"],
            "epistemic_stance": mk["charter"]["epistemic_stance"],
            "capabilities": list(mk["capabilities"]),
            "requires_ports": list(mk["snap_protocol"]["requires"]),
            "provides_ports": list(mk["snap_protocol"]["provides"]),
            "default_entrypoint": mk["snap_protocol"]["default_entrypoint"],
            "cli": c_entry["cli"],
            "cli_commands": [c["command"] for c in cli_cmds],
            "domain_tags": list(c_entry.get("domain_tags") or []),
            "invariants": list(mk["invariants"]),
            "stages": list(mk["task_loop"]["stages"]),
        }
        port_adapters = mk["snap_protocol"].get("port_adapters")
        if port_adapters:
            node_obj["port_adapters"] = dict(port_adapters)
        harness_nodes[hname] = node_obj

        triples.append({"subject": hname, "predicate": "BELONGS_TO", "object": f"domain:{mk['charter']['domain']}", "provenance": prov, "inferred": False})
        for cap in mk["capabilities"]:
            if cap not in cap_nodes:
                cap_nodes[cap] = {"id": cap, "parent": mk["charter"]["domain"], "aliases": [cap.replace("_", " ")]}
            triples.append({"subject": hname, "predicate": "ACTIVATES", "object": f"cap:{cap}", "provenance": prov, "inferred": False})
        for rp in mk["snap_protocol"]["requires"]:
            triples.append({"subject": hname, "predicate": "REQUIRES", "object": f"port:{rp}", "provenance": prov, "inferred": False})
        for pp in mk["snap_protocol"]["provides"]:
            triples.append({"subject": hname, "predicate": "COMPLEMENTS", "object": f"port:{pp}", "provenance": prov, "inferred": False})
        for inv in mk["invariants"]:
            triples.append({"subject": hname, "predicate": "MANDATES", "object": f"inv:{inv['name']}", "provenance": prov, "inferred": False})

        # Outgoing snap rules + catalog port edges
        seen_snap_keys: set[tuple[str, str, str]] = set()
        for rule in mk["snap_protocol"].get("snap_rules") or []:
            tgt = str(rule["target_harness"])
            port = str(rule["port"])
            rel = str(rule.get("relation") or "FEEDS")
            key = (hname, tgt, port)
            seen_snap_keys.add(key)
            edge_obj = {
                "from": hname,
                "to": tgt,
                "port": port,
                "relation": rel,
                "producer_cmd": str(rule.get("producer_cmd") or "kg-export"),
                "consumer_cmd": str(rule.get("consumer_cmd") or "fuse"),
                "condition": str(rule.get("condition") or ""),
            }
            snap_edges.append(edge_obj)
            triples.append({"subject": hname, "predicate": rel, "object": tgt, "provenance": prov, "inferred": False, "metadata": {"port": port}})

        for conn in catalog["connections"]:
            if conn["from"] == hname:
                key = (hname, conn["to"], conn["port"])
                if key not in seen_snap_keys:
                    seen_snap_keys.add(key)
                    dst_mk = microkernels.get(conn["to"], {})
                    dst_adapters = (dst_mk.get("snap_protocol") or {}).get("port_adapters") or {}
                    cons_adapter = dst_adapters.get(f"{conn['port']}:consumer") or {}
                    default_cons_cmd = (
                        "fuse"
                        if conn["to"] == "harness-knowledge-graph"
                        else ("query-dialog" if conn["to"] == "harness-ontology-spider" else "run-pipeline")
                    )
                    cons_cmd = str(cons_adapter.get("cmd") or default_cons_cmd)
                    edge_obj = {
                        "from": hname,
                        "to": conn["to"],
                        "port": conn["port"],
                        "relation": "FEEDS",
                        "producer_cmd": "kg-export" if conn["port"] == "kg_triples/1" else "run-pipeline",
                        "consumer_cmd": cons_cmd,
                        "condition": f"Typed catalog edge over {conn['port']}",
                    }
                    snap_edges.append(edge_obj)
                    triples.append({"subject": hname, "predicate": "FEEDS", "object": conn["to"], "provenance": "comp:catalog", "inferred": False, "metadata": {"port": conn["port"]}})

        # Inhibitory boundaries & redirections
        for bd in mk["refuse_and_delegate"]:
            cap = str(bd["capability"])
            tgt = bd.get("target_harness")
            keywords = [str(k).lower() for k in (bd.get("keywords") or [])]
            oos_rec = {"harness": hname, "capability": cap, "keywords": keywords, "target_harness": tgt, "reason": str(bd["reason"])}
            out_of_scope.append(oos_rec)
            triples.append({"subject": f"cap:{cap}", "predicate": "OUT_OF_SCOPE_FOR", "object": hname, "provenance": prov, "inferred": False})
            if tgt:
                delegations.append({"from": hname, "to": str(tgt), "for_capability": cap, "reason": str(bd["reason"])})
                triples.append({"subject": hname, "predicate": "DELEGATES_TO", "object": str(tgt), "provenance": prov, "inferred": False, "metadata": {"capability": cap}})

    # 3. Catalog checked-in recipes as verified multi-hop archetypes
    recipes: list[dict[str, Any]] = []
    for rid, (rp, rdata) in load_recipes_dir(root / "recipes").items():
        if isinstance(rdata, dict):
            recipes.append({
                "recipe_id": rdata.get("recipe_id", rid),
                "path": f"recipes/{rp.name}",
                "description": rdata.get("description", ""),
                "harnesses": [s["harness"] for s in (rdata.get("steps") or []) if isinstance(s, dict) and s.get("harness")],
            })

    declared_caps_total = sum(len(h["capabilities"]) for h in harness_nodes.values())
    declared_caps_unique = len({c for h in harness_nodes.values() for c in h["capabilities"]})

    body = {
        "schema": LANDSCAPE_GRAPH_SCHEMA,
        "subject": "spawned-harnesses:landscape",
        "harness_count": len(harness_nodes),
        "capability_count": len(cap_nodes),
        "declared_capability_count": declared_caps_total,
        "unique_declared_capability_count": declared_caps_unique,
        "ontology_capability_count": len(cap_nodes),
        "snap_edge_count": len(snap_edges),
        "delegation_count": len(delegations),
        "triple_count": len(triples),
        "harnesses": harness_nodes,
        "capabilities": cap_nodes,
        "taxonomy": taxonomy_edges,
        "snap_edges": sorted(snap_edges, key=lambda e: (e["from"], e["to"], e["port"])),
        "out_of_scope": out_of_scope,
        "delegations": delegations,
        "recipes": recipes,
        "triples": triples,
    }
    return {**body, "landscape_sha256": sha256_hex(canonical_json(body))}


def render_landscape_dialog(graph: dict[str, Any]) -> str:
    """Render `.dialog` binary facts natively queryable by `harness-ontology-spider`."""
    lines = [
        "% Auto-generated Spawned-Harnesses Landscape Ontology (.dialog)",
        "% Compatible with harness-ontology-spider dialog_reasoner.py",
        "",
    ]
    for hname, h in sorted(graph["harnesses"].items()):
        ha = _dialog_atom(hname)
        lines.append(f"belongs_to({ha}, {_dialog_atom(h['domain'])}).")
        for cap in h["capabilities"]:
            lines.append(f"activates({ha}, {_dialog_atom(cap)}).")
        for rp in h["requires_ports"]:
            lines.append(f"requires_port({ha}, {_dialog_atom(rp)}).")
        for pp in h["provides_ports"]:
            lines.append(f"provides_port({ha}, {_dialog_atom(pp)}).")
    lines.append("")
    for edge in graph["taxonomy"]:
        lines.append(f"sub_capability({_dialog_atom(edge['child'])}, {_dialog_atom(edge['parent'])}).")
    lines.append("")
    for edge in graph["snap_edges"]:
        pred = edge["relation"].lower()
        lines.append(f"{pred}({_dialog_atom(edge['from'])}, {_dialog_atom(edge['to'])}).")
    lines.append("")
    for bd in graph["out_of_scope"]:
        lines.append(f"out_of_scope({_dialog_atom(bd['harness'])}, {_dialog_atom(bd['capability'])}).")
        if bd.get("target_harness"):
            lines.append(f"delegates_to({_dialog_atom(bd['harness'])}, {_dialog_atom(bd['target_harness'])}).")
    lines.append("")
    return "\n".join(lines)


def render_landscape_cypher(graph: dict[str, Any]) -> str:
    """Render idempotent Cypher statements mirroring Brain Harness .harness/graph/."""
    lines = [
        "// Spawned-Harnesses Landscape Knowledge Graph (Cypher)",
        "",
    ]
    for hname, h in sorted(graph["harnesses"].items()):
        lines.append(
            f"MERGE (h:Harness {{name: {json.dumps(hname)}, domain: {json.dumps(h['domain'])}, icm_form: {json.dumps(h['icm_form'])}}});"
        )
    for edge in graph["taxonomy"]:
        lines.append(
            f"MERGE (c:Capability {{id: {json.dumps(edge['child'])}}}) "
            f"MERGE (p:Capability {{id: {json.dumps(edge['parent'])}}}) "
            "MERGE (c)-[:SUB_CAPABILITY_OF]->(p);"
        )
    for edge in graph["snap_edges"]:
        lines.append(
            f"MATCH (a:Harness {{name: {json.dumps(edge['from'])}}}), (b:Harness {{name: {json.dumps(edge['to'])}}}) "
            f"MERGE (a)-[:{edge['relation']} {{port: {json.dumps(edge['port'])}}}]->(b);"
        )
    for bd in graph["out_of_scope"]:
        lines.append(
            f"MATCH (h:Harness {{name: {json.dumps(bd['harness'])}}}) "
            f"MERGE (c:Capability {{id: {json.dumps(bd['capability'])}}}) "
            "MERGE (c)-[:OUT_OF_SCOPE_FOR]->(h);"
        )
        if bd.get("target_harness"):
            lines.append(
                f"MATCH (a:Harness {{name: {json.dumps(bd['harness'])}}}), (b:Harness {{name: {json.dumps(bd['target_harness'])}}}) "
                f"MERGE (a)-[:DELEGATES_TO {{capability: {json.dumps(bd['capability'])}}}]->(b);"
            )
    lines.append("")
    return "\n".join(lines)


def write_landscape_artifacts(workspace_root: str | Path) -> dict[str, Any]:
    """Compile and persist landscape_graph.json, landscape.dialog, and landscape_graph.cypher."""
    root = Path(workspace_root).resolve()
    cards_dir = root / "cards"
    cards_dir.mkdir(parents=True, exist_ok=True)
    graph = compile_landscape_graph(root)
    atomic_write_json(cards_dir / "landscape_graph.json", graph)
    atomic_write_text(cards_dir / "landscape.dialog", render_landscape_dialog(graph))
    atomic_write_text(cards_dir / "landscape_graph.cypher", render_landscape_cypher(graph))
    return graph


def load_workspace_snapshot(
    workspace_root: str | Path,
    *,
    include_memory: bool = True,
    prefer_compiled_graph: bool = False,
    include_recipes: bool = False,
    budgets: Budgets | None = None,
) -> WorkspaceSnapshot:
    """Load microkernels, catalog, landscape graph, and snap memory in a single deterministic pass."""
    root = Path(workspace_root).resolve()
    b = budgets or Budgets()
    microkernels = load_all_microkernels(root, budgets=b)
    catalog = build_catalog(root)
    graph_file = root / "cards" / "landscape_graph.json"
    if prefer_compiled_graph and graph_file.is_file():
        graph = bounded_read_json(graph_file, b.max_bytes, operation="load_landscape_graph")
    else:
        graph = compile_landscape_graph(root, catalog=catalog, microkernels=microkernels)
    if include_memory:
        memory = load_snap_memory(root / "cards" / "snap_memory.json", budgets=b)
    else:
        memory = {"schema": SNAP_MEMORY_SCHEMA, "episode_count": 0, "episodes": []}
    recipes = load_recipes_dir(root / "recipes", max_bytes=b.max_bytes) if include_recipes else None
    return WorkspaceSnapshot(
        root=root,
        microkernels=microkernels,
        catalog=catalog,
        graph=graph,
        memory=memory,
        recipes=recipes,
    )
