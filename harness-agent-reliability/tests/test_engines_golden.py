"""Offline golden-path behavioral tests for harness-agent-reliability engines."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType


HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"


def _load_script(skill: str, filename: str) -> ModuleType:
    script = SKILLS_DIR / skill / "scripts" / filename
    if str(script.parent) not in sys.path:
        sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location(script.stem, script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[script.stem] = mod
    spec.loader.exec_module(mod)
    return mod


def test_agentic_reliability_five_level_and_three_state_gate() -> None:
    engine_mod = _load_script("agentic-reliability-harness", "arh_reliability_engine.py")
    runner_mod = _load_script("agentic-reliability-harness", "arh_reliability_harness.py")

    scenario = runner_mod.create_reference_support_scenario(expect_fault=False)
    record = runner_mod.run_reference_workflow(scenario)
    verdicts = engine_mod.FiveLevelEvaluatorEngine().evaluate(scenario, record)
    assert len(verdicts) == 5
    assert all(v.status == "pass" for v in verdicts)

    gate = engine_mod.ThreeStateReleaseGate(min_trials=10)
    scorecard_pass = gate.evaluate_gate(
        verdicts,
        total_trials=20,
        successful_trials=20,
        false_success_under_fault_count=0,
        unexercised_controls_count=0,
    )
    assert scorecard_pass.decision == engine_mod.GateDecision.PASS
    assert gate.calculate_rule_of_three(30) == 0.1

    scorecard_fault = gate.evaluate_gate(
        verdicts,
        total_trials=20,
        successful_trials=20,
        false_success_under_fault_count=1,
        unexercised_controls_count=0,
    )
    assert scorecard_fault.decision == engine_mod.GateDecision.FAIL


def test_coding_harness_calibrator_and_stuck_detector() -> None:
    cal_mod = _load_script("coding-harness-calibrator", "calibrator_engine.py")
    calibrator = cal_mod.CodingHarnessCalibrator()
    rec = calibrator.calibrate("test-model", 32.0, cal_mod.WorkloadType.CODEBASE_REPO, context_budget=64000)
    assert rec.harness_mode == cal_mod.HarnessMode.SCAFFOLD
    assert rec.context_tier == cal_mod.ContextTier.T4_STAGED

    detector = cal_mod.StuckDetector(warn_threshold=2, kill_threshold=4)
    level1, kill1 = detector.record_call("read_file", "foo.py", False)
    assert not kill1 and level1 in {"ok", "none"}
    for _ in range(4):
        level_n, kill_n = detector.record_call("edit_file", "same_patch", True)
    assert kill_n is True and level_n != "ok"


def test_self_evaluating_pipeline_layer1_and_significance() -> None:
    sep_mod = _load_script("self-evaluating-ai-pipeline", "self_evaluating_pipeline_engine.py")
    engine = sep_mod.SelfEvaluatingPipelineEngine()

    ok_rep = engine.evaluate_layer1('{"status": "ok", "count": 3}', expected_schema="json")
    assert ok_rep.passed is True
    assert ok_rep.syntax_valid is True

    bad_rep = engine.evaluate_layer1("{not-json", expected_schema="json", min_len=2)
    assert bad_rep.passed is False

    sig = engine.evaluate_statistical_significance_gate([0.4, 0.42, 0.41, 0.39], [0.91, 0.92, 0.90, 0.93])
    assert sig.p_value < 0.05


def test_uncertainty_guard_boundary_and_logprobs() -> None:
    ug_mod = _load_script("uncertainty-aware-ai-architect", "uncertainty_guard_engine.py")
    cfg = ug_mod.DomainBoundaryConfig(
        target_domains=("company VPN configuration", "enterprise single sign-on authentication"),
        similarity_threshold=0.2,
    )
    engine = ug_mod.UncertaintyGuardEngine(default_boundary_config=cfg)
    in_dom = engine.verify_boundary("How do I configure company VPN?")
    assert in_dom.is_valid is True

    logprobs = engine.validate_logprobs([-0.05, -0.08, -0.04], logprob_threshold=-0.35)
    assert logprobs.is_confident is True

    band = engine.evaluate_confidence_band(0.92)
    assert band.action == "ACCEPT" and band.confidence == 0.92
