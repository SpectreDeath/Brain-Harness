"""Tests for pure-stdlib _tools/kg_core and kg_cli.py including cross-harness OSINT/RE triple fusion."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from kg_core import (
    TargetFailure,
    analyze_recursive_sql_cte,
    export_kg_triples,
    export_mermaid_graph,
    fuse_triple_envelopes,
    generate_idempotent_cypher_plan,
    ingest_triples_file,
    inspect_kg_bundle,
    lint_cypher_query,
    pack_kg_bundle,
    parse_triples_payload,
    render_concept_markdown,
    run_kg_pipeline,
    validate_ontology_spec,
    verify_hierarchy_in_sqlite,
)
from kg_core.io_guard import redact_sensitive_text


def test_cross_harness_triple_ingestion_and_fusion() -> None:
    osint_env = ingest_triples_file(HARNESS_ROOT / "fixtures" / "osint_triples.json")
    re_env = ingest_triples_file(HARNESS_ROOT / "fixtures" / "re_triples.json")

    assert osint_env["facets"]["normalized_triples"]["data"]["inferred_count"] == 1
    assert osint_env["facets"]["normalized_triples"]["data"]["observed_count"] == 3
    assert re_env["facets"]["normalized_triples"]["data"]["source_schema"] == "re_core.kg_triples/1"

    fused = fuse_triple_envelopes([osint_env, re_env], source_label="demo-fusion")
    f_data = fused["facets"]["fused_graph"]["data"]
    assert f_data["total_triples"] == 7
    assert f_data["inferred_count"] == 1
    assert fused["facets"]["communities"]["data"]["community_count"] >= 1

    exported = export_kg_triples(fused)
    assert exported["schema"] == "kg_core.kg_triples/1"
    assert exported["triple_count"] == 7

    mermaid = export_mermaid_graph(fused)
    assert "flowchart LR" in mermaid
    assert "-.->" in mermaid  # inferred edge dashed


def test_bitemporal_clamping_and_as_of_filtering() -> None:
    env = parse_triples_payload([
        {"subject": "A", "predicate": "owns", "object": "B", "valid_from": "2025-01-01", "valid_to": "2026-01-01"},
        {"subject": "A", "predicate": "owns", "object": "C", "valid_from": "2026-05-01", "valid_to": "2026-01-01"},
    ])
    fused = fuse_triple_envelopes([env], as_of="2025-06-01")
    f_data = fused["facets"]["fused_graph"]["data"]
    assert f_data["active_triples"] == 1
    assert fused["facets"]["temporal_audit"]["data"]["clamped_or_flagged"] == 1


def test_gruber_ontology_cycle_and_disjoint_detection() -> None:
    bad_spec = {
        "classes": [
            {"name": "neo4j_A", "subClassOf": "B", "definition": "Short"},
            {"name": "B", "subClassOf": "neo4j_A", "definition": "Valid definition for B"},
        ],
        "relations": [],
    }
    env = validate_ontology_spec(bad_spec)
    val = env["facets"]["gruber_validation"]["data"]
    assert val["valid"] is False
    assert val["error_count"] >= 1
    assert val["criteria"]["coherence"] is False
    assert val["criteria"]["minimal_encoding_bias"] is False


def test_cypher_linter_and_idempotent_etl_plan() -> None:
    bad = lint_cypher_query("MATCH (a)-[*]->(b) MERGE (c:Node {created_at: timestamp()}) RETURN a")
    bad_data = bad["facets"]["cypher_lint"]["data"]
    assert bad_data["valid"] is False
    assert bad_data["error_count"] == 2

    plan = generate_idempotent_cypher_plan([
        {"subject": "S1", "predicate": "rel", "object": "O1", "inferred": True}
    ])
    assert plan["facets"]["cypher_etl_plan"]["data"]["lint_valid"] is True
    assert "UNWIND $batch AS row" in plan["facets"]["cypher_etl_plan"]["data"]["ingest_cypher"]


def test_sql_cte_static_and_sqlite_cycle_safe_execution() -> None:
    unsafe = analyze_recursive_sql_cte("WITH RECURSIVE x AS (SELECT 1 UNION ALL SELECT n+1 FROM x) SELECT * FROM x")
    assert unsafe["facets"]["sql_cte_static_audit"]["data"]["termination_safe"] is False

    cyclic_triples = [
        {"subject": "n1", "predicate": "edge", "object": "n2"},
        {"subject": "n2", "predicate": "edge", "object": "n3"},
        {"subject": "n3", "predicate": "edge", "object": "n1"},
    ]
    res = verify_hierarchy_in_sqlite(cyclic_triples, root_node="n1", max_depth=6)
    exec_data = res["facets"]["sql_cte_execution"]["data"]
    assert exec_data["cycles_blocked"] >= 1
    assert exec_data["row_count"] >= 2


def test_bundle_tamper_detection_and_redaction() -> None:
    env = ingest_triples_file(HARNESS_ROOT / "fixtures" / "osint_triples.json")
    bundle = pack_kg_bundle([env], case_id="tamper-test")
    info = inspect_kg_bundle(bundle, verify=True)
    assert info["envelope_count"] == 1

    bundle["envelopes"][0]["artifact"]["path"] = "tampered.json"
    with pytest.raises(TargetFailure):
        inspect_kg_bundle(bundle, verify=True)

    redacted, hits = redact_sensitive_text("bolt+s://neo4j:supersecret123@db.internal:7687")
    assert "supersecret123" not in redacted
    assert "neo4j_uri_auth" in hits


def test_end_to_end_pipeline_and_cli() -> None:
    report = run_kg_pipeline(HARNESS_ROOT / "fixtures" / "kg_manifest.json")
    assert report["case_id"] == "KG-DEMO-001"
    assert report["ontology_summary"]["valid"] is True
    assert report["cypher_lint_summary"]["valid"] is True
    assert report["sql_cte_static_summary"]["termination_safe"] is True
    assert "KG-DEMO-001" in render_concept_markdown(report)

    cli = HARNESS_ROOT / ".agents" / "skills" / "knowledge-graph-pipeline" / "scripts" / "kg_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "kg_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["case_id"] == "KG-DEMO-001"


def test_export_kg_triples_preserves_bitemporal_bounds() -> None:
    env = parse_triples_payload([
        {"subject": "case:C1", "predicate": "tracks_entity", "object": "person:Alice", "valid_at": "2026-12-08T10:00:00Z"},
        {"subject": "case:C1", "predicate": "has_tag", "object": "demo", "valid_from": "2026-12-09T00:00:00Z", "valid_to": "2026-12-10T00:00:00Z"},
        {"subject": "case:C1", "predicate": "has_status", "object": "open"},
    ])
    fused = fuse_triple_envelopes([env])
    exported = export_kg_triples(fused)
    by_pred = {t["predicate"]: t for t in exported["triples"]}
    assert by_pred["tracks_entity"]["valid_from"] == "2026-12-08T10:00:00Z"
    assert by_pred["has_tag"]["valid_from"] == "2026-12-09T00:00:00Z"
    assert by_pred["has_tag"]["valid_to"] == "2026-12-10T00:00:00Z"
    assert "valid_from" not in by_pred["has_status"]


def test_fusion_independence_and_cypher_preserve_provenances() -> None:
    from kg_core.cypher_etl import generate_idempotent_cypher_plan

    env1 = parse_triples_payload({"schema": "osint_core.kg_triples/1", "triples": [{"subject": "e:1", "predicate": "rel", "object": "e:2", "provenance": "ev:same", "confidence": 0.7}]})
    env2 = parse_triples_payload({"schema": "re_core.kg_triples/1", "triples": [{"subject": "e:1", "predicate": "rel", "object": "e:2", "provenance": "ev:same", "confidence": 0.7}]})
    fused_same = fuse_triple_envelopes([env1, env2])
    t_same = fused_same["facets"]["fused_graph"]["data"]["triples"][0]
    assert t_same["independent_source_count"] == 1

    env3 = parse_triples_payload({"schema": "re_core.kg_triples/1", "triples": [{"subject": "e:1", "predicate": "rel", "object": "e:2", "provenance": "ev:other", "confidence": 0.7}]})
    fused_diff = fuse_triple_envelopes([env1, env3])
    t_diff = fused_diff["facets"]["fused_graph"]["data"]["triples"][0]
    assert t_diff["independent_source_count"] == 2
    assert t_diff["provenances"] == ["ev:other", "ev:same"]

    exported = export_kg_triples(fused_diff)
    assert exported["triples"][0]["provenances"] == ["ev:other", "ev:same"]

    cypher = generate_idempotent_cypher_plan(fused_diff["facets"]["fused_graph"]["data"]["triples"])
    assert "row.provenances" in cypher["facets"]["cypher_etl_plan"]["data"]["ingest_cypher"]
    assert cypher["facets"]["cypher_etl_plan"]["data"]["sample_batch"][0]["provenances"] == ["ev:other", "ev:same"]

    # Same-schema + distinct provenances remain independent (not schema-unioned)
    env_s1 = parse_triples_payload({"schema": "osint_core.kg_triples/1", "triples": [{"subject": "e:1", "predicate": "rel", "object": "e:2", "provenance": "ev:a", "confidence": 0.8}]})
    env_s2 = parse_triples_payload({"schema": "osint_core.kg_triples/1", "triples": [{"subject": "e:1", "predicate": "rel", "object": "e:2", "provenance": "ev:b", "confidence": 0.8}]})
    fused_same_schema = fuse_triple_envelopes([env_s1, env_s2])
    ts_data = fused_same_schema["facets"]["fused_graph"]["data"]
    assert ts_data["triples"][0]["independent_source_count"] == 2
    assert ts_data["corroborated_count"] == 1
    assert ts_data["cross_harness_corroborated_count"] == 0

    # Same provenance across different schemas must NOT count as cross-harness corroborated
    assert fused_same["facets"]["fused_graph"]["data"]["cross_harness_corroborated_count"] == 0
    assert fused_diff["facets"]["fused_graph"]["data"]["cross_harness_corroborated_count"] == 1

    # Export -> re-ingest -> re-fuse preserves provenances list, confidence, opinion, and corroborated_count
    assert exported["corroborated_count"] == 1
    assert exported["triples"][0]["corroborated"] is True
    assert exported["triples"][0]["independent_source_count"] == 2
    reingested = parse_triples_payload(exported)
    re_t = reingested["facets"]["normalized_triples"]["data"]["triples"][0]
    assert re_t["provenances"] == ["ev:other", "ev:same"]
    assert re_t["confidence"] == t_diff["confidence"]
    assert re_t["independent_source_count"] == 2
    assert re_t["corroborated"] is True
    assert "opinion" in re_t
    refused = fuse_triple_envelopes([reingested])
    ref_data = refused["facets"]["fused_graph"]["data"]
    ref_t = ref_data["triples"][0]
    assert ref_t["provenances"] == ["ev:other", "ev:same"]
    assert ref_t["confidence"] == t_diff["confidence"]
    assert ref_t["independent_source_count"] == 2
    assert ref_t["corroborated"] is True
    assert ref_data["corroborated_count"] == 1

    # Spoofed independent_source_count > attributed provenance count must be bounded
    spoof_env = parse_triples_payload({"triples": [{"subject": "x", "predicate": "rel", "object": "y", "provenances": ["ev:only1"], "independent_source_count": 99}]})
    spoof_fused = fuse_triple_envelopes([spoof_env])["facets"]["fused_graph"]["data"]
    assert spoof_fused["triples"][0]["independent_source_count"] == 1
    assert spoof_fused["corroborated_count"] == 0
