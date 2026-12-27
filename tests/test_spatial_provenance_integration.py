"""Integration tests for Pylibs #3 spatial-provenance extraction across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import spatial_provenance as sp  # noqa: E402
from _compose import spatial_provenance_synth as sps  # noqa: E402
from gov_core.spatial_provenance import (  # noqa: E402
    evaluate_spatial_provenance_manifest,
    run_spatial_provenance_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "spatial_provenance_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "spatial_provenance_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == sps.make_spatial_provenance_manifest()

    report = run_spatial_provenance_manifest(FIXTURE_PATH, as_of_utc=sps.AS_OF_UTC)
    assert report["case_id"] == "Case-SpatialProvenance-1"
    assert report["case_count"] == 6
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["knowledge_image", "webxtract", "corpus_ingest"]
    assert report["de_scoped_surfaces"] == [
        "live_liteparse_runtime",
        "live_tesseract_ocr_engine",
        "live_pdf_raster_renderer",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    a = by_id["run-a-completed-verified"]
    assert a["verdict"] == "completed_verified"
    assert a["complete"] is True
    assert a["knowledge_image_projection"]["claim_proven"] is False
    assert a["webxtract_projection"]["summarized_at_ingest"] is False

    b = by_id["run-b-partial-ocr-uncertain"]
    assert b["verdict"] == "partial_ocr_uncertain"
    assert b["denominator"]["ocr_uncertain_count"] == 1
    assert b["corpus_ingest_projection"]["native_verified_count"] == 1

    c = by_id["run-c-blocked-ocr-labelled-native"]
    assert c["verdict"] == "blocked_relocation_mismatch"
    assert c["label_contradicts_shape"] is True
    assert "ocr_labelled_as_native:p-lie-native" in c["contradictions"]

    d = by_id["run-d-incomplete-missing-bbox"]
    assert d["verdict"] == "incomplete"
    assert d["denominator"]["missing_bbox_count"] == 1

    e = by_id["run-e-blocked-bbox-out-of-page"]
    assert e["verdict"] == "blocked_relocation_mismatch"
    assert "bbox_out_of_page" in e["reasons"]

    f = by_id["run-f-unknown-unsupported-format"]
    assert f["verdict"] == "unknown"
    assert f["format_supported"] is False


def test_wrapper_manifest_strictness() -> None:
    base = sps.make_spatial_provenance_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["skip_relocation"] = True
    with pytest.raises(sp.SpatialProvenanceFailure, match="unknown_key"):
        evaluate_spatial_provenance_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["trust_ocr_as_native"] = True
    with pytest.raises(sp.SpatialProvenanceFailure, match="unknown_key"):
        evaluate_spatial_provenance_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(sp.SpatialProvenanceFailure, match="duplicate_run_id"):
        evaluate_spatial_provenance_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_liteparse_runtime"
    with pytest.raises(sp.SpatialProvenanceFailure, match="unsupported_surface"):
        evaluate_spatial_provenance_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 456
    with pytest.raises(sp.SpatialProvenanceFailure, match="type_error"):
        evaluate_spatial_provenance_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(sp.SpatialProvenanceFailure, match="invalid_cases"):
        evaluate_spatial_provenance_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "spatial-provenance", str(FIXTURE_PATH), "--as-of", sps.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-SpatialProvenance-1"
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

    run_dir = tmp_path / "spatial_provenance_run"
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
    assert "conn:runtime-governor-spatial-provenance-manifest-json" in receipt["connections_used"]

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
        "completed_verified",
        "partial_ocr_uncertain",
        "blocked_relocation_mismatch",
        "incomplete",
        "unknown",
    ):
        assert any(t["predicate"] == "spprov_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "spprov_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "spprov_summarized_at_ingest")


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-spatial-provenance-manifest-json" for c in conns["connections"])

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
        "spatial-provenance",
        "knowledge_image",
        "webxtract",
        "corpus_ingest",
        "spatial_provenance_kg_chain.json",
        "live_liteparse_runtime",
        "live_tesseract_ocr_engine",
        "live_pdf_raster_renderer",
    ):
        assert marker in c1
