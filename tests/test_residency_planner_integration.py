"""Integration tests for Strata #1 Item 2: dual-surface wiring, CLI, KG recipe, fixture & CARD parity."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CTX_TOOLS = _REPO_ROOT / "harness-context-economizer" / "_tools"
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_CTX_TOOLS) not in sys.path:
    sys.path.insert(0, str(_CTX_TOOLS))

from _compose import knowledge_image as ki  # noqa: E402
from _compose import residency_planner as rp  # noqa: E402
from ctx_core import run_residency_manifest  # noqa: E402
from ctx_core.residency_planner import evaluate_residency_manifest  # noqa: E402

_FIXTURE = _REPO_ROOT / "harness-context-economizer" / "fixtures" / "residency_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "residency_planner_kg_chain.json"
_CLI = _REPO_ROOT / "harness-context-economizer" / ".agents" / "skills" / "token-economizer" / "scripts" / "ctx_cli.py"


def test_fixture_cases_and_dual_surface_wiring() -> None:
    report = run_residency_manifest(_FIXTURE, as_of_utc="2026-12-26T12:00:00Z")
    assert report["case_id"] == "Case-Residency-1"
    assert report["absence_claimable"] is False
    assert set(report["wired_surfaces"]) == {"context_economizer", "knowledge_image_mount"}
    assert set(report["de_scoped_surfaces"]) == {
        "skill_runtime_loader",
        "live_drive_archive_tier",
        "live_model_kv_cache",
    }

    by_id = {c["case_id"]: c for c in report["cases"]}

    # (a) working set fits hot
    a = by_id["case-a-fits-hot"]
    assert a["verdict"] == "planned"
    assert a["eviction_count"] == 0
    assert a["hot_hits"] == 3
    assert a["hot_misses"] == 0
    assert a["absence_claimable"] is False

    # (b) overflow evicts coldest with receipt
    b = by_id["case-b-overflow-evicts-coldest"]
    assert b["verdict"] == "planned"
    assert b["swaps_executed"] == 1
    ev_b = [e for e in b["evictions"] if e["item_id"] == "ctx-hot-b" and e["reason"] == "adaptive_swap_eviction"]
    assert len(ev_b) == 1
    assert ev_b[0]["measured_last_use_step"] == 0
    assert ev_b[0]["measured_hit_count"] == 1
    assert ev_b[0]["to_tier"] == "warm"
    assert ev_b[0]["absence_claimable"] is False

    # (c) profile pre-fill hits (claim, never truth)
    c = by_id["case-c-profile-prefill-hits"]
    assert c["verdict"] == "planned"
    assert c["profile_status"] == "fresh"
    assert c["profile_is_claim_not_truth"] is True
    assert set(c["prefilled_hot_ids"]) == {"ctx-item-c", "ctx-item-a"}
    assert c["hot_hits"] == 3
    assert c["hot_misses"] == 0

    # (d) miss reads unknown
    d = by_id["case-d-miss-reads-unknown"]
    assert d["verdict"] == "partial"
    assert d["hot_hits"] == 1
    assert d["hot_misses"] == 1
    assert d["unresident_misses"] == 1
    assert d["unknown_item_misses"] == ["ctx-missing-item"]
    assert d["absence_claimable"] is False

    # (e) adaptation-off static
    e = by_id["case-e-adaptation-off-static"]
    assert e["verdict"] == "planned"
    assert e["adaptation_mode"] == "off"
    assert e["swaps_executed"] == 0
    assert e["adaptation_regressed"] is False
    assert math.isclose(e["active_hot_hit_rate"], e["static_baseline_hot_hit_rate"])

    # (f) harmful adaptation surfaced
    f = by_id["case-f-harmful-adaptation-surfaced"]
    assert f["verdict"] == "degraded_regressed"
    assert f["adaptation_regressed"] is True
    assert f["recommended_action"] == "disable_adaptation"
    assert math.isclose(f["active_hot_hit_rate"], 0.0)
    assert math.isclose(f["static_baseline_hot_hit_rate"], 0.5)
    assert f["hit_rate_delta"] == -0.5
    assert f["label_contradicts_shape"] is True

    # (g) verified knowledge_image_mount bridge
    g = by_id["case-g-knowledge-image-mount"]
    assert g["surface"] == "knowledge_image_mount"
    assert g["verdict"] == "planned"
    assert g["hot_hits"] == 2
    assert g["warm_hits"] == 1
    assert g["knowledge_mount_meta"]["claim_proven"] is False
    assert g["knowledge_mount_meta"]["absence_claimable"] is False

    # KG export: code-derived counts, verbatim verdicts & never upgraded
    kg = report["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert report["kg_triples_count"] == kg["triple_count"]
    assert kg["absence_claimable"] is False
    verdicts = {t["object"] for t in kg["triples"] if t["predicate"] == "residency_verdict"}
    assert verdicts == {"planned", "partial", "degraded_regressed"}
    abs_flags = {t["object"] for t in kg["triples"] if t["predicate"] == "residency_absence_claimable"}
    assert abs_flags == {"false"}
    reg_flags = {t["object"] for t in kg["triples"] if t["predicate"] == "residency_adaptation_regressed"}
    assert reg_flags == {"true", "false"}


def test_tampered_knowledge_image_mount_rejected() -> None:
    manifest = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    ki_case = next(c for c in manifest["cases"] if c["case_id"] == "case-g-knowledge-image-mount")
    mounted = ki.mount_image(ki_case["knowledge_image_manifest"], as_of="2026-12-26T12:00:00Z")
    assert mounted["knowledge_status"] == "mounted"
    assert mounted["mounted"] is True

    tampered = copy.deepcopy(mounted)
    tampered["entries"][0]["content"] = "tampered"
    with pytest.raises(rp.ResidencyPlannerFailure, match="invalid_knowledge_mount"):
        rp.build_items_from_knowledge_mount(tampered)

    claim_flip = copy.deepcopy(mounted)
    claim_flip["claim_proven"] = True
    claim_flip["mount_seal"] = ki.compute_mount_seal(claim_flip)
    with pytest.raises(rp.ResidencyPlannerFailure):
        rp.build_items_from_knowledge_mount(claim_flip)


def test_cli_recipe_and_card_parity(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_CLI), "residency-plan", str(_FIXTURE), "--as-of", "2026-12-26T12:00:00Z", "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_id"] == "Case-Residency-1"
    assert out["absence_claimable"] is False

    # Validate & run KG recipe
    subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(_RECIPE)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    run_dir = tmp_path / "rs_run"
    receipt_path = run_dir / "receipt.json"
    subprocess.run(
        [
            sys.executable,
            str(_REPO_ROOT / "_compose" / "compose_cli.py"),
            "run",
            str(_RECIPE),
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
    inspect_proc = subprocess.run(
        [
            sys.executable,
            str(_REPO_ROOT / "_compose" / "compose_cli.py"),
            "inspect-receipt",
            str(receipt_path),
            "--run-dir",
            str(run_dir),
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    inspected = json.loads(inspect_proc.stdout)
    assert inspected["verified"] is True
    assert inspected["recipe_id"] == "residency_planner_kg_chain"
    assert "conn:context-economizer-residency-manifest-json" in inspected["connections_used"]

    # CARD parity & wired/de-scoped limitation assertions
    c1 = (_REPO_ROOT / "harness-context-economizer" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-context-economizer.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "residency-plan",
        "context_economizer",
        "knowledge_image_mount",
        "skill_runtime_loader",
        "live_drive_archive_tier",
        "live_model_kv_cache",
        "absence_claimable: false",
        "recipes/residency_planner_kg_chain.json",
        "PROFILE_SEED_SCORE_CAP",
        "unbudgeted_item_cost_metadata_only",
    ):
        assert phrase in c1


def test_wrapper_manifest_strictness_item0() -> None:
    base = json.loads(_FIXTURE.read_text(encoding="utf-8"))

    # Every KG triple exported by wrapper is source_rederived
    report = evaluate_residency_manifest(base, as_of_utc="2026-12-26T12:00:00Z")
    ver_vals = {
        t["object"] for t in report["kg_triples"]["triples"] if t["predicate"] == "residency_export_verification"
    }
    assert ver_vals == {"source_rederived"}

    # Duplicate case_id rejected (no double-counted case_count or triples)
    dup = copy.deepcopy(base)
    dup["cases"].append(copy.deepcopy(dup["cases"][0]))
    with pytest.raises(rp.ResidencyPlannerFailure, match="duplicate_case_id"):
        evaluate_residency_manifest(dup, as_of_utc="2026-12-26T12:00:00Z")

    # Unknown manifest key blocked
    uk_man = copy.deepcopy(base)
    uk_man["ignore_budget"] = True
    with pytest.raises(rp.ResidencyPlannerFailure, match="unknown_key"):
        evaluate_residency_manifest(uk_man, as_of_utc="2026-12-26T12:00:00Z")

    # Unknown case keys (pin_all, ignore_budget, any unknown) blocked at wrapper level
    for bad_key in ("pin_all", "ignore_budget", "mystery_flag"):
        uk_case = copy.deepcopy(base)
        uk_case["cases"][0][bad_key] = True
        with pytest.raises(rp.ResidencyPlannerFailure, match="unknown_key"):
            evaluate_residency_manifest(uk_case, as_of_utc="2026-12-26T12:00:00Z")

    # Wrong types for case_id / fleet_id rejected (not coerced via str())
    bad_cid = copy.deepcopy(base)
    bad_cid["case_id"] = 12345
    with pytest.raises(rp.ResidencyPlannerFailure, match="type_error"):
        evaluate_residency_manifest(bad_cid, as_of_utc="2026-12-26T12:00:00Z")

    bad_fid = copy.deepcopy(base)
    bad_fid["fleet_id"] = ["fleet-a"]
    with pytest.raises(rp.ResidencyPlannerFailure, match="type_error"):
        evaluate_residency_manifest(bad_fid, as_of_utc="2026-12-26T12:00:00Z")

    bad_inner_cid = copy.deepcopy(base)
    bad_inner_cid["cases"][0]["case_id"] = True
    with pytest.raises(rp.ResidencyPlannerFailure, match="type_error"):
        evaluate_residency_manifest(bad_inner_cid, as_of_utc="2026-12-26T12:00:00Z")

    # Falsy wrong type for tier_budgets rejected (not coerced via `or {}`)
    bad_tb = copy.deepcopy(base)
    bad_tb["cases"][0]["tier_budgets"] = False
    with pytest.raises(rp.ResidencyPlannerFailure, match="type_error"):
        evaluate_residency_manifest(bad_tb, as_of_utc="2026-12-26T12:00:00Z")
