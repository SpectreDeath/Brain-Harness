"""Integration tests for Pylibs #4 adaptive selector relocation across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import adaptive_selector as asel  # noqa: E402
from _compose import adaptive_selector_synth as asels  # noqa: E402
from gov_core.adaptive_selector import (  # noqa: E402
    evaluate_adaptive_selector_manifest,
    run_adaptive_selector_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "adaptive_selector_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "adaptive_selector_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == asels.make_adaptive_selector_manifest()

    report = run_adaptive_selector_manifest(FIXTURE_PATH, as_of_utc=asels.AS_OF_UTC)
    assert report["case_id"] == "Case-AdaptiveSelector-1"
    assert report["case_count"] == 6
    assert report["live_scraping_enabled"] is False
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["webxtract", "injection_shield", "corpus_ingest"]
    assert report["de_scoped_surfaces"] == [
        "live_http_scraper",
        "live_browser_crawler",
        "live_scrapling_runtime",
        "js_rendered_dom_engine",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    a = by_id["run-a-exact-match-verified"]
    assert a["verdict"] == "exact_match_verified"
    assert a["complete"] is True
    assert a["relocated"] is False
    assert a["selector_match_kind"] == "exact_selector"
    assert a["shield_verdict"] == "clean"

    b = by_id["run-b-relocated-flagged"]
    assert b["verdict"] == "relocated_flagged"
    assert b["complete"] is False
    assert b["partial"] is True
    assert b["claim_blocked"] is True
    assert b["relocated"] is True
    assert b["selector_match_kind"] == "relocated"
    assert b["downstream_evidence"]["relocated"] is True
    assert b["corpus_ingest_projection"]["relocated"] is True
    assert b["webxtract_projection"]["relocated"] is True
    assert b["score_interval"] is not None

    c = by_id["run-c-unknown-near-tie"]
    assert c["verdict"] == "unknown_near_tie"
    assert c["label_contradicts_shape"] is True
    assert c["claim_blocked"] is True

    d = by_id["run-d-unknown-below-floor"]
    assert d["verdict"] == "unknown_below_floor"
    assert d["claim_blocked"] is True

    e = by_id["run-e-blocked-hidden-text"]
    assert e["verdict"] == "blocked_hidden_text"
    assert e["hidden_detected"] is True
    assert e["injection_shield_projection"]["shield_verdict"] == "flagged"

    f = by_id["run-f-blocked-domain-mismatch"]
    assert f["verdict"] == "blocked_domain_mismatch"
    assert "cross_domain_fingerprint_rejected" in f["reasons"]


def test_wrapper_manifest_strictness() -> None:
    base = asels.make_adaptive_selector_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["skip_margin_check"] = True
    with pytest.raises(asel.AdaptiveSelectorFailure, match="unknown_key"):
        evaluate_adaptive_selector_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["allow_hidden_text"] = True
    with pytest.raises(asel.AdaptiveSelectorFailure, match="unknown_key"):
        evaluate_adaptive_selector_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(asel.AdaptiveSelectorFailure, match="duplicate_run_id"):
        evaluate_adaptive_selector_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_http_scraper"
    with pytest.raises(asel.AdaptiveSelectorFailure, match="unsupported_surface"):
        evaluate_adaptive_selector_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 123
    with pytest.raises(asel.AdaptiveSelectorFailure, match="type_error"):
        evaluate_adaptive_selector_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(asel.AdaptiveSelectorFailure, match="invalid_cases"):
        evaluate_adaptive_selector_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "adaptive-selector", str(FIXTURE_PATH), "--as-of", asels.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-AdaptiveSelector-1"
    assert cli_out["live_scraping_enabled"] is False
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

    run_dir = tmp_path / "adaptive_selector_run"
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
    assert "conn:runtime-governor-adaptive-selector-manifest-json" in receipt["connections_used"]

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
        "exact_match_verified",
        "relocated_flagged",
        "unknown_near_tie",
        "unknown_below_floor",
        "blocked_hidden_text",
        "blocked_domain_mismatch",
    ):
        assert any(t["predicate"] == "asel_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "asel_relocated" and t["object"] == "true" for t in triples)
    assert any(t["predicate"] == "asel_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "asel_live_scraping_enabled")


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-adaptive-selector-manifest-json" for c in conns["connections"])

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
        "adaptive_selector",
        "webxtract",
        "injection_shield",
        "corpus_ingest",
        "adaptive_selector_kg_chain.json",
        "live_http_scraper",
        "live_browser_crawler",
        "live_scrapling_runtime",
        "js_rendered_dom_engine",
    ):
        assert marker in c1
