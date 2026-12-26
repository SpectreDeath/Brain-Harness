"""Integration tests for Trend2 #4 Item 2: bi-temporal KG seam, backward compatibility, fixture, and recipe."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
KG_TOOLS = REPO_ROOT / "harness-knowledge-graph" / "_tools"
for p in (str(REPO_ROOT), str(KG_TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from _compose.bitemporal_synth import make_bitemporal_manifest  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import inspect_receipt, run_recipe, validate_recipe  # noqa: E402
from kg_core.bitemporal import evaluate_bitemporal_manifest, run_bitemporal_manifest  # noqa: E402
from kg_core.envelope import make_envelope, make_facet  # noqa: E402
from kg_core.graph_fusion import fuse_triple_envelopes  # noqa: E402
from kg_core.kg_bundle import export_kg_triples, inspect_kg_bundle  # noqa: E402

FIXTURE_PATH = REPO_ROOT / "harness-knowledge-graph" / "fixtures" / "bitemporal_manifest.json"
RECIPE_PATH = REPO_ROOT / "recipes" / "bitemporal_kg_chain.json"


def test_checked_in_fixture_matches_generator():
    assert FIXTURE_PATH.is_file()
    assert json.loads(FIXTURE_PATH.read_text(encoding="utf-8")) == make_bitemporal_manifest()


def test_fixture_scenarios_a_through_d_and_corroboration_interplay():
    facet = evaluate_bitemporal_manifest(make_bitemporal_manifest())
    assert facet["absence_claimable"] is False
    assert facet["edge_count"] == 4
    assert facet["conflict_count"] == 0  # resolved after gated invalidation

    q = facet["as_of_results"]
    # (a) valid 2020-2023, learned 2024
    assert [e["edge_id"] for e in q["a_valid_2021"]["active_edges"]] == ["edge-a1"]
    assert q["a_known_2021"]["active_edges"] == []
    assert [e["edge_id"] for e in q["a_known_2025"]["active_edges"]] == ["edge-a1"]
    assert [e["edge_id"] for e in q["a_valid_2025"]["historical_edges"]] == ["edge-a1"]

    # (b) / (d) coexistence conflict until gated invalidation
    assert len(q["b_conflict_coexists"]["active_edges"]) == 2
    assert q["b_conflict_coexists"]["conflict_count"] == 1
    assert [e["edge_id"] for e in q["b_known_before_inv"]["active_edges"]] == ["edge-b1", "edge-b2"]
    assert [e["edge_id"] for e in q["b_known_after_inv"]["active_edges"]] == ["edge-b2"]
    assert [e["edge_id"] for e in q["b_known_after_inv"]["historical_edges"]] == ["edge-b1"]
    assert q["b_known_after_inv"]["historical_edges"][0]["label_contradicts_interval"] is True

    # (c) unknown valid_at kept unknown on valid axis (never dated by created_at)
    assert q["c_valid_unknown"]["active_edges"] == []
    assert [e["edge_id"] for e in q["c_valid_unknown"]["unknown_edges"]] == ["edge-c1"]
    assert q["c_valid_unknown"]["unknown_edges"][0]["provenance_status"] == "partial"

    # Corroboration excludes superseded edge-b1
    cc = facet["corroboration_checks"]["subject_2_active_support"]
    assert cc["eligible_edge_ids"] == ["edge-b2"]
    assert cc["excluded_expired_count"] == 1


def test_manifest_runner_bundle_and_backward_compat_fusion():
    report = run_bitemporal_manifest(FIXTURE_PATH)
    assert report["schema"] == "kg_core.bitemporal_pipeline_report/1"
    assert report["absence_claimable"] is False
    assert report["kg_triples"]["triple_count"] == 4
    inspected = inspect_kg_bundle(report["bundle"])
    assert inspected["schema"] == "kg_core.bundle/2"
    assert inspected["envelope_count"] == 1

    # Fusion + export_kg_triples preserves bi-temporal fields verbatim
    bt_env = make_envelope(
        target_path="<bt>",
        detected_kind="triples",
        facets={"normalized_triples": make_facet("normalized_triples", {"source_schema": "bitemporal", "triples": report["kg_triples"]["triples"]})},
        source_mode="offline_capture",
        sha256="0" * 64,
    )
    fused = fuse_triple_envelopes([bt_env])
    exported = export_kg_triples(fused)
    by_id = {t["edge_id"]: t for t in exported["triples"]}
    assert by_id["edge-a1"]["derived_status_valid"] == "ended"
    assert by_id["edge-a1"]["derived_status_known"] == "active"
    assert by_id["edge-b1"]["invalidation_reason"] == "contradiction_resolved"
    assert by_id["edge-c1"]["valid_at"] == "unknown"

    # Existing undated triples remain backward compatible (no forced bi-temporal keys)
    plain_env = make_envelope(
        target_path="<plain>",
        detected_kind="triples",
        facets={"normalized_triples": make_facet("normalized_triples", {"source_schema": "plain", "triples": [{"subject": "S", "predicate": "p", "object": "O", "provenance": "ev:1"}]})},
        source_mode="offline_capture",
        sha256="1" * 64,
    )
    plain_exported = export_kg_triples(fuse_triple_envelopes([plain_env]))
    assert "valid_at" not in plain_exported["triples"][0]
    assert plain_exported["triple_count"] == 1


def test_recipe_validates_and_runs_end_to_end(tmp_path: Path):
    recipe = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
    catalog = build_catalog(REPO_ROOT)
    val = validate_recipe(recipe, catalog, strict_effects=True)
    assert val["valid"] is True

    run_dir = tmp_path / "bt_run"
    receipt = run_recipe(RECIPE_PATH, workspace_root=REPO_ROOT, run_dir=run_dir, strict_effects=True)
    inspected = inspect_receipt(receipt, verify=True, run_dir=run_dir)
    assert inspected["verified"] is True
    assert inspected["recipe_id"] == "bitemporal_kg_chain"
    assert "conn:knowledge-graph-bitemporal-manifest-json" in inspected["connections_used"]


def test_card_parity_and_descope_declarations_pinned():
    c1 = (REPO_ROOT / "harness-knowledge-graph" / "CARD.md").read_text(encoding="utf-8")
    c2 = (REPO_ROOT / "cards" / "harness-knowledge-graph.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "new information wins",
        "absence_claimable",
        "independent_active_support_edges",
        "recipes/bitemporal_kg_chain.json",
        "valid_from`/`valid_to` clamping remains separate",
    ):
        assert phrase in c1
