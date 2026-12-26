"""Integration tests for Strata #4 regime-conditional defaults registry across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import injection_shield as ishd  # noqa: E402
from _compose import regime_defaults as rd  # noqa: E402
from _compose import regime_defaults_synth as rds  # noqa: E402
from _compose import residency_planner as rp  # noqa: E402
from gov_core.regime_defaults import (  # noqa: E402
    evaluate_regime_defaults_manifest,
    run_regime_defaults_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "regime_defaults_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "regime_defaults_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == rds.make_regime_defaults_manifest()

    report = run_regime_defaults_manifest(FIXTURE_PATH, as_of_utc=rds.AS_OF_UTC)
    assert report["case_id"] == "Case-RegimeDefaults-1"
    assert report["case_count"] == 6
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["residency_adaptation", "injection_shield_ttl"]
    assert report["de_scoped_surfaces"] == [
        "live_model_gateway_loop_count",
        "live_cuda_hip_runtime_probe",
        "live_kv_cache_defaults",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["case_id"]: c for c in report["cases"]}

    # Case A: Regime A exact match -> residency adaptation ON, losing cell retained.
    ca = by_id["case-a-regime-a-default-on"]
    assert ca["verdict"] == "measured_applied"
    assert ca["resolution"]["resolved_value"] == "on"
    assert ca["resolution"]["regime_status"] == "exact_match"
    assert len(ca["resolution"]["losing_cells"]) == 1
    assert ca["residency_adaptation_projection"]["effective_adaptation_mode"] == "on"
    assert ca["residency_adaptation_projection"]["absence_claimable"] is False

    # Case B: Regime B harmful -> residency adaptation OFF (aligned with residency_planner conservative default).
    cb = by_id["case-b-regime-b-harmful-off"]
    assert cb["verdict"] == "harmful_disabled"
    assert cb["resolution"]["resolved_value"] == rp.DEFAULT_POLICY["adaptation_mode"] == "off"
    assert cb["resolution"]["regression_attached"] is True
    assert cb["resolution"]["measured_delta"] == -0.13
    assert len(cb["resolution"]["losing_cells"]) == 2
    assert cb["residency_adaptation_projection"]["effective_adaptation_mode"] == "off"

    # Case C: Unknown regime -> conservative injection_shield TTL (3600), regime_status='unknown'.
    cc = by_id["case-c-unknown-regime-conservative"]
    assert cc["verdict"] == "unknown"
    assert cc["resolution"]["regime_status"] == "unknown"
    assert cc["resolution"]["resolved_value"] == ishd.DEFAULT_FRESHNESS_TTL_SECONDS == 3600
    assert cc["resolution"]["nearest_regime_used"] is False
    assert cc["injection_shield_ttl_projection"]["effective_freshness_ttl_seconds"] == 3600

    # Case D: Evidence-free folklore flip refused, favourable label contradicted.
    cd = by_id["case-d-evidence-free-flip-refused"]
    assert cd["verdict"] == "refused"
    assert cd["flip_results"][0]["flip_verdict"] == "refused_no_evidence"
    assert cd["flip_results"][0]["flipped"] is False
    assert cd["label_contradicts_shape"] is True

    # Case E: Shield TTL exact match on Regime A -> measured 1800 applied.
    ce = by_id["case-e-shield-ttl-regime-a-measured"]
    assert ce["verdict"] == "measured_applied"
    assert ce["resolution"]["resolved_value"] == 1800
    assert ce["injection_shield_ttl_projection"]["effective_freshness_ttl_seconds"] == 1800

    # Case F: Unmeasured entry labelled "measured" -> conservative 3600, contradiction named.
    cf = by_id["case-f-unmeasured-label-contradicts-shape"]
    assert cf["verdict"] == "conservative_unmeasured"
    assert cf["resolution"]["resolved_value"] == 3600
    assert cf["label_contradicts_shape"] is True
    assert any("favourable_label_measured_contradicts_unmeasured" in c for c in cf["contradictions"])


def test_wrapper_manifest_strictness() -> None:
    base = rds.make_regime_defaults_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["force_default"] = True
    with pytest.raises(rd.RegimeDefaultsFailure, match="unknown_key"):
        evaluate_regime_defaults_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["ignore_regime"] = True
    with pytest.raises(rd.RegimeDefaultsFailure, match="unknown_key"):
        evaluate_regime_defaults_manifest(bad_case)

    dup_cid = copy.deepcopy(base)
    dup_cid["cases"][1]["case_id"] = dup_cid["cases"][0]["case_id"]
    with pytest.raises(rd.RegimeDefaultsFailure, match="duplicate_case_id"):
        evaluate_regime_defaults_manifest(dup_cid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_cuda_hip_runtime_probe"
    with pytest.raises(rd.RegimeDefaultsFailure, match="unsupported_surface"):
        evaluate_regime_defaults_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 123
    with pytest.raises(rd.RegimeDefaultsFailure, match="type_error"):
        evaluate_regime_defaults_manifest(bad_type)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    # 1. CLI summary invocation works end-to-end.
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "regime-defaults", str(FIXTURE_PATH), "--as-of", rds.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-RegimeDefaults-1"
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
    run_dir = tmp_path / "regime_defaults_run"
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
    assert "conn:runtime-governor-regime-defaults-manifest-json" in receipt["connections_used"]

    insp_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "inspect-receipt", str(receipt_path)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(insp_proc.stdout)["verified"] is True

    # 4. Inspect fused KG triples verbatim: regime, delta, denominator, losing cells, absence_claimable=false.
    kg_out = json.loads((run_dir / "kg_export" / "stdout.json").read_text(encoding="utf-8"))
    triples = kg_out["triples"]
    assert triples
    assert any(t["predicate"] == "regime_defaults_verdict" and t["object"] == "harmful_disabled" for t in triples)
    assert any(t["predicate"] == "regime_defaults_verdict" and t["object"] == "measured_applied" for t in triples)
    assert any(t["predicate"] == "regime_defaults_verdict" and t["object"] == "unknown" for t in triples)
    assert any(t["predicate"] == "regime_defaults_verdict" and t["object"] == "refused" for t in triples)
    assert any(t["predicate"] == "measured_delta" and t["object"] == "-0.13" for t in triples)
    assert any(t["predicate"] == "denominator" and t["object"] == "18" for t in triples)
    assert any(t["predicate"] == "regime_defaults_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert all(
        t["object"] == "false"
        for t in triples
        if t["predicate"].endswith("absence_claimable")
    )


def test_code_derived_counts_and_card_parity() -> None:
    # Derive counts strictly from code/repo, never hard-coded stale numbers.
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-regime-defaults-manifest-json" for c in conns["connections"])

    arch = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{len(recipe_files)}` multi-harness recipes" in arch
    assert f"`{len(conns['connections'])}` `connections.json` bindings" in arch

    agents = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert f"`connections.json` holds `{len(conns['connections'])}` entries" in agents

    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "regime-defaults",
        "residency_adaptation",
        "injection_shield_ttl",
        "regime_defaults_kg_chain.json",
        "live_model_gateway_loop_count",
        "live_cuda_hip_runtime_probe",
        "live_kv_cache_defaults",
    ):
        assert marker in c1
