"""Tests for Dec 14 adoption Tracks 1, 2 & 6 in `_compose`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.benchmark import compare_benchmark_runs, evaluate_scenario_pack
from _compose.cards import render_llms_index
from _compose.dag_runner import run_recipe, validate_step_timeout
from _compose.io_guard import Budgets, ComposeFailure
from _compose.microkernel import build_execution_guidance, load_microkernel


def test_microkernel_tool_scoped_guidance_and_depth_suppression() -> None:
    mk = load_microkernel(REPO_ROOT / "harness-reverse-engineering")
    mk_scoped = {
        **mk,
        "task_loop": {
            **(mk.get("task_loop") or {}),
            "stages": [
                {"name": "triage", "required_tools": ["re_triage"]},
                {"name": "romfs_carve", "required_tools": ["romfs", "missing_ghidra_bridge"]},
            ],
        },
        "snap_protocol": {
            "snap_rules": [
                {"target_harness": "harness-security-forensics"},
                {"target_harness": "harness-ontology-spider"},
            ]
        },
    }

    g_filtered = build_execution_guidance(
        mk_scoped,
        "inspect firmware blob",
        enabled_tools={"re_triage", "romfs"},
        disabled_harnesses={"harness-ontology-spider"},
    )
    assert g_filtered.should_inject is True
    assert len(g_filtered.selected_stages) == 1
    assert g_filtered.selected_stages[0]["name"] == "triage"
    assert g_filtered.snap_targets == ("harness-security-forensics",)
    assert any("missing_tools:missing_ghidra_bridge" in r for r in g_filtered.suppressed_guidance_reasons)
    assert "snap_disabled:harness-ontology-spider" in g_filtered.suppressed_guidance_reasons

    g_disabled = build_execution_guidance(mk_scoped, "inspect", disabled_harnesses={mk["harness"]})
    assert g_disabled.should_inject is False
    assert g_disabled.selected_stages == ()
    assert any("harness_disabled:" in r for r in g_disabled.suppressed_guidance_reasons)

    g_max_depth = build_execution_guidance(mk_scoped, "inspect", at_max_depth=True)
    assert g_max_depth.should_inject is False
    assert g_max_depth.selected_stages == ()
    assert g_max_depth.suppressed_guidance_reasons == ("at_max_depth",)


def test_dag_runner_step_timeout_bounds_prelaunch() -> None:
    assert validate_step_timeout(1) == 1
    assert validate_step_timeout(3600) == 3600

    for bad in (0, -5, True, 3601, 1 << 64, "30"):
        with pytest.raises(ComposeFailure) as exc:
            validate_step_timeout(bad)
        assert exc.value.failure_kind == "selection"

    # Pre-launch check prevents run_step execution on out-of-bounds Budgets.
    launched = False

    def _never_called(*_args, **_kwargs):
        nonlocal launched
        launched = True
        return (0, "{}", "")

    bad_budgets = Budgets(step_timeout_seconds=1 << 64)
    with pytest.raises(ComposeFailure) as run_exc:
        run_recipe(
            REPO_ROOT / "recipes" / "cloud_security_kg_chain.json",
            workspace_root=REPO_ROOT,
            budgets=bad_budgets,
            executor=_never_called,
        )
    assert run_exc.value.failure_kind == "selection"
    assert launched is False


def test_benchmark_seeded_prior_events_and_comparability(tmp_path: Path) -> None:
    mem_path = REPO_ROOT / "cards" / "snap_memory.json"
    before_bytes = mem_path.read_bytes()

    pack = {
        "scenarios": [
            {
                "id": "SC-SEED-01",
                "category": "firmware",
                "query": "carve romfs binary headers",
                "expected_harnesses": ["harness-reverse-engineering"],
                "prior_events": [
                    {
                        "query": "carve romfs binary headers",
                        "harness_chain": ["harness-reverse-engineering"],
                        "outcome": "ok",
                    }
                ],
            },
            {
                "id": "SC-BASE-02",
                "category": "security",
                "query": "audit kubernetes rbac security policy",
                "expected_harnesses": ["harness-cloud-k8s-audit"],
            },
        ]
    }
    pack_file = tmp_path / "pack.json"
    pack_file.write_text(json.dumps(pack), encoding="utf-8")

    baseline = evaluate_scenario_pack(
        REPO_ROOT,
        scenarios_path=pack_file,
        strategies=("onto_graph_memory",),
    )
    assert baseline["scenario_count"] == 2
    # Must never mutate cards/snap_memory.json during scenario runs.
    assert mem_path.read_bytes() == before_bytes

    # Identical report is comparable & passes
    same = compare_benchmark_runs(baseline, baseline)
    assert same["comparability"] == "comparable"
    assert same["outcome"] == "pass"
    assert same["gate_passed"] is True

    # Incomparable ablations fail when on_incomparable="fail"
    diff_abl = {**baseline, "ablations": {**baseline["ablations"], "disable_inhibitory": True}}
    inc = compare_benchmark_runs(baseline, diff_abl, on_incomparable="fail")
    assert inc["comparability"] == "incomparable"
    assert inc["outcome"] == "incomparable"
    assert inc["gate_passed"] is False

    # Per-task regression while aggregate improves -> task_regression (warn vs fail)
    cand_details = []
    for row in baseline["details"]:
        r = dict(row)
        if r["scenario_id"] == "SC-SEED-01":
            r["top_k_f1"] = 0.25
        else:
            r["top_k_f1"] = 1.0
        cand_details.append(r)
    base_eq_details = [{**dict(r), "top_k_f1": 0.5} for r in baseline["details"]]
    base_mod = {**baseline, "details": base_eq_details}
    cand_mod = {**baseline, "details": cand_details}

    warn_cmp = compare_benchmark_runs(base_mod, cand_mod, on_task_regression="warn")
    assert warn_cmp["outcome"] == "task_regression"
    assert warn_cmp["gate_passed"] is True
    assert len(warn_cmp["task_regressions"]) == 1

    fail_cmp = compare_benchmark_runs(base_mod, cand_mod, on_task_regression="fail")
    assert fail_cmp["gate_passed"] is False

    golden_cmp = compare_benchmark_runs(base_mod, cand_mod, golden_ids=("SC-SEED-01",), on_task_regression="warn")
    assert golden_cmp["outcome"] == "golden_failure"
    assert golden_cmp["gate_passed"] is False


def test_cards_render_llms_index_covers_all_harnesses() -> None:
    index_txt = render_llms_index(REPO_ROOT)
    assert "# Spawned Harnesses" in index_txt
    assert "(cards/harness-reverse-engineering.md)" in index_txt
    assert "(cards/harness-portal-hub.md)" in index_txt
    assert index_txt.count("](cards/harness-") == 28
    # Every harness line includes its charter purpose summary
    assert "Conduct passive open-source intelligence investigations" in index_txt
