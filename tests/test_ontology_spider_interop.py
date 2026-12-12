"""Subprocess interoperability tests linking Ontology-Spider upgrades with harness-portal-hub & harness-ontology-spider."""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PORTAL_TOOLS = REPO_ROOT / "harness-portal-hub" / "_tools"
ONT_CLI = REPO_ROOT / "harness-ontology-spider" / ".agents" / "skills" / "ontology-spider" / "scripts" / "ont_cli.py"

if str(PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(PORTAL_TOOLS))

from portal_core.mcp_bridge import audit_mcp_server  # noqa: E402

HAS_ONTOLOGY_SPIDER = importlib.util.find_spec("ontology_spider") is not None


@pytest.mark.skipif(not HAS_ONTOLOGY_SPIDER, reason="Ontology-Spider package is not installed in this environment")
def test_portal_hub_audits_curated_readonly_ontology_spider_mcp(tmp_path: Path) -> None:
    """Spawn Ontology-Spider MCP --curated-readonly over stdio and audit via portal_core."""
    dialog_file = tmp_path / "fleet.dialog"
    dialog_file.write_text(
        "dialog urn:interop:fleet\n"
        "assert drone subclass_of vehicle\n"
        "assert sky_scout instance_of drone\n",
        encoding="utf-8",
    )

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "check_readiness", "arguments": {}}},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "check_answerable", "arguments": {"query": "query ancestors of sky_scout"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "query", "arguments": {"session_id": "default", "query": "query ancestors of sky_scout"}},
        },
    ]
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ontology_spider.mcp",
            "--root",
            str(tmp_path),
            "--model",
            "fleet.dialog",
            "--curated-readonly",
            "--backend",
            "python",
        ],
        input=stdin_payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=True,
    )
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(responses) == 5

    tool_names = [t["name"] for t in responses[1]["result"]["tools"]]
    assert len(tool_names) == 8
    assert responses[2]["result"]["ready"] is True
    assert responses[3]["result"]["status"] == "ANSWERABLE"
    assert responses[4]["result"]["evidence_state"] == "inferred"

    audit = audit_mcp_server(
        {
            "name": "ontology-spider-curated",
            "transport": "stdio",
            "tools": tool_names,
            "semantic_layer_mode": True,
        },
        target_path="ontology_spider.mcp",
    )["facets"]["mcp_audit"]["data"]

    assert audit["valid"] is True
    assert audit["semantic_layer_mode"] is True
    assert audit["has_readiness_tool"] is True
    assert audit["curation_score"] == 1.0
    assert audit["curation_warnings"] == []
    assert audit["bypass_tools"] == []
    assert audit["raw_openapi_names"] == []


@pytest.mark.skipif(not HAS_ONTOLOGY_SPIDER, reason="Ontology-Spider package is not installed in this environment")
def test_tabular_bootstrap_dialog_consumed_by_harness_ontology_spider(tmp_path: Path) -> None:
    """Bootstrap CSVs via Ontology-Spider CLI and traverse semantic_fk_to inside harness-ontology-spider."""
    data_dir = tmp_path / "tables"
    data_dir.mkdir()

    with open(data_dir / "customers.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["customer_id", "segment"])
        w.writeheader()
        w.writerow({"customer_id": "C-101", "segment": "enterprise"})
        w.writerow({"customer_id": "C-102", "segment": "startup"})

    with open(data_dir / "orders.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["order_id", "customer_id"])
        w.writeheader()
        w.writerow({"order_id": "O-1", "customer_id": "C-101"})
        w.writerow({"order_id": "O-2", "customer_id": "C-102"})

    boot_dialog = tmp_path / "boot.dialog"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "ontology_spider.cli",
            "bootstrap",
            str(data_dir),
            "--format",
            "dialog",
            "-o",
            str(boot_dialog),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=True,
    )
    assert boot_dialog.is_file()

    cli_proc = subprocess.run(
        [
            sys.executable,
            str(ONT_CLI),
            "query-dialog",
            str(boot_dialog),
            "--start",
            "col_orders_customer_id",
            "--target",
            "col_customers_customer_id",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=True,
    )
    envelope = json.loads(cli_proc.stdout)
    reasoning = envelope["facets"]["dialog_reasoning"]["data"]
    assert any(
        item["node"] == "col_customers_customer_id" and item["via_predicate"] == "semantic_fk_to"
        for item in reasoning["reachable"]
    )
    assert reasoning["shortest_path"][0]["predicate"] == "semantic_fk_to"
    assert reasoning["shortest_path"][0]["to"] == "col_customers_customer_id"
