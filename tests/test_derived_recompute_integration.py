"""Integration tests for Pylibs #2 incremental derived-artifact recomputation across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import derived_recompute as dr  # noqa: E402
from _compose import derived_recompute_synth as drs  # noqa: E402
from gov_core.derived_recompute import (  # noqa: E402
    evaluate_derived_recompute_manifest,
    run_derived_recompute_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "derived_recompute_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "derived_recompute_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == drs.make_derived_recompute_manifest()

    report = run_derived_recompute_manifest(FIXTURE_PATH, as_of_utc=drs.AS_OF_UTC)
    assert report["case_id"] == "Case-DerivedRecompute-1"
    assert report["case_count"] == 6
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["knowledge_image", "patchbay", "dag_runner"]
    assert report["de_scoped_surfaces"] == [
        "live_pixeltable_runtime",
        "live_llm_recompute_executor",
        "live_distributed_artifact_cache",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    a = by_id["run-a-completed-incremental"]
    assert a["verdict"] == "completed_incremental"
    assert a["complete"] is True
    assert a["partial"] is False
    assert a["valid_cached_artifact_ids"] == ["art-a", "art-b", "art-c"]
    assert a["knowledge_image_projection"]["claim_proven"] is False
    assert a["dag_runner_projection"]["affected_subgraph_ids"] == []

    b = by_id["run-b-partial-invalidated"]
    assert b["verdict"] == "partial_invalidated"
    assert b["partial"] is True
    assert b["valid_cached_artifact_ids"] == ["art-c"]
    assert b["invalidated_artifact_ids"] == ["art-a", "art-b"]
    assert b["label_contradicts_shape"] is True
    assert "dependent_omitted_from_cascade:art-b" in b["contradictions"]
    assert b["dag_runner_projection"]["affected_subgraph_ids"] == ["art-a", "art-b"]

    c = by_id["run-c-partial-with-errors"]
    assert c["verdict"] == "partial_with_errors"
    assert c["denominator"]["error_rows"] == 2
    assert c["denominator"]["total_rows"] == 20
    assert c["error_artifact_ids"] == ["art-a"]
    assert c["valid_cached_artifact_ids"] == ["art-c"]

    d = by_id["run-d-explicit-rollback"]
    assert d["rollback_artifact_ids"] == ["art-a"]
    assert d["patchbay_projection"]["rollback_count"] == 1

    e = by_id["run-e-blocked-cross-surface"]
    assert e["verdict"] == "blocked_lineage_mismatch"
    assert "previous_state_surface_mismatch" in e["reasons"]

    f = by_id["run-f-unknown-empty-graph"]
    assert f["verdict"] == "unknown"
    assert "empty_artifact_graph" in f["reasons"]


def test_wrapper_manifest_strictness() -> None:
    base = drs.make_derived_recompute_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["skip_lineage"] = True
    with pytest.raises(dr.DerivedRecomputeFailure, match="unknown_key"):
        evaluate_derived_recompute_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["trust_cache_claim"] = True
    with pytest.raises(dr.DerivedRecomputeFailure, match="unknown_key"):
        evaluate_derived_recompute_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(dr.DerivedRecomputeFailure, match="duplicate_run_id"):
        evaluate_derived_recompute_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_pixeltable_runtime"
    with pytest.raises(dr.DerivedRecomputeFailure, match="unsupported_surface"):
        evaluate_derived_recompute_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 456
    with pytest.raises(dr.DerivedRecomputeFailure, match="type_error"):
        evaluate_derived_recompute_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(dr.DerivedRecomputeFailure, match="invalid_cases"):
        evaluate_derived_recompute_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "derived-recompute", str(FIXTURE_PATH), "--as-of", drs.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-DerivedRecompute-1"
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

    run_dir = tmp_path / "derived_recompute_run"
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
    assert "conn:runtime-governor-derived-recompute-manifest-json" in receipt["connections_used"]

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
        "completed_incremental",
        "partial_invalidated",
        "partial_with_errors",
        "blocked_lineage_mismatch",
        "unknown",
    ):
        assert any(t["predicate"] == "drvrec_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "drvrec_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "drvrec_error_rows" and t["object"] == "2" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-derived-recompute-manifest-json" for c in conns["connections"])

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
        "derived-recompute",
        "knowledge_image",
        "patchbay",
        "dag_runner",
        "derived_recompute_kg_chain.json",
        "live_pixeltable_runtime",
        "live_llm_recompute_executor",
        "live_distributed_artifact_cache",
    ):
        assert marker in c1
