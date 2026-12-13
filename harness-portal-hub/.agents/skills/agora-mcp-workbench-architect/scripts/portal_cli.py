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
from portal_core.connectors import audit_connector_spec, audit_env_policy, fetch_local_source, query_sqlite_readonly  # noqa: E402
from portal_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from portal_core.kinetic_actions import audit_action_catalog, evaluate_kinetic_action  # noqa: E402
from portal_core.mcp_bridge import (  # noqa: E402
    audit_mcp_server,
    audit_session_mcp_bindings,
    build_lazy_mcp_manifest,
    build_mcp_jsonrpc_frame,
)
from portal_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402
from portal_core.registry import load_registry, register_portal  # noqa: E402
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


if __name__ == "__main__":
    cli()
