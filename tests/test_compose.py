"""Comprehensive tests for `_compose/` linking, routing, port contracts, failure modes & live recipes."""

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
from _compose.io_guard import Budgets, ComposeFailure, assert_confined_path, bounded_read_json, canonical_json, sanitize_path, sha256_hex  # noqa: E402
from _compose.ports import VALID_PORTS, extract_port_payload, ports_compatible, verify_artifact_schema, verify_envelope_checksum  # noqa: E402


def test_catalog_freshness_all_links_and_cli_filters() -> None:
    catalog = build_catalog(REPO_ROOT)
    assert catalog["schema"] == "compose_core.catalog/1"
    assert catalog["harness_count"] == 29
    assert catalog["connection_count"] == 65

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
    assert ("harness-electronics-lab", "harness-knowledge-graph", "kg_triples/1") in edge_tuples
    assert ("harness-electronics-lab", "harness-ontology-spider", "kg_triples/1") in edge_tuples
    assert ("harness-portal-hub", "harness-data-lakehouse", "records/1") in edge_tuples
    assert ("harness-portal-hub", "harness-ml-ops", "records/1") in edge_tuples
    assert ("harness-portal-hub", "harness-stylometry-forensics", "records/1") in edge_tuples
    assert ("harness-stylometry-forensics", "harness-knowledge-graph", "kg_triples/1") in edge_tuples
    assert ("harness-stylometry-forensics", "harness-ontology-spider", "kg_triples/1") in edge_tuples
    assert ("harness-ontology-spider", "harness-portal-hub", "action_proposal/1") in edge_tuples
    assert ("harness-agent-reliability", "harness-self-evolution", "eval_report/1") in edge_tuples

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


def test_routing_port_contracts_and_io_guard(tmp_path: Path) -> None:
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

    # Empty / stopword-only routing query must fail cleanly
    for bad_query in ("", "and the for with"):
        try:
            route_task(bad_query, catalog)
            raise AssertionError(f"Expected ComposeFailure for query {bad_query!r}")
        except ComposeFailure as exc:
            assert exc.failure_kind == "selection"

    # Port compatibility rejects unknown ports and un-extracted pipeline_report -> typed consumer ports
    assert ports_compatible("pipeline_report/1", "sarif/2.1.0", has_extract=True) is False
    assert ports_compatible("unknown/1", "json/any") is False
    assert ports_compatible("sarif/2.1.0", "json/any") is True

    # Port validators (positive & negative) for all 11 supported schemas
    assert VALID_PORTS == {"kg_triples/1", "bundle/2", "envelope/1", "sarif/2.1.0", "geojson/1", "records/1", "action_proposal/1", "eval_report/1", "mcp_gateway/1", "pipeline_report/1", "json/any"}
    assert verify_artifact_schema({"schema": "x.kg_triples/1", "triples": [{"subject": "a"}]}, "kg_triples/1")["triple_count"] == 1
    assert verify_artifact_schema({"bundle_id": "case:abc", "entries": []}, "bundle/2", deep_verify=False)["bundle_id"] == "case:abc"
    assert verify_artifact_schema({"evidence_id": "ev:123", "facets": {}}, "envelope/1", deep_verify=False)["evidence_id"] == "ev:123"
    assert verify_artifact_schema({"version": "2.1.0", "runs": [{"results": [{"ruleId": "R1"}]}]}, "sarif/2.1.0")["sarif_result_count"] == 1
    assert verify_artifact_schema({"type": "FeatureCollection", "features": [{"type": "Feature"}]}, "geojson/1")["feature_count"] == 1
    assert verify_artifact_schema({"schema": "portal_core.records/1", "records": [{"id": 1}]}, "records/1")["record_count"] == 1
    assert verify_artifact_schema({"schema": "ont_core.action_proposal/1", "action_id": "flag_failed_payment", "caller": "ont"}, "action_proposal/1")["action_id"] == "flag_failed_payment"
    assert verify_artifact_schema({"schema": "rel_core.eval_report/1", "candidates": [{"candidate_id": "c1"}]}, "eval_report/1")["candidate_count"] == 1
    assert verify_artifact_schema(
        {
            "schema": "portal_core.mcp_gateway/1",
            "connection_ref": "conn:kuku-remote",
            "transport": "streamable_http",
            "read_only": True,
            "status": "unreachable",
            "bounds": {"timeout_s": 5.0, "max_bytes": 1048576, "max_tools": 64},
            "tools": [],
        },
        "mcp_gateway/1",
    )["connection_ref"] == "conn:kuku-remote"
    assert verify_artifact_schema({"schema": "demo_core.pipeline_report/1", "bundle_id": "demob:1"}, "pipeline_report/1")["bundle_id"] == "demob:1"
    assert verify_artifact_schema([1, 2, 3], "json/any")["port"] == "json/any"

    negative_cases = [
        ({"schema": "wrong/1", "triples": "not-list"}, "kg_triples/1", "malformed"),
        ({"bundle_id": 123, "envelopes": []}, "bundle/2", "malformed"),
        ({"evidence_id": "bad", "facets": {}}, "envelope/1", "malformed"),
        ({"wrong": True}, "sarif/2.1.0", "malformed"),
        ({"type": "Point"}, "geojson/1", "malformed"),
        ({"schema": "portal_core.records/1", "records": "not-list"}, "records/1", "malformed"),
        ({"schema": "ont_core.action_proposal/1", "caller": "ont"}, "action_proposal/1", "malformed"),
        ({"schema": "rel_core.eval_report/1", "candidates": []}, "eval_report/1", "malformed"),
        ({"schema": "portal_core.mcp_gateway/1", "connection_ref": "bad", "transport": "stdio", "read_only": True, "status": "ok", "bounds": {"timeout_s": 1, "max_bytes": 10, "max_tools": 1}}, "mcp_gateway/1", "malformed"),
        ({"schema": "portal_core.mcp_gateway/1", "connection_ref": "conn:x", "transport": "stdio", "read_only": True, "status": "ok", "bounds": {"timeout_s": 1, "max_bytes": 10, "max_tools": 1}, "tools": ["a", "b"]}, "mcp_gateway/1", "malformed"),
        ({"schema": "not_a_report"}, "pipeline_report/1", "malformed"),
        ("scalar-string", "json/any", "malformed"),
        ({}, "bogus_port/9", "unsupported"),
    ]
    for bad_payload, port_name, expected_kind in negative_cases:
        try:
            verify_artifact_schema(bad_payload, port_name)
            raise AssertionError(f"Expected ComposeFailure for {port_name}")
        except ComposeFailure as exc:
            assert exc.failure_kind == expected_kind

    # Tampered/unverified port payloads must fail closed under default deep_verify=True
    for fail_payload, fail_port, fail_kind in (
        ({"triples": [{"subject": "a"}]}, "kg_triples/1", "malformed"),
        ({"schema": "x.kg_triples/1", "triples": ["not-a-dict"]}, "kg_triples/1", "malformed"),
        ({"bundle_id": "osintb:fake", "envelopes": [{"tampered": True}]}, "bundle/2", "integrity"),
        ({"evidence_id": "ev:TAMPERED", "facets": {}}, "envelope/1", "malformed"),
        ({"case_id": None, "bundle": None}, "pipeline_report/1", "malformed"),
    ):
        try:
            verify_artifact_schema(fail_payload, fail_port, deep_verify=True)
            raise AssertionError(f"Expected deep_verify=True failure for {fail_port}")
        except ComposeFailure as exc:
            assert exc.failure_kind == fail_kind

    nested = {"facets": {"fused_graph": {"data": {"total_triples": 4}}}}
    assert extract_port_payload(nested, "facets.fused_graph.data.total_triples") == 4
    try:
        extract_port_payload(nested, "facets.missing")
        raise AssertionError("Expected ComposeFailure on missing key")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"

    # io_guard helpers & boundary failures
    assert sanitize_path("ev:abc123") == "ev:abc123"
    assert sanitize_path("compb:def456") == "compb:def456"
    try:
        bounded_read_json(tmp_path / "does_not_exist.json", 1024)
        raise AssertionError("Expected access failure")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"

    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{broken", encoding="utf-8")
    try:
        bounded_read_json(bad_json, 1024)
        raise AssertionError("Expected malformed failure")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"

    big_json = tmp_path / "big.json"
    big_json.write_text("[]" + (" " * 64), encoding="utf-8")
    try:
        bounded_read_json(big_json, 10)
        raise AssertionError("Expected truncated failure")
    except ComposeFailure as exc:
        assert exc.failure_kind == "truncated"


def test_cross_harness_static_type_safety_and_validation_edges() -> None:
    catalog = build_catalog(REPO_ROOT)

    for bad_path in (Path("../escape"), REPO_ROOT / "Brain Harness" / "out"):
        try:
            assert_confined_path(bad_path)
            raise AssertionError(f"Expected confinement failure for {bad_path}")
        except ComposeFailure as exc:
            assert exc.failure_kind == "access"

    # Cross-harness typed consumer checks EVEN WITHOUT an explicit 'inputs' block
    miswired_cross_recipes = [
        (
            {"id": "geo", "harness": "harness-geospatial-gis", "args": [], "stdout_port": "geojson/1"},
            {"id": "sec", "harness": "harness-security-forensics", "args": ["ingest-sarif", "${steps.geo.outputs.stdout}"]},
        ),
        (
            {"id": "k8s", "harness": "harness-cloud-k8s", "args": [], "stdout_port": "sarif/2.1.0"},
            {"id": "kg", "harness": "harness-knowledge-graph", "args": ["fuse", "${steps.k8s.outputs.stdout}"]},
        ),
        (
            {"id": "k8s", "harness": "harness-cloud-k8s", "args": [], "stdout_port": "pipeline_report/1"},
            {"id": "ont", "harness": "harness-ontology-spider", "args": ["query-dialog", "${steps.k8s.outputs.stdout}"]},
        ),
    ]
    for up_step, down_step in miswired_cross_recipes:
        try:
            validate_recipe({"schema": "compose_core.recipe/1", "steps": [up_step, down_step]}, catalog)
            raise AssertionError(f"Expected static port conflict between {up_step['id']} and {down_step['id']}")
        except ComposeFailure as exc:
            assert exc.failure_kind == "conflict"

    malformed_recipes = [
        ({"schema": "wrong/1", "steps": []}, "malformed"),
        ({"schema": "compose_core.recipe/1", "steps": []}, "selection"),
        ({"schema": "compose_core.recipe/1", "steps": [{"id": "../../escape", "harness": "harness-cloud-k8s"}]}, "access"),
        ({"schema": "compose_core.recipe/1", "steps": [{"id": "s1", "harness": "harness-electronics-lab", "stdout_port": "sarif/2.1.0"}]}, "conflict"),
        ({"schema": "compose_core.recipe/1", "steps": [{"id": "s1"}]}, "malformed"),
        ({"schema": "compose_core.recipe/1", "steps": [{"id": "s1", "harness": "harness-nonexistent"}]}, "selection"),
        (
            {
                "schema": "compose_core.recipe/1",
                "steps": [
                    {"id": "dup", "harness": "harness-cloud-k8s", "args": []},
                    {"id": "dup", "harness": "harness-cloud-k8s", "args": []},
                ],
            },
            "conflict",
        ),
        ({"schema": "compose_core.recipe/1", "steps": [{"id": "s1", "harness": "harness-cloud-k8s", "args": "not-list"}]}, "malformed"),
        ({"schema": "compose_core.recipe/1", "steps": [{"id": "s1", "harness": "harness-cloud-k8s", "inputs": []}]}, "malformed"),
        (
            {"schema": "compose_core.recipe/1", "steps": [{"id": "self", "harness": "harness-cloud-k8s", "args": ["${steps.self.outputs.stdout}"]}]},
            "conflict",
        ),
        (
            {"schema": "compose_core.recipe/1", "steps": [{"id": "s1", "harness": "harness-cloud-k8s", "args": ["${steps.ghost.outputs.stdout}"]}]},
            "selection",
        ),
        (
            {
                "schema": "compose_core.recipe/1",
                "steps": [
                    {"id": "s1", "harness": "harness-cloud-k8s", "args": [], "stdout_port": "pipeline_report/1"},
                    {"id": "s2", "harness": "harness-cloud-k8s", "args": ["${steps.s1.outputs.missing_key}"]},
                ],
            },
            "selection",
        ),
        (
            {
                "schema": "compose_core.recipe/1",
                "steps": [{"id": "s1", "harness": "harness-cloud-k8s", "inputs": {"bad": {"from": "no_dot"}}}],
            },
            "malformed",
        ),
        (
            {
                "schema": "compose_core.recipe/1",
                "steps": [{"id": "s1", "harness": "harness-cloud-k8s", "inputs": {"bad": {"from": "ghost.stdout", "port": "json/any"}}}],
            },
            "selection",
        ),
        (
            {
                "schema": "compose_core.recipe/1",
                "steps": [
                    {"id": "a", "harness": "harness-cloud-k8s", "args": ["${steps.b.outputs.stdout}"], "stdout_port": "sarif/2.1.0"},
                    {"id": "b", "harness": "harness-security-forensics", "args": ["${steps.a.outputs.stdout}"], "stdout_port": "envelope/1"},
                ],
            },
            "conflict",
        ),
    ]
    for bad_recipe, expected_kind in malformed_recipes:
        try:
            validate_recipe(bad_recipe, catalog)
            raise AssertionError(f"Expected {expected_kind} for {bad_recipe}")
        except ComposeFailure as exc:
            assert exc.failure_kind == expected_kind

    # Budgets(max_steps=1) rejects multi-step recipe
    try:
        run_recipe(
            REPO_ROOT / "recipes" / "cloud_security_kg_chain.json",
            workspace_root=REPO_ROOT,
            budgets=Budgets(max_steps=1),
        )
        raise AssertionError("Expected truncated failure on max_steps=1")
    except ComposeFailure as exc:
        assert exc.failure_kind == "truncated"

    # Dry-run topological invariant check
    runner = CliRunner()
    dry = runner.invoke(compose_cli.cli, ["run", str(REPO_ROOT / "recipes" / "cloud_security_kg_chain.json"), "--dry-run"])
    assert dry.exit_code == 0, dry.output
    order = json.loads(dry.output)["plan"]["execution_order"]
    assert set(order) == {"k8s_audit", "k8s_sarif", "sec_ingest_k8s", "sec_k8s_kg", "sec_pipeline", "kg_fuse"}
    assert order.index("k8s_audit") < order.index("k8s_sarif") < order.index("sec_ingest_k8s") < order.index("sec_k8s_kg") < order.index("kg_fuse")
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


def test_all_remaining_10_harnesses_and_bidirectional_ont_kg_live_link(tmp_path: Path) -> None:
    """Execute the remaining 10 harnesses + bidirectional ont <-> kg round-trip via dag_runner."""
    producer_specs = [
        ("rel", "harness-agent-reliability", "fixtures/rel_manifest.json"),
        ("arch", "harness-arch-modernizer", "fixtures/arch_manifest.json"),
        ("ctx", "harness-context-economizer", "fixtures/ctx_manifest.json"),
        ("kpd", "harness-kernel-plugin-dev", "fixtures/kpd_manifest.json"),
        ("lit", "harness-literature-media-forge", "fixtures/lit_manifest.json"),
        ("mem", "harness-memory-graph", "fixtures/mem_manifest.json"),
        ("mind", "harness-mind-artifact-miner", "fixtures/mind_manifest.json"),
        ("gov", "harness-runtime-governor", "fixtures/gov_manifest.json"),
        ("evo", "harness-self-evolution", "fixtures/evo_manifest.json"),
        ("swarm", "harness-swarm-orchestrator", "fixtures/swarm_manifest.json"),
        ("ont_seed", "harness-ontology-spider", "fixtures/ont_manifest.json"),
    ]
    steps: list[dict[str, object]] = [
        {
            "id": sid,
            "harness": hname,
            "args": ["run-pipeline", manifest, "--detail", "complete"],
            "stdout_port": "pipeline_report/1",
            "extract": {"kg_triples": {"path": "kg_triples", "port": "kg_triples/1"}},
        }
        for sid, hname, manifest in producer_specs
    ]
    fuse_args = ["fuse", *[f"${{steps.{sid}.outputs.kg_triples}}" for sid, _, _ in producer_specs]]
    steps.append({
        "id": "kg_fuse",
        "harness": "harness-knowledge-graph",
        "args": fuse_args,
        "inputs": {sid: {"from": f"{sid}.kg_triples", "port": "kg_triples/1"} for sid, _, _ in producer_specs},
        "stdout_port": "envelope/1",
    })
    steps.append({
        "id": "kg_export",
        "harness": "harness-knowledge-graph",
        "args": ["export-triples", "${steps.kg_fuse.outputs.stdout}"],
        "inputs": {"fused": {"from": "kg_fuse.stdout", "port": "envelope/1"}},
        "stdout_port": "kg_triples/1",
    })
    steps.append({
        "id": "ont_reason",
        "harness": "harness-ontology-spider",
        "args": ["query-dialog", "${steps.kg_export.outputs.stdout}"],
        "inputs": {"facts": {"from": "kg_export.stdout", "port": "kg_triples/1"}},
        "stdout_port": "envelope/1",
    })

    recipe_file = tmp_path / "all_remaining_recipe.json"
    recipe_file.write_text(
        json.dumps({"schema": "compose_core.recipe/1", "recipe_id": "all_remaining_and_ont_kg_roundtrip", "steps": steps}),
        encoding="utf-8",
    )

    run_dir = tmp_path / "run_all_remaining"
    receipt = run_recipe(recipe_file, workspace_root=REPO_ROOT, run_dir=run_dir)
    assert receipt["receipt_id"].startswith("compb:")
    assert receipt["step_count"] == 14
    assert all(step["returncode"] == 0 for step in receipt["steps"])
    assert inspect_receipt(receipt, verify=True)["verified"] is True

    kg_fused = json.loads((run_dir / "kg_fuse" / "stdout.json").read_text(encoding="utf-8"))
    fused_data = kg_fused["facets"]["fused_graph"]["data"]
    assert fused_data["total_triples"] >= 20
    assert "ont_core.kg_triples/1" in kg_fused["source_provenance"]["source_schemas"]

    ont_out = json.loads((run_dir / "ont_reason" / "stdout.json").read_text(encoding="utf-8"))
    assert ont_out["evidence_id"].startswith("ev:")


def test_runtime_failure_modes_and_cli_surface(tmp_path: Path) -> None:
    runner = CliRunner()

    # Non-zero subprocess exit raises ComposeFailure("io") directly and exits 2 in CLI
    bad_exit_recipe = tmp_path / "bad_exit.json"
    bad_exit_recipe.write_text(
        json.dumps({
            "schema": "compose_core.recipe/1",
            "recipe_id": "bad_exit",
            "steps": [{"id": "fail", "harness": "harness-cloud-k8s", "args": ["audit-manifests", "fixtures/does_not_exist.yaml"]}],
        }),
        encoding="utf-8",
    )
    try:
        run_recipe(bad_exit_recipe, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_fail")
        raise AssertionError("Expected ComposeFailure('io') on non-zero child exit")
    except ComposeFailure as exc:
        assert exc.failure_kind == "io"

    cli_fail = runner.invoke(compose_cli.cli, ["run", str(bad_exit_recipe), "--run-dir", str(tmp_path / "r_cli_fail")])
    assert cli_fail.exit_code == 2
    assert "invalid" in cli_fail.output.lower() or "io" in cli_fail.output.lower()

    # Runtime stdout_port mismatch (expects sarif/2.1.0, receives pipeline_report/1)
    bad_port_recipe = tmp_path / "bad_port.json"
    bad_port_recipe.write_text(
        json.dumps({
            "schema": "compose_core.recipe/1",
            "recipe_id": "bad_port",
            "steps": [
                {
                    "id": "mismatch",
                    "harness": "harness-cloud-k8s",
                    "args": ["run-pipeline", "fixtures/k8s_manifest.json", "--detail", "complete"],
                    "stdout_port": "sarif/2.1.0",
                }
            ],
        }),
        encoding="utf-8",
    )
    try:
        run_recipe(bad_port_recipe, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_port")
        raise AssertionError("Expected ComposeFailure('malformed') on runtime port mismatch")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"

    # Runtime missing extract dot-path
    bad_ext_recipe = tmp_path / "bad_ext.json"
    bad_ext_recipe.write_text(
        json.dumps({
            "schema": "compose_core.recipe/1",
            "recipe_id": "bad_ext",
            "steps": [
                {
                    "id": "ext",
                    "harness": "harness-cloud-k8s",
                    "args": ["run-pipeline", "fixtures/k8s_manifest.json", "--detail", "complete"],
                    "stdout_port": "pipeline_report/1",
                    "extract": {"missing": {"path": "does.not.exist", "port": "json/any"}},
                }
            ],
        }),
        encoding="utf-8",
    )
    try:
        run_recipe(bad_ext_recipe, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_ext")
        raise AssertionError("Expected ComposeFailure('malformed') on missing extract key")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"

    # Full CLI surface: build-catalog, route, validate-recipe, run --detail summary, tampered inspect-receipt
    cat_out = tmp_path / "cat.json"
    assert runner.invoke(compose_cli.cli, ["build-catalog", "-o", str(cat_out)]).exit_code == 0
    assert json.loads(cat_out.read_text(encoding="utf-8"))["harness_count"] == 29

    route_res = runner.invoke(compose_cli.cli, ["route", "audit kubernetes rbac", "--top", "2"])
    assert route_res.exit_code == 0
    assert json.loads(route_res.output)["match_count"] == 2

    val_res = runner.invoke(compose_cli.cli, ["validate-recipe", str(REPO_ROOT / "recipes" / "re_security_kg_chain.json")])
    assert val_res.exit_code == 0
    assert json.loads(val_res.output)["valid"] is True

    sum_receipt = tmp_path / "sum_receipt.json"
    sum_res = runner.invoke(
        compose_cli.cli,
        ["run", str(REPO_ROOT / "recipes" / "re_security_kg_chain.json"), "--run-dir", str(tmp_path / "r_sum"), "--detail", "summary", "-o", str(sum_receipt)],
    )
    assert sum_res.exit_code == 0, sum_res.output
    assert json.loads(sum_res.output)["verified"] is True
    assert runner.invoke(compose_cli.cli, ["inspect-receipt", str(sum_receipt), "--run-dir", str(tmp_path / "r_sum")]).exit_code == 0

    tampered_file = tmp_path / "tampered_receipt.json"
    tampered_file.write_text(json.dumps({"schema": "compose_core.receipt/1", "receipt_id": "compb:bad"}), encoding="utf-8")
    tamper_cli = runner.invoke(compose_cli.cli, ["inspect-receipt", str(tampered_file)])
    assert tamper_cli.exit_code == 2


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

        insp_res = runner.invoke(compose_cli.cli, ["inspect-receipt", str(receipt_file), "--run-dir", str(run_dir)])
        assert insp_res.exit_code == 0, insp_res.output
        insp_data = json.loads(insp_res.output)
        assert insp_data["verification_scope"] == "full_artifacts"

        # Fail closed when step artifacts are absent and --allow-receipt-only is omitted
        fail_res = runner.invoke(compose_cli.cli, ["inspect-receipt", str(receipt_file)])
        assert fail_res.exit_code != 0
        assert json.loads(insp_res.output)["verified"] is True

        # Verify fused KG triples materialized inside kg_fuse step
        kg_fused = json.loads((run_dir / "kg_fuse" / "stdout.json").read_text(encoding="utf-8"))
        assert kg_fused["facets"]["fused_graph"]["data"]["total_triples"] >= 1

        # Tamper detection check (both receipt body and on-disk step artifact)
        if idx == 1:
            tampered = json.loads(json.dumps(receipt))
            tampered["recipe_id"] = "TAMPERED"
            try:
                inspect_receipt(tampered, verify=True)
                raise AssertionError("Expected ComposeFailure on tampered receipt")
            except ComposeFailure as exc:
                assert exc.failure_kind == "integrity"
            (run_dir / "kg_fuse" / "stdout.json").write_text('{"tampered": true}\n', encoding="utf-8")
            art_tamper_cli = runner.invoke(compose_cli.cli, ["inspect-receipt", str(receipt_file), "--run-dir", str(run_dir)])
            assert art_tamper_cli.exit_code == 2


def test_deep_cryptographic_port_verification_stops_tampering(tmp_path: Path) -> None:
    core_env = {
        "schema": "demo_core.envelope/1",
        "artifact": {"path": "sample.json", "detected_kind": "demo", "sha256": "abc"},
        "facets": {"f": {"state": "available", "data": {"ok": True}}},
        "signatures": [],
        "limitations": [],
        "provider": "demo_core",
        "source_provenance": {"source_mode": "static_analysis", "fetched_at_utc": "2026-12-06T00:00:00Z"},
    }
    valid_env = {**core_env, "evidence_id": "ev:" + sha256_hex(canonical_json(core_env))}
    verify_envelope_checksum(valid_env)
    assert verify_artifact_schema(valid_env, "envelope/1")["evidence_id"] == valid_env["evidence_id"]

    tampered_env = {**valid_env, "provider": "tampered_core"}
    try:
        verify_artifact_schema(tampered_env, "envelope/1")
        raise AssertionError("Expected ComposeFailure('integrity') for tampered envelope/1")
    except ComposeFailure as exc:
        assert exc.failure_kind == "integrity"

    bundle_body = {"schema": "demo_core.bundle/2", "case_id": "C1", "envelopes": [valid_env]}
    valid_bundle = {**bundle_body, "bundle_id": "demob:" + sha256_hex(canonical_json(bundle_body))}
    assert verify_artifact_schema(valid_bundle, "bundle/2")["bundle_id"] == valid_bundle["bundle_id"]

    tampered_bundle = {**valid_bundle, "case_id": "TAMPERED"}
    try:
        verify_artifact_schema(tampered_bundle, "bundle/2")
        raise AssertionError("Expected ComposeFailure('integrity') for tampered bundle/2")
    except ComposeFailure as exc:
        assert exc.failure_kind == "integrity"

    # Tampered envelope stops mid-chain inside run_recipe before downstream runs
    catalog = build_catalog(REPO_ROOT)
    recipe_file = tmp_path / "tamper_hop.json"
    recipe_file.write_text(
        json.dumps({
            "schema": "compose_core.recipe/1",
            "recipe_id": "tamper_hop",
            "steps": [
                {"id": "s1", "harness": "harness-cloud-k8s", "args": [], "stdout_port": "envelope/1"},
                {"id": "s2", "harness": "harness-cloud-k8s", "args": ["${steps.s1.outputs.stdout}"], "stdout_port": "envelope/1"},
            ],
        }),
        encoding="utf-8",
    )
    executed: list[str] = []

    def _tampered_exec(cli: Path, args: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        del cli, args, cwd, env, timeout
        executed.append("called")
        return 0, json.dumps(tampered_env), ""

    try:
        run_recipe(recipe_file, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_tamper", catalog=catalog, executor=_tampered_exec)
        raise AssertionError("Expected mid-chain integrity stop")
    except ComposeFailure as exc:
        assert exc.failure_kind == "integrity"
    assert len(executed) == 1


def test_convention_discovery_without_contracts_file(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    for hname, core, cli_name, manifest_name in (
        ("harness-alpha-synth", "alpha_core", "alpha_cli.py", "alpha_manifest.json"),
        ("harness-knowledge-graph", "kg_core", "kg_cli.py", "kg_manifest.json"),
    ):
        hdir = ws / hname
        (hdir / "_tools" / core).mkdir(parents=True)
        cli = hdir / ".agents" / "skills" / "main-skill" / "scripts" / cli_name
        cli.parent.mkdir(parents=True)
        cli.write_text("# cli stub\n", encoding="utf-8")
        man = hdir / "fixtures" / manifest_name
        man.parent.mkdir(parents=True)
        man.write_text("{}\n", encoding="utf-8")
        (hdir / "dock.yaml").write_text(f"name: {hname}\ndescription: Synthetic\ntools:\n- main-skill\n", encoding="utf-8")
        (hdir / "README.md").write_text("# Synth\n\n## Mission\n\nSynthetic test harness.\n", encoding="utf-8")

    # Pass an override giving harness-knowledge-graph typed consumes while harness-alpha-synth has NO override
    overrides = tmp_path / "overrides.json"
    overrides.write_text(json.dumps({"harness-knowledge-graph": {"consumes": ["kg_triples/1"]}}), encoding="utf-8")

    cat = build_catalog(ws, contracts_path=overrides)
    assert cat["harness_count"] == 2
    alpha = next(h for h in cat["harnesses"] if h["harness"] == "harness-alpha-synth")
    assert alpha["core_package"] == "alpha_core"
    assert alpha["cli"].endswith("alpha_cli.py")
    assert alpha["default_manifest"] == "fixtures/alpha_manifest.json"
    assert {"from": "harness-alpha-synth", "to": "harness-knowledge-graph", "port": "kg_triples/1"} in cat["connections"]


def test_injected_executor_fast_error_paths(tmp_path: Path) -> None:
    catalog = build_catalog(REPO_ROOT)
    recipe_file = tmp_path / "simple.json"
    recipe_file.write_text(
        json.dumps({
            "schema": "compose_core.recipe/1",
            "recipe_id": "fast_err",
            "steps": [{"id": "s1", "harness": "harness-cloud-k8s", "args": [], "stdout_port": "json/any"}],
        }),
        encoding="utf-8",
    )

    def _non_json_exec(cli: Path, args: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        del cli, args, cwd, env, timeout
        return 0, "NOT_JSON{{{", ""

    try:
        run_recipe(recipe_file, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_nonjson", catalog=catalog, executor=_non_json_exec)
        raise AssertionError("Expected malformed failure for non-JSON child stdout")
    except ComposeFailure as exc:
        assert exc.failure_kind == "malformed"

    def _timeout_exec(cli: Path, args: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        del cli, args, cwd, env, timeout
        raise ComposeFailure("io", "Simulated timeout", operation="run_recipe")

    try:
        run_recipe(recipe_file, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_timeout", catalog=catalog, executor=_timeout_exec)
        raise AssertionError("Expected io failure for timeout")
    except ComposeFailure as exc:
        assert exc.failure_kind == "io"


def test_compose_env_scrubbing_tempfile_hooks_and_external_call_trace(tmp_path: Path) -> None:
    from _compose.call_trace import ComposeCallTrace
    from _compose.shell_env import filter_env, run_lifecycle_hooks

    # 1. Environment scrubbing drops *KEY*, *SECRET*, *TOKEN* when ignore_default_excludes=False
    scrubbed = filter_env(
        {"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-secret", "MY_TOKEN": "tok", "SAFE_FLAG": "1"},
        {"inherit": "all", "ignore_default_excludes": False, "set": {"COMPOSE_MODE": "strict"}},
    )
    assert "OPENAI_API_KEY" not in scrubbed
    assert "MY_TOKEN" not in scrubbed
    assert scrubbed["SAFE_FLAG"] == "1"
    assert scrubbed["COMPOSE_MODE"] == "strict"

    # 2. Self-declared hook source without trusted_origin is refused, and repo-origin hooks are refused
    try:
        run_lifecycle_hooks("pre_step", {"step_id": "s1"}, {"source": "user_config", "pre_step": ["echo hi"]}, blocking=True)
        raise AssertionError("Expected policy rejection when trusted_origin is omitted")
    except ComposeFailure as exc:
        assert exc.failure_kind == "selection"

    try:
        run_lifecycle_hooks("pre_step", {"step_id": "s1"}, {"pre_step": ["echo hi"]}, blocking=True, trusted_origin="repo")
        raise AssertionError("Expected policy rejection for repo-origin hooks")
    except ComposeFailure as exc:
        assert exc.failure_kind == "selection"

    catalog = build_catalog(REPO_ROOT)
    recipe_file = tmp_path / "hooked.json"
    recipe_file.write_text(
        json.dumps({
            "schema": "compose_core.recipe/1",
            "recipe_id": "hooked_recipe",
            "steps": [{"id": "s1", "harness": "harness-cloud-k8s", "args": [], "stdout_port": "json/any"}],
        }),
        encoding="utf-8",
    )
    seen_envs: list[dict[str, str]] = []

    def _ok_exec(cli: Path, args: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str, str]:
        del cli, args, cwd, timeout
        seen_envs.append(env)
        return 0, json.dumps({"status": "ok"}), ""

    # Trace dir nested inside work_dir must be refused
    work_dir = tmp_path / "run_work"
    bad_trace = work_dir / "nested_trace"
    try:
        run_recipe(
            recipe_file,
            workspace_root=REPO_ROOT,
            run_dir=work_dir,
            catalog=catalog,
            executor=_ok_exec,
            trace_dir=bad_trace,
        )
        raise AssertionError("Expected policy failure for trace inside work_dir")
    except ComposeFailure as exc:
        assert exc.failure_kind == "selection"

    # External trace dir + env scrubbing succeed cleanly
    ext_trace = tmp_path / "ext_trace"
    receipt = run_recipe(
        recipe_file,
        workspace_root=REPO_ROOT,
        run_dir=work_dir,
        catalog=catalog,
        executor=_ok_exec,
        env_policy={"inherit": "core", "ignore_default_excludes": False, "set": {"TEST_SANDBOX": "yes"}},
        hooks_config={"pre_step": [f'{sys.executable} -c "import sys; sys.exit(0)"']},
        hooks_trusted_origin="user_config",
        trace_dir=ext_trace,
    )
    assert receipt["step_count"] == 1
    assert seen_envs and seen_envs[0].get("TEST_SANDBOX") == "yes"
    assert (ext_trace / "blobs.jsonl").is_file()
    assert (ext_trace / "requests.jsonl").is_file()
    assert ComposeCallTrace(ext_trace, work_dir=work_dir).dir == ext_trace.resolve()

    # Blocking hook non-zero exit halts execution before step runs
    try:
        run_recipe(
            recipe_file,
            workspace_root=REPO_ROOT,
            run_dir=tmp_path / "run_blocked",
            catalog=catalog,
            executor=_ok_exec,
            hooks_config={
                "pre_step": [f'{sys.executable} -c "import sys; sys.stderr.write(\'denied_by_hook\'); sys.exit(2)"'],
            },
            hooks_trusted_origin="user_config",
        )
        raise AssertionError("Expected blocking hook refusal")
    except ComposeFailure as exc:
        assert exc.failure_kind == "selection"
        assert "denied_by_hook" in str(exc)
