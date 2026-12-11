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
    TargetFailure,
    audit_action_catalog,
    audit_connector_spec,
    audit_mcp_server,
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
