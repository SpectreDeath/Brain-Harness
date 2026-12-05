"""Comprehensive tests for `_compose/` linking, routing, port contracts & live recipe execution."""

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
from _compose.io_guard import ComposeFailure, assert_confined_path  # noqa: E402
from _compose.ports import VALID_PORTS, extract_port_payload, ports_compatible, verify_artifact_schema  # noqa: E402


def test_catalog_freshness_all_links_and_cli_filters() -> None:
    catalog = build_catalog(REPO_ROOT)
    assert catalog["schema"] == "compose_core.catalog/1"
    assert catalog["harness_count"] == 22
    assert catalog["connection_count"] == 45

    checked_in = json.loads((REPO_ROOT / "catalog.json").read_text(encoding="utf-8"))
    assert checked_in["catalog_sha256"] == catalog["catalog_sha256"]

    by_name = {h["harness"]: h for h in catalog["harnesses"]}
    for hname, meta in by_name.items():
        assert (REPO_ROOT / hname / meta["cli"]).is_file(), f"Missing CLI for {hname}"
        assert meta["produces"], f"Expected non-empty produces for {hname}"
        assert meta["consumes"], f"Expected non-empty consumes for {hname}"

    edge_tuples = {(e["from"], e["to"], e["port"]) for e in catalog["connections"]}
    for src, dst, port in edge_tuples:
        assert src != dst
        assert port in by_name[src]["produces"]
        assert port in by_name[dst]["consumes"]
        assert ports_compatible(port, port)

    # Specialized bridge links must all exist in the catalog
    assert ("harness-cloud-k8s", "harness-security-forensics", "sarif/2.1.0") in edge_tuples
    assert ("harness-reverse-engineering", "harness-security-forensics", "sarif/2.1.0") in edge_tuples
    assert ("harness-osint", "harness-geospatial-gis", "geojson/1") in edge_tuples
    assert ("harness-knowledge-graph", "harness-ontology-spider", "kg_triples/1") in edge_tuples
    assert ("harness-ontology-spider", "harness-knowledge-graph", "kg_triples/1") in edge_tuples

    runner = CliRunner()
    sarif_res = runner.invoke(compose_cli.cli, ["list-connections", "--port", "sarif/2.1.0"])
    assert sarif_res.exit_code == 0, sarif_res.output
    assert json.loads(sarif_res.output)["connection_count"] == 2

    osint_gis = runner.invoke(
        compose_cli.cli,
        ["list-connections", "--from", "harness-osint", "--to", "harness-geospatial-gis"],
    )
    assert osint_gis.exit_code == 0, osint_gis.output
    conns = json.loads(osint_gis.output)["connections"]
    assert conns == [{"from": "harness-osint", "to": "harness-geospatial-gis", "port": "geojson/1"}]

    osint_all = runner.invoke(compose_cli.cli, ["list-connections", "--from", "harness-osint"])
    assert osint_all.exit_code == 0, osint_all.output
    assert json.loads(osint_all.output)["connection_count"] == 3


def test_routing_and_port_schema_contracts() -> None:
    catalog = build_catalog(REPO_ROOT)

    k8s_route = route_task("audit kubernetes rbac and ingest sarif into security forensics and knowledge graph", catalog, top_k=5)
    top_names = [m["harness"] for m in k8s_route["matches"]]
    assert "harness-cloud-k8s" in top_names
    assert "harness-security-forensics" in top_names
    assert "harness-knowledge-graph" in top_names
    assert any(
        e["from"] == "harness-cloud-k8s" and e["to"] == "harness-security-forensics" and e["port"] == "sarif/2.1.0"
        for e in k8s_route["suggested_edges"]
    )

    geo_route = route_task("osint recon exif coordinates into geospatial geojson gis", catalog, top_k=5)
    assert geo_route["matches"][0]["harness"] in {"harness-osint", "harness-geospatial-gis"}
    assert any(
        e["from"] == "harness-osint" and e["to"] == "harness-geospatial-gis" and e["port"] == "geojson/1"
        for e in geo_route["suggested_edges"]
    )

    assert route_task("ebbinghaus memory decay bm25 minhash", catalog, top_k=3)["matches"][0]["harness"] == "harness-memory-graph"

    # Port validators for all 7 supported schemas
    assert VALID_PORTS == {"kg_triples/1", "bundle/2", "envelope/1", "sarif/2.1.0", "geojson/1", "pipeline_report/1", "json/any"}
    assert verify_artifact_schema({"schema": "x.kg_triples/1", "triples": [{"subject": "a"}]}, "kg_triples/1")["triple_count"] == 1
    assert verify_artifact_schema({"bundle_id": "case:abc", "entries": []}, "bundle/2")["bundle_id"] == "case:abc"
    assert verify_artifact_schema({"evidence_id": "ev:123", "facets": {}}, "envelope/1")["evidence_id"] == "ev:123"
    assert verify_artifact_schema({"version": "2.1.0", "runs": [{"results": [{"ruleId": "R1"}]}]}, "sarif/2.1.0")["sarif_result_count"] == 1
    assert verify_artifact_schema({"type": "FeatureCollection", "features": [{"type": "Feature"}]}, "geojson/1")["feature_count"] == 1
    assert verify_artifact_schema({"schema": "demo_core.pipeline_report/1", "bundle_id": "demob:1"}, "pipeline_report/1")["bundle_id"] == "demob:1"
    assert verify_artifact_schema([1, 2, 3], "json/any")["port"] == "json/any"

    nested = {"facets": {"fused_graph": {"data": {"total_triples": 4}}}}
    assert extract_port_payload(nested, "facets.fused_graph.data.total_triples") == 4
    try:
        extract_port_payload(nested, "facets.missing")
        raise AssertionError("Expected ComposeFailure on missing key")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"

    try:
        verify_artifact_schema({"wrong": True}, "sarif/2.1.0")
        raise AssertionError("Expected ComposeFailure on bad sarif payload")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"


def test_guards_path_confinement_and_failure_modes(tmp_path: Path) -> None:
    catalog = build_catalog(REPO_ROOT)

    for bad_path in (Path("../escape"), REPO_ROOT / "Brain Harness" / "out"):
        try:
            assert_confined_path(bad_path)
            raise AssertionError(f"Expected confinement failure for {bad_path}")
        except ComposeFailure as exc:
            assert exc.failure_kind == "access"

    try:
        validate_recipe({"schema": "compose_core.recipe/1", "steps": [{"id": "s1", "harness": "harness-nonexistent"}]}, catalog)
        raise AssertionError("Expected ComposeFailure for unknown harness")
    except ComposeFailure as exc:
        assert exc.failure_kind == "selection"

    try:
        validate_recipe(
            {
                "schema": "compose_core.recipe/1",
                "steps": [
                    {"id": "dup", "harness": "harness-cloud-k8s", "args": []},
                    {"id": "dup", "harness": "harness-cloud-k8s", "args": []},
                ],
            },
            catalog,
        )
        raise AssertionError("Expected ComposeFailure on duplicate step id")
    except ComposeFailure as exc:
        assert exc.failure_kind == "conflict"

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


def test_osint_geojson_to_gis_live_link(tmp_path: Path) -> None:
    """Exercise the live GeoJSON pipe from harness-osint into harness-geospatial-gis."""
    dynamic_recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "osint_geojson_to_gis_link",
        "steps": [
            {
                "id": "osint_case",
                "harness": "harness-osint",
                "args": ["run-case", "fixtures/case_manifest.json", "--detail", "full"],
                "stdout_port": "pipeline_report/1",
                "extract": {"bundle": {"path": "bundle", "port": "bundle/2"}},
            },
            {
                "id": "osint_geo",
                "harness": "harness-osint",
                "args": ["geojson-export", "${steps.osint_case.outputs.bundle}"],
                "inputs": {"bundle": {"from": "osint_case.bundle", "port": "bundle/2"}},
                "stdout_port": "geojson/1",
            },
            {
                "id": "gis_audit",
                "harness": "harness-geospatial-gis",
                "args": ["audit-geojson", "${steps.osint_geo.outputs.stdout}"],
                "inputs": {"geojson": {"from": "osint_geo.stdout", "port": "geojson/1"}},
                "stdout_port": "envelope/1",
            },
        ],
    }
    recipe_file = tmp_path / "osint_gis_link.json"
    recipe_file.write_text(json.dumps(dynamic_recipe), encoding="utf-8")

    run_dir = tmp_path / "run_osint_gis"
    receipt = run_recipe(recipe_file, workspace_root=REPO_ROOT, run_dir=run_dir)
    assert receipt["receipt_id"].startswith("compb:")
    assert [s["harness"] for s in receipt["steps"]] == ["harness-osint", "harness-osint", "harness-geospatial-gis"]
    gis_env = json.loads((run_dir / "gis_audit" / "stdout.json").read_text(encoding="utf-8"))
    assert gis_env["evidence_id"].startswith("ev:")


def test_live_recipes_and_cli_receipt_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    recipes = (
        "cloud_security_kg_chain.json",
        "osint_gis_kg_ontology.json",
        "cluster3_knowledge_fabric.json",
        "re_security_kg_chain.json",
    )
    for idx, recipe_name in enumerate(recipes, start=1):
        run_dir = tmp_path / f"run_{idx}"
        receipt_file = tmp_path / f"receipt_{idx}.json"
        res = runner.invoke(
            compose_cli.cli,
            [
                "run",
                str(REPO_ROOT / "recipes" / recipe_name),
                "--run-dir",
                str(run_dir),
                "--detail",
                "complete",
                "-o",
                str(receipt_file),
            ],
        )
        assert res.exit_code == 0, res.output
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        assert receipt["schema"] == "compose_core.receipt/1"
        assert receipt["receipt_id"].startswith("compb:")
        assert all(step["returncode"] == 0 for step in receipt["steps"])

        insp_res = runner.invoke(compose_cli.cli, ["inspect-receipt", str(receipt_file)])
        assert insp_res.exit_code == 0, insp_res.output
        assert json.loads(insp_res.output)["verified"] is True

        # Verify fused KG triples materialized inside kg_fuse step
        kg_fused = json.loads((run_dir / "kg_fuse" / "stdout.json").read_text(encoding="utf-8"))
        assert kg_fused["facets"]["fused_graph"]["data"]["total_triples"] >= 1

        # Tamper detection check
        if idx == 1:
            tampered = json.loads(json.dumps(receipt))
            tampered["recipe_id"] = "TAMPERED"
            try:
                inspect_receipt(tampered, verify=True)
                raise AssertionError("Expected ComposeFailure on tampered receipt")
            except ComposeFailure as exc:
                assert exc.failure_kind == "integrity"
