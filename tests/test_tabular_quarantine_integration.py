"""Integration tests for Pylibs #6 tabular schema quarantine across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import tabular_quarantine as tq  # noqa: E402
from _compose import tabular_quarantine_synth as tqs  # noqa: E402
from gov_core.tabular_quarantine import (  # noqa: E402
    evaluate_tabular_quarantine_manifest,
    run_tabular_quarantine_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "tabular_quarantine_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "tabular_quarantine_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == tqs.make_tabular_quarantine_manifest()

    report = run_tabular_quarantine_manifest(FIXTURE_PATH, as_of_utc=tqs.AS_OF_UTC)
    assert report["case_id"] == "Case-TabularQuarantine-1"
    assert report["case_count"] == 6
    assert report["quarantined_values_exported"] is False
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["corpus_ingest", "knowledge_image", "budget_ledger"]
    assert report["de_scoped_surfaces"] == [
        "live_polars_runtime",
        "live_dataframely_library",
        "live_parquet_streaming_engine",
        "live_sql_database_connector",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    a = by_id["run-a-complete-valid-csv"]
    assert a["verdict"] == "complete_valid"
    assert a["complete"] is True
    assert a["valid_subset_is_whole"] is False
    assert a["corpus_ingest_projection"]["export_verification"] == "source_rederived"
    assert a["knowledge_image_projection"]["claim_proven"] is False

    b = by_id["run-b-partial-quarantined-jsonl"]
    assert b["verdict"] == "partial_quarantined"
    assert b["partial"] is True
    assert b["denominator"]["valid_row_count"] == 1
    assert b["denominator"]["quarantined_row_count"] == 2
    assert b["label_contradicts_shape"] is True
    assert "Case-A-redacted" not in json.dumps(report)

    c = by_id["run-c-partial-unparseable-csv"]
    assert c["verdict"] == "partial_unparseable"
    assert c["denominator"]["valid_row_count"] == 1
    assert c["denominator"]["quarantined_row_count"] == 1
    assert c["denominator"]["unparseable_row_count"] == 1
    assert c["denominator"]["duplicate_row_count"] == 1

    d = by_id["run-d-schema-version-bump-preserved"]
    assert d["verdict"] == "complete_valid"
    assert d["schema_version"] == 2
    assert d["schema_changed_from_prior"] is True
    assert d["prior_verdict_preserved"] is True
    assert d["prior_verdict_relabelled"] is False

    e = by_id["run-e-unknown-empty-dataset"]
    assert e["verdict"] == "unknown_empty_dataset"
    assert e["complete"] is False

    f = by_id["run-f-blocked-subset-as-fleet"]
    assert f["verdict"] == "incomplete"
    assert f["claim_blocked"] is True
    assert "subset_presented_as_fleet_whole" in f["contradictions"]


def test_wrapper_manifest_strictness() -> None:
    base = tqs.make_tabular_quarantine_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["allow_drop_invalid_rows"] = True
    with pytest.raises(tq.TabularQuarantineFailure, match="unknown_key"):
        evaluate_tabular_quarantine_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["allow_silent_coercion"] = True
    with pytest.raises(tq.TabularQuarantineFailure, match="unknown_key"):
        evaluate_tabular_quarantine_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(tq.TabularQuarantineFailure, match="duplicate_run_id"):
        evaluate_tabular_quarantine_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_polars_runtime"
    with pytest.raises(tq.TabularQuarantineFailure, match="unsupported_surface"):
        evaluate_tabular_quarantine_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(tq.TabularQuarantineFailure, match="type_error"):
        evaluate_tabular_quarantine_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(tq.TabularQuarantineFailure, match="invalid_cases"):
        evaluate_tabular_quarantine_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "tabular-quarantine", str(FIXTURE_PATH), "--as-of", tqs.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-TabularQuarantine-1"
    assert cli_out["quarantined_values_exported"] is False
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

    run_dir = tmp_path / "tabular_quarantine_run"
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
    assert "conn:runtime-governor-tabular-quarantine-manifest-json" in receipt["connections_used"]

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
        "complete_valid",
        "partial_quarantined",
        "partial_unparseable",
        "unknown_empty_dataset",
        "incomplete",
    ):
        assert any(t["predicate"] == "tq_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "tq_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "tq_quarantined_values_exported")
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "tq_valid_subset_is_whole")
    assert "Case-A-redacted" not in json.dumps(kg_out)


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-tabular-quarantine-manifest-json" for c in conns["connections"])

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
        "tabular_quarantine",
        "corpus_ingest",
        "knowledge_image",
        "budget_ledger",
        "tabular_quarantine_kg_chain.json",
        "live_polars_runtime",
        "live_dataframely_library",
        "live_parquet_streaming_engine",
        "live_sql_database_connector",
    ):
        assert marker in c1
