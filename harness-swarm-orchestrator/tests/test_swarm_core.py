"""Tests for pure-stdlib _tools/swarm_core and swarm_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from swarm_core import (
    TargetFailure,
    evaluate_independence_weighted_consensus,
    evaluate_swarm_consensus,
    inspect_swarm_bundle,
    run_swarm_pipeline,
    run_textual_backprop,
    schedule_orca_turns,
)


def test_turn_leases_hop_limits_and_consensus_voting() -> None:
    sched = schedule_orca_turns(
        [
            {"task_id": "t1", "worker": "w1", "hop_depth": 1, "worktree": "wt-shared"},
            {"task_id": "t2", "worker": "w2", "hop_depth": 5, "worktree": "wt-shared"},
        ],
        max_hop_depth=3,
    )
    d = sched["facets"]["turn_schedule"]["data"]
    assert d["settled_count"] == 1
    assert d["violation_count"] == 1
    assert len(d["violations"][0]["reasons"]) == 2

    # Condorcet cycle ballot
    cyc = evaluate_swarm_consensus([["a", "b", "c"], ["b", "c", "a"], ["c", "a", "b"]])
    assert cyc["facets"]["consensus_vote"]["data"]["condorcet_cycle_detected"] is True


def test_textual_backprop_bundle_and_cli() -> None:
    with pytest.raises(TargetFailure):
        run_textual_backprop(["a", "b"], [("a", "b"), ("b", "a")], {})

    report = run_swarm_pipeline(HARNESS_ROOT / "fixtures" / "swarm_manifest.json")
    assert report["case_id"] == "SWARM-DEMO-001"
    assert report["turn_summary"]["settled_count"] == 3
    assert report["consensus_summary"]["condorcet_winner"] == "plan_a"
    assert report["backprop_summary"]["top_attribution_node"] == "critic"
    assert report["kg_triples"]["schema"] == "swarm_core.kg_triples/1"

    info = inspect_swarm_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_swarm_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "orca-orchestrator" / "scripts" / "swarm_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "swarm_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "SWARM-DEMO-001"


def test_independence_weighted_consensus_collapses_correlated_provider(tmp_path: Path) -> None:
    # 4 clones from provider_a vote ["bad", "good"], while 2 independent voices (provider_b + human) vote ["good", "bad"]
    ballots = [["bad", "good"]] * 4 + [["good", "bad"], ["good", "bad"]]
    voters = [
        {"voter_id": f"m{i}", "kind": "model", "provider": "provider_a"} for i in range(4)
    ] + [
        {"voter_id": "m_other", "kind": "model", "provider": "provider_b"},
        {"voter_id": "h1", "kind": "human"},
    ]
    env = evaluate_independence_weighted_consensus(ballots, voters)
    d = env["facets"]["independence_consensus"]["data"]
    assert d["effective_independent_voices"] == 3
    assert d["correlated_provider_groups"] == {"model:provider_a": 4}
    assert d["raw_borda_winner"] == "bad"
    assert d["independence_weighted_winner"] == "good"
    assert d["winner_changed_after_correlation_collapse"] is True

    spec = tmp_path / "ind_ballots.json"
    spec.write_text(json.dumps({"ballots": ballots, "voters": voters}), encoding="utf-8")
    cli = HARNESS_ROOT / ".agents" / "skills" / "orca-orchestrator" / "scripts" / "swarm_cli.py"
    proc = subprocess.run([sys.executable, str(cli), "vote-independent", str(spec)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout)["facets"]["independence_consensus"]["data"]["independence_weighted_winner"] == "good"
