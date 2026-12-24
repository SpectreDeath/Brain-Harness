"""Tests for pure-stdlib portal_core connectors, MCP bridges, ACP/A2A handoffs & CLI entrypoints."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from portal_core import (  # noqa: E402
    ProfileSecretStore,
    TargetFailure,
    audit_action_catalog,
    audit_connector_spec,
    audit_mcp_server,
    audit_profile_secret_scope,
    build_mcp_jsonrpc_frame,
    evaluate_kinetic_action,
    fetch_local_source,
    load_registry,
    query_sqlite_readonly,
    register_portal,
    route_acp_handoff,
    run_pipeline,
    validate_agent_card,
    verify_bundle,
)


def test_portal_core_has_zero_forbidden_imports() -> None:
    forbidden = ("harness", "psycopg", "boto3", "yaml", "structlog", "requests", "httpx", "pymysql", "duckdb")
    for py_file in (TOOLS_DIR / "portal_core").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden, f"{py_file.name} imports forbidden module {root}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden, f"{py_file.name} imports from forbidden module {root}"


def test_end_to_end_pipeline_and_tamper_detection() -> None:
    report = run_pipeline(HARNESS_ROOT / "fixtures" / "default_manifest.json")
    assert report["schema"] == "portal_core.pipeline_report/1"
    assert report["envelope_count"] == 7
    assert report["record_count"] == 6
    assert report["bundle_id"].startswith("portalb:")
    assert verify_bundle(report["bundle"])["valid"] is True
    assert report["kg_triples"]["schema"] == "portal_core.kg_triples/1"
    assert report["kg_triples"]["triple_count"] >= 16

    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["envelopes"][0]["facets"]["local_source"]["data"]["record_count"] = 999
    with pytest.raises(TargetFailure) as exc:
        verify_bundle(tampered)
    assert exc.value.failure_kind == "integrity"


def test_local_source_and_sqlite_readonly_guards(tmp_path: Path) -> None:
    dir_env = fetch_local_source(HARNESS_ROOT / "fixtures", glob_pattern="*.json")
    assert dir_env["facets"]["local_source"]["data"]["record_count"] >= 4

    csv_env = fetch_local_source(HARNESS_ROOT / "fixtures" / "sample_records.csv")
    assert csv_env["facets"]["local_source"]["data"]["record_count"] == 3

    db_file = tmp_path / "ro_test.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
    conn.execute("INSERT INTO items VALUES (1, 'alpha'), (2, 'beta')")
    conn.commit()
    conn.close()

    ok = query_sqlite_readonly(db_file, "SELECT id, label FROM items ORDER BY id")
    assert ok["facets"]["sqlite_query"]["data"]["record_count"] == 2

    for bad_sql in (
        "DELETE FROM items",
        "DROP TABLE items",
        "SELECT 1; SELECT 2",
        "PRAGMA journal_mode = WAL",
    ):
        with pytest.raises(TargetFailure) as exc:
            query_sqlite_readonly(db_file, bad_sql)
        assert exc.value.failure_kind == "policy"


def test_connector_mcp_acp_and_registry_contracts(tmp_path: Path) -> None:
    conn = audit_connector_spec({
        "name": "s3-audit",
        "kind": "s3",
        "uri": "s3://bucket/data?sig=supersecret123",
        "allowed_source_ids": ["pub_a"],
        "requested_source_ids": ["pub_a", "priv_b"],
        "cursor_source_ids": ["pub_a", "priv_b"],
        "payload_bytes": 300 * 1024 * 1024,
    })["facets"]["connector_audit"]["data"]
    assert conn["credentials_redacted"] is True
    assert "[redacted]" in conn["sanitized_uri"]
    assert conn["permitted_sources"] == ["pub_a"]
    assert conn["masked_not_found_count"] == 1
    assert conn["valid"] is False

    mcp = audit_mcp_server({
        "name": "bad-sidecar",
        "transport": "streamable_http",
        "host": "0.0.0.0",
        "env": {"SIDECAR_PORT": "9999"},
        "tools": ["a", "a", "parallel_execute", "poll_batch"],
        "blocked_tools": ["parallel_execute"],
        "workers": [{"id": "w1", "in_flight": 5}, {"id": "w2", "in_flight": 1}],
    })["facets"]["mcp_audit"]["data"]
    assert mcp["valid"] is False
    assert set(["poll_batch", "collect_batch", "cancel_batch"]).issubset(mcp["effective_blocked_tools"])
    assert mcp["selected_worker"] == "w2"

    frame = build_mcp_jsonrpc_frame("tools/list", correlation_id="corr-42")
    assert frame["facets"]["mcp_frame"]["data"]["jsonrpc"] == "2.0"

    card = validate_agent_card({"agent_id": "agent-1", "protocol": "a2a/1.0", "endpoint": "https://127.0.0.1:9000/a2a", "capabilities": ["route"]})
    assert card["facets"]["acp_agent_card"]["data"]["valid"] is True

    cycle = route_acp_handoff({
        "protocol": "acp/1",
        "sender_agent": "agent-a",
        "recipient_agent": "agent-b",
        "visited_agents": ["agent-a", "agent-b"],
        "hop_count": 7,
        "max_hops": 6,
    })["facets"]["acp_handoff"]["data"]
    assert cycle["valid"] is False
    assert len(cycle["violations"]) >= 2

    reg_path = tmp_path / "portals.json"
    entry = register_portal("corp-pg", "postgres", "postgres://user:pass123@host:5432/db", registry_path=reg_path)
    assert "[redacted]" in entry["uri"]
    assert load_registry(reg_path)["portal_count"] == 1


def test_portal_cli_subcommands_and_error_exit() -> None:
    cli = HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
    p_run = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", "fixtures/default_manifest.json", "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_run.returncode == 0, p_run.stderr
    assert json.loads(p_run.stdout)["bundle_id"].startswith("portalb:")

    p_sql = subprocess.run(
        [sys.executable, str(cli), "query-sqlite", "fixtures/sample_inventory.db", "--sql", "SELECT count(*) AS n FROM portals"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_sql.returncode == 0, p_sql.stderr
    assert json.loads(p_sql.stdout)["facets"]["sqlite_query"]["data"]["records"][0]["n"] == 3

    p_bad = subprocess.run(
        [sys.executable, str(cli), "query-sqlite", "fixtures/sample_inventory.db", "--sql", "DROP TABLE portals"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_bad.returncode == 2


def test_kinetic_action_gate_and_acme_cross_silo_manifest(tmp_path: Path) -> None:
    cat_path = HARNESS_ROOT / "fixtures" / "acme_silos" / "acme_kinetic_catalog.json"
    catalog = json.loads(cat_path.read_text(encoding="utf-8"))

    cat_audit = audit_action_catalog(catalog, target_path=str(cat_path))["facets"]["kinetic_catalog"]["data"]
    assert cat_audit["valid"] is True and cat_audit["action_count"] == 3

    bad_cat = audit_action_catalog([
        {"action_id": "raw_sql", "target_object": "DB", "risk_tier": "auto_with_undo", "undo_supported": False, "required_permissions": ["db:write"], "required_params": ["sql"]}
    ])["facets"]["kinetic_catalog"]["data"]
    assert bad_cat["valid"] is False and len(bad_cat["violations"]) >= 2

    # Missing permissions -> DENY
    deny_perm = evaluate_kinetic_action(
        {"action_id": "flag_failed_payment", "caller": "bot", "caller_permissions": [], "params": {"account_id": "acct_42", "failed_payments": 2}, "evidence_refs": ["ev:1"]},
        catalog,
    )["facets"]["kinetic_action"]["data"]
    assert deny_perm["decision"] == "DENY"

    # Missing evidence_refs on auto_with_undo -> DENY
    deny_ev = evaluate_kinetic_action(
        {"action_id": "flag_failed_payment", "caller": "bot", "caller_permissions": ["billing:flag"], "params": {"account_id": "acct_42", "failed_payments": 2}, "evidence_refs": []},
        catalog,
    )["facets"]["kinetic_action"]["data"]
    assert deny_ev["decision"] == "DENY"

    # Unknown action -> DENY
    deny_unknown = evaluate_kinetic_action({"action_id": "drop_everything", "caller": "bot"}, catalog)["facets"]["kinetic_action"]["data"]
    assert deny_unknown["decision"] == "DENY"

    # High-risk human approval gate toggles based on human_approved + scrubs credentials
    need_human = evaluate_kinetic_action(
        {"action_id": "issue_refund", "caller": "bot", "caller_permissions": ["billing:refund"], "params": {"stripe_sub_id": "sub_1", "amount_usd": 100, "token": "sk-secret123456789"}, "human_approved": False},
        catalog,
    )["facets"]["kinetic_action"]["data"]
    assert need_human["decision"] == "REQUIRE_HUMAN_APPROVAL"
    assert need_human["params"]["token"] == "[redacted_token]"

    ok_human = evaluate_kinetic_action(
        {"action_id": "issue_refund", "caller": "bot", "caller_permissions": ["billing:refund"], "params": {"stripe_sub_id": "sub_1", "amount_usd": 100}, "human_approved": True},
        catalog,
    )["facets"]["kinetic_action"]["data"]
    assert ok_human["decision"] == "ALLOW_APPROVED"

    # End-to-end Acme Limited cross-silo pipeline + CLI subprocess tests
    report = run_pipeline(HARNESS_ROOT / "fixtures" / "acme_silos" / "acme_manifest.json")
    assert report["record_count"] == 3
    assert report["envelope_count"] == 6
    assert verify_bundle(report["bundle"])["valid"] is True

    cli = HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
    p_cat = subprocess.run([sys.executable, str(cli), "audit-actions", str(cat_path)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, timeout=30)
    assert p_cat.returncode == 0, p_cat.stderr
    assert json.loads(p_cat.stdout)["facets"]["kinetic_catalog"]["data"]["valid"] is True

    call_file = tmp_path / "call.json"
    call_file.write_text(json.dumps(json.loads((HARNESS_ROOT / "fixtures" / "acme_silos" / "acme_kinetic_calls.json").read_text(encoding="utf-8"))[0]), encoding="utf-8")
    p_eval = subprocess.run([sys.executable, str(cli), "eval-action", str(call_file), "--catalog", str(cat_path)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, timeout=30)
    assert p_eval.returncode == 0, p_eval.stderr
    assert json.loads(p_eval.stdout)["facets"]["kinetic_action"]["data"]["decision"] == "ALLOW_WITH_UNDO"


def test_live_http_mcp_and_acp_transports(tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    script_dir = HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts"
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    from portal_transports import call_mcp_live, dispatch_acp_local, fetch_http_readonly  # noqa: E402

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            body = json.dumps({"status": "ok", "leaked_token": "sk-live1234567890abcd"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            req = json.loads(raw.decode("utf-8"))
            if self.path == "/mcp":
                resp = {"jsonrpc": "2.0", "id": req.get("id", 1), "result": {"tools": ["fetch_source", "route_acp"]}}
            else:
                resp = {"data": {"query": req.get("query")}}
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # Allowed loopback HTTP GET scrubs inline secret token
        http_env = fetch_http_readonly(f"http://127.0.0.1:{port}/data", allow_hosts=["127.0.0.1"])
        hdata = http_env["facets"]["http_fetch"]["data"]
        assert hdata["status_code"] == 200
        assert hdata["payload"]["leaked_token"] == "[redacted_token]"

        # Unlisted host & GraphQL mutations refused by policy
        with pytest.raises(TargetFailure) as exc_host:
            fetch_http_readonly(f"http://127.0.0.1:{port}/data", allow_hosts=["example.com"])
        assert exc_host.value.failure_kind == "policy"

        with pytest.raises(TargetFailure) as exc_mut:
            fetch_http_readonly(f"http://127.0.0.1:{port}/graphql", allow_hosts=["127.0.0.1"], graphql_query="mutation { deleteAll }")
        assert exc_mut.value.failure_kind == "policy"

        # Live streamable_http MCP call
        mcp_http = call_mcp_live("streamable_http", method="tools/list", url=f"http://127.0.0.1:{port}/mcp")
        assert mcp_http["facets"]["mcp_live_call"]["data"]["response"]["result"]["tools"] == ["fetch_source", "route_acp"]
    finally:
        srv.shutdown()
        srv.server_close()

    # Live stdio MCP call against isolated Python JSON-RPC echo worker
    echo_code = "import json,sys; req=json.loads(sys.stdin.readline()); print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'echo':req['method']}}))"
    mcp_stdio = call_mcp_live("stdio", method="initialize", command=[sys.executable, "-c", echo_code])
    assert mcp_stdio["facets"]["mcp_live_call"]["data"]["response"]["result"]["echo"] == "initialize"

    # Live ACP local dispatch from harness-portal-hub into sibling harness-ontology-spider
    handoff = {
        "protocol": "acp/1",
        "sender_agent": "harness-portal-hub",
        "recipient_agent": "harness-ontology-spider",
        "intent": "Verify Acme question answerability via sister harness",
        "payload_port": "json/any",
        "hop_count": 1,
        "max_hops": 4,
    }
    disp = dispatch_acp_local(
        handoff,
        harnesses_root=HARNESS_ROOT.parent,
        target_args=[
            "check-answerable",
            "fixtures/acme_mvo_ontology.json",
            "--question",
            "which enterprise accounts have failed_payment_count and renewal_notice_days",
        ],
    )["facets"]["acp_dispatch"]["data"]
    assert disp["state"] == "completed"
    assert disp["response"]["facets"]["answerable_gate"]["data"]["verdict"] == "ANSWERABLE"

    # Cyclic ACP handoff refused before dispatching
    with pytest.raises(TargetFailure) as exc_cyc:
        dispatch_acp_local(
            {**handoff, "visited_agents": ["harness-portal-hub", "harness-ontology-spider"]},
            harnesses_root=HARNESS_ROOT.parent,
        )
    assert exc_cyc.value.failure_kind == "policy"

    # Click CLI subprocess test for acp-dispatch
    hf_file = tmp_path / "handoff.json"
    hf_file.write_text(json.dumps(handoff), encoding="utf-8")
    cli = script_dir / "portal_cli.py"
    p_acp = subprocess.run(
        [
            sys.executable,
            str(cli),
            "acp-dispatch",
            str(hf_file),
            "--args-json",
            json.dumps(["check-answerable", "fixtures/acme_mvo_ontology.json", "--question", "what is our return on ad spend"]),
        ],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_acp.returncode == 0, p_acp.stderr
    assert json.loads(p_acp.stdout)["facets"]["acp_dispatch"]["data"]["response"]["facets"]["answerable_gate"]["data"]["verdict"] == "UNANSWERABLE_REFUSE"

    # Upstream UNANSWERABLE_REFUSE proposal must be DENIED by evaluate_kinetic_action
    from portal_core import evaluate_kinetic_action

    catalog = json.loads((HARNESS_ROOT / "fixtures" / "acme_silos" / "acme_kinetic_catalog.json").read_text(encoding="utf-8"))
    unans = evaluate_kinetic_action(
        {
            "action_id": "flag_failed_payment",
            "caller": "ontology-agent",
            "caller_permissions": ["billing:flag"],
            "params": {"account_id": "acct_42", "failed_payments": 2},
            "evidence_refs": ["ev:1"],
            "answerable_verdict": "UNANSWERABLE_REFUSE",
        },
        catalog,
    )["facets"]["kinetic_action"]["data"]
    assert unans["decision"] == "DENY"
    assert "UNANSWERABLE_REFUSE" in unans["reasons"][0]


def test_curated_semantic_mcp_surface_audit() -> None:
    from portal_core import audit_mcp_server

    curated_spec = {
        "name": "semantic-ontology-mcp",
        "transport": "stdio",
        "semantic_layer_mode": True,
        "tools": [
            "check_readiness",
            "search_terms",
            "get_term",
            "get_term_columns",
            "get_term_sql_attributes",
            "describe_table",
            "check_answerable",
        ],
    }
    good = audit_mcp_server(curated_spec)["facets"]["mcp_audit"]["data"]
    assert good["valid"] is True
    assert good["curation_score"] == 1.0
    assert good["has_readiness_tool"] is True
    assert good["curation_warnings"] == []

    bloated_spec = {
        "name": "raw-openapi-mirror",
        "transport": "stdio",
        "semantic_layer_mode": True,
        "tools": [f"get_api_route_{i}_" for i in range(18)] + ["information_schema_query", "admin_sso_config"],
    }
    bad = audit_mcp_server(bloated_spec)["facets"]["mcp_audit"]["data"]
    assert bad["valid"] is False
    assert bad["curation_score"] < 0.5
    assert bad["has_readiness_tool"] is False
    assert len(bad["raw_openapi_names"]) == 18
    assert sorted(bad["bypass_tools"]) == ["admin_sso_config", "information_schema_query"]


def test_session_mcp_fail_closed_lazy_manifest_and_env_policy() -> None:
    from portal_core import (
        audit_env_policy,
        audit_session_mcp_bindings,
        build_lazy_mcp_manifest,
        filter_subprocess_env,
    )

    clean_env = filter_subprocess_env(
        {"PATH": "/bin", "SECRET_TOKEN": "abc", "DB_KEY": "xyz", "PORTAL_MODE": "ro"},
        {"inherit": "all", "ignore_default_excludes": False},
    )
    assert "SECRET_TOKEN" not in clean_env and "DB_KEY" not in clean_env
    assert clean_env["PORTAL_MODE"] == "ro"

    env_audit = audit_env_policy(
        {"inherit": "all", "ignore_default_excludes": False},
        sample_env={"PATH": "/bin", "API_KEY": "secret123"},
    )["facets"]["env_policy_audit"]["data"]
    assert env_audit["valid"] is True
    assert env_audit["dropped_keys"] == ["API_KEY"]

    # Session MCP: valid literal env/http binding with no secret leakage
    ok_sess = audit_session_mcp_bindings({
        "mcpServers": [
            {"name": "local_db", "type": "stdio", "command": "python", "args": ["srv.py"], "env": [{"name": "DB_PASS", "value": "supersecret99"}]},
            {"name": "docs_http", "type": "http", "url": "http://127.0.0.1:8787/mcp", "headers": [{"name": "Authorization", "value": "Bearer tok123456789"}]},
        ],
        "global_server_names": ["global_files"],
        "persisted_metadata": {"names": ["local_db", "docs_http"]},
        "cli_argv": ["portal", "--session", "s1"],
    })["facets"]["session_mcp_audit"]["data"]
    assert ok_sess["valid"] is True

    # Disconnected session server must fail closed (never fall back to global) + shadow/busy/leak checks
    bad_sess = audit_session_mcp_bindings({
        "mcpServers": [
            {"name": "global_files", "type": "http", "url": "https://user:pw@example.com/mcp#frag"},
            {"name": "busy_srv", "type": "sse", "url": "http://127.0.0.1:9000/sse"},
        ],
        "global_server_names": ["global_files"],
        "disconnected_servers": ["global_files"],
        "requested_calls": ["global_files", "busy_srv"],
        "active_calls": ["busy_srv"],
    })["facets"]["session_mcp_audit"]["data"]
    assert bad_sess["valid"] is False
    assert "global_files" in bad_sess["disconnected_fail_closed"]
    assert any("shadow" in v.lower() for v in bad_sess["violations"])

    # Lazy CLI-mediated manifest shrinks context vs upfront schemas
    lazy = build_lazy_mcp_manifest({
        "servers": [
            {"name": "github", "tool_schemas": [{"name": f"tool_{i}", "description": "long schema payload " * 10} for i in range(10)]}
        ]
    })["facets"]["lazy_mcp_manifest"]["data"]
    assert lazy["schema_injected_upfront"] is False
    assert lazy["estimated_tokens_saved"] > 0
    assert lazy["stubs"][0]["list_tools_cmd"].endswith("mcp tools github")


def test_progressive_discovery_and_contract_refusal_teaching() -> None:
    from portal_core import audit_mcp_server, format_contract_refusal

    bad_disc = audit_mcp_server({
        "name": "poor-docs-mcp",
        "transport": "stdio",
        "semantic_layer_mode": True,
        "tools": ["check_readiness", "inspect_slice"],
        "tool_metadata": [
            {"name": "check_readiness", "description": "Check server readiness before running queries."},
            {"name": "inspect_slice", "description": "Inspect slice bytes.", "prerequisites": ["open_target"]},
        ],
        "sample_refusals": ["Invalid value"],
    })["facets"]["mcp_audit"]["data"]
    assert bad_disc["valid"] is False
    assert any("open_target" in w for w in bad_disc["discovery_warnings"])
    assert any("Bare refusal" in w for w in bad_disc["discovery_warnings"])

    refusal = format_contract_refusal(
        "source.uri",
        "HTTPS scheme required",
        "https://host/path without query secrets",
        rejected_preview="http://user:supersecret@example.com/path?token=abc",
    )
    assert "Invalid source.uri: HTTPS scheme required; expected https://host/path without query secrets." == refusal["message"]
    assert "supersecret" not in refusal["rejected_preview"]


def test_profile_scoped_secret_isolation_and_audit() -> None:
    store = ProfileSecretStore(
        {"prod": {"db_token": "tok_prod_123456"}, "dev": {}},
        global_secrets={"db_token": "tok_global_should_never_leak", "fallback_key": "glob_999"},
    )
    assert store.no_per_turn_memoization is True
    assert store.allow_global_fallback is False
    assert store.resolve("prod", "db_token") == "tok_prod_123456"

    # Rotation is visible immediately (no per-turn memoization)
    store.set_secret("prod", "db_token", "tok_prod_rotated_999")
    assert store.resolve("prod", "db_token") == "tok_prod_rotated_999"

    # Dev profile must NEVER fall back to global_secrets or prod
    with pytest.raises(TargetFailure) as exc:
        store.resolve("dev", "db_token")
    assert exc.value.failure_kind == "access"
    assert "tok_prod" not in exc.value.reason

    safe_err = store.format_safe_error("Auth failed using tok_global_should_never_leak")
    assert "tok_global_should_never_leak" not in safe_err
    assert "<REDACTED>" in safe_err

    bad_audit = audit_profile_secret_scope({
        "active_profile": "dev",
        "profile_secrets": {"dev": {"k1": "val_secret_111"}},
        "global_secrets": {"db_pass": "val_secret_global_222"},
        "required_keys": ["k1", "db_pass"],
        "fallback_to_global": True,
        "memoize_across_turns": True,
        "error_logs": ["Connect error: val_secret_111"],
    })["facets"]["profile_secret_scope"]["data"]
    assert bad_audit["isolated"] is False
    assert any("cross_profile_fallback_forbidden" in v for v in bad_audit["violations"])
    assert any("per_turn_secret_memoization_forbidden" in v for v in bad_audit["violations"])
    assert any("missing_profile_secrets:dev:db_pass" in v for v in bad_audit["violations"])
    assert "val_secret_111" not in bad_audit["scrubbed_error_logs"][0]


def test_connection_lifecycle_manage_and_wiring_map(tmp_path: Path) -> None:
    from portal_core.connections import (
        _strip_secret_fields,
        adapt_connection,
        bind_connection,
        bind_root,
        build_wiring_map,
        connections_health,
        export_connections,
        import_connections,
        list_connections,
        remove_connection,
        serve_connection,
        show_connection,
    )

    ws = tmp_path / "ws"
    ws.mkdir()
    ext = tmp_path / "ext"
    ext.mkdir()
    f = ext / "records.json"
    f.write_text(json.dumps([{"id": 1}]), encoding="utf-8")

    bind_root(ws, root_id="vault", root_path=ext, max_files=10, max_bytes=4096)
    bind_connection(ws, name="ext-recs", target_path="records.json", root_id="vault")

    listed = list_connections(ws)
    assert listed["root_count"] == 1 and listed["connection_count"] == 1
    assert listed["roots"] == ["vault"]

    shown = show_connection(ws, "conn:ext-recs")
    assert shown["health_status"] == "hash-verified"
    assert shown["integrity_level"] == "hash-verified"
    assert shown["connection"]["root_id"] == "vault"

    wmap = build_wiring_map(ws)
    assert wmap["schema"] == "portal_core.kg_triples/1"
    assert wmap["healthy"] is True
    assert wmap["degraded_count"] == 0
    assert any(t["predicate"] == "mounted_in_root" and t["object"] == "root:vault" for t in wmap["triples"])

    # Modify file in place -> wiring map automatically reports degraded status
    f.write_text(json.dumps([{"id": 2}]), encoding="utf-8")
    wmap_bad = build_wiring_map(ws)
    assert wmap_bad["healthy"] is False
    assert wmap_bad["degraded_refs"] == ["conn:ext-recs"]

    # Export / import strips secret-shaped fields recursively at any depth
    exported = export_connections(ws)
    exported["connections"][0]["api_token"] = "should_be_stripped"
    exported["connections"][0]["meta"] = {
        "label": "keep-me",
        "author": "keep-author",
        "authority": "keep-authority",
        "auth": {"api_key": "nested_secret_key"},
        "private_key": "pem_secret",
        "passwd": "pw_secret",
        "authkey": "ak_secret",
        "xauth": "xa_secret",
        "apikey": "apk_secret",
        "client_secret": "cs_secret",
        "authorship": "keep-authorship",
        "nested_meta": {"db_auth": "db_a", "nested_list": [{"db_token": "deep_tok", "authors": ["a"], "safe": 1}]},
    }
    ws2 = tmp_path / "ws2"
    ws2.mkdir()
    imp = import_connections(ws2, exported)
    assert imp["imported"] is True and imp["connection_count"] == 1
    assert imp["quarantined_roots"] == ["vault"]
    assert imp["quarantined_connections"] == ["conn:ext-recs"]

    # Item 1: imported untrusted external root is quarantined -> adapt/serve refuse fail-closed
    with pytest.raises(TargetFailure) as exc_q_adapt:
        adapt_connection(ws2, "conn:ext-recs")
    assert exc_q_adapt.value.failure_kind == "access"
    with pytest.raises(TargetFailure) as exc_q_serve:
        serve_connection(ws2, "conn:ext-recs")
    assert exc_q_serve.value.failure_kind == "access"
    h_q = connections_health(ws2)
    assert h_q["healthy"] is False and h_q["quarantined_count"] == 1
    shown_q = show_connection(ws2, "conn:ext-recs")
    assert shown_q["health_status"] == "quarantined"
    assert shown_q["integrity_level"] == "quarantined"
    assert "api_token" not in shown_q["connection"]
    assert "auth" not in shown_q["connection"]["meta"]
    assert "private_key" not in shown_q["connection"]["meta"]
    assert "passwd" not in shown_q["connection"]["meta"]
    assert "authkey" not in shown_q["connection"]["meta"]
    assert "xauth" not in shown_q["connection"]["meta"]
    assert "apikey" not in shown_q["connection"]["meta"]
    assert "client_secret" not in shown_q["connection"]["meta"]
    assert "db_auth" not in shown_q["connection"]["meta"]["nested_meta"]
    assert "db_token" not in shown_q["connection"]["meta"]["nested_meta"]["nested_list"][0]
    assert shown_q["connection"]["meta"]["label"] == "keep-me"
    assert shown_q["connection"]["meta"]["author"] == "keep-author"
    assert shown_q["connection"]["meta"]["authority"] == "keep-authority"
    assert shown_q["connection"]["meta"]["authorship"] == "keep-authorship"
    assert shown_q["connection"]["meta"]["nested_meta"]["nested_list"][0]["authors"] == ["a"]
    assert shown_q["connection"]["meta"]["nested_meta"]["nested_list"][0]["safe"] == 1

    # Tuple-nested secret stripping for in-process callers
    stripped_tuple = _strip_secret_fields(({"private_key": "x", "author": "ok", "db_token": "t"}, {"authority": "yes"}))
    assert isinstance(stripped_tuple, tuple)
    assert stripped_tuple == ({"author": "ok"}, {"authority": "yes"})

    # export_connections also strips nested secrets already present on disk
    reg_file = ws2 / "connections.json"
    on_disk = json.loads(reg_file.read_text(encoding="utf-8"))
    on_disk["connections"][0]["meta"]["secret_nested"] = "leak_on_export"
    reg_file.write_text(json.dumps(on_disk), encoding="utf-8")
    re_exported = export_connections(ws2)
    assert "secret_nested" not in re_exported["connections"][0]["meta"]

    # After explicitly binding the external root locally (and restoring original file bytes), adapt works
    f.write_text(json.dumps([{"id": 1}]), encoding="utf-8")
    bind_root(ws2, root_id="vault", root_path=ext, max_files=10, max_bytes=4096)
    adapted_ok = adapt_connection(ws2, "conn:ext-recs", output_port="records/1")
    assert adapted_ok["record_count"] == 1

    # Import overwrite guard: colliding root_id & connection name MUST NOT replace local state
    alt_ext = tmp_path / "alt_ext"
    alt_ext.mkdir()
    (alt_ext / "records.json").write_text(json.dumps([{"id": 999}]), encoding="utf-8")
    collision_payload = {
        "schema": "portal_core.connections/1",
        "roots": [{"root_id": "vault", "path": str(alt_ext), "read_only": True}],
        "connections": [{"name": "ext-recs", "path": "other.json", "root_id": "vault", "kind": "json"}],
    }
    imp_col = import_connections(ws2, collision_payload, merge=True)
    assert any(r["root_id"] == "vault" and r["reason"] == "local_root_exists_collision" for r in imp_col["skipped_roots"])
    assert any(c["ref"] == "conn:ext-recs" and c["reason"] == "local_connection_exists_collision" for c in imp_col["skipped_connections"])
    # Local binding & root remain intact and readable
    after_col = adapt_connection(ws2, "conn:ext-recs", output_port="records/1")
    assert after_col["records"] == [{"id": 1}]
    shown_after = show_connection(ws2, "conn:ext-recs")
    assert shown_after["health_status"] == "hash-verified"

    # Remove binding leaves underlying file untouched
    rem = remove_connection(ws, "conn:ext-recs")
    assert rem["removed"] is True and rem["connection_count"] == 0
    assert f.is_file()

    # Empty registry health is NOT healthy:true
    ws_empty = tmp_path / "ws_empty"
    ws_empty.mkdir()
    h_empty = connections_health(ws_empty)
    assert h_empty["healthy"] is False
    assert h_empty["status"] == "empty"
    assert h_empty["connection_count"] == 0

    # CLI wiring map smoke
    cli = HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
    p_map = subprocess.run([sys.executable, str(cli), "connections-map", "--workspace", str(ws2)], capture_output=True, text=True, timeout=15)
    assert p_map.returncode == 0, p_map.stderr
    map_doc = json.loads(p_map.stdout)
    assert map_doc["map_schema"] == "portal_core.wiring_map/1"
    assert map_doc["hash_verified_count"] == 1 or map_doc["existence_only_count"] == 1


def test_declared_external_root_full_lifecycle(tmp_path: Path) -> None:
    from portal_core.connections import (
        adapt_connection,
        bind_connection,
        bind_root,
        build_wiring_map,
        connections_health,
        verify_connection,
    )

    ws = tmp_path / "ws_ext_e2e"
    ws.mkdir()
    ext = tmp_path / "external_data_root"
    ext.mkdir()
    f1 = ext / "alpha.json"
    f1.write_text(json.dumps([{"id": 1}]), encoding="utf-8")
    (ext / "bravo.txt").write_text("second file content", encoding="utf-8")

    # bind-root -> bind (file + dir) -> verify -> adapt with bounds -> health -> map
    bind_root(ws, root_id="ext_scratch", root_path=ext, max_files=1, max_bytes=4096)
    bind_connection(ws, name="ext-file", target_path="alpha.json", root_id="ext_scratch")
    bound_dir = bind_connection(ws, name="ext-dir", target_path=".", root_id="ext_scratch")
    assert isinstance(bound_dir["connection"]["expected_sha256"], str) and len(bound_dir["connection"]["expected_sha256"]) == 64
    assert verify_connection(ws, "conn:ext-dir")["integrity_level"] == "hash-verified"

    # Explicitly null out ext-dir's expected_sha256 to exercise existence-only reporting
    reg_path = ws / "connections.json"
    reg_doc = json.loads(reg_path.read_text(encoding="utf-8"))
    for c in reg_doc["connections"]:
        if c["name"] == "ext-dir":
            c["expected_sha256"] = None
    reg_path.write_text(json.dumps(reg_doc), encoding="utf-8")

    v_file = verify_connection(ws, "conn:ext-file")
    assert v_file["verified"] is True and v_file["integrity_level"] == "hash-verified"
    v_dir = verify_connection(ws, "conn:ext-dir")
    assert v_dir["verified"] is True and v_dir["integrity_level"] == "existence-only"

    ad_dir = adapt_connection(ws, "conn:ext-dir", output_port="records/1", limit=10)
    assert ad_dir["record_count"] == 1
    assert ad_dir["root_bounds"]["truncated"] is True

    hlth = connections_health(ws)
    assert hlth["healthy"] is True
    assert hlth["all_hash_verified"] is False
    assert hlth["status"] == "healthy_with_existence_only"
    assert hlth["healthy_verified_count"] == 1
    assert hlth["hash_verified_count"] == 1
    assert hlth["existence_only_count"] == 1
    assert hlth["degraded_count"] == 0

    wmap = build_wiring_map(ws)
    assert wmap["healthy"] is True
    assert wmap["all_hash_verified"] is False
    assert wmap["status"] == "healthy_with_existence_only"
    assert wmap["healthy_verified_count"] == 1
    assert wmap["hash_verified_count"] == 1
    assert wmap["existence_only_count"] == 1
    assert wmap["existence_only_refs"] == ["conn:ext-dir"]
    assert any(t["predicate"] == "mounted_in_root" and t["object"] == "root:ext_scratch" for t in wmap["triples"])
    assert any(t["predicate"] == "integrity_level" and t["object"] == "hash-verified" for t in wmap["triples"])
    assert any(t["predicate"] == "integrity_level" and t["object"] == "existence-only" for t in wmap["triples"])


def test_chunk5_hub_ssrf_value_scrub_caps_and_starvation(tmp_path: Path) -> None:
    from unittest.mock import patch
    import urllib.request
    from portal_core.connections import (
        _strip_secret_fields,
        adapt_connection,
        bind_connection,
        bind_root,
        serve_connection,
    )

    script_dir = str(HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts")
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from portal_transports import _SafeRedirectHandler, fetch_http_readonly  # noqa: E402

    # 1. SSRF: hostname resolving to private IP blocked
    with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.9", 443))]):
        with pytest.raises(TargetFailure) as exc_priv:
            fetch_http_readonly("https://rebind.example.com/data")
        assert exc_priv.value.failure_kind == "policy"

    # 2. SSRF: 302 redirect to 127.0.0.1 refused
    rh = _SafeRedirectHandler(allow_hosts=None, operation="fetch_http_readonly")
    req = urllib.request.Request("https://example.com/start")
    with pytest.raises(TargetFailure) as exc_redir:
        rh.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/secret")
    assert exc_redir.value.failure_kind == "policy"

    # 3. Secret-strip tail 2 + value scrubbing (DSN in description)
    dirty = {
        "author": "keep-author",
        "passphrase": "p",
        "session_id": "s",
        "session": "s2",
        "cookie": "c",
        "signing_key": "sk",
        "encryption_key": "ek",
        "ssh_key": "ssh",
        "master_key": "mk",
        "jwt": "j",
        "otp": "123456",
        "dsn": "postgres://u:p@h/d",
        "connection_string": "x",
        "database_url": "y",
        "cert_pem": "pem",
        "description": "connect via postgres://admin:supersecret@db.internal/app",
    }
    cleaned = _strip_secret_fields(dirty)
    assert cleaned["author"] == "keep-author"
    assert set(cleaned.keys()) == {"author", "description"}
    assert "supersecret" not in cleaned["description"]

    # 4. Adapt/serve JSON truncation flag + kg_triples root_bounds
    ws = tmp_path / "ws_c5"
    ws.mkdir()
    big_json = ws / "big.json"
    big_json.write_text(json.dumps([{"i": i} for i in range(10)]), encoding="utf-8")
    bind_connection(ws, name="big-json", target_path="big.json")
    ad_j = adapt_connection(ws, "conn:big-json", output_port="records/1", limit=3)
    assert ad_j["record_count"] == 3
    assert ad_j["root_bounds"]["truncated"] is True
    assert ad_j["root_bounds"]["total_available"] == 10
    sv_j = serve_connection(ws, "conn:big-json", limit=3)
    assert sv_j["truncated"] is True
    ad_kg = adapt_connection(ws, "conn:big-json", output_port="kg_triples/1", limit=3)
    assert "root_bounds" in ad_kg

    # 5. Directory bounds starvation fix: big first file skipped, later small file still read
    ext = tmp_path / "ext_starve"
    ext.mkdir()
    (ext / "a_huge.txt").write_text("X" * 500, encoding="utf-8")
    (ext / "b_small.txt").write_text("ok", encoding="utf-8")
    bind_root(ws, root_id="starve_root", root_path=ext, max_files=10, max_bytes=100)
    bind_connection(ws, name="starve-dir", target_path=".", root_id="starve_root")
    ad_s = adapt_connection(ws, "conn:starve-dir", output_port="records/1", limit=10)
    assert ad_s["record_count"] == 1
    assert ad_s["records"][0]["rel_path"] == "b_small.txt"
    assert ad_s["root_bounds"]["truncated"] is True
    assert ad_s["root_bounds"]["skipped_oversize_files"] == ["a_huge.txt"]


def test_adapt_kg_triples_emits_per_record_triples_with_provenance(tmp_path: Path) -> None:
    from portal_core.connections import adapt_connection, bind_connection

    ws = tmp_path / "ws_adapt_kg"
    ws.mkdir()
    src = ws / "entities.json"
    src.write_text(
        json.dumps([
            {"id": "r1", "label": "Entity-Alpha", "role": "supplier"},
            {"id": "r2", "label": "Entity-Beta", "role": "carrier"},
        ]),
        encoding="utf-8",
    )
    bind_connection(ws, name="entities-json", target_path="entities.json")
    out = adapt_connection(ws, "conn:entities-json", output_port="kg_triples/1", limit=10)
    assert out["schema"] == "portal_core.kg_triples/1"
    assert out["record_count"] == 2
    assert out["triple_count"] > 1
    triples = out["triples"]
    assert any(t["predicate"] == "bound_to_path" and t["provenance"].startswith("sha256:") for t in triples)
    assert any(t["subject"] == "record:entities-json:r1" and t["predicate"] == "label" and t["object"] == "Entity-Alpha" for t in triples)
    assert any(t["subject"] == "record:entities-json:r2" and t["predicate"] == "role" and t["object"] == "carrier" for t in triples)
    assert all("#row=" in t["provenance"] for t in triples if t["subject"].startswith("record:"))


def test_adapt_kg_triples_strips_secret_fields_and_credentials(tmp_path: Path) -> None:
    from portal_core.connections import adapt_connection, bind_connection

    ws = tmp_path / "ws_adapt_secrets"
    ws.mkdir()
    src = ws / "creds.json"
    src.write_text(
        json.dumps([
            {
                "id": "r1",
                "label": "Entity-Gamma",
                "author": "safe-author",
                "authority": "public-registry",
                "password": "my-secret-password-999",
                "api_key": "sk-secret-key-12345",
                "api-key": "sk-hyphen-api-key-111",
                "x-api-key": "sk-x-api-key-222",
                "access-key": "ak-access-key-333",
                "private-key": "pk-private-key-444",
                "accessKey": "ak-camel-access-555",
                "sessionId": "sid-camel-session-666",
                "token": "tok-secret-value-777",
                "auth": "Bearer supersecret.jwt.token",
                "endpoint": "https://admin:hunter2@db.example.org/api",
            }
        ]),
        encoding="utf-8",
    )
    bind_connection(ws, name="creds-json", target_path="creds.json")
    leaks = (
        "my-secret-password-999",
        "sk-secret-key-12345",
        "sk-hyphen-api-key-111",
        "sk-x-api-key-222",
        "ak-access-key-333",
        "pk-private-key-444",
        "ak-camel-access-555",
        "sid-camel-session-666",
        "tok-secret-value-777",
        "supersecret.jwt.token",
        "hunter2",
    )
    for port in ("kg_triples/1", "records/1", "json/any"):
        out = adapt_connection(ws, "conn:creds-json", output_port=port, limit=10)
        serialized = json.dumps(out)
        for leak in leaks:
            assert leak not in serialized, f"{leak} leaked on port {port}"
        assert "safe-author" in serialized
        assert "public-registry" in serialized
    out_kg = adapt_connection(ws, "conn:creds-json", output_port="kg_triples/1", limit=10)
    assert any(t["subject"] == "record:creds-json:r1" and t["predicate"] == "label" and t["object"] == "Entity-Gamma" for t in out_kg["triples"])


def test_declare_external_mcp_gateway_in_place(tmp_path: Path) -> None:
    from portal_core.connections import bind_external_mcp, list_connections, resolve_connection_ref

    ws = tmp_path / "ws_mcp_decl"
    ws.mkdir()
    res = bind_external_mcp(
        ws,
        name="kuku-remote",
        transport="streamable_http",
        endpoint="http://127.0.0.1:17581",
        stdio_command=["kuku", "mcp", "stdio"],
        source_url="https://github.com/kukuvm/kuku-remote",
        description="External MCP gateway connected in place.",
    )
    assert res["bound"] is True
    conn = res["connection"]
    assert conn["kind"] == "mcp_gateway"
    assert conn["external"] is True and conn["in_place"] is True and conn["vendored"] is False
    assert conn["read_only"] is True
    assert conn["expected_sha256"] is None

    listed = list_connections(ws)
    assert listed["connection_count"] == 1
    assert listed["connections"][0]["ref"] == "conn:kuku-remote"
    assert listed["connections"][0]["external"] is True
    assert listed["connections"][0]["in_place"] is True

    resolved = resolve_connection_ref(ws, "conn:kuku-remote")
    assert resolved["resolved_endpoint"] == "http://127.0.0.1:17581"

    # Repo root connections.json declares kuku-remote in place without vendoring
    repo_root = HARNESS_ROOT.parent
    repo_conn = resolve_connection_ref(repo_root, "conn:kuku-remote")
    assert repo_conn["kind"] == "mcp_gateway"
    assert repo_conn["external"] is True and repo_conn["in_place"] is True and repo_conn["vendored"] is False
    assert repo_conn["endpoint"] == "http://127.0.0.1:17581"


def test_external_mcp_gateway_health_check_honest_states(tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import socket
    import threading
    from portal_core.connections import (
        bind_external_mcp,
        build_wiring_map,
        connections_health,
        show_connection,
        verify_connection,
    )

    class _NoopHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()

    ws = tmp_path / "ws_mcp_health"
    ws.mkdir()

    # 1. Reachable loopback HTTP gateway
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _NoopHandler)
    live_port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        bind_external_mcp(ws, name="gw-live", transport="streamable_http", endpoint=f"http://127.0.0.1:{live_port}")
        ver = verify_connection(ws, "conn:gw-live")
        assert ver["verified"] is True
        assert ver["integrity_level"] == "external_reachable"
        assert ver["probe"]["reachable"] is True

        h_live = connections_health(ws)
        assert h_live["healthy"] is True
        assert h_live["all_hash_verified"] is False
        assert h_live["status"] == "healthy_with_external"
        assert h_live["reachable_count"] == 1
        assert h_live["unreachable_count"] == 0

        shown_live = show_connection(ws, "conn:gw-live")
        assert shown_live["health_status"] == "reachable"
        assert shown_live["integrity_level"] == "external_reachable"

        wmap = build_wiring_map(ws)
        assert wmap["healthy"] is True
        assert wmap["reachable_count"] == 1
        assert any(tr["predicate"] == "bound_to_endpoint" and tr["subject"] == "conn:gw-live" for tr in wmap["triples"])
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Unreachable closed loopback port fails closed (never reports healthy)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    bind_external_mcp(
        ws,
        name="gw-down",
        transport="streamable_http",
        endpoint=f"http://127.0.0.1:{closed_port}",
        bounds={"timeout_s": 0.5},
    )
    with pytest.raises(TargetFailure) as exc_down:
        verify_connection(ws, "conn:gw-down")
    assert exc_down.value.failure_kind == "io"

    h_mix = connections_health(ws)
    assert h_mix["healthy"] is False
    assert h_mix["status"] == "degraded"
    assert h_mix["unreachable_count"] >= 1
    down_row = next(r for r in h_mix["results"] if r["ref"] == "conn:gw-down")
    assert down_row["status"] == "unreachable"
    assert down_row["integrity_level"] == "external_unreachable"

    shown_down = show_connection(ws, "conn:gw-down")
    assert shown_down["health_status"] == "unreachable"
    assert shown_down["integrity_level"] == "external_unreachable"

    # 3. Missing stdio executable reports unreachable honestly
    bind_external_mcp(
        ws,
        name="gw-stdio-missing",
        transport="stdio",
        stdio_command=["nonexistent-kuku-bin-xyz-999", "mcp", "stdio"],
    )
    with pytest.raises(TargetFailure) as exc_stdio:
        verify_connection(ws, "conn:gw-stdio-missing")
    assert exc_stdio.value.failure_kind == "io"


def test_external_mcp_gateway_bounds_fail_closed_and_quarantine(tmp_path: Path) -> None:
    from portal_core.connections import (
        adapt_connection,
        bind_external_mcp,
        check_mcp_gateway_tool_allowed,
        connections_health,
        export_connections,
        import_connections,
        resolve_connection_ref,
        serve_connection,
        verify_connection,
    )

    ws = tmp_path / "ws_mcp_bounds"
    ws.mkdir()

    # Non-loopback rejected when loopback_only=true (default)
    with pytest.raises(TargetFailure) as exc_ext:
        bind_external_mcp(ws, name="bad-ext", endpoint="https://example.com/mcp")
    assert exc_ext.value.failure_kind == "policy"

    # Embedded userinfo & fragment rejected
    for bad_url in ("http://user:pw@127.0.0.1:17581/mcp", "http://127.0.0.1:17581/mcp#frag", "file:///etc/passwd"):
        with pytest.raises(TargetFailure):
            bind_external_mcp(ws, name="bad-url", endpoint=bad_url)

    # Numeric bounds fail closed (zero, negative, bool, oversize, NaN)
    for bad_bounds in (
        {"timeout_s": 0},
        {"timeout_s": 31.0},
        {"timeout_s": True},
        {"timeout_s": float("nan")},
        {"max_bytes": 0},
        {"max_bytes": 20 * 1024 * 1024},
        {"max_tools": 0},
        {"max_tools": 999},
        {"allowed_modes": ["operate"]},
    ):
        with pytest.raises(TargetFailure):
            bind_external_mcp(ws, name="bad-bounds", endpoint="http://127.0.0.1:17581", bounds=bad_bounds)

    # Shell wrapper stdio command rejected
    for wrapper in (["sh", "-c", "echo hi"], ["cmd.exe", "/c", "dir"], ["powershell", "-Command", "ls"]):
        with pytest.raises(TargetFailure) as exc_sh:
            bind_external_mcp(ws, name="bad-shell", transport="stdio", stdio_command=wrapper)
        assert exc_sh.value.failure_kind == "policy"

    # Empty allowed_tools denies ALL tools by default in view/read_only (even non-matching names)
    ws_empty = tmp_path / "ws_mcp_empty"
    ws_empty.mkdir()
    bind_external_mcp(
        ws_empty,
        name="kuku-empty-allow",
        endpoint="http://127.0.0.1:17581",
        bounds={"allowed_modes": ["view"], "allowed_tools": [], "blocked_tools": ["kuku_secret_dump"]},
    )
    empty_entry = resolve_connection_ref(ws_empty, "conn:kuku-empty-allow")
    for denied_tool in (
        "kuku_screen_view",
        "getScreenInfo",
        "listDevices",
        "editFile",
        "setValue",
        "frobnicate",
        "kuku_secret_dump",
        "kuku_click_mouse",
        "kuku_run_shell",
    ):
        with pytest.raises(TargetFailure) as exc_empty:
            check_mcp_gateway_tool_allowed(empty_entry, denied_tool, mode="view")
        assert exc_empty.value.failure_kind == "policy"

    # Empty allowed_tools also denies in view mode even when read_only=False
    empty_rw_entry = {
        **empty_entry,
        "read_only": False,
        "bounds": {**empty_entry["bounds"], "allowed_modes": ["view", "operate"]},
    }
    for denied_tool in ("kuku_screen_view", "editFile", "setValue", "frobnicate"):
        with pytest.raises(TargetFailure) as exc_empty_rw:
            check_mcp_gateway_tool_allowed(empty_rw_entry, denied_tool, mode="view")
        assert exc_empty_rw.value.failure_kind == "policy"

    # Explicit allowlist permits listed read-only tools, but still enforces denylist, allowlist, mode, and mutating checks
    bind_external_mcp(
        ws,
        name="kuku-safe",
        endpoint="http://127.0.0.1:17581",
        bounds={
            "allowed_modes": ["view"],
            "allowed_tools": [
                "kuku_screen_view",
                "getScreenInfo",
                "listDevices",
                "write_file",
                "kuku_writeFile",
            ],
            "blocked_tools": ["kuku_secret_dump"],
        },
    )
    entry = resolve_connection_ref(ws, "conn:kuku-safe")
    assert check_mcp_gateway_tool_allowed(entry, "kuku_screen_view", mode="view")["allowed"] is True
    assert check_mcp_gateway_tool_allowed(entry, "getScreenInfo", mode="view")["allowed"] is True
    assert check_mcp_gateway_tool_allowed(entry, "listDevices", mode="view")["allowed"] is True
    for bad_tool, bad_mode in (
        ("kuku_secret_dump", "view"),
        ("KukuSecretDump", "view"),
        ("kuku-secret-dump", "view"),
        ("kuku_click_mouse", "view"),
        ("kuku_run_shell", "view"),
        ("clickAt", "view"),
        ("typeText", "view"),
        ("kuku_clickAt", "view"),
        ("kuku.typeText", "view"),
        ("kuku-sendKeys", "view"),
        ("mouseClick", "view"),
        ("dragAndDrop", "view"),
        ("HTTPPost", "view"),
        ("runCommand", "view"),
        ("write_file", "view"),
        ("kuku_writeFile", "view"),
        ("editFile", "view"),
        ("setValue", "view"),
        ("frobnicate", "view"),
        ("kuku_screen_view", "operate"),
    ):
        with pytest.raises(TargetFailure) as exc_tool:
            check_mcp_gateway_tool_allowed(entry, bad_tool, mode=bad_mode)
        assert exc_tool.value.failure_kind == "policy"

    # Explicit allowlist with write_file still denied in view mode even when read_only=False
    explicit_rw_entry = {
        **entry,
        "read_only": False,
        "bounds": {**entry["bounds"], "allowed_modes": ["view", "operate"]},
    }
    with pytest.raises(TargetFailure) as exc_wf_view:
        check_mcp_gateway_tool_allowed(explicit_rw_entry, "write_file", mode="view")
    assert exc_wf_view.value.failure_kind == "policy"

    # Generic file/SQLite adapt/serve refused fail-closed on mcp_gateway
    with pytest.raises(TargetFailure) as exc_adapt:
        adapt_connection(ws, "conn:kuku-safe", output_port="records/1")
    assert exc_adapt.value.failure_kind == "policy"
    with pytest.raises(TargetFailure) as exc_serve:
        serve_connection(ws, "conn:kuku-safe")
    assert exc_serve.value.failure_kind == "policy"

    # Import quarantine: imported mcp_gateway cannot be resolved/probed until locally bound
    exported = export_connections(ws)
    exported["connections"][0]["api_token"] = "must_be_stripped"
    ws2 = tmp_path / "ws_mcp_imp"
    ws2.mkdir()
    imp = import_connections(ws2, exported)
    assert imp["quarantined_connections"] == ["conn:kuku-safe"]
    with pytest.raises(TargetFailure) as exc_q:
        verify_connection(ws2, "conn:kuku-safe")
    assert exc_q.value.failure_kind == "access"
    h_q = connections_health(ws2)
    assert h_q["healthy"] is False and h_q["quarantined_count"] == 1


def test_mcp_gateway_typed_port_and_cli_bind_mcp(tmp_path: Path) -> None:
    from portal_core.connections import adapt_connection
    from portal_core.mcp_bridge import MCP_GATEWAY_PORT_SCHEMA, build_mcp_gateway_port

    repo_root = HARNESS_ROOT.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from _compose.ports import verify_artifact_schema

    # Repo kuku-remote adapts cleanly to typed mcp_gateway/1 port (honest unreachable when offline)
    port_payload = adapt_connection(repo_root, "conn:kuku-remote", output_port="mcp_gateway/1")
    assert port_payload["schema"] == MCP_GATEWAY_PORT_SCHEMA
    assert port_payload["connection_ref"] == "conn:kuku-remote"
    assert port_payload["vendored"] is False and port_payload["in_place"] is True
    assert port_payload["status"] in {"unreachable", "reachable"}
    checked = verify_artifact_schema(port_payload, "mcp_gateway/1")
    assert checked["port"] == "mcp_gateway/1"

    # Tool-count cap enforced fail-closed
    with pytest.raises(TargetFailure) as exc_cap:
        build_mcp_gateway_port(
            {
                "name": "tiny-gw",
                "ref": "conn:tiny-gw",
                "kind": "mcp_gateway",
                "transport": "stdio",
                "read_only": True,
                "bounds": {"timeout_s": 5.0, "max_bytes": 4096, "max_tools": 1},
            },
            tools=["t1", "t2"],
        )
    assert exc_cap.value.failure_kind == "policy"

    # CLI bind-mcp + adapt --output-port mcp_gateway/1
    ws = tmp_path / "ws_cli_mcp"
    ws.mkdir()
    cli = HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
    p_bind = subprocess.run(
        [
            sys.executable,
            str(cli),
            "bind-mcp",
            "--name",
            "ext-cli-gw",
            "--endpoint",
            "http://127.0.0.1:17582",
            "--source-url",
            "https://github.com/kukuvm/kuku-remote",
            "--workspace",
            str(ws),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_bind.returncode == 0, p_bind.stderr
    assert json.loads(p_bind.stdout)["connection"]["vendored"] is False

    p_ad = subprocess.run(
        [
            sys.executable,
            str(cli),
            "adapt",
            "conn:ext-cli-gw",
            "--output-port",
            "mcp_gateway/1",
            "--workspace",
            str(ws),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_ad.returncode == 0, p_ad.stderr
    ad_doc = json.loads(p_ad.stdout)
    assert ad_doc["schema"] == "portal_core.mcp_gateway/1"
    assert ad_doc["status"] == "unreachable"
