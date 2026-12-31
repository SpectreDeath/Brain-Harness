# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for harness-portal-hub delegating to pure-stdlib portal_core."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import click

_SCRIPT_DIR = Path(__file__).resolve().parent
_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
for _p in (_SCRIPT_DIR, _TOOLS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from portal_core.acp_bridge import route_acp_handoff, validate_agent_card  # noqa: E402
from portal_core.api_discovery import run_api_surface_manifest  # noqa: E402
from portal_core.connections import (  # noqa: E402
    adapt_connection,
    bind_connection,
    bind_external_mcp,
    bind_root,
    build_wiring_map,
    connections_health,
    discover_connections,
    export_connections,
    import_connections,
    list_connections,
    probe_connection,
    remove_connection,
    serve_connection,
    show_connection,
    verify_connection,
)
from portal_core.connectors import audit_connector_spec, audit_env_policy, fetch_local_source, query_sqlite_readonly  # noqa: E402
from portal_core.federated_hub_query import run_federated_hub_query_manifest  # noqa: E402
from portal_core.streamhouse_union import run_streamhouse_union_manifest  # noqa: E402
from portal_core.trust_tier_promotion import run_trust_tier_promotion_manifest  # noqa: E402
from portal_core.idempotent_merge import run_idempotent_merge_manifest  # noqa: E402
from portal_core.snapshot_asof import run_snapshot_asof_manifest  # noqa: E402
from portal_core.describe_before_query import run_describe_before_query_manifest  # noqa: E402
from portal_core.metric_caveat_semantics import run_metric_caveat_manifest  # noqa: E402
from portal_core.checkpointed_stream_ingest import run_stream_ingest_manifest  # noqa: E402
from portal_core.anti_rationalization_ledger import run_anti_rationalization_manifest  # noqa: E402
from portal_core.edge_provenance_tiers import run_edge_provenance_manifest  # noqa: E402
from portal_core.reuse_ladder_audit import run_reuse_ladder_manifest  # noqa: E402
from portal_core.doc_roundtrip_fidelity import run_doc_roundtrip_manifest  # noqa: E402
from portal_core.design_slop_detector import run_design_slop_manifest  # noqa: E402
from portal_core.compression_fidelity import run_compression_fidelity_manifest  # noqa: E402
from portal_core.guided_tour_coverage import run_guided_tour_manifest  # noqa: E402
from portal_core.skill_trigger_eval import run_skill_trigger_manifest  # noqa: E402
from portal_core.claim_citation_audit import run_claim_citation_manifest  # noqa: E402
from portal_core.knowledge_lifecycle import run_knowledge_lifecycle_manifest  # noqa: E402
from portal_core.contradiction_resolver import run_contradiction_resolver_manifest  # noqa: E402
from portal_core.retraction_derived_copies import run_retraction_manifest  # noqa: E402
from portal_core.adversarial_demotion_gate import run_demotion_manifest  # noqa: E402
from portal_core.ingest_scope_gate import run_ingest_scope_manifest  # noqa: E402
from portal_core.query_gap_honesty import run_query_gap_manifest  # noqa: E402
from portal_core.export_eligibility_guard import run_export_eligibility_manifest  # noqa: E402
from portal_core.vocabulary_elicitation import run_vocabulary_elicitation_manifest  # noqa: E402
from portal_core.reuse_audit import run_reuse_audit_manifest  # noqa: E402
from portal_core.ladder_rung_honesty import run_ladder_rung_manifest  # noqa: E402
from portal_core.competency_question_session import run_cqs_manifest  # noqa: E402
from portal_core.term_basket_import import run_tbi_manifest  # noqa: E402
from portal_core.vocab_overlap_mapping import run_vom_manifest  # noqa: E402
from portal_core.guardrail_checker_placement import run_gcp_manifest  # noqa: E402
from portal_core.relation_provenance_entity import run_rpe_manifest  # noqa: E402
from portal_core.conversion_loss_ledger import run_cll_manifest  # noqa: E402
from portal_core.unified_selector import run_us_manifest  # noqa: E402
from portal_core.selector_edit_plan import run_sep_manifest  # noqa: E402
from portal_core.explicit_format_binding import run_efb_manifest  # noqa: E402
from portal_core.scalar_type_fidelity import run_stf_manifest  # noqa: E402
from portal_core.recursive_search_coverage import run_rsc_manifest  # noqa: E402
from portal_core.merge_spread_conflict import run_msc_manifest  # noqa: E402
from portal_core.selector_dialect_migration import run_sdm_manifest  # noqa: E402
from portal_core.role_coverage_audit import run_rca_manifest  # noqa: E402
from portal_core.hot_reload_tx import run_hrtx_manifest  # noqa: E402
from portal_core.object_contract_parity import run_ocp_manifest  # noqa: E402
from portal_core.durable_turn_ledger import run_dtl_manifest  # noqa: E402
from portal_core.place_inheritance import run_pip_manifest  # noqa: E402
from portal_core.multiplayer_convergence import run_mpc_manifest  # noqa: E402
from portal_core.invite_link_principal import run_ilp_manifest  # noqa: E402
from portal_core.lazy_tool_disclosure import run_ltd_manifest  # noqa: E402
from portal_core.dependency_culprit_bisect import run_dcb_manifest  # noqa: E402
from portal_core.cited_context_compiler import run_ccc_manifest  # noqa: E402
from portal_core.contract_strength_mutation import run_csm_manifest  # noqa: E402
from portal_core.finding_accuracy_ledger import run_fal_manifest  # noqa: E402
from portal_core.semantic_wait_executor import run_swe_manifest  # noqa: E402
from portal_core.inverse_journal_snapback import run_ijs_manifest  # noqa: E402
from portal_core.sealed_model_edit_gate import run_smeg_manifest  # noqa: E402
from portal_core.tiny_specialist_extractor import run_tse_manifest  # noqa: E402
from portal_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from portal_core.kinetic_actions import audit_action_catalog, evaluate_kinetic_action  # noqa: E402
from portal_core.mcp_bridge import (  # noqa: E402
    audit_mcp_server,
    audit_session_mcp_bindings,
    build_lazy_mcp_manifest,
    build_mcp_jsonrpc_frame,
)
from portal_core.model_gateway import run_model_gateway_manifest  # noqa: E402
from portal_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402
from portal_core.registry import load_registry, register_portal  # noqa: E402
from portal_core.traffic_contract import run_traffic_contract_manifest  # noqa: E402
from portal_transports import call_mcp_live, dispatch_acp_local, fetch_http_readonly  # noqa: E402


def _emit(payload: dict[str, Any]) -> None:
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _guarded_run(fn: Any, *args: Any, **kwargs: Any) -> None:
    try:
        _emit(fn(*args, **kwargs))
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@click.group(help="Portal-Hub CLI: universal local/cloud storage, SQLite/DB connectors, MCP bridges & ACP/A2A handoffs.")
def cli() -> None:
    pass


@cli.command("run-pipeline")
@click.argument("manifest")
@click.option("--detail", default="complete")
def cmd_run_pipeline(manifest: str, detail: str) -> None:
    """Execute end-to-end Portal-Hub pipeline and emit sealed portalb:<sha256> bundle and kg_triples/1."""
    _guarded_run(run_pipeline, manifest, detail=detail)


@cli.command("fetch-source")
@click.argument("path")
@click.option("--max-rows", type=int, default=200)
def cmd_fetch_source(path: str, max_rows: int) -> None:
    """Read local files, CSV/JSON/JSONL tables, or mounted cloud drive folders safely."""
    _guarded_run(fetch_local_source, path, max_rows=max_rows)


@cli.command("query-sqlite")
@click.argument("database")
@click.option("--sql", required=True)
@click.option("--max-rows", type=int, default=200)
def cmd_query_sqlite(database: str, sql: str, max_rows: int) -> None:
    """Execute read-only SELECT/WITH/PRAGMA query against a SQLite database."""
    _guarded_run(query_sqlite_readonly, database, sql, max_rows=max_rows)


@cli.command("audit-connector")
@click.argument("spec")
def cmd_audit_connector(spec: str) -> None:
    """Audit DB/cloud-silo connector spec, redact DSN secrets, and check driver availability."""
    _guarded_run(lambda p: audit_connector_spec(bounded_read_json(p), target_path=p), spec)


@cli.command("audit-mcp")
@click.argument("spec")
def cmd_audit_mcp(spec: str) -> None:
    """Audit MCP server transport, loopback sidecar locks, Gateway cascades & worker routing."""
    _guarded_run(lambda p: audit_mcp_server(bounded_read_json(p), target_path=p), spec)


@cli.command("mcp-frame")
@click.argument("method")
@click.option("--params", default="{}")
@click.option("--correlation-id", default="mcp-corr-001")
def cmd_mcp_frame(method: str, params: str, correlation_id: str) -> None:
    """Construct and validate a bounded JSON-RPC 2.0 MCP envelope."""
    _guarded_run(lambda m, p, c: build_mcp_jsonrpc_frame(m, json.loads(p), correlation_id=c), method, params, correlation_id)


@cli.command("validate-agent-card")
@click.argument("card")
def cmd_validate_agent_card(card: str) -> None:
    """Validate an ACP/A2A Agent Card for protocol conformance and typed port contracts."""
    _guarded_run(lambda p: validate_agent_card(bounded_read_json(p), target_path=p), card)


@cli.command("route-acp")
@click.argument("handoff")
def cmd_route_acp(handoff: str) -> None:
    """Validate and seal an ACP/A2A agent-to-agent task handoff against cycles and hop limits."""
    _guarded_run(lambda p: route_acp_handoff(bounded_read_json(p), target_path=p), handoff)


@cli.command("register-portal")
@click.argument("name")
@click.option("--kind", required=True)
@click.option("--uri", required=True)
@click.option("--registry", default=None)
def cmd_register_portal(name: str, kind: str, uri: str, registry: str | None) -> None:
    """Persist a credential-scrubbed connector, MCP, or ACP endpoint to the portal registry."""
    _guarded_run(register_portal, name, kind, uri, registry_path=registry)


@cli.command("list-portals")
@click.option("--registry", default=None)
def cmd_list_portals(registry: str | None) -> None:
    """List registered data sources, MCP bridges, and ACP/A2A agent peers."""
    _guarded_run(load_registry, registry)


@cli.command("inspect-bundle")
@click.argument("bundle")
def cmd_inspect_bundle(bundle: str) -> None:
    """Verify portalb:<sha256> bundle integrity across sealed envelopes."""
    _guarded_run(lambda p: verify_bundle((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle)


@cli.command("audit-actions")
@click.argument("catalog")
def cmd_audit_actions(catalog: str) -> None:
    """Audit typed kinetic action verbs to block raw write SQL and unguarded undo tiers."""
    _guarded_run(lambda p: audit_action_catalog(bounded_read_json(p), target_path=p), catalog)


@cli.command("eval-action")
@click.argument("call")
@click.option("--catalog", required=True, help="Path to typed kinetic action catalog JSON.")
def cmd_eval_action(call: str, catalog: str) -> None:
    """Evaluate a proposed typed kinetic action against permissions, parameters & risk tier."""
    _guarded_run(
        lambda c, cat: evaluate_kinetic_action(bounded_read_json(c), bounded_read_json(cat), target_path=c),
        call,
        catalog,
    )


@cli.command("fetch-http")
@click.argument("url")
@click.option("--allow-host", multiple=True, help="Explicitly allow-listed hostname(s) for SSRF policy.")
@click.option("--graphql", default=None, help="Read-only GraphQL query string (mutations refused).")
@click.option("--max-bytes", type=int, default=1024 * 1024)
def cmd_fetch_http(url: str, allow_host: tuple[str, ...], graphql: str | None, max_bytes: int) -> None:
    """Perform an SSRF-guarded, credential-scrubbed read-only HTTP/GraphQL fetch."""
    _guarded_run(
        fetch_http_readonly,
        url,
        allow_hosts=list(allow_host) if allow_host else None,
        graphql_query=graphql,
        max_bytes=max_bytes,
    )


@cli.command("mcp-call")
@click.option("--transport", type=click.Choice(["stdio", "streamable_http"]), required=True)
@click.option("--method", required=True)
@click.option("--params", default="{}")
@click.option("--cmd", "cmd_json", default=None, help="JSON list of argv tokens for stdio MCP servers.")
@click.option("--url", default=None, help="Loopback or TLS-approved URL for streamable_http MCP servers.")
@click.option("--allow-remote-tls", is_flag=True, default=False)
def cmd_mcp_call(
    transport: str,
    method: str,
    params: str,
    cmd_json: str | None,
    url: str | None,
    allow_remote_tls: bool,
) -> None:
    """Dispatch a live JSON-RPC 2.0 MCP call over stdio or streamable_http."""
    cmd_list = json.loads(cmd_json) if cmd_json else None
    _guarded_run(
        call_mcp_live,
        transport,
        method=method,
        params=json.loads(params),
        command=cmd_list,
        url=url,
        allow_remote_tls=allow_remote_tls,
    )


@cli.command("acp-dispatch")
@click.argument("handoff_file")
@click.option("--args-json", default=None, help="Optional JSON list of target CLI args.")
@click.option("--harnesses-root", default="..", help="Parent directory containing sibling spawned harnesses.")
def cmd_acp_dispatch(handoff_file: str, args_json: str | None, harnesses_root: str) -> None:
    """Validate an ACP/A2A handoff and execute it against a confined sibling harness CLI."""
    root = Path(harnesses_root)
    resolved_root = root.resolve() if root.is_absolute() else (Path(__file__).resolve().parents[4] / root).resolve()
    targs = json.loads(args_json) if args_json else None
    _guarded_run(
        lambda p: dispatch_acp_local(
            (lambda r: r[0] if isinstance(r, list) else r)(bounded_read_json(p)),
            harnesses_root=resolved_root,
            target_args=targs,
        ),
        handoff_file,
    )


@cli.command("kg-export")
@click.argument("bundle")
def cmd_kg_export(bundle: str) -> None:
    """Project verified Portal-Hub bundle into portal_core.kg_triples/1."""
    _guarded_run(lambda p: export_kg_triples((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle)


@cli.command("audit-env-policy")
@click.argument("spec")
def cmd_audit_env_policy(spec: str) -> None:
    """Audit subprocess shell_environment_policy and preview dropped secret keys."""
    _guarded_run(lambda p: audit_env_policy(bounded_read_json(p), target_path=p), spec)


@cli.command("audit-session-mcp")
@click.argument("spec")
def cmd_audit_session_mcp(spec: str) -> None:
    """Audit session-local ACP/MCP server bindings for fail-closed isolation and busy rejections."""
    _guarded_run(lambda p: audit_session_mcp_bindings(bounded_read_json(p), target_path=p), spec)


@cli.command("lazy-mcp-manifest")
@click.argument("spec")
def cmd_lazy_mcp_manifest(spec: str) -> None:
    """Generate a compact CLI-mediated MCP stub manifest with zero upfront tool-schema bloat."""
    _guarded_run(lambda p: build_lazy_mcp_manifest(bounded_read_json(p), target_path=p), spec)


@cli.command("bind-root")
@click.option("--root-id", required=True, help="External root slug.")
@click.option("--root-path", required=True, help="External directory path to mount read-only.")
@click.option("--max-files", default=500, type=int, show_default=True)
@click.option("--max-bytes", default=10485760, type=int, show_default=True)
@click.option("--description", default="", help="Optional description.")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_bind_root(
    root_id: str,
    root_path: str,
    max_files: int,
    max_bytes: int,
    description: str,
    workspace: str,
    registry: str | None,
) -> None:
    """Declare a bounded external root directory in connections.json for in-place reads."""
    _guarded_run(
        lambda p: bind_root(
            workspace,
            root_id=root_id,
            root_path=p,
            max_files=max_files,
            max_bytes=max_bytes,
            description=description,
            registry_path=registry,
        ),
        root_path,
    )


@cli.command("probe")
@click.argument("target_path")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_probe(target_path: str, workspace: str, registry: str | None) -> None:
    """Probe a workspace-confined file, SQLite DB, or directory."""
    _guarded_run(lambda p: probe_connection(workspace, p, registry_path=registry), target_path)


@cli.command("discover")
@click.option("--scan-dir", default=".", show_default=True, help="Directory under workspace to scan.")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--max-items", default=50, type=int, show_default=True)
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_discover(scan_dir: str, workspace: str, max_items: int, registry: str | None) -> None:
    """Discover candidate data sources under a workspace directory."""
    _guarded_run(lambda p: discover_connections(workspace, scan_dir=p, max_items=max_items, registry_path=registry), scan_dir)


@cli.command("bind")
@click.option("--name", required=True, help="Connection slug (without or with conn: prefix).")
@click.option("--target", "target_path", required=True, help="Workspace-confined target path.")
@click.option("--kind", default=None, help="Optional connection kind (sqlite, json, jsonl, csv, file, directory).")
@click.option("--description", default="", help="Optional description.")
@click.option("--root-id", default=None, help="Optional declared external root_id.")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_bind(name: str, target_path: str, kind: str | None, description: str, root_id: str | None, workspace: str, registry: str | None) -> None:
    """Bind a named conn:<name> entry into connections.json."""
    _guarded_run(
        lambda p: bind_connection(workspace, name=name, target_path=p, kind=kind, description=description, root_id=root_id, registry_path=registry),
        target_path,
    )


@cli.command("bind-mcp")
@click.option("--name", required=True, help="External MCP gateway slug (without or with conn: prefix).")
@click.option("--transport", default="streamable_http", show_default=True, type=click.Choice(["stdio", "streamable_http", "sse"]))
@click.option("--endpoint", default=None, help="Loopback MCP gateway URL (e.g. http://127.0.0.1:17581).")
@click.option("--stdio-cmd", default=None, help="JSON list of argv tokens for stdio MCP launcher.")
@click.option("--source-url", default="", help="Upstream repository URL (connect in place; not vendored).")
@click.option("--timeout-s", default=5.0, type=float, show_default=True)
@click.option("--max-bytes", default=1048576, type=int, show_default=True)
@click.option("--max-tools", default=64, type=int, show_default=True)
@click.option("--allowed-tool", multiple=True, help="Explicit allowlisted tool name(s).")
@click.option("--blocked-tool", multiple=True, help="Explicit blocked tool name(s).")
@click.option("--description", default="", help="Optional description.")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_bind_mcp(
    name: str,
    transport: str,
    endpoint: str | None,
    stdio_cmd: str | None,
    source_url: str,
    timeout_s: float,
    max_bytes: int,
    max_tools: int,
    allowed_tool: tuple[str, ...],
    blocked_tool: tuple[str, ...],
    description: str,
    workspace: str,
    registry: str | None,
) -> None:
    """Declare an external MCP gateway connection in place (fail-closed bounds)."""
    cmd_list = json.loads(stdio_cmd) if stdio_cmd else None
    bounds = {
        "loopback_only": True,
        "allow_remote_tls": False,
        "timeout_s": timeout_s,
        "max_bytes": max_bytes,
        "max_tools": max_tools,
        "allowed_modes": ["view"],
        "allowed_tools": list(allowed_tool),
        "blocked_tools": list(blocked_tool),
    }
    _guarded_run(
        lambda: bind_external_mcp(
            workspace,
            name=name,
            transport=transport,
            endpoint=endpoint,
            stdio_command=cmd_list,
            source_url=source_url,
            read_only=True,
            bounds=bounds,
            description=description,
            registry_path=registry,
        )
    )


@cli.command("adapt")
@click.argument("ref")
@click.option("--output-port", default="records/1", show_default=True, type=click.Choice(["records/1", "json/any", "kg_triples/1", "mcp_gateway/1"]))
@click.option("--limit", default=50, type=int, show_default=True)
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_adapt(ref: str, output_port: str, limit: int, workspace: str, registry: str | None) -> None:
    """Adapt a verified conn:<name> into records/1, json/any, or kg_triples/1."""
    _guarded_run(lambda r: adapt_connection(workspace, r, output_port=output_port, registry_path=registry, limit=limit), ref)


@cli.command("verify")
@click.argument("ref")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_verify(ref: str, workspace: str, registry: str | None) -> None:
    """Verify existence, confinement, and SHA-256 of a bound connection."""
    _guarded_run(lambda r: verify_connection(workspace, r, registry_path=registry), ref)


@cli.command("serve")
@click.argument("ref")
@click.option("--query", default=None, help="Optional read-only SQLite SELECT/WITH/PRAGMA query.")
@click.option("--limit", default=50, type=int, show_default=True)
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_serve(ref: str, query: str | None, limit: int, workspace: str, registry: str | None) -> None:
    """Serve bounded read-only data from a verified workspace connection."""
    _guarded_run(lambda r: serve_connection(workspace, r, query=query, registry_path=registry, limit=limit), ref)


@cli.command("health")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_health(workspace: str, registry: str | None) -> None:
    """Check health and integrity of all registered connections."""
    _guarded_run(lambda w: connections_health(w, registry_path=registry), workspace)


@cli.command("connections-list")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_connections_list(workspace: str, registry: str | None) -> None:
    """List declared external roots and bound connections."""
    _guarded_run(lambda w: list_connections(w, registry_path=registry), workspace)


@cli.command("connections-show")
@click.argument("ref")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_connections_show(ref: str, workspace: str, registry: str | None) -> None:
    """Show metadata and live health status for a bound connection."""
    _guarded_run(lambda r: show_connection(workspace, r, registry_path=registry), ref)


@cli.command("connections-remove")
@click.argument("ref")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_connections_remove(ref: str, workspace: str, registry: str | None) -> None:
    """Remove a binding from connections.json without deleting underlying data."""
    _guarded_run(lambda r: remove_connection(workspace, r, registry_path=registry), ref)


@cli.command("connections-export")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_connections_export(workspace: str, registry: str | None) -> None:
    """Export roots and bindings with secret-shaped keys stripped recursively (note: root paths grant read access when trusted locally)."""
    _guarded_run(lambda w: export_connections(w, registry_path=registry), workspace)


@cli.command("connections-import")
@click.argument("bundle_file")
@click.option("--replace", is_flag=True, default=False, help="Replace registry instead of merging.")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_connections_import(bundle_file: str, replace: bool, workspace: str, registry: str | None) -> None:
    """Import connection bindings fail-closed: external roots and out-of-workspace targets are quarantined until locally bound via bind-root or bind."""
    _guarded_run(lambda p: import_connections(workspace, bounded_read_json(p), registry_path=registry, merge=not replace), bundle_file)


@cli.command("connections-map")
@click.option("--workspace", default=".", show_default=True, help="Workspace root directory.")
@click.option("--registry", default=None, help="Optional path to connections.json.")
def cmd_connections_map(workspace: str, registry: str | None) -> None:
    """Derive a live kg_triples/1 wiring map from the registry and health checks."""
    _guarded_run(lambda w: build_wiring_map(w, registry_path=registry), workspace)


@cli.command("traffic-contract")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_traffic_contract(manifest: str, detail: str, output: str | None) -> None:
    """Ingest offline HAR captures through redaction gate, derive candidate contracts, replay-check, and export KG triples."""
    def _run(path: str) -> dict[str, Any]:
        report = run_traffic_contract_manifest(path)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return payload
    _guarded_run(_run, manifest)


@cli.command("discover-api")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_discover_api(manifest: str, detail: str, output: str | None) -> None:
    """Derive typed API surface ports from declared OpenAPI-like JSON and HTML forms (no live network)."""
    def _run(path: str) -> dict[str, Any]:
        report = run_api_surface_manifest(path)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return payload
    _guarded_run(_run, manifest)


@cli.command("route-model")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_route_model(manifest: str, detail: str, output: str | None) -> None:
    """Evaluate quota-aware model gateway routing manifest and emit sealed routing decisions."""
    def _run(path: str) -> dict[str, Any]:
        report = run_model_gateway_manifest(path)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return payload
    _guarded_run(_run, manifest)


@cli.command("federated-hub-query")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_federated_hub_query(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline federated hub query manifest (connect in place) and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_federated_hub_query_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("streamhouse-union")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_streamhouse_union(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline streamhouse union freshness and overlap dedup manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_streamhouse_union_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("trust-tier-promotion")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_trust_tier_promotion(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline trust-tier promotion contract manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_trust_tier_promotion_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("idempotent-merge")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_idempotent_merge(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline idempotent merge with change-hash manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_idempotent_merge_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("snapshot-asof")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_snapshot_asof(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline snapshot as-of query and before/after diff manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_snapshot_asof_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("describe-before-query")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_describe_before_query(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline describe-before-query read-only agent session manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_describe_before_query_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("metric-caveat-semantics")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_metric_caveat_semantics(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline metric definitions with caveats and unknown-cause nulling manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_metric_caveat_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("checkpointed-stream-ingest")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_checkpointed_stream_ingest(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline checkpointed bounded stream ingest and exactly-once claim audit manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_stream_ingest_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("anti-rationalization-ledger")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_anti_rationalization_ledger(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline anti-rationalization ledger and excuse rebuttal gate manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_anti_rationalization_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("edge-provenance-tiers")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_edge_provenance_tiers(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline edge provenance tiers and ambiguous review queue manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_edge_provenance_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("reuse-ladder-audit")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_reuse_ladder_audit(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline reuse ladder and smallest-complete-change audit manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_reuse_ladder_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("doc-roundtrip-fidelity")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_doc_roundtrip_fidelity(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline document round-trip fidelity manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_doc_roundtrip_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("design-slop-detector")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_design_slop_detector(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline design slop detector and context override hierarchy manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_design_slop_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("compression-fidelity")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_compression_fidelity(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline compression fidelity manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_compression_fidelity_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("guided-tour-coverage")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_guided_tour_coverage(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline guided tour coverage + diff-impact manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_guided_tour_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("skill-trigger-eval")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_skill_trigger_eval(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline skill trigger / routing eval manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_skill_trigger_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("claim-citation-audit")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_claim_citation_audit(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline claim-citation faithfulness audit manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_claim_citation_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("knowledge-lifecycle")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_knowledge_lifecycle(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline 5-state knowledge lifecycle manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_knowledge_lifecycle_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("contradiction-resolver")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_contradiction_resolver(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline contradiction resolver manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_contradiction_resolver_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("retraction-derived-copies")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_retraction_derived_copies(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline sensitive-data retraction manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_retraction_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("adversarial-demotion-gate")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_adversarial_demotion_gate(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline adversarial warning demotion gate manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_demotion_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("ingest-scope-gate")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_ingest_scope_gate(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline ingest scope gate + truncation provenance manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_ingest_scope_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("query-gap-honesty")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_query_gap_honesty(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline query decomposition + knowledge-gap honesty manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_query_gap_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("export-eligibility-guard")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_export_eligibility_guard(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline export eligibility + self-ingest loop guard manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_export_eligibility_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("vocabulary-elicitation")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_vocabulary_elicitation(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #1 vocabulary-first elicitation manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_vocabulary_elicitation_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("reuse-audit")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_reuse_audit(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #2 pick-and-roll reuse audit manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_reuse_audit_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("ladder-rung-honesty")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_ladder_rung_honesty(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #3 ladder rung honesty manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_ladder_rung_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("competency-question-session")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_competency_question_session(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #4 competency-question session manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_cqs_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("term-basket-import")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_term_basket_import(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #5 collected-term basket import manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_tbi_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("vocab-overlap-mapping")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_vocab_overlap_mapping(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #6 vocabulary overlap mapping honesty manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_vom_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "code", getattr(exc, "failure_kind", "input"))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("guardrail-checker-placement")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_guardrail_checker_placement(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #7 guardrail checker placement (door vs ledger) manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_gcp_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("relation-provenance-entity")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_relation_provenance_entity(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Onto #8 relation-as-entity provenance manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_rpe_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("conversion-loss-ledger")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_conversion_loss_ledger(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #1 cross-format conversion loss ledger manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_cll_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("unified-selector")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_unified_selector(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #2 unified selector manifest with missing/null/empty denominator and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_us_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("selector-edit-plan")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_selector_edit_plan(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #3 selector-bound edit plan manifest (preview diff, no write without consent) and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_sep_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("explicit-format-binding")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_explicit_format_binding(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #4 explicit format binding manifest (no ambient default, label vs shape) and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_efb_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("scalar-type-fidelity")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_scalar_type_fidelity(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #5 scalar type fidelity manifest (ambiguous scalars stay ambiguous) and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_stf_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("recursive-search-coverage")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_recursive_search_coverage(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #6 recursive search coverage denominator manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_rsc_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("merge-spread-conflict")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_merge_spread_conflict(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #7 merge / spread conflict provenance manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_msc_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("selector-dialect-migration")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_selector_dialect_migration(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Dasel #8 selector dialect / version migration honesty manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_sdm_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("role-coverage-audit")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_role_coverage_audit(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #1 role-coverage + existence-hiding principal audit manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_rca_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("hot-reload-tx")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_hot_reload_tx(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #2 hot-reload self-modification transaction manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_hrtx_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("object-contract-parity")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_object_contract_parity(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #3 versioned object-contract parity manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_ocp_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("durable-turn-ledger")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_durable_turn_ledger(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #4 write-ahead durable turn ledger manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_dtl_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("place-inheritance")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_place_inheritance(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #5 effective place-inheritance provenance manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_pip_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("multiplayer-convergence")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_multiplayer_convergence(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #6 multiplayer convergence & filtered-view completeness manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_mpc_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("invite-link-principal")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_invite_link_principal(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #7 invite-link bearer principal lifecycle & facilitator transit manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_ilp_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("lazy-tool-disclosure")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_lazy_tool_disclosure(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline PiRoam #8 lazy code-mode tool disclosure & doc-before-use drift manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_ltd_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("dependency-culprit-bisect")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_dependency_culprit_bisect(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #1 dependency culprit-set delta-debugging manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_dcb_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("cited-context-compiler")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_cited_context_compiler(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #2 cited context compiler & supersession manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_ccc_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("contract-strength-mutation")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_contract_strength_mutation(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #3 contract-strength mutation & proof-perimeter manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_csm_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("finding-accuracy-ledger")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_finding_accuracy_ledger(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #4 finding accuracy ledger & contradicting-evidence manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_fal_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("semantic-wait-executor")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_semantic_wait_executor(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #5 semantic waits & deterministic executor manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_swe_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("inverse-journal-snapback")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_inverse_journal_snapback(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #6 per-step inverse journal + snap-back manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_ijs_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("sealed-model-edit-gate")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_sealed_model_edit_gate(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #7 sealed-test model-edit gate + restore proof manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_smeg_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@cli.command("tiny-specialist-extractor")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False))
@click.option("--as-of", default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False), default=None)
def cmd_tiny_specialist_extractor(manifest: str, as_of: str | None, detail: str, output: str | None) -> None:
    """Evaluate offline Trend3 #8 tiny-specialist table extractor provenance & honesty manifest and export source-rederived KG triples."""
    try:
        eff_detail = "complete" if detail == "complete" else "summary"
        report = run_tse_manifest(manifest, as_of_utc=as_of, detail=eff_detail)
        payload = {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")} if detail == "summary" else report
        if output:
            out_p = Path(output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _emit(payload)
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "kind", getattr(exc, "code", getattr(exc, "failure_kind", "input")))}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


if __name__ == "__main__":
    cli()
