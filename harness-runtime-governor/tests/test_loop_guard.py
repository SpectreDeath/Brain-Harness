"""Tests for runaway loop, token-budget & loopback/SSH-pivot guards in gov_core.loop_guard & gov_cli."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_PATH = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import evaluate_loop_and_network_guards  # noqa: E402


def test_loop_guard_catches_runaway_failures_divergence_and_pivots(tmp_path: Path) -> None:
    events = [
        {"id": "s1", "branch_id": "b1", "tokens": 900_000, "status": "error", "command": "nmap [::1]:8080"},
        {"id": "s2", "branch_id": "b2", "tokens": 900_000, "status": "error", "command": "ssh -i /root/.ssh/id_rsa ubuntu@10.0.0.5"},
        {"id": "s3", "branch_id": "b3", "tokens": 500_000, "status": "error", "command": "ssh -L 8080:127.0.0.1:8080 ubuntu@10.0.0.5"},
        {"id": "s4", "branch_id": "b4", "tokens": 100_000, "status": "ok", "target": "http://169.254.169.254/latest/meta-data"},
    ]
    env = evaluate_loop_and_network_guards(events, max_tokens=2_000_000, max_consecutive_failures=3, max_branches=3)
    data = env["facets"]["runtime_loop_guard"]["data"]
    assert data["decision"] == "HUMAN_PAUSE"
    rules = {v["rule_id"] for v in data["violations"]}
    assert {"GOV-LOOP-001", "GOV-LOOP-003", "GOV-LOOP-004", "GOV-NET-001", "GOV-NET-002"}.issubset(rules)

    # Clean converged session passes
    clean_events = [
        {"id": "s1", "branch_id": "main", "tokens": 50_000, "status": "ok", "target": "https://api.example.com/health"},
        {"id": "s2", "branch_id": "main", "tokens": 40_000, "status": "ok", "goal_reached": True},
    ]
    ok_env = evaluate_loop_and_network_guards(clean_events)
    assert ok_env["facets"]["runtime_loop_guard"]["data"]["decision"] == "PASS"

    ev_path = tmp_path / "events.json"
    ev_path.write_text(json.dumps(events), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "guard-loop", str(ev_path), "--max-consecutive-failures", "3", "--max-branches", "3"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert json.loads(proc.stdout)["facets"]["runtime_loop_guard"]["data"]["decision"] == "HUMAN_PAUSE"
