"""Tests for Meta-Harness outer-loop primitives in _tools/evo_core/meta_harness_loop.py & evo_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_PATH = HARNESS_ROOT / ".agents" / "skills" / "harness-compass" / "scripts" / "evo_cli.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from evo_core import (  # noqa: E402
    TargetFailure,
    check_dead_end_traps_gate,
    evaluate_frontier_promotion,
    index_candidate_filesystem,
    plan_fork_round_and_diversity,
    repair_corrupted_toolcall_json,
)


def test_blended_promotion_rule_noise_margin_and_transfer_tags() -> None:
    incumbent = [
        {"pooled_criterion_rate": 72.8, "all_pass_rate": 0.0, "tokens_per_million": 1.8},
        {"pooled_criterion_rate": 72.5, "all_pass_rate": 0.0, "tokens_per_million": 1.8},
        {"pooled_criterion_rate": 73.1, "all_pass_rate": 0.0, "tokens_per_million": 1.8},
    ]
    winner_trials = [
        {"pooled_criterion_rate": 79.0, "all_pass_rate": 4.2, "tokens_per_million": 1.8},
        {"pooled_criterion_rate": 79.4, "all_pass_rate": 4.2, "tokens_per_million": 1.8},
        {"pooled_criterion_rate": 79.2, "all_pass_rate": 4.2, "tokens_per_million": 1.8},
    ]
    env = evaluate_frontier_promotion(
        incumbent_trials=incumbent,
        candidate_trials=winner_trials,
        candidate_id="deliverable_landing_gate",
        mechanism_kind="code_deliverable_gate",
    )
    data = env["facets"]["meta_harness_promotion"]["data"]
    assert data["promoted"] is True
    assert data["blended_delta"] > 8.0
    assert data["expected_transfer"] == "cross_family_likely"
    assert data["warnings"] == []

    # Small noisy improvement below min_delta=1.0 is rejected
    noisy_trials = [{"pooled_criterion_rate": 73.2, "all_pass_rate": 0.0, "tokens_per_million": 1.8}] * 3
    env_noisy = evaluate_frontier_promotion(
        incumbent_trials=incumbent,
        candidate_trials=noisy_trials,
        candidate_id="noisy_tweak",
        mechanism_kind="prompt_playbook",
        is_mixed_edit=True,
    )
    ndata = env_noisy["facets"]["meta_harness_promotion"]["data"]
    assert ndata["promoted"] is False
    assert ndata["is_confounded_mixed_edit"] is True
    assert ndata["expected_transfer"] == "confounded_low_transfer"
    assert any("Confounded" in w for w in ndata["warnings"])


def test_held_out_leakage_guard_and_toolcall_json_repair(tmp_path: Path) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_frontier_promotion(
            incumbent_trials=[{"pooled_criterion_rate": 63.1, "all_pass_rate": 0.0}],
            candidate_trials=[{"pooled_criterion_rate": 90.0, "all_pass_rate": 10.0}],
            touched_paths=["data/held_out_test_split/task_01.json"],
        )
    assert exc.value.failure_kind == "integrity"

    corrupted = 'log prefix\n```json\n{"action": "write", "args": {"path": "output/memo.md",}}\n```'
    parsed, repairs = repair_corrupted_toolcall_json(corrupted)
    assert parsed == {"action": "write", "args": {"path": "output/memo.md"}}
    assert "stripped_markdown_fence" in repairs
    assert "removed_trailing_commas" in repairs

    truncated = '{"action": "patch", "items": [1, 2'
    parsed2, repairs2 = repair_corrupted_toolcall_json(truncated)
    assert parsed2 == {"action": "patch", "items": [1, 2]}
    assert any("closed_" in r for r in repairs2)

    # Filesystem candidate archive indexing + CLI smoke
    cand_dir = tmp_path / "archive" / "cand_001"
    (cand_dir / "traces").mkdir(parents=True)
    (cand_dir / "harness.py").write_text("def run(): pass\n", encoding="utf-8")
    (cand_dir / "scores.json").write_text('{"pooled": 79.2}\n', encoding="utf-8")
    (cand_dir / "traces" / "task_01.log").write_text("ERROR: file saved in scratch/ not output/\n", encoding="utf-8")

    idx_env = index_candidate_filesystem(tmp_path / "archive")
    idata = idx_env["facets"]["history_index"]["data"]
    assert idata["candidate_count"] == 1
    assert idata["indexed_files"] == 3
    assert "ERROR: file saved in scratch/ not output/" in idata["trace_clues"][0]["error_snippets"][0]

    proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "index-history", str(tmp_path / "archive")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert json.loads(proc.stdout)["facets"]["history_index"]["data"]["candidate_count"] == 1


def test_fork_round_diversity_and_dead_end_traps_gate(tmp_path: Path) -> None:
    fork_env = plan_fork_round_and_diversity(
        [
            {"lane_id": "trunk", "official_score": 2.365, "score": 2.36, "consecutive_misses": 0, "keeps_since_seed": ["k1"]},
            {"lane_id": "smallt", "score": 2.34, "consecutive_misses": 3, "keeps_since_seed": ["k2"]},
            {"lane_id": "d16moe", "score": 2.31, "consecutive_misses": 6, "keeps_since_seed": []},
        ],
        traps=[{"mechanism_tag": "side_streams", "reason_died": "-2.1 us overhead", "measured_delta": -0.02}],
        explore_ratio=0.25,
    )
    fdata = fork_env["facets"]["fork_round_plan"]["data"]
    assert fdata["leader_lane_id"] == "trunk"
    assert fdata["explore_lane_count"] >= 1
    by_lane = {a["lane_id"]: a for a in fdata["assignments"]}
    assert by_lane["trunk"]["empty_handoff"] is False
    assert by_lane["smallt"]["empty_handoff"] is True
    assert by_lane["smallt"]["seed_from_leader"] == "trunk"
    assert by_lane["smallt"]["remerge_checklist"] == ["k2"]
    assert by_lane["d16moe"]["ambition_tier"] == "fresh_explore"
    assert by_lane["d16moe"]["seed_from_leader"] is None

    traps = [{"mechanism_tag": "side_streams", "base_sha": "abc123", "measured_delta": -0.02, "kill_bar": 0.01, "reason_died": "launch overhead"}]
    blocked = check_dead_end_traps_gate({"candidate_id": "c1", "mechanism_tag": "side_streams"}, traps)
    bdata = blocked["facets"]["dead_end_trap_gate"]["data"]
    assert bdata["allowed"] is False
    assert bdata["verdict"] == "BLOCKED_DEAD_END_TRAP"

    justified = check_dead_end_traps_gate(
        {
            "candidate_id": "c2",
            "mechanism_tag": "side_streams",
            "retry_override": {
                "reason_died_acknowledged": "launch overhead",
                "why_no_longer_holds": "graph capture batches launches in single node",
            },
        },
        traps,
    )
    jdata = justified["facets"]["dead_end_trap_gate"]["data"]
    assert jdata["allowed"] is True
    assert jdata["verdict"] == "RETRY_JUSTIFIED"

    # CLI smoke for fork-round & check-traps
    fork_spec = tmp_path / "fork.json"
    fork_spec.write_text(json.dumps({"lanes": [{"lane_id": "trunk", "score": 1.2}, {"lane_id": "alt", "score": 1.0, "consecutive_misses": 4}]}), encoding="utf-8")
    p1 = subprocess.run([sys.executable, str(CLI_PATH), "fork-round", str(fork_spec)], capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(p1.stdout)["facets"]["fork_round_plan"]["data"]["leader_lane_id"] == "trunk"

    trap_spec = tmp_path / "trap_gate.json"
    trap_spec.write_text(json.dumps({"candidate": {"candidate_id": "c3", "mechanism_tag": "l2_prefetch"}, "traps": traps}), encoding="utf-8")
    p2 = subprocess.run([sys.executable, str(CLI_PATH), "check-traps", str(trap_spec)], capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(p2.stdout)["facets"]["dead_end_trap_gate"]["data"]["verdict"] == "CLEAR"
