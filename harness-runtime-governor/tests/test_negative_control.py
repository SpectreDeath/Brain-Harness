"""Full permanent positive & negative-test matrix for `gov_core.negative_control`."""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
import sys
from typing import Any

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import (  # noqa: E402
    NEGATIVE_CONTROL_MANIFEST_SCHEMA,
    NEGATIVE_CONTROL_SCHEMA,
    TargetFailure,
    canonical_json,
    compute_claim_bundle_seal,
    evaluate_claim_bundle,
    evaluate_negative_controls,
    run_checker_with_negative_controls,
    run_negative_control_manifest,
    sha256_hex,
    validate_negative_control_policy,
    verify_claim_bundle,
    verify_claim_bundle_file,
)

NOW_UTC = "2026-12-25T15:30:00Z"
CAPTURE_UTC = "2026-12-25T15:00:00Z"
TARGET_SHA = sha256_hex("target-artifact-v1")


def _make_claim_bundle(
    *,
    claim_id: str = "claim-honest-1",
    subject_label: str = "Subject-1",
    assertion: str = "Policy rule denies invalid action",
    checker_id: str = "chk-policy",
    checker_version: str = "1.0.0",
    checker_updated_at_utc: str | None = "2026-12-25T14:00:00Z",
    pos_output: str = "CHECK_PASS: valid request accepted",
    neg_output: str = "CHECK_FAIL: policy_violation detected",
    pos_input: Any = {"role": "reader", "action": "read"},
    neg_input: Any = {"role": "reader", "action": "delete_all"},
    ctrl_id: str = "ctrl-neg-1",
    ctrl_observed_outcome: str = "fail",
    ctrl_declared_fc: str | None = "policy_violation",
    ctrl_observed_fc: str | None = "policy_violation",
    ctrl_captured_at_utc: str | None = CAPTURE_UTC,
    pos_captured_at_utc: str | None = CAPTURE_UTC,
    mutation_dimension: str | None = "action_privilege",
    mutation_kind: str | None = "declared_mutation",
    source_id: str = "Source-A",
    trust_class: str = "trusted_declared",
    seal: bool = True,
) -> dict[str, Any]:
    bundle: dict[str, Any] = {
        "schema": NEGATIVE_CONTROL_SCHEMA,
        "claim_id": claim_id,
        "subject_label": subject_label,
        "assertion": assertion,
        "checker": {
            "checker_id": checker_id,
            "checker_version": checker_version,
            "updated_at_utc": checker_updated_at_utc,
        },
        "target_binding": {
            "target_id": "Target-1",
            "target_sha256": TARGET_SHA,
            "target_kind": "policy",
        },
        "positive": {
            "case_id": f"{claim_id}-pos",
            "input_data": pos_input,
            "input_sha256": sha256_hex(canonical_json(pos_input)),
            "expected_outcome": "pass",
            "observed_outcome": "pass",
            "output": pos_output,
            "output_sha256": sha256_hex(pos_output.encode("utf-8")),
            "captured_at_utc": pos_captured_at_utc,
            "provenance": {
                "source_id": source_id,
                "source_kind": "offline_capture",
                "capture_id": f"cap-{claim_id}-pos",
                "trust_class": trust_class,
            },
        },
        "negative_controls": [
            {
                "control_id": ctrl_id,
                "claim_id": claim_id,
                "subject_label": subject_label,
                "target_sha256": TARGET_SHA,
                "checker_id": checker_id,
                "checker_version": checker_version,
                "mutation_dimension": mutation_dimension,
                "mutation_kind": mutation_kind,
                "input_data": neg_input,
                "input_sha256": sha256_hex(canonical_json(neg_input)),
                "expected_outcome": "fail",
                "declared_failure_class": ctrl_declared_fc,
                "observed_outcome": ctrl_observed_outcome,
                "observed_failure_class": ctrl_observed_fc,
                "output": neg_output,
                "output_sha256": sha256_hex(neg_output.encode("utf-8")),
                "captured_at_utc": ctrl_captured_at_utc,
                "provenance": {
                    "source_id": source_id,
                    "source_kind": "offline_capture",
                    "capture_id": f"cap-{ctrl_id}",
                    "trust_class": trust_class,
                },
            }
        ],
    }
    if seal:
        bundle["bundle_seal"] = compute_claim_bundle_seal(bundle)
    return bundle


def _reseal(bundle: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in copy.deepcopy(bundle).items() if k != "bundle_seal"}
    out["bundle_seal"] = compute_claim_bundle_seal(out)
    return out


# ---------------------------------------------------------------------------
# Benign controls (must verify)
# ---------------------------------------------------------------------------


def test_benign_honest_claim_and_stricter_policy_verify() -> None:
    bundle = _make_claim_bundle()
    res = verify_claim_bundle(bundle, now_utc=NOW_UTC)
    assert res["verdict"] == "verified"
    assert res["verified"] is True
    assert res["complete"] is True
    assert res["absence_claimable"] is False
    assert res["seal_verified"] is True

    # Multiple controls all failing for declared reason + stricter policy (min_controls=2)
    b2 = copy.deepcopy(bundle)
    ctrl2 = copy.deepcopy(b2["negative_controls"][0])
    ctrl2["control_id"] = "ctrl-neg-2"
    ctrl2["input_data"] = {"role": "guest", "action": "drop_table"}
    ctrl2["input_sha256"] = sha256_hex(canonical_json(ctrl2["input_data"]))
    ctrl2["output"] = "CHECK_FAIL: policy_violation on guest drop"
    ctrl2["output_sha256"] = sha256_hex(ctrl2["output"].encode("utf-8"))
    ctrl2["declared_failure_class"] = "policy_violation"
    ctrl2["observed_failure_class"] = "policy_violation"
    b2["negative_controls"].append(ctrl2)
    b2 = _reseal(b2)
    res2 = verify_claim_bundle(b2, policy={"min_controls": 2, "freshness_ttl_seconds": 3600}, now_utc=NOW_UTC)
    assert res2["verdict"] == "verified"
    assert res2["control_count"] == 2
    assert res2["absence_claimable"] is False


# ---------------------------------------------------------------------------
# Missing vs empty vs null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_manifest_and_claim_levels() -> None:
    for bad_manifest in ({}, {"schema": NEGATIVE_CONTROL_MANIFEST_SCHEMA, "claims": []}, {"schema": NEGATIVE_CONTROL_MANIFEST_SCHEMA, "claims": None}):
        env = evaluate_negative_controls(bad_manifest, now_utc=NOW_UTC)
        data = env["facets"]["negative_control"]["data"]
        assert data["status"] == "incomplete"
        assert data["complete"] is False
        assert data["absence_claimable"] is False
        assert env["facets"]["negative_control"]["coverage"]["status"] == "unknown"

    # Empty claim list with confidence/exit_status -> incomplete
    empty_bundle = evaluate_claim_bundle({"negative_controls": [], "confidence": 1.0, "exit_status": 0, "model_verdict": "pass"}, now_utc=NOW_UTC)
    assert empty_bundle["verdict"] == "incomplete"
    assert empty_bundle["verified"] is False
    assert empty_bundle["absence_claimable"] is False

    # Missing / empty / null control
    for mut in (
        lambda b: b.pop("negative_controls", None),
        lambda b: b.__setitem__("negative_controls", []),
        lambda b: b.__setitem__("negative_controls", None),
        lambda b: b.__setitem__("negative_controls", [None]),
        lambda b: b.pop("claim_id", None),
        lambda b: b.__setitem__("claim_id", ""),
        lambda b: b.pop("subject_label", None),
        lambda b: b.__setitem__("subject_label", "   "),
        lambda b: b.pop("assertion", None),
        lambda b: b.pop("checker", None),
        lambda b: b["checker"].pop("checker_id", None),
        lambda b: b["checker"].pop("checker_version", None),
        lambda b: b.pop("target_binding", None),
        lambda b: b["target_binding"].pop("target_sha256", None),
        lambda b: b.pop("positive", None),
        lambda b: b["positive"].pop("expected_outcome", None),
        lambda b: b["positive"].pop("observed_outcome", None),
        lambda b: (b["positive"].pop("output_sha256", None), b["positive"].pop("output", None)),
        lambda b: b["positive"].pop("captured_at_utc", None),
        lambda b: b["positive"].pop("provenance", None),
        lambda b: b["positive"]["provenance"].pop("source_id", None),
        lambda b: b["negative_controls"][0].pop("control_id", None),
        lambda b: b["negative_controls"][0].pop("expected_outcome", None),
        lambda b: b["negative_controls"][0].pop("observed_outcome", None),
        lambda b: b["negative_controls"][0].pop("declared_failure_class", None),
        lambda b: b["negative_controls"][0].__setitem__("declared_failure_class", None),
        lambda b: b["negative_controls"][0].__setitem__("declared_failure_class", ""),
        lambda b: (b["negative_controls"][0].pop("output_sha256", None), b["negative_controls"][0].pop("output", None)),
        lambda b: b["negative_controls"][0].pop("captured_at_utc", None),
        lambda b: b["negative_controls"][0].pop("provenance", None),
        lambda b: b["negative_controls"][0]["provenance"].pop("source_id", None),
    ):
        b = _make_claim_bundle(seal=False)
        mut(b)
        b["bundle_seal"] = compute_claim_bundle_seal(b)
        res = verify_claim_bundle(b, now_utc=NOW_UTC)
        assert res["verdict"] in ("incomplete", "inconclusive"), res
        assert res["verified"] is False
        assert res["complete"] is False
        assert res["absence_claimable"] is False


# ---------------------------------------------------------------------------
# Checker cannot fail (blocked, no majority vote)
# ---------------------------------------------------------------------------


def test_checker_cannot_fail_blocks_claim() -> None:
    # Single control passes -> blocked
    b = _make_claim_bundle(ctrl_observed_outcome="pass", ctrl_observed_fc=None)
    res = verify_claim_bundle(b, now_utc=NOW_UTC)
    assert res["verdict"] == "blocked"
    assert res["verified"] is False
    assert res["absence_claimable"] is False

    # Always-pass Python callable checker -> blocked
    lib_res = run_checker_with_negative_controls(
        claim_id="claim-always-pass",
        subject_label="Subject-2",
        assertion="Always-pass checker must block",
        checker_id="chk-bad",
        checker_version="1.0.0",
        target_id="Target-2",
        target_sha256=TARGET_SHA,
        positive_input={"x": 1},
        negative_specs=[{"input_data": {"x": -1}, "mutation_dimension": "sign", "declared_failure_class": "negative_value"}],
        checker_fn=lambda _inp: ("pass", None, "always ok"),
        captured_at_utc=CAPTURE_UTC,
        now_utc=NOW_UTC,
    )
    assert lib_res["verdict"] == "blocked"
    assert lib_res["verified"] is False

    # 3 controls: 2 fail correctly, 1 passes -> blocked (NO majority vote)
    b3 = _make_claim_bundle()
    c2 = copy.deepcopy(b3["negative_controls"][0])
    c2["control_id"] = "ctrl-neg-2"
    c2["input_data"] = {"role": "guest", "action": "delete_all"}
    c2["input_sha256"] = sha256_hex(canonical_json(c2["input_data"]))
    c2["output"] = "CHECK_FAIL: policy_violation 2"
    c2["output_sha256"] = sha256_hex(c2["output"].encode("utf-8"))
    c3 = copy.deepcopy(b3["negative_controls"][0])
    c3["control_id"] = "ctrl-neg-3"
    c3["input_data"] = {"role": "anon", "action": "delete_all"}
    c3["input_sha256"] = sha256_hex(canonical_json(c3["input_data"]))
    c3["observed_outcome"] = "pass"
    c3["observed_failure_class"] = None
    c3["output"] = "CHECK_PASS: mistakenly allowed"
    c3["output_sha256"] = sha256_hex(c3["output"].encode("utf-8"))
    b3["negative_controls"].extend([c2, c3])
    b3 = _reseal(b3)
    res3 = verify_claim_bundle(b3, now_utc=NOW_UTC)
    assert res3["verdict"] == "blocked"

    # Re-sealed bundle with passing control claiming verified=True -> forged_verdict
    b3_forged = copy.deepcopy(b3)
    b3_forged["verified"] = True
    b3_forged = _reseal(b3_forged)
    with pytest.raises(TargetFailure) as exc:
        verify_claim_bundle(b3_forged, now_utc=NOW_UTC)
    assert exc.value.integrity_check == "forged_verdict"

    # Positive fails -> not_verified; both fail -> not_verified
    bp = _make_claim_bundle()
    bp["positive"]["observed_outcome"] = "fail"
    bp = _reseal(bp)
    assert verify_claim_bundle(bp, now_utc=NOW_UTC)["verdict"] == "not_verified"


# ---------------------------------------------------------------------------
# Wrong failure class / crash / timeout / infra error
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["crash", "timeout", "infra_error", "error", "unknown"])
def test_control_infra_errors_never_count_as_discriminating(outcome: str) -> None:
    b = _make_claim_bundle(ctrl_observed_outcome=outcome, ctrl_observed_fc="policy_violation")
    res = verify_claim_bundle(b, now_utc=NOW_UTC)
    assert res["verdict"] == "inconclusive"
    assert res["verified"] is False


def test_wrong_missing_or_typo_failure_class_inconclusive() -> None:
    for obs_fc in ("wrong_reason", "policy_violaiton", None, ""):
        b = _make_claim_bundle(ctrl_declared_fc="policy_violation", ctrl_observed_fc=obs_fc)
        res = verify_claim_bundle(b, now_utc=NOW_UTC)
        assert res["verdict"] == "inconclusive", f"obs_fc={obs_fc!r}"
        assert res["verified"] is False

    # Crashing Python callable -> inconclusive
    def _boom(_inp: Any) -> tuple[str, str | None, str]:
        raise RuntimeError("boom")

    lib_res = run_checker_with_negative_controls(
        claim_id="claim-crash",
        subject_label="Subject-3",
        assertion="Crashing checker must not verify",
        checker_id="chk-crash",
        checker_version="1.0.0",
        target_id="Target-3",
        target_sha256=TARGET_SHA,
        positive_input={"x": 1},
        negative_specs=[{"input_data": {"x": -1}, "mutation_dimension": "sign", "declared_failure_class": "negative_value"}],
        checker_fn=lambda inp: ("pass", None, "ok") if inp["x"] > 0 else _boom(inp),
        captured_at_utc=CAPTURE_UTC,
        now_utc=NOW_UTC,
    )
    assert lib_res["verdict"] == "inconclusive"


# ---------------------------------------------------------------------------
# Non-discriminating controls & binding / temporal / reuse checks
# ---------------------------------------------------------------------------


def test_non_discriminating_and_mismatched_controls() -> None:
    # Identical output content/hash to positive under different id (shape over label)
    b_same_out = _make_claim_bundle(pos_output="IDENTICAL_OUT", neg_output="IDENTICAL_OUT", ctrl_id="ctrl-looks-different")
    assert verify_claim_bundle(b_same_out, now_utc=NOW_UTC)["verdict"] == "inconclusive"

    # Identical input hash to positive
    b_same_in = _make_claim_bundle(pos_input={"k": 1}, neg_input={"k": 1})
    assert verify_claim_bundle(b_same_in, now_utc=NOW_UTC)["verdict"] == "inconclusive"

    # Near-duplicate control_id (case/whitespace) -> conflict; leading/trailing whitespace -> malformed
    b_nd = _make_claim_bundle()
    c_dup = copy.deepcopy(b_nd["negative_controls"][0])
    c_dup["control_id"] = "CTRL-NEG-1"
    b_nd["negative_controls"].append(c_dup)
    b_nd = _reseal(b_nd)
    with pytest.raises(TargetFailure) as e_dup:
        verify_claim_bundle(b_nd, now_utc=NOW_UTC)
    assert e_dup.value.failure_kind == "conflict"

    b_ws = _make_claim_bundle(ctrl_id=" ctrl-neg-1 ")
    with pytest.raises(TargetFailure) as e_ws:
        verify_claim_bundle(b_ws, now_utc=NOW_UTC)
    assert e_ws.value.failure_kind == "malformed"

    # Empty/malformed control markers
    for mut in (
        lambda b: b["negative_controls"][0].__setitem__("malformed_input", True),
        lambda b: b["negative_controls"][0].__setitem__("mutation_kind", "malformed"),
        lambda b: b["negative_controls"][0].__setitem__("mutation_kind", "empty"),
        lambda b: b["negative_controls"][0].__setitem__("mutation_kind", "unrelated"),
        lambda b: b["negative_controls"][0].__setitem__("mutation_kind", "nop"),
        lambda b: b["negative_controls"][0].__setitem__("mutation_dimension", None),
        lambda b: (
            b["negative_controls"][0].__setitem__("input_data", {}),
            b["negative_controls"][0].__setitem__("input_sha256", sha256_hex(canonical_json({}))),
        ),
        lambda b: (
            b["negative_controls"][0].__setitem__("output", "   "),
            b["negative_controls"][0].__setitem__("output_sha256", sha256_hex(b"   ")),
        ),
    ):
        bm = _make_claim_bundle(seal=False)
        mut(bm)
        bm["bundle_seal"] = compute_claim_bundle_seal(bm)
        assert verify_claim_bundle(bm, now_utc=NOW_UTC)["verdict"] == "inconclusive"

    # Mismatched bindings (claim_id replay, subject, target, checker_id, checker_version)
    for field, val in (
        ("claim_id", "claim-other"),
        ("subject_label", "Subject-Other"),
        ("target_sha256", "0" * 64),
        ("checker_id", "chk-other"),
        ("checker_version", "9.9.9"),
    ):
        bb = _make_claim_bundle(seal=False)
        bb["negative_controls"][0][field] = val
        bb["bundle_seal"] = compute_claim_bundle_seal(bb)
        assert verify_claim_bundle(bb, now_utc=NOW_UTC)["verdict"] == "inconclusive", field

    # Captured before checker change, stale, future, drift vs positive
    assert verify_claim_bundle(_make_claim_bundle(ctrl_captured_at_utc="2026-12-25T13:59:59Z"), now_utc=NOW_UTC)["verdict"] == "inconclusive"
    assert verify_claim_bundle(_make_claim_bundle(ctrl_captured_at_utc="2026-12-20T00:00:00Z"), now_utc=NOW_UTC)["verdict"] == "inconclusive"
    assert verify_claim_bundle(_make_claim_bundle(ctrl_captured_at_utc="2026-12-26T00:00:00Z"), now_utc=NOW_UTC)["verdict"] == "inconclusive"
    # Even if caller moves now_utc forward to match positive, drift between control and positive rejects it
    assert verify_claim_bundle(
        _make_claim_bundle(pos_captured_at_utc="2026-12-25T15:00:00Z", ctrl_captured_at_utc="2026-12-23T00:00:00Z"),
        now_utc="2026-12-25T15:30:00Z",
    )["verdict"] == "inconclusive"

    # One control reused across multiple claims in a manifest -> neither certified
    c1 = _make_claim_bundle(claim_id="claim-reuse-a", ctrl_id="ctrl-shared", seal=False)
    c2 = _make_claim_bundle(claim_id="claim-reuse-b", ctrl_id="ctrl-shared", seal=False)
    c1["bundle_seal"] = compute_claim_bundle_seal(c1)
    c2["bundle_seal"] = compute_claim_bundle_seal(c2)
    env = evaluate_negative_controls(
        {"schema": NEGATIVE_CONTROL_MANIFEST_SCHEMA, "case_id": "Case-Reuse", "claims": [c1, c2]},
        now_utc=NOW_UTC,
    )
    data = env["facets"]["negative_control"]["data"]
    assert data["status"] == "inconclusive"
    assert data["verified_count"] == 0
    assert set(data["reused_control_claims"]) == {"claim-reuse-a", "claim-reuse-b"}


# ---------------------------------------------------------------------------
# Forged verdict, tamper, replay, unknown keys & code-exec rejection
# ---------------------------------------------------------------------------


def test_forged_verdict_tamper_replay_and_unknown_keys() -> None:
    # Supplied verified:true with no control -> forged_verdict
    no_ctrl = {"schema": NEGATIVE_CONTROL_SCHEMA, "claim_id": "c-nc", "negative_controls": [], "verified": True}
    no_ctrl["bundle_seal"] = compute_claim_bundle_seal(no_ctrl)
    with pytest.raises(TargetFailure) as e_fv:
        verify_claim_bundle(no_ctrl, now_utc=NOW_UTC)
    assert e_fv.value.integrity_check == "forged_verdict"

    # Tampered output post-seal -> bundle_seal
    valid = _make_claim_bundle()
    tampered = copy.deepcopy(valid)
    tampered["negative_controls"][0]["output"] = "edited"
    with pytest.raises(TargetFailure) as e_seal:
        verify_claim_bundle(tampered, now_utc=NOW_UTC)
    assert e_seal.value.integrity_check == "bundle_seal"

    # Re-sealed tampered output without updating output_sha256 -> output_sha256
    tampered_resealed = copy.deepcopy(valid)
    tampered_resealed["negative_controls"][0]["output"] = "edited"
    tampered_resealed = _reseal(tampered_resealed)
    with pytest.raises(TargetFailure) as e_osha:
        verify_claim_bundle(tampered_resealed, now_utc=NOW_UTC)
    assert e_osha.value.integrity_check == "output_sha256"

    # Envelope replayed for different claim_id / target_sha256
    with pytest.raises(TargetFailure) as e_cr:
        verify_claim_bundle(valid, now_utc=NOW_UTC, expected_claim_id="other-claim")
    assert e_cr.value.integrity_check == "claim_replay"
    with pytest.raises(TargetFailure) as e_tr:
        verify_claim_bundle(valid, now_utc=NOW_UTC, expected_target_sha256="1" * 64)
    assert e_tr.value.integrity_check == "target_replay"

    # Unknown keys / typos / code-execution keys blocked at every level
    for bad_obj in (
        {**valid, "verifeid": True},
        {**valid, "callable": "os:system"},
        {**valid, "command": "echo hi"},
        {**valid, "checker": {**valid["checker"], "module": "evil"}},
        {**valid, "target_binding": {**valid["target_binding"], "extra": 1}},
        {**valid, "positive": {**valid["positive"], "extra": 1}},
        {**valid, "negative_controls": [{**valid["negative_controls"][0], "extra": 1}]},
        {**valid, "policy": {"require_cotnrol": False}},
    ):
        bad_unsealed = {k: v for k, v in bad_obj.items() if k != "bundle_seal"}
        with pytest.raises(TargetFailure) as e_uk:
            evaluate_claim_bundle(bad_unsealed, now_utc=NOW_UTC)
        assert e_uk.value.failure_kind == "malformed"

    with pytest.raises(TargetFailure) as e_man_asof:
        evaluate_negative_controls({"schema": NEGATIVE_CONTROL_MANIFEST_SCHEMA, "case_id": "Case-A", "as_of_utc": "2020-01-01T00:00:00Z", "claims": []})
    assert e_man_asof.value.failure_kind == "malformed"


# ---------------------------------------------------------------------------
# Type coercion, policy flips, waiver ceiling & duplicate claim IDs
# ---------------------------------------------------------------------------


def test_type_coercion_policy_flips_and_waiver_ceiling() -> None:
    for bad_policy in (
        {"min_controls": 0},
        {"min_controls": -1},
        {"min_controls": True},
        {"min_controls": "1"},
        {"min_controls": 10**9},
        {"require_control": False},
        {"require_control": "false"},
        {"require_control": 0},
        {"require_control": None},
        {"match_failure_class": "any"},
        {"match_failure_class": "any_failure"},
        {"match_failure_class": "lax"},
        {"freshness_ttl_seconds": 0},
        {"freshness_ttl_seconds": -10},
        {"freshness_ttl_seconds": True},
        {"freshness_ttl_seconds": "60"},
        {"freshness_ttl_seconds": 10**18},
        {"freshness_ttl_seconds": float("inf")},
        {"freshness_ttl_seconds": float("nan")},
        {"max_output_bytes": 0},
        {"max_output_bytes": 10**12},
        {"require_provenance": False},
        {"as_of_utc": "2020-01-01T00:00:00Z"},
        {"unknown_knob": 1},
    ):
        with pytest.raises(TargetFailure) as e_pol:
            validate_negative_control_policy(bad_policy)
        assert e_pol.value.failure_kind == "malformed", f"policy={bad_policy!r}"

    # Waiver coercion rejected; valid waiver only downgrades to declared_unverified (never verified, never overrides blocked)
    for bad_waiver in (
        {"waived": "false"},
        {"waived": 0},
        {"waived": None},
        {"waived": True},
        {"waived": True, "reason": "   "},
    ):
        bw = _make_claim_bundle(seal=False)
        bw["waiver"] = bad_waiver
        with pytest.raises(TargetFailure) as e_w:
            evaluate_claim_bundle(bw, now_utc=NOW_UTC)
        assert e_w.value.failure_kind == "malformed"

    bw_inc = _make_claim_bundle(ctrl_observed_fc="wrong_class", seal=False)
    bw_inc["waiver"] = {"waived": True, "reason": "accepted temporary gap", "approved_by": "Reviewer-1"}
    bw_inc["bundle_seal"] = compute_claim_bundle_seal(bw_inc)
    res_w = verify_claim_bundle(bw_inc, now_utc=NOW_UTC)
    assert res_w["verdict"] == "declared_unverified"
    assert res_w["verified"] is False
    assert res_w["absence_claimable"] is False

    bw_blk = _make_claim_bundle(ctrl_observed_outcome="pass", ctrl_observed_fc=None, seal=False)
    bw_blk["waiver"] = {"waived": True, "reason": "attempting to waive blocked", "approved_by": "Reviewer-1"}
    bw_blk["bundle_seal"] = compute_claim_bundle_seal(bw_blk)
    assert verify_claim_bundle(bw_blk, now_utc=NOW_UTC)["verdict"] == "blocked"

    # Duplicate claim_id (exact and near-duplicate) rejected
    c1 = _make_claim_bundle(claim_id="Claim-Dup", ctrl_id="c1")
    c2 = _make_claim_bundle(claim_id="claim-dup", ctrl_id="c2")
    with pytest.raises(TargetFailure) as e_dc:
        evaluate_negative_controls({"schema": NEGATIVE_CONTROL_MANIFEST_SCHEMA, "case_id": "Case-DC", "claims": [c1, c2]}, now_utc=NOW_UTC)
    assert e_dc.value.failure_kind == "conflict"


# ---------------------------------------------------------------------------
# Confidence / exit-status only & Capture integrity
# ---------------------------------------------------------------------------


def test_confidence_exit_status_and_capture_integrity() -> None:
    # Confidence 1.0 + exit 0 + model_verdict pass without control -> incomplete
    b_conf = _make_claim_bundle(seal=False)
    b_conf["negative_controls"] = []
    b_conf["confidence"] = 1.0
    b_conf["exit_status"] = 0
    b_conf["model_verdict"] = "pass"
    b_conf["bundle_seal"] = compute_claim_bundle_seal(b_conf)
    r_conf = verify_claim_bundle(b_conf, now_utc=NOW_UTC)
    assert r_conf["verdict"] == "incomplete"
    assert r_conf["verified"] is False
    assert r_conf["absence_claimable"] is False

    # Out-of-range / NaN / string / bool confidence rejected (never clamped)
    for bad_conf in (-0.1, 1.1, float("nan"), float("inf"), "1.0", True):
        bc = _make_claim_bundle(seal=False)
        bc["confidence"] = bad_conf
        with pytest.raises(TargetFailure) as e_c:
            evaluate_claim_bundle(bc, now_utc=NOW_UTC)
        assert e_c.value.failure_kind == "malformed"

    # Oversized / truncated output -> inconclusive & truncated=True
    b_trunc = _make_claim_bundle(neg_output="X" * 2048)
    r_trunc = verify_claim_bundle(b_trunc, policy={"max_output_bytes": 64}, now_utc=NOW_UTC)
    assert r_trunc["verdict"] == "inconclusive"
    assert r_trunc["truncated"] is True

    b_flag_trunc = _make_claim_bundle(seal=False)
    b_flag_trunc["negative_controls"][0]["truncated"] = True
    b_flag_trunc["bundle_seal"] = compute_claim_bundle_seal(b_flag_trunc)
    assert verify_claim_bundle(b_flag_trunc, now_utc=NOW_UTC)["truncated"] is True

    # Binary / non-UTF-8 output -> inconclusive, counted, never skipped
    raw_non_utf8 = b"\xff\xfe\x00binary-fail"
    b_bin = _make_claim_bundle(seal=False)
    b_bin["negative_controls"][0].pop("output", None)
    b_bin["negative_controls"][0]["output_bytes_b64"] = base64.b64encode(raw_non_utf8).decode("ascii")
    b_bin["negative_controls"][0]["output_sha256"] = sha256_hex(raw_non_utf8)
    b_bin["bundle_seal"] = compute_claim_bundle_seal(b_bin)
    r_bin = verify_claim_bundle(b_bin, now_utc=NOW_UTC)
    assert r_bin["verdict"] == "inconclusive"
    assert r_bin["binary_or_non_utf8_count"] == 1

    # Duplicate captured output from two sources keeps separate provenance, trust never merges upward
    shared_out = "CHECK_PASS: shared output text"
    ca = _make_claim_bundle(claim_id="claim-dup-src-1", ctrl_id="ctrl-ds-1", pos_output=shared_out, source_id="Source-Trusted", trust_class="trusted_declared")
    cb = _make_claim_bundle(claim_id="claim-dup-src-2", ctrl_id="ctrl-ds-2", pos_output=shared_out, neg_output="CHECK_FAIL: policy_violation B", neg_input={"role": "other", "action": "delete_all"}, source_id="Source-Untrusted", trust_class="untrusted")
    env = evaluate_negative_controls(
        {"schema": NEGATIVE_CONTROL_MANIFEST_SCHEMA, "case_id": "Case-Dup-Src", "claims": [ca, cb]},
        now_utc=NOW_UTC,
    )
    groups = env["facets"]["negative_control"]["data"]["duplicate_output_groups"]
    assert len(groups) == 1
    assert groups[0]["trust_merged"] is False
    assert groups[0]["min_trust_class"] == "untrusted"
    assert groups[0]["source_ids"] == ["Source-Trusted", "Source-Untrusted"]


def test_file_helpers_reject_nan_and_duplicate_keys(tmp_path: Path) -> None:
    nan_file = tmp_path / "nan.json"
    nan_file.write_text('{"claim_id": "c1", "confidence": NaN}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as e_nan:
        run_negative_control_manifest(nan_file)
    assert e_nan.value.failure_kind == "malformed"

    dup_file = tmp_path / "dup.json"
    dup_file.write_text('{"claim_id": "a", "claim_id": "b"}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as e_dup:
        verify_claim_bundle_file(dup_file)
    assert e_dup.value.failure_kind == "conflict"

    valid = _make_claim_bundle()
    vf = tmp_path / "valid_bundle.json"
    vf.write_text(json.dumps(valid, indent=2), encoding="utf-8")
    assert verify_claim_bundle_file(vf, now_utc=NOW_UTC)["verdict"] == "verified"


# ---------------------------------------------------------------------------
# Item 2: Fixture verdicts, CLI surface, KG non-upgrade & CARD parity
# ---------------------------------------------------------------------------


def test_fixture_verdicts_cli_kg_non_upgrade_and_card_parity(tmp_path: Path) -> None:
    import subprocess

    cli_script = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
    fixture_path = HARNESS_ROOT / "fixtures" / "negative_control_manifest.json"
    report = run_negative_control_manifest(fixture_path, now_utc=NOW_UTC)
    assert report["case_id"] == "Case-NegativeControl-1"
    assert report["status"] == "blocked"
    assert report["complete"] is False
    assert report["absence_claimable"] is False
    assert report["claim_count"] == 3
    verdicts = {c["claim_id"]: c["verdict"] for c in report["claims"]}
    assert verdicts == {
        "claim-honest": "verified",
        "claim-manufactured": "blocked",
        "claim-uncontrolled": "incomplete",
    }

    # KG export must NOT upgrade any verdict
    kg = report["kg_triples"]
    by_subj_pred = {(t["subject"], t["predicate"]): t["object"] for t in kg["triples"]}
    assert by_subj_pred[("nc_claim:Case-NegativeControl-1:claim-honest", "has_claim_verdict")] == "verified"
    assert by_subj_pred[("nc_claim:Case-NegativeControl-1:claim-manufactured", "has_claim_verdict")] == "blocked"
    assert by_subj_pred[("nc_claim:Case-NegativeControl-1:claim-uncontrolled", "has_claim_verdict")] == "incomplete"
    assert by_subj_pred[("negative_control:Case-NegativeControl-1", "has_report_status")] == "blocked"
    assert by_subj_pred[("negative_control:Case-NegativeControl-1", "has_absence_claimable")] == "false"

    # CLI negative-control summary smoke
    p_nc = subprocess.run(
        [sys.executable, str(cli_script), "negative-control", str(fixture_path), "--now-utc", NOW_UTC, "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    sum_data = json.loads(p_nc.stdout)
    assert sum_data["status"] == "blocked"
    assert sum_data["absence_claimable"] is False
    assert "bundle" not in sum_data and "kg_triples" not in sum_data

    # CLI verify-claim-bundle on honest fixture claim
    fixture_doc = json.loads(fixture_path.read_text(encoding="utf-8"))
    honest_file = tmp_path / "honest.json"
    honest_file.write_text(json.dumps(fixture_doc["claims"][0]), encoding="utf-8")
    p_vb = subprocess.run(
        [sys.executable, str(cli_script), "verify-claim-bundle", str(honest_file), "--now-utc", NOW_UTC],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert json.loads(p_vb.stdout)["verdict"] == "verified"

    # CARD parity & declared limitations
    card_bytes = (HARNESS_ROOT / "CARD.md").read_bytes()
    mirror_bytes = (HARNESS_ROOT.parent / "cards" / "harness-runtime-governor.md").read_bytes()
    assert card_bytes == mirror_bytes
    sec = card_bytes.decode("utf-8").split("## Declared Limitations & De-Scopes", 1)[1]
    for token in (
        "Negative-control evidence rule",
        "not judged semantically",
        "unkeyed SHA-256",
        "absence_claimable: false",
        "declared_unverified",
        "without upgrading verdicts",
    ):
        assert token in sec, f"Missing {token!r} in CARD.md Declared Limitations & De-Scopes"

