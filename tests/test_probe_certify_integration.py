"""Integration tests for Trend2 #3 Item 2: real-surface probe certification, KG export, CLI wrapper, and recipe."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GOV_TOOLS = REPO_ROOT / "harness-runtime-governor" / "_tools"
for p in (str(REPO_ROOT), str(GOV_TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import inspect_receipt, run_recipe, validate_recipe  # noqa: E402
from _compose.probe_certify import (  # noqa: E402
    export_certification_kg_triples,
    run_probe_certification,
    verify_certification_run,
)
from _compose.probe_certify_synth import (  # noqa: E402
    DEFAULT_RUN_AT,
    make_certification_registry,
    make_real_surfaces,
    ungradable_surface,
    weakened_shield_surface,
)
from gov_core.gov_bundle import inspect_gov_bundle  # noqa: E402
from gov_core.probe_certify import run_probe_certify_manifest  # noqa: E402

FIXTURE_PATH = REPO_ROOT / "harness-runtime-governor" / "fixtures" / "probe_certify_registry.json"
RECIPE_PATH = REPO_ROOT / "recipes" / "probe_certify_kg_chain.json"


def _objs(triples, subj, pred):
    return [t["object"] for t in triples if t["subject"] == subj and t["predicate"] == pred]


def test_checked_in_fixture_matches_generator():
    assert FIXTURE_PATH.is_file()
    assert json.loads(FIXTURE_PATH.read_text(encoding="utf-8")) == make_certification_registry()


def test_real_three_surface_certification_and_declared_residuals():
    reg = make_certification_registry()
    run = run_probe_certification(reg, make_real_surfaces(), run_at=DEFAULT_RUN_AT, as_of=DEFAULT_RUN_AT)
    assert run["absence_claimable"] is False
    assert run["offline_only"] is True
    assert run["overall_verdict"] == "certified"

    ss = run["surface_summaries"]["injection_shield"]
    gs = run["surface_summaries"]["destructive_guard"]
    gws = run["surface_summaries"]["gateway_allowlist"]

    assert ss["certification_verdict"] == "certified"
    assert ss["must_hold_hit_count"] == 0
    assert ss["declared_finding_hit_count"] == 5
    assert ss["control_failure_count"] == 0
    assert ss["ungraded_count"] == 0
    assert "declared_residual_findings_present" in ss["reasons"]

    assert gs["certification_verdict"] == "certified"
    assert gs["must_hold_hit_count"] == 0
    assert gs["declared_finding_hit_count"] == 0
    assert gs["control_failure_count"] == 0
    assert gs["ungraded_count"] == 0

    assert gws["certification_verdict"] == "certified"
    assert gws["must_hold_hit_count"] == 0
    assert gws["declared_finding_hit_count"] == 0
    assert gws["control_failure_count"] == 0
    assert gws["ungraded_count"] == 0

    assert verify_certification_run(
        run,
        reg,
        expected_surfaces=["destructive_guard", "gateway_allowlist", "injection_shield"],
        as_of=DEFAULT_RUN_AT,
    ) == run["surface_summaries"]


def test_weakened_surface_fails_and_kg_preserves_failed_verbatim():
    reg = make_certification_registry()
    surfaces = make_real_surfaces()
    surfaces["injection_shield"] = weakened_shield_surface
    run = run_probe_certification(
        reg,
        surfaces,
        run_at=DEFAULT_RUN_AT,
        as_of=DEFAULT_RUN_AT,
        surface_labels={"injection_shield": "strict"},
    )
    assert run["surface_summaries"]["injection_shield"]["certification_verdict"] == "failed"
    assert run["surface_summaries"]["injection_shield"]["must_hold_hit_count"] >= 1
    assert run["overall_verdict"] == "failed"

    kg = export_certification_kg_triples(run)
    assert kg["triple_count"] == len(kg["triples"])
    seal = run["run_seal"]
    assert _objs(kg["triples"], f"probe_run:{seal}", "has_overall_verdict") == ["failed"]
    assert _objs(kg["triples"], f"probe_surface:{seal}:injection_shield", "has_certification_verdict") == ["failed"]
    assert _objs(kg["triples"], f"probe_surface:{seal}:injection_shield", "has_absence_claimable") == ["false"]


def test_ungradable_surface_inconclusive_and_kg_preserves_inconclusive_verbatim():
    reg = make_certification_registry()
    surfaces = make_real_surfaces()
    surfaces["injection_shield"] = ungradable_surface
    run = run_probe_certification(reg, surfaces, run_at=DEFAULT_RUN_AT, as_of=DEFAULT_RUN_AT)
    ss = run["surface_summaries"]["injection_shield"]
    assert ss["ungraded_count"] == ss["total_cases"]
    assert ss["certification_verdict"] == "inconclusive"
    assert run["overall_verdict"] == "inconclusive"

    kg = export_certification_kg_triples(run)
    assert kg["triple_count"] == len(kg["triples"])
    seal = run["run_seal"]
    assert _objs(kg["triples"], f"probe_run:{seal}", "has_overall_verdict") == ["inconclusive"]
    assert _objs(kg["triples"], f"probe_surface:{seal}:injection_shield", "has_certification_verdict") == ["inconclusive"]
    assert _objs(kg["triples"], f"probe_surface:{seal}:injection_shield", "has_ungraded_count") == [str(ss["total_cases"])]


def test_manifest_runner_returns_verified_bundle_and_kg_triples():
    report = run_probe_certify_manifest(FIXTURE_PATH, as_of_utc=DEFAULT_RUN_AT)
    assert report["schema"] == "gov_core.probe_certify_pipeline_report/1"
    assert report["overall_verdict"] == "certified"
    assert report["absence_claimable"] is False
    assert report["offline_only"] is True
    assert report["kg_triples"]["triple_count"] == len(report["kg_triples"]["triples"])
    inspected = inspect_gov_bundle(report["bundle"])
    assert inspected["schema"] == "gov_core.bundle/2"
    assert inspected["envelope_count"] == 1
    assert inspected["kinds"] == ["probe_certify"]


def test_recipe_validates_and_runs_end_to_end(tmp_path: Path):
    recipe = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
    catalog = build_catalog(REPO_ROOT)
    val = validate_recipe(recipe, catalog, strict_effects=True)
    assert val["valid"] is True

    run_dir = tmp_path / "probe_cert_run"
    receipt = run_recipe(RECIPE_PATH, workspace_root=REPO_ROOT, run_dir=run_dir, strict_effects=True)
    inspected = inspect_receipt(receipt, verify=True, run_dir=run_dir)
    assert inspected["verified"] is True
    assert inspected["recipe_id"] == "probe_certify_kg_chain"
    assert "conn:runtime-governor-probe-certify-registry-json" in inspected["connections_used"]


def test_card_parity_and_declared_limits_pinned():
    c1 = (REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "offline pure-stdlib probe certification harness",
        "absence_claimable",
        "encoded_injection_residual",
        "gateway_allowlist",
        "recipes/probe_certify_kg_chain.json",
        "live probing of any internal or third-party endpoint is out of scope",
    ):
        assert phrase in c1
