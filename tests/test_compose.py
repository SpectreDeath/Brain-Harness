"""End-to-end tests for `_compose/` catalog discovery, routing, DAG validation & live recipes."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.catalog import build_catalog, route_task  # noqa: E402
from _compose.dag_runner import inspect_receipt, run_recipe, validate_recipe  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402


def test_catalog_freshness_and_routing() -> None:
    catalog = build_catalog(REPO_ROOT)
    assert catalog["schema"] == "compose_core.catalog/1"
    assert catalog["harness_count"] == 22
    assert catalog["connection_count"] >= 40

    checked_in = json.loads((REPO_ROOT / "catalog.json").read_text(encoding="utf-8"))
    assert checked_in["catalog_sha256"] == catalog["catalog_sha256"]

    routed = route_task("audit kubernetes rbac and ingest sarif into security forensics and knowledge graph", catalog, top_k=5)
    top_names = [m["harness"] for m in routed["matches"]]
    assert "harness-cloud-k8s" in top_names
    assert "harness-security-forensics" in top_names
    assert "harness-knowledge-graph" in top_names
    assert any(edge["from"] == "harness-cloud-k8s" and edge["to"] == "harness-security-forensics" and edge["port"] == "sarif/2.1.0" for edge in routed["suggested_edges"])


def test_validate_recipe_guards_and_tamper_detection(tmp_path: Path) -> None:
    catalog = build_catalog(REPO_ROOT)

    # Reject unknown harness
    try:
        validate_recipe({"schema": "compose_core.recipe/1", "steps": [{"id": "s1", "harness": "harness-nonexistent"}]}, catalog)
        raise AssertionError("Expected ComposeFailure for unknown harness")
    except ComposeFailure as exc:
        assert exc.failure_kind == "selection"

    # Reject cycle
    try:
        validate_recipe(
            {
                "schema": "compose_core.recipe/1",
                "steps": [
                    {"id": "a", "harness": "harness-cloud-k8s", "args": ["${steps.b.outputs.stdout}"], "stdout_port": "sarif/2.1.0"},
                    {"id": "b", "harness": "harness-security-forensics", "args": ["${steps.a.outputs.stdout}"], "stdout_port": "envelope/1"},
                ],
            },
            catalog,
        )
        raise AssertionError("Expected ComposeFailure on cycle")
    except ComposeFailure as exc:
        assert exc.failure_kind == "conflict"

    # Reject incompatible port (geojson -> security forensics)
    try:
        validate_recipe(
            {
                "schema": "compose_core.recipe/1",
                "steps": [
                    {"id": "geo", "harness": "harness-geospatial-gis", "args": ["run-pipeline", "fixtures/gis_manifest.json"], "stdout_port": "geojson/1"},
                    {"id": "sec", "harness": "harness-security-forensics", "args": ["ingest-sarif", "${steps.geo.outputs.stdout}"], "inputs": {"in": {"from": "geo.stdout", "port": "sarif/2.1.0"}}},
                ],
            },
            catalog,
        )
        raise AssertionError("Expected ComposeFailure on port mismatch")
    except ComposeFailure as exc:
        assert exc.failure_kind == "conflict"

    # Dry-run & CLI inspection
    runner = CliRunner()
    dry = runner.invoke(compose_cli.cli, ["run", str(REPO_ROOT / "recipes" / "cloud_security_kg_chain.json"), "--dry-run"])
    assert dry.exit_code == 0, dry.output
    order = json.loads(dry.output)["plan"]["execution_order"]
    assert set(order) == {"k8s_audit", "k8s_sarif", "sec_ingest_k8s", "sec_pipeline", "kg_fuse"}
    assert order.index("k8s_audit") < order.index("k8s_sarif") < order.index("sec_ingest_k8s")
    assert order.index("k8s_audit") < order.index("kg_fuse")
    assert order.index("sec_pipeline") < order.index("kg_fuse")


def test_live_recipes_end_to_end(tmp_path: Path) -> None:
    for idx, recipe_name in enumerate(
        ("cloud_security_kg_chain.json", "osint_gis_kg_ontology.json", "cluster3_knowledge_fabric.json"),
        start=1,
    ):
        run_dir = tmp_path / f"run_{idx}"
        receipt = run_recipe(REPO_ROOT / "recipes" / recipe_name, workspace_root=REPO_ROOT, run_dir=run_dir)
        assert receipt["schema"] == "compose_core.receipt/1"
        assert receipt["receipt_id"].startswith("compb:")
        assert all(step["returncode"] == 0 for step in receipt["steps"])
        summary = inspect_receipt(receipt, verify=True)
        assert summary["verified"] is True

        # Tamper detection check on first receipt
        if idx == 1:
            tampered = json.loads(json.dumps(receipt))
            tampered["recipe_id"] = "TAMPERED"
            try:
                inspect_receipt(tampered, verify=True)
                raise AssertionError("Expected ComposeFailure on tampered receipt")
            except ComposeFailure as exc:
                assert exc.failure_kind == "integrity"
