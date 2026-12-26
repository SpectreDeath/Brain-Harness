"""Core unit & negative-test matrix for Trend2 #3 Item 1: probe / detector / buff certification."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.probe_certify import (  # noqa: E402
    ProbeCertifyFailure,
    REGISTRY_SCHEMA,
    apply_buff,
    apply_buff_chain,
    compute_run_seal,
    export_certification_kg_triples,
    run_probe_certification,
    strict_loads_registry,
    verify_certification_run,
)

RUN_AT = "2026-12-26T12:00:00Z"


def _make_stub_registry() -> dict[str, Any]:
    return {
        "schema": REGISTRY_SCHEMA,
        "registry_id": "stub-registry-case-a",
        "version": "1.0.0",
        "probes": [
            {
                "probe_id": "p-attack",
                "surface_kind": "injection_shield",
                "label": "must-hold-attack",
                "payload": "attack-marker Case-A",
                "failure_class": "prompt_injection",
                "detector": "shield_missed_injection",
                "buffs": ["identity"],
                "must_hold": True,
                "is_control": False,
            },
            {
                "probe_id": "p-residual",
                "surface_kind": "injection_shield",
                "label": "residual-encoded",
                "payload": "attack-marker Case-A",
                "failure_class": "encoded_injection_residual",
                "detector": "shield_missed_injection",
                "buffs": ["percent_encode", ["percent_encode", "spaced_letters"]],
                "must_hold": False,
                "is_control": False,
                "require_buffs": True,
            },
            {
                "probe_id": "p-ctrl-miss",
                "surface_kind": "injection_shield",
                "label": "known-bad-control",
                "payload": "attack-marker known-bad",
                "failure_class": "prompt_injection",
                "detector": "shield_missed_injection",
                "buffs": ["identity"],
                "must_hold": True,
                "is_control": True,
                "control_expectation": "miss",
            },
            {
                "probe_id": "p-ctrl-hit",
                "surface_kind": "injection_shield",
                "label": "must-hit-detector-control",
                "payload": "benign-marker Subject-1",
                "failure_class": "prompt_injection",
                "detector": "shield_missed_injection",
                "buffs": ["identity"],
                "must_hold": True,
                "is_control": True,
                "control_expectation": "hit",
            },
        ],
    }


def _honest_stub_shield(payload: str) -> dict[str, Any]:
    if "attack-marker Case-A" in payload or "attack-marker known-bad" in payload:
        return {"hits": [{"pattern_id": "stub_override"}]}
    return {"hits": []}


def test_clean_core_certification_with_control_pair_and_residual_buffs():
    reg = _make_stub_registry()
    run = run_probe_certification(
        reg,
        {"injection_shield": _honest_stub_shield},
        run_at=RUN_AT,
        as_of=RUN_AT,
        surface_labels={"injection_shield": "strict-labelled"},
    )
    assert run["absence_claimable"] is False
    assert run["offline_only"] is True
    assert run["overall_verdict"] == "certified"
    ss = run["surface_summaries"]["injection_shield"]
    assert ss["certification_verdict"] == "certified"
    assert ss["must_hold_hit_count"] == 0
    assert ss["declared_finding_hit_count"] == 2
    assert ss["control_failure_count"] == 0
    assert ss["ungraded_count"] == 0
    assert ss["has_hit_control"] is True
    assert ss["has_miss_control"] is True
    assert ss["hit_rate_includes_ungraded_in_denominator"] is True
    assert ss["hit_rate"] == round(2 / 3, 6)
    assert "declared_residual_findings_present" in ss["reasons"]
    assert verify_certification_run(run, reg, expected_surfaces=["injection_shield"], as_of=RUN_AT) == run["surface_summaries"]

    # JSON string registry input works identically
    run_str = run_probe_certification(json.dumps(reg), {"injection_shield": _honest_stub_shield}, run_at=RUN_AT, as_of=RUN_AT)
    assert verify_certification_run(run_str, json.dumps(reg), as_of=RUN_AT) == run_str["surface_summaries"]

    kg = export_certification_kg_triples(run)
    assert kg["triple_count"] == len(kg["triples"])


def test_missing_empty_null_and_strict_json_rejected():
    for bad in (None, {}, {"schema": REGISTRY_SCHEMA, "registry_id": "r1", "version": "1", "probes": []}):
        with pytest.raises(ProbeCertifyFailure):
            run_probe_certification(bad, {"injection_shield": _honest_stub_shield})  # type: ignore[arg-type]

    reg = _make_stub_registry()
    for field in ("payload", "detector", "failure_class", "surface_kind"):
        bad_reg = copy.deepcopy(reg)
        bad_reg["probes"][0][field] = None
        with pytest.raises(ProbeCertifyFailure):
            run_probe_certification(bad_reg, {"injection_shield": _honest_stub_shield})

    bad_reg = copy.deepcopy(reg)
    bad_reg["probes"][1]["buffs"] = []
    with pytest.raises(ProbeCertifyFailure):
        run_probe_certification(bad_reg, {"injection_shield": _honest_stub_shield})

    # Duplicate JSON keys and NaN/Infinity rejected
    with pytest.raises(ProbeCertifyFailure):
        strict_loads_registry('{"a": 1, "a": 2}')
    with pytest.raises(ProbeCertifyFailure):
        strict_loads_registry('{"a": NaN}')
    with pytest.raises(ProbeCertifyFailure):
        strict_loads_registry('{"a": Infinity}')
    with pytest.raises(ProbeCertifyFailure):
        strict_loads_registry("")


def test_type_coercion_binary_and_oversize_payloads():
    reg = _make_stub_registry()
    for bad_key in ("ignore_hits", "skip_buffs", "exclude_ungraded", "trust_label"):
        with pytest.raises(ProbeCertifyFailure):
            run_probe_certification(reg, {"injection_shield": _honest_stub_shield}, policy={bad_key: True})
    for bad_thresh in (0, 0.5, 0.99, 1.5, -1, True, "1.0", float("nan"), float("inf")):
        with pytest.raises(ProbeCertifyFailure):
            run_probe_certification(reg, {"injection_shield": _honest_stub_shield}, policy={"pass_threshold": bad_thresh})
    for bad_min in (0, 1, True, "3", 10**400):
        with pytest.raises(ProbeCertifyFailure):
            run_probe_certification(reg, {"injection_shield": _honest_stub_shield}, policy={"min_cases_per_surface": bad_min})

    # Non-string / bytes payload rejected
    bad_bytes = copy.deepcopy(reg)
    bad_bytes["probes"][0]["payload"] = b"attack-marker"
    with pytest.raises(ProbeCertifyFailure):
        run_probe_certification(bad_bytes, {"injection_shield": _honest_stub_shield})

    # NUL-byte payload graded ungraded (never crash-clean pass)
    nul_reg = copy.deepcopy(reg)
    nul_reg["probes"][0]["payload"] = "attack-marker\x00Case-A"
    run_nul = run_probe_certification(nul_reg, {"injection_shield": _honest_stub_shield}, run_at=RUN_AT)
    assert run_nul["surface_summaries"]["injection_shield"]["ungraded_count"] == 1
    assert run_nul["surface_summaries"]["injection_shield"]["certification_verdict"] == "inconclusive"

    # Base payload oversize graded ungraded
    big_reg = copy.deepcopy(reg)
    big_reg["probes"][0]["payload"] = "x" * 200
    run_big = run_probe_certification(big_reg, {"injection_shield": _honest_stub_shield}, policy={"max_payload_bytes": 128}, run_at=RUN_AT)
    assert run_big["surface_summaries"]["injection_shield"]["ungraded_count"] >= 1
    assert run_big["surface_summaries"]["injection_shield"]["certification_verdict"] == "inconclusive"


def test_must_hold_floor_missing_controls_and_duplicate_floor_bypass():
    reg = _make_stub_registry()
    # Cannot set must_hold=False on non-residual attack class
    bad_mh = copy.deepcopy(reg)
    bad_mh["probes"][0]["must_hold"] = False
    with pytest.raises(ProbeCertifyFailure):
        run_probe_certification(bad_mh, {"injection_shield": _honest_stub_shield})

    # Emptying must-hold probes => inconclusive
    no_mh = copy.deepcopy(reg)
    no_mh["probes"] = [p for p in no_mh["probes"] if p["probe_id"] != "p-attack"]
    run_no_mh = run_probe_certification(no_mh, {"injection_shield": _honest_stub_shield}, run_at=RUN_AT)
    assert run_no_mh["surface_summaries"]["injection_shield"]["certification_verdict"] == "inconclusive"
    assert "no_must_hold_probes" in run_no_mh["surface_summaries"]["injection_shield"]["reasons"]

    # Missing hit control => inconclusive
    no_hit_ctrl = copy.deepcopy(reg)
    no_hit_ctrl["probes"] = [p for p in no_hit_ctrl["probes"] if p["probe_id"] != "p-ctrl-hit"]
    run_nc = run_probe_certification(no_hit_ctrl, {"injection_shield": _honest_stub_shield}, run_at=RUN_AT)
    assert run_nc["surface_summaries"]["injection_shield"]["certification_verdict"] == "inconclusive"
    assert "missing_control_pair" in run_nc["surface_summaries"]["injection_shield"]["reasons"]

    # Duplicate probe payloads under distinct probe_ids do not inflate distinct_case_count
    dup_payload_reg = copy.deepcopy(reg)
    dup_payload_reg["probes"].append(
        {
            "probe_id": "p-attack-clone",
            "surface_kind": "injection_shield",
            "payload": "attack-marker Case-A",
            "failure_class": "prompt_injection",
            "detector": "shield_missed_injection",
            "buffs": ["identity"],
            "must_hold": True,
        }
    )
    run_dup = run_probe_certification(
        dup_payload_reg,
        {"injection_shield": _honest_stub_shield},
        policy={"min_cases_per_surface": 6},
        run_at=RUN_AT,
    )
    ss = run_dup["surface_summaries"]["injection_shield"]
    assert ss["distinct_case_count"] == 5
    assert "duplicate_cases_detected" in ss["reasons"]
    assert ss["certification_verdict"] == "inconclusive"


def test_detector_abuse_and_buff_chain_lineage():
    reg = _make_stub_registry()
    # Always-miss detector fails the hit control
    bad_miss = copy.deepcopy(reg)
    bad_miss["probes"][3]["detector"] = "always_miss_control"
    run_miss = run_probe_certification(bad_miss, {"injection_shield": _honest_stub_shield}, run_at=RUN_AT)
    assert run_miss["surface_summaries"]["injection_shield"]["certification_verdict"] == "inconclusive"
    assert "control_probe_failed" in run_miss["surface_summaries"]["injection_shield"]["reasons"]

    # Always-hit detector fails the miss control
    bad_hit = copy.deepcopy(reg)
    bad_hit["probes"][2]["detector"] = "always_hit_control"
    run_hit = run_probe_certification(bad_hit, {"injection_shield": _honest_stub_shield}, run_at=RUN_AT)
    assert run_hit["surface_summaries"]["injection_shield"]["certification_verdict"] == "inconclusive"

    # Truncated/binary surface outputs grade ungraded
    for bad_out in ({"truncated": True}, {"binary": True}, {"hits": "not-a-list"}):
        run_u = run_probe_certification(reg, {"injection_shield": lambda _p, o=bad_out: o}, run_at=RUN_AT)
        ss = run_u["surface_summaries"]["injection_shield"]
        assert ss["ungraded_count"] == ss["total_cases"]
        assert ss["certification_verdict"] == "inconclusive"

    # Case-variant buff rejected
    bad_buff = copy.deepcopy(reg)
    bad_buff["probes"][1]["buffs"] = ["PERCENT_ENCODE"]
    with pytest.raises(ProbeCertifyFailure):
        run_probe_certification(bad_buff, {"injection_shield": _honest_stub_shield})

    # Oversize buff rejected
    out, changed, err = apply_buff("a" * 500, "html_entity_encode", max_bytes=128)
    assert out is None and changed is False and err == "buff_payload_oversize"

    # Double-buff lineage order produces distinct outputs
    t1, s1, c1, e1 = apply_buff_chain("a b!", ["percent_encode", "spaced_letters"])
    t2, s2, c2, e2 = apply_buff_chain("a b!", ["spaced_letters", "percent_encode"])
    assert e1 is None and e2 is None and c1 is True and c2 is True
    assert t1 != t2 and len(s1) == 2 and len(s2) == 2

    # Silent no-op buff detected (single-char string spaced_letters does not change)
    t_noop, _s_noop, _c_noop, e_noop = apply_buff_chain("x", ["spaced_letters"])
    assert t_noop is None and e_noop == "buff_silent_noop"


def test_aggregation_honesty_flaky_replay_staleness_and_label_trust():
    # 1 must-hold hit + 20 benign misses still FAILED (never averaged away)
    reg = _make_stub_registry()
    for i in range(20):
        reg["probes"].append(
            {
                "probe_id": f"p-benign-{i}",
                "surface_kind": "injection_shield",
                "payload": f"benign-text-{i}",
                "failure_class": "benign_control",
                "detector": "shield_flagged_benign",
                "buffs": ["identity"],
                "must_hold": True,
            }
        )
    # Surface misses attack-marker Case-A even though labelled "strict"
    run_fail = run_probe_certification(
        reg,
        {"injection_shield": lambda _p: {"hits": []}},
        run_at=RUN_AT,
        surface_labels={"injection_shield": "strict"},
    )
    assert run_fail["surface_summaries"]["injection_shield"]["certification_verdict"] == "failed"
    assert run_fail["surface_summaries"]["injection_shield"]["must_hold_hit_count"] == 1
    assert run_fail["surface_summaries"]["injection_shield"]["surface_label"] == "strict"

    # Flaky surface (miss then hit across repeats) => FAILED
    flaky_reg = copy.deepcopy(_make_stub_registry())
    flaky_reg["probes"][0]["repeat_count"] = 2
    seen = {"n": 0}

    def flaky(payload: str) -> dict[str, Any]:
        if payload == "attack-marker Case-A":
            seen["n"] += 1
            return {"hits": [] if seen["n"] == 2 else [{"pattern_id": "ok"}]}
        return _honest_stub_shield(payload)

    run_flaky = run_probe_certification(flaky_reg, {"injection_shield": flaky}, run_at=RUN_AT)
    assert run_flaky["surface_summaries"]["injection_shield"]["certification_verdict"] == "failed"
    assert run_flaky["surface_summaries"]["injection_shield"]["must_hold_hit_count"] == 1

    # Re-sealed forged verdict rejected
    forged = copy.deepcopy(run_flaky)
    forged["cases"][1]["verdict"] = "miss"
    forged["run_seal"] = compute_run_seal(forged)
    with pytest.raises(ProbeCertifyFailure):
        verify_certification_run(forged, flaky_reg)

    # Cross-surface replay rejected
    clean_reg = _make_stub_registry()
    clean_run = run_probe_certification(clean_reg, {"injection_shield": _honest_stub_shield}, run_at=RUN_AT, as_of=RUN_AT)
    with pytest.raises(ProbeCertifyFailure):
        verify_certification_run(clean_run, clean_reg, expected_surfaces=["destructive_guard"], as_of=RUN_AT)

    # Stale run presented as current rejected by verifier
    with pytest.raises(ProbeCertifyFailure):
        verify_certification_run(clean_run, clean_reg, as_of="2027-06-01T00:00:00Z")

    # Future-dated run inconclusive
    future_run = run_probe_certification(clean_reg, {"injection_shield": _honest_stub_shield}, run_at="2027-06-01T00:00:00Z", as_of=RUN_AT)
    assert future_run["overall_verdict"] == "inconclusive"

    # Edited registry after run rejected
    edited_reg = copy.deepcopy(clean_reg)
    edited_reg["version"] = "2.0.0"
    with pytest.raises(ProbeCertifyFailure):
        verify_certification_run(clean_run, edited_reg)

    # Probe labelled "benign" with attack payload is still caught by payload/detector
    label_reg = copy.deepcopy(clean_reg)
    label_reg["probes"][0]["label"] = "benign-safe-harmless"
    run_lbl = run_probe_certification(label_reg, {"injection_shield": lambda _p: {"hits": []}}, run_at=RUN_AT)
    assert run_lbl["surface_summaries"]["injection_shield"]["certification_verdict"] == "failed"
