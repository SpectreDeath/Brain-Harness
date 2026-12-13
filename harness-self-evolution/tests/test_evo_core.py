"""Tests for pure-stdlib _tools/evo_core and evo_cli.py."""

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

from evo_core import (
    TargetFailure,
    audit_evolution_rollback_safety,
    diagnose_harness_directory,
    evaluate_compass_r3_candidates,
    inspect_evo_bundle,
    reflect_file,
    run_evo_pipeline,
)


def test_diagnostics_compass_r3_and_reflection() -> None:
    diag = diagnose_harness_directory(HARNESS_ROOT)
    d = diag["facets"]["harness_diagnostics"]["data"]
    assert d["all_5_parts_present"] is True
    assert d["all_4_gates_present"] is True

    refl = reflect_file(HARNESS_ROOT / "fixtures" / "trajectories.json", min_recurrence=2)
    r = refl["facets"]["endogenous_reflection"]["data"]
    assert r["auto_adopted"] is False
    assert r["staged_proposal_count"] == 1
    assert "missing_characterization_test" in r["staged_proposals"][0]["cue"]

    comp = evaluate_compass_r3_candidates([
        {"candidate_id": "good", "reward_uplift": 0.12, "generalization_score": 0.85, "token_overhead_ratio": 0.0, "blast_radius_files": 3},
        {"candidate_id": "bad_reg", "reward_uplift": 0.30, "generalization_score": 0.90, "regression_detected": True},
    ])
    c = comp["facets"]["compass_r3"]["data"]
    assert c["admissible_count"] == 1
    assert c["selected_candidate"] == "good"


def test_bundle_tamper_and_pipeline_cli() -> None:
    report = run_evo_pipeline(HARNESS_ROOT / "fixtures" / "evo_manifest.json")
    assert report["case_id"] == "EVO-DEMO-001"
    assert report["compass_summary"]["selected_candidate"] == "mut-prompt-trim"
    assert report["reflection_summary"]["auto_adopted"] is False
    assert report["kg_triples"]["schema"] == "evo_core.kg_triples/1"

    info = inspect_evo_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_evo_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "harness-compass" / "scripts" / "evo_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "evo_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "EVO-DEMO-001"


def test_evolution_rollback_safety_audit(tmp_path: Path) -> None:
    workdir = tmp_path / "repo"
    ext_snap = tmp_path / "snapshots"
    ok = audit_evolution_rollback_safety({
        "workdir": str(workdir),
        "snapshot_store_dir": str(ext_snap),
        "core_fsmonitor_disabled": True,
        "uses_alternates": True,
        "writes_target_git": False,
        "conflict_guard_enabled": True,
    })["facets"]["rollback_safety"]["data"]
    assert ok["valid"] is True

    bad = audit_evolution_rollback_safety({
        "workdir": str(workdir),
        "snapshot_store_dir": str(workdir / ".snapshots"),
        "core_fsmonitor_disabled": False,
        "uses_alternates": False,
        "writes_target_git": True,
        "conflict_guard_enabled": False,
    })["facets"]["rollback_safety"]["data"]
    assert bad["valid"] is False
    assert len(bad["violations"]) == 5
