"""Integration tests for Strata #5 DAG lookahead / prefetch staging across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import dag_runner as dr  # noqa: E402
from _compose import prefetch_staging as ps  # noqa: E402
from _compose import prefetch_staging_synth as pss  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from gov_core.prefetch_staging import (  # noqa: E402
    evaluate_prefetch_staging_manifest,
    run_prefetch_staging_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "prefetch_staging_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "prefetch_staging_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == pss.make_prefetch_staging_manifest()

    report = run_prefetch_staging_manifest(FIXTURE_PATH, as_of_utc=pss.AS_OF_UTC)
    assert report["case_id"] == "Case-PrefetchStaging-1"
    assert report["case_count"] == 6
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["dag_runner_lookahead", "knowledge_mount_prefetch"]
    assert report["de_scoped_surfaces"] == [
        "live_gpu_expert_prefetch",
        "live_network_http_prefetch",
        "live_tool_subprocess_prewarm",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["case_id"]: c for c in report["cases"]}

    # Case A: next-step inputs staged + used -> enabled_paying.
    ca = by_id["case-a-dag-next-step-paying"]
    assert ca["verdict"] == "enabled_paying"
    assert ca["prefetch_enabled"] is True
    assert ca["staged_count"] == 5
    assert ca["used_count"] == 5
    assert ca["waste_count"] == 0
    assert ca["dag_runner_projection"]["lookahead_enabled"] is True
    assert ca["dag_runner_projection"]["absence_claimable"] is False

    # Case B: unused waste recorded -> disabled_low_payoff.
    cb = by_id["case-b-unused-waste-disabled"]
    assert cb["verdict"] == "disabled_low_payoff"
    assert cb["prefetch_enabled"] is False
    assert cb["staged_count"] == 6
    assert cb["used_count"] == 1
    assert cb["unused_count"] == 5
    assert cb["waste_count"] == 5
    assert cb["dag_runner_projection"]["lookahead_enabled"] is False

    # Case C: stale staged discarded (digest changed + expired) -> disabled_low_payoff.
    cc = by_id["case-c-stale-staged-discarded"]
    assert cc["verdict"] == "disabled_low_payoff"
    assert cc["stale_discarded_count"] == 2
    assert cc["used_count"] == 1
    assert cc["unused_count"] == 2
    assert cc["waste_count"] == 4
    assert cc["knowledge_mount_projection"]["mount_prefetch_enabled"] is False
    assert cc["label_contradicts_shape"] is True

    # Case D: undeclared needs stage nothing, prefetchable label contradicted.
    cd = by_id["case-d-undeclared-needs-stage-nothing"]
    assert cd["verdict"] == "no_declared_needs"
    assert cd["staged_count"] == 0
    assert cd["undeclared_not_staged_count"] == 1
    assert cd["label_contradicts_shape"] is True

    # Case E: chunked fast path paying.
    ce = by_id["case-e-chunked-fast-path-paying"]
    assert ce["verdict"] == "enabled_paying"
    assert ce["ingestion_plan"]["path"] == "chunked_fast_path"
    assert ce["ingestion_plan"]["fast_path_used"] is True
    assert ce["knowledge_mount_projection"]["mount_prefetch_enabled"] is True

    # Case F: unsealed item never counted as hit.
    cf = by_id["case-f-unsealed-item-never-hit"]
    assert cf["used_count"] == 4
    assert cf["unsealed_count"] == 1
    assert cf["waste_count"] == 1
    assert cf["label_contradicts_shape"] is True


def test_dag_runner_lookahead_plan_builder_is_inert_and_declared_only() -> None:
    cat = build_catalog(_REPO_ROOT)
    recipe = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
    specs = dr.build_dag_prefetch_plan(recipe, cat, current_step_index=-1, lookahead_window=1)
    assert specs
    assert specs[0]["is_next_step"] is True
    assert "conn-runtime-governor-prefetch-staging-manifest-json" in specs[0]["declared_needs"]
    assert all(s["is_next_step"] is False for s in specs[1:])


def test_wrapper_manifest_strictness() -> None:
    base = pss.make_prefetch_staging_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["prefetch_all"] = True
    with pytest.raises(ps.PrefetchStagingFailure, match="unknown_key"):
        evaluate_prefetch_staging_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["ignore_waste"] = True
    with pytest.raises(ps.PrefetchStagingFailure, match="unknown_key"):
        evaluate_prefetch_staging_manifest(bad_case)

    dup_cid = copy.deepcopy(base)
    dup_cid["cases"][1]["case_id"] = dup_cid["cases"][0]["case_id"]
    with pytest.raises(ps.PrefetchStagingFailure, match="duplicate_case_id"):
        evaluate_prefetch_staging_manifest(dup_cid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_gpu_expert_prefetch"
    with pytest.raises(ps.PrefetchStagingFailure, match="unsupported_surface"):
        evaluate_prefetch_staging_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 123
    with pytest.raises(ps.PrefetchStagingFailure, match="type_error"):
        evaluate_prefetch_staging_manifest(bad_type)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    # 1. CLI summary invocation works end-to-end.
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "prefetch-staging", str(FIXTURE_PATH), "--as-of", pss.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-PrefetchStaging-1"
    assert cli_out["absence_claimable"] is False

    # 2. Recipe validates with strict effects.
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

    # 3. Recipe executes and receipt verifies.
    run_dir = tmp_path / "prefetch_staging_run"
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
    assert "conn:runtime-governor-prefetch-staging-manifest-json" in receipt["connections_used"]

    insp_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "inspect-receipt", str(receipt_path)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(insp_proc.stdout)["verified"] is True

    # 4. Inspect fused KG triples verbatim: hit/waste, stale discard, verdicts, absence_claimable=false.
    kg_out = json.loads((run_dir / "kg_export" / "stdout.json").read_text(encoding="utf-8"))
    triples = kg_out["triples"]
    assert triples
    assert any(t["predicate"] == "prefetch_verdict" and t["object"] == "enabled_paying" for t in triples)
    assert any(t["predicate"] == "prefetch_verdict" and t["object"] == "disabled_low_payoff" for t in triples)
    assert any(t["predicate"] == "prefetch_verdict" and t["object"] == "no_declared_needs" for t in triples)
    assert any(t["predicate"] == "prefetch_stale_discarded_count" and t["object"] == "2" for t in triples)
    assert any(t["predicate"] == "prefetch_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert all(
        t["object"] == "false"
        for t in triples
        if t["predicate"].endswith("absence_claimable")
    )


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-prefetch-staging-manifest-json" for c in conns["connections"])

    arch = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{len(recipe_files)}` multi-harness recipes" in arch
    assert f"`{len(conns['connections'])}` `connections.json` bindings" in arch

    agents = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert f"`connections.json` holds `{len(conns['connections'])}` entries" in agents

    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "prefetch-staging",
        "dag_runner_lookahead",
        "knowledge_mount_prefetch",
        "prefetch_staging_kg_chain.json",
        "live_gpu_expert_prefetch",
        "live_network_http_prefetch",
        "live_tool_subprocess_prewarm",
    ):
        assert marker in c1
