"""Integration tests for Pylibs #7 LOD aggregation honesty across wired surfaces, CLI, KG recipe, and fixture."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_GOV_TOOLS = _REPO_ROOT / "harness-runtime-governor" / "_tools"
if str(_GOV_TOOLS) not in sys.path:
    sys.path.insert(0, str(_GOV_TOOLS))

from _compose import lod_aggregation as la  # noqa: E402
from _compose import lod_aggregation_synth as las  # noqa: E402
from gov_core.lod_aggregation import (  # noqa: E402
    evaluate_lod_aggregation_manifest,
    run_lod_aggregation_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "lod_aggregation_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "lod_aggregation_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == las.make_lod_aggregation_manifest()

    report = run_lod_aggregation_manifest(FIXTURE_PATH, as_of_utc=las.AS_OF_UTC)
    assert report["case_id"] == "Case-LodAggregation-1"
    assert report["case_count"] == 6
    assert report["absence_in_view_is_absence_in_data"] is False
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["knowledge_image", "budget_ledger", "corpus_ingest"]
    assert report["de_scoped_surfaces"] == [
        "live_xy_gpu_renderer",
        "live_webgl_canvas_pipeline",
        "live_dataframe_engine",
        "live_dashboard_streaming_socket",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    a = by_id["run-a-complete-aggregated"]
    assert a["verdict"] == "complete_aggregated"
    assert a["complete"] is True
    assert a["view_mode"] == "aggregated"
    assert a["resolution"] == 10
    assert a["empty_bucket_policy"] == "omitted_never_zero"
    assert a["denominator"]["empty_gap_bucket_count"] == 1
    assert a["knowledge_image_projection"]["claim_proven"] is False
    assert a["knowledge_image_projection"]["export_verification"] == "source_rederived"

    b = by_id["run-b-partial-flagged-extremes"]
    assert b["verdict"] == "partial_flagged_anomalies"
    assert b["partial"] is True
    assert b["claim_blocked"] is True
    assert b["label_contradicts_shape"] is True
    assert b["global_max"]["y"] == 950
    assert b["flagged_point_ids"] == ["pt-b3"]
    assert b["budget_ledger_projection"]["anomalies_averaged_away"] is False
    assert "favourable_label_clean_contradicts_partial_flagged_anomalies" in b["contradictions"]

    c = by_id["run-c-partial-duplicates"]
    assert c["verdict"] == "partial_with_duplicates"
    assert c["denominator"]["distinct_point_count"] == 2
    assert c["denominator"]["duplicate_point_count"] == 1
    assert c["denominator"]["total_input_point_count"] == 3
    assert c["corpus_ingest_projection"]["duplicates_inflate_bucket_count"] is False

    d = by_id["run-d-unknown-empty-series"]
    assert d["verdict"] == "unknown_empty_series"
    assert d["complete"] is False
    assert d["buckets"] == []
    assert d["global_min"] is None

    e = by_id["run-e-incomplete-unsealed"]
    assert e["verdict"] == "incomplete"
    assert e["claim_blocked"] is True
    assert e["denominator"]["unsealed_point_count"] == 1

    f = by_id["run-f-blocked-subset-as-whole"]
    assert f["verdict"] == "incomplete"
    assert f["claim_blocked"] is True
    assert "subset_presented_as_fleet_whole" in f["contradictions"]


def test_wrapper_manifest_strictness() -> None:
    base = las.make_lod_aggregation_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["allow_drop_extremes"] = True
    with pytest.raises(la.LodAggregationFailure, match="unknown_key"):
        evaluate_lod_aggregation_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["allow_hide_flagged"] = True
    with pytest.raises(la.LodAggregationFailure, match="unknown_key"):
        evaluate_lod_aggregation_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(la.LodAggregationFailure, match="duplicate_run_id"):
        evaluate_lod_aggregation_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_xy_gpu_renderer"
    with pytest.raises(la.LodAggregationFailure, match="unsupported_surface"):
        evaluate_lod_aggregation_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(la.LodAggregationFailure, match="type_error"):
        evaluate_lod_aggregation_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(la.LodAggregationFailure, match="invalid_cases"):
        evaluate_lod_aggregation_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "lod-aggregation", str(FIXTURE_PATH), "--as-of", las.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-LodAggregation-1"
    assert cli_out["absence_in_view_is_absence_in_data"] is False
    assert cli_out["absence_claimable"] is False

    recipe = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
    assert recipe["effects_strict"] is True

    val_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "validate-recipe", str(RECIPE_PATH)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(val_proc.stdout)
    assert val["valid"] is True
    assert val["step_count"] == 4
    assert val["effects_audit"]["undeclared_needs_steps"] == []
    assert val["effects_audit"]["unknown_fails_steps"] == []

    run_dir = tmp_path / "lod_aggregation_run"
    receipt_path = run_dir / "receipt.json"
    run_proc = subprocess.run(
        [
            sys.executable,
            str(COMPOSE_CLI),
            "run",
            str(RECIPE_PATH),
            "--run-dir",
            str(run_dir),
            "-o",
            str(receipt_path),
            "--detail",
            "summary",
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    receipt = json.loads(run_proc.stdout)
    assert receipt["verified"] is True
    assert receipt["artifacts_verified"] is True
    assert "conn:runtime-governor-lod-aggregation-manifest-json" in receipt["connections_used"]

    insp_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "inspect-receipt", str(receipt_path)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(insp_proc.stdout)["verified"] is True

    kg_out = json.loads((run_dir / "kg_export" / "stdout.json").read_text(encoding="utf-8"))
    triples = kg_out["triples"]
    assert triples
    for v in (
        "complete_aggregated",
        "partial_flagged_anomalies",
        "partial_with_duplicates",
        "unknown_empty_series",
        "incomplete",
    ):
        assert any(t["predicate"] == "loda_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "loda_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "loda_view_mode" and t["object"] == "aggregated" for t in triples)
    assert any(t["predicate"] == "loda_global_max_value" and t["object"] == "950" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "loda_absence_in_view_is_absence_in_data")


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-lod-aggregation-manifest-json" for c in conns["connections"])

    arch = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{len(recipe_files)}` multi-harness recipes" in arch
    assert f"across all `{len(recipe_files)}` recipes" in arch
    assert f"`{len(conns['connections'])}` `connections.json` bindings" in arch

    agents = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert f"`connections.json` holds `{len(conns['connections'])}` entries" in agents

    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "lod_aggregation",
        "knowledge_image",
        "budget_ledger",
        "corpus_ingest",
        "lod_aggregation_kg_chain.json",
        "live_xy_gpu_renderer",
        "live_webgl_canvas_pipeline",
        "live_dataframe_engine",
        "live_dashboard_streaming_socket",
    ):
        assert marker in c1
