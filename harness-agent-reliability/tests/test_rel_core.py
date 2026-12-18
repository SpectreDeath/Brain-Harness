"""Tests for pure-stdlib _tools/rel_core and rel_cli.py."""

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

from rel_core import (
    TargetFailure,
    audit_retry_trace,
    audit_uncertainty_3layer,
    classify_failure_retry,
    compute_calibration_report,
    evaluate_5level_reliability,
    evaluate_aa_keep_gate,
    evaluate_confidence_band,
    evaluate_gate_comparability,
    inspect_rel_bundle,
    paired_t_test_regression,
    run_rel_pipeline,
    verify_independence_and_status,
)


def test_calibration_ece_brier_and_aspest_band() -> None:
    assert evaluate_confidence_band(0.42)["action"] == "ABSTAIN"
    assert evaluate_confidence_band(0.65)["action"] == "ESCALATE_HUMAN"
    assert evaluate_confidence_band(0.91)["action"] == "ACCEPT"

    cal = json.loads((HARNESS_ROOT / "fixtures" / "calibration.json").read_text(encoding="utf-8"))
    env = compute_calibration_report(cal["probabilities"], cal["labels"])
    m = env["facets"]["calibration_metrics"]["data"]
    assert m["accuracy"] == 1.0
    assert m["ece"] < 0.25
    assert m["brier_score"] < 0.1


def test_uncertainty_3layer_and_overconfidence_interception() -> None:
    u = audit_uncertainty_3layer(
        top_probs=[0.55, 0.45],
        rollout_answers=["yes", "no", "maybe"],
        response_text="This is 100% guaranteed to work.",
    )
    d = u["facets"]["uncertainty_interception"]["data"]
    assert d["overconfidence_mismatch"] is True
    assert d["intercepted"] is True
    assert d["band_decision"]["action"] == "ABSTAIN"

    empty_rollouts = audit_uncertainty_3layer(
        top_probs=[0.95, 0.05],
        rollout_answers=[],
        response_text="Checking.",
    )["facets"]["uncertainty_interception"]["data"]
    assert empty_rollouts["layer2_rollout_agreement"] == 0.0
    assert empty_rollouts["band_decision"]["action"] != "ACCEPT"


def test_paired_ttest_and_5level_gate() -> None:
    reg = paired_t_test_regression([0.85, 0.87, 0.86, 0.88], [0.60, 0.61, 0.59, 0.62])
    assert reg["facets"]["paired_regression"]["data"]["verdict"] == "REGRESSION"

    small_df = paired_t_test_regression([0.0, 0.0], [0.6, 1.4])["facets"]["paired_regression"]["data"]
    assert small_df["t_statistic"] == pytest.approx(2.5, abs=1e-6)
    assert abs(small_df["p_value_approx"] - 0.2422) < 0.002
    assert small_df["verdict"] == "NEUTRAL"

    blk = evaluate_5level_reliability({"levels": {"L1_structural": 0.9, "L2_contract": 0.4}})
    assert blk["facets"]["reliability_gate"]["data"]["release_gate"] == "BLOCK"


def test_bundle_tamper_and_pipeline_cli() -> None:
    report = run_rel_pipeline(HARNESS_ROOT / "fixtures" / "rel_manifest.json")
    assert report["case_id"] == "REL-DEMO-001"
    assert report["gate_summary"]["release_gate"] == "PASS"
    assert report["regression_summary"]["verdict"] == "UPLIFT"
    assert report["kg_triples"]["schema"] == "rel_core.kg_triples/1"

    info = inspect_rel_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 4

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_rel_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "agentic-reliability-harness" / "scripts" / "rel_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "rel_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "REL-DEMO-001"


def test_aa_calibrated_keep_gate_and_cli(tmp_path: Path) -> None:
    # Unanimous gain beating A/A floor + passing fresh confirmation -> KEEP
    keep_env = evaluate_aa_keep_gate(
        aa_ratios=[1.002, 0.997, 1.001],
        discovery_gains=[0.008, 0.011, 0.009],
        confirmation_gains=[0.007, 0.010, 0.008],
        candidate_aa_deltas=[0.001, -0.002, 0.001],
        cold_compile_seconds=12.0,
        max_cold_compile_seconds=30.0,
    )
    kd = keep_env["facets"]["aa_keep_gate"]["data"]
    assert kd["verdict"] == "KEEP"
    assert kd["keep"] is True
    assert kd["noise_floor"] == 0.003

    # Median beats floor, but one discovery run is negative -> REJECT
    split_env = evaluate_aa_keep_gate(
        aa_deltas=[0.003, -0.002],
        discovery_gains=[0.010, 0.012, -0.001],
        confirmation_gains=[0.010, 0.011, 0.009],
    )
    assert split_env["facets"]["aa_keep_gate"]["data"]["verdict"] == "REJECT"

    # Missing confirmation -> NEEDS_CONFIRMATION (never premature KEEP)
    pend_env = evaluate_aa_keep_gate(
        aa_deltas=[0.002],
        discovery_gains=[0.010, 0.012, 0.011],
    )
    assert pend_env["facets"]["aa_keep_gate"]["data"]["verdict"] == "NEEDS_CONFIRMATION"

    # CLI smoke test
    spec = tmp_path / "aa_keep.json"
    spec.write_text(
        json.dumps({
            "aa_deltas": [0.002, -0.004, 0.001],
            "discovery_gains": [0.009, 0.011, 0.010],
            "confirmation_gains": [0.008, 0.009, 0.007],
        }),
        encoding="utf-8",
    )
    cli = HARNESS_ROOT / ".agents" / "skills" / "agentic-reliability-harness" / "scripts" / "rel_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "aa-keep-gate", str(spec)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["facets"]["aa_keep_gate"]["data"]["verdict"] == "KEEP"


def test_verifier_independence_and_confirmation_gate(tmp_path: Path) -> None:
    parts = {
        "claude": {"kind": "model", "provider": "anthropic"},
        "claude_2": {"kind": "model", "provider": "anthropic"},
        "gpt": {"kind": "model", "provider": "openai"},
        "ext_human": {"kind": "human"},
    }
    # Model-only agreement cannot claim independently-confirmed; self-verify and wrong provider class are caught
    bad = verify_independence_and_status(
        {
            "id": "RES-1",
            "author": "claude",
            "status": "independently-confirmed",
            "artifacts": [{"path": "out.json", "sha256": "aaa"}, {"path": "out.json", "sha256": "bbb"}],
        },
        [
            {"verifier": "claude", "method": "reproduction", "outcome": "confirms", "independence": {"class": "self"}},
            {"verifier": "claude_2", "method": "reproduction", "outcome": "confirms", "independence": {"class": "cross-provider-model"}},
            {"verifier": "gpt", "method": "review", "outcome": "confirms", "independence": {"class": "human-external"}},
        ],
        participants=parts,
    )
    bdata = bad["facets"]["independence_audit"]["data"]
    assert bdata["compliant"] is False
    codes = {v["code"] for v in bdata["violations"]}
    assert {"VERIFY", "IND", "CONF", "ARTIFACT"} <= codes

    # External human reproduction passes independently-confirmed
    good = verify_independence_and_status(
        {"id": "RES-2", "author": "claude", "status": "independently-confirmed", "artifacts": [{"path": "out.json", "sha256": "aaa"}]},
        [{"verifier": "ext_human", "method": "reproduction", "outcome": "confirms", "independence": {"class": "human-external"}}],
        participants=parts,
    )
    gdata = good["facets"]["independence_audit"]["data"]
    assert gdata["compliant"] is True
    assert gdata["verdict"] == "PASS"

    spec = tmp_path / "ind.json"
    spec.write_text(
        json.dumps({
            "target_record": {"id": "RES-2", "author": "claude", "status": "reproduced"},
            "verifications": [{"verifier": "gpt", "method": "reproduction", "outcome": "confirms", "independence": {"class": "cross-provider-model"}}],
            "participants": parts,
        }),
        encoding="utf-8",
    )
    cli = HARNESS_ROOT / ".agents" / "skills" / "agentic-reliability-harness" / "scripts" / "rel_cli.py"
    proc = subprocess.run([sys.executable, str(cli), "audit-independence", str(spec)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout)["facets"]["independence_audit"]["data"]["compliant"] is True


def test_retry_taxonomy_and_fail_closed_safety_refusal() -> None:
    non_ret = classify_failure_retry("quota_exceeded")["facets"]["retry_policy"]["data"]
    assert non_ret["decision"] == "HALT_NON_RETRYABLE"
    assert non_ret["retryable"] is False

    transient = classify_failure_retry("timeout", http_status=503, attempt=1, max_retries=3)["facets"]["retry_policy"]["data"]
    assert transient["decision"] == "RETRY_BACKOFF"
    assert transient["retryable"] is True

    refusal = classify_failure_retry("content_policy_violation", is_safety_refusal=True)["facets"]["retry_policy"]["data"]
    assert refusal["decision"] == "HALT_SAFETY_REFUSAL"
    assert refusal["keep_partial_output"] is False
    assert refusal["execute_partial_tools"] is False
    assert refusal["allow_cross_model_fallback"] is False

    bad_trace = audit_retry_trace([
        {"error_code": "content_policy_violation", "is_safety_refusal": True, "kept_partial_output": True, "retried_on_other_model": True},
        {"error_code": "invalid_api_key", "was_retried": True},
    ])["facets"]["retry_trace_audit"]["data"]
    assert bad_trace["valid"] is False
    assert len(bad_trace["violations"]) == 3


def test_gate_comparability_per_task_regression_and_golden_ids() -> None:
    base = {"t1": 0.9, "t2": 0.6, "t3": True}
    cand_improved_avg_with_task_drop = {"t1": 0.7, "t2": 1.0, "t3": True, "t4": 0.8}
    meta = {"model": "m1", "eval_v": 2, "run_id": "r1"}

    unverified = evaluate_gate_comparability(base, cand_improved_avg_with_task_drop)["facets"]["gate_comparability"]["data"]
    assert unverified["comparability"] == "unverified"

    incomparable = evaluate_gate_comparability(
        base,
        cand_improved_avg_with_task_drop,
        baseline_meta=meta,
        candidate_meta={"model": "m2", "eval_v": 2, "run_id": "r2"},
        on_incomparable="fail",
    )["facets"]["gate_comparability"]["data"]
    assert incomparable["comparability"] == "incomparable"
    assert incomparable["outcome"] == "incomparable"
    assert incomparable["gate_passed"] is False

    warned = evaluate_gate_comparability(
        base,
        cand_improved_avg_with_task_drop,
        baseline_meta=meta,
        candidate_meta={**meta, "run_id": "r2"},
        on_task_regression="warn",
    )["facets"]["gate_comparability"]["data"]
    assert warned["comparability"] == "comparable"
    assert warned["outcome"] == "task_regression"
    assert warned["gate_passed"] is True
    assert warned["new_tasks"] == ["t4"]
    assert warned["task_regressions"][0]["task_id"] == "t1"

    blocked = evaluate_gate_comparability(
        base,
        cand_improved_avg_with_task_drop,
        baseline_meta=meta,
        candidate_meta={**meta, "run_id": "r2"},
        on_task_regression="fail",
    )["facets"]["gate_comparability"]["data"]
    assert blocked["gate_passed"] is False

    golden = evaluate_gate_comparability(
        base,
        cand_improved_avg_with_task_drop,
        baseline_meta=meta,
        candidate_meta={**meta, "run_id": "r2"},
        golden_ids=("t1",),
        on_task_regression="warn",
    )["facets"]["gate_comparability"]["data"]
    assert golden["outcome"] == "golden_failure"
    assert golden["gate_passed"] is False
    assert golden["golden_failures"] == ["t1"]
