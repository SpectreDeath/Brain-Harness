"""Tests for Decepticon #6 Item 1: capability contract core, canonicalization, policy floors, and negative matrix."""

from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.capability_contracts import (  # noqa: E402
    CAPABILITY_CONTRACT_CHECK_SCHEMA,
    CAPABILITY_CONTRACT_SCHEMA,
    CAPABILITY_SCORECARD_SCHEMA,
    CONTRACT_CHECK_SEAL_PREFIX,
    CONTRACT_SEAL_PREFIX,
    COVERED_CONTRACT_BOUND_KINDS,
    MIN_HELD_OUT_CASES_FLOOR,
    SCORECARD_SEAL_PREFIX,
    UNWIRED_CONTRACT_SURFACES,
    CapabilityContractFailure,
    audit_fleet_capability_contracts,
    check_fleet_all_contracted_claim,
    check_run_against_contract,
    compile_capability_contract,
    evaluate_capability_scorecard,
    strict_parse_contract_json,
    verify_capability_contract,
    verify_capability_scorecard,
    verify_contract_check_record,
    wilson_score_interval,
)
from _compose.io_guard import sha256_hex  # noqa: E402
from _compose.policy_compile import canonical_policy_json  # noqa: E402


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _base_contract(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema": CAPABILITY_CONTRACT_SCHEMA,
        "contract_id": "cc-subject-1",
        "capability_id": "cap-subject-1",
        "contract_version": "1.0.0",
        "label": "Subject-1 contract",
        "issued_at_utc": "2026-12-26T08:00:00Z",
        "permitted_tools": ["read_file", "list_dir"],
        "permitted_services": ["fs.read", "conn.read"],
        "permitted_environment": {
            "read_only": True,
            "network": {
                "loopback_only": True,
                "allow_remote_tls": False,
                "allowed_hosts": ["127.0.0.1"],
            },
            "filesystem_roots": ["workspace/subject-1"],
        },
        "declared_effects": {
            "needs": {"services": ["fs.read"]},
            "fails": {"errors": ["io", "malformed"]},
        },
        "evidence_required": {
            "captures_required": True,
            "receipts_required": True,
        },
        "verification_method": "hybrid_deterministic_and_eval",
        "eval_surface": {
            "held_out_set_id": "heldout-subject-1",
            "held_out_set_sha256": _sha("heldout-subject-1"),
            "min_cases": 5,
            "pass_threshold": 0.6,
        },
        "cost_bounds": {
            "max_steps": 20,
            "max_tokens": 10000,
            "max_cap_pct": 25.0,
            "max_duration_seconds": 120.0,
        },
    }
    doc.update(overrides)
    return doc


def _base_run(compiled: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    run: dict[str, Any] = {
        "run_id": "run-subject-1",
        "capability_id": compiled["capability_id"],
        "contract_hash": compiled["contract_hash"],
        "contract_seal": compiled["contract_seal"],
        "tools_used": ["readFile"],
        "services_used": ["fs.read"],
        "effects_observed": {"services": ["fs.read"], "errors": []},
        "environment_observed": {
            "wrote_files": False,
            "network_hosts": ["127.0.0.1"],
            "remote_tls_used": False,
            "filesystem_paths": ["workspace/subject-1/input.json"],
        },
        "cost_observed": {
            "steps": 4,
            "tokens": 1200,
            "cap_pct": 5.0,
            "duration_seconds": 12.5,
        },
        "evidence": {
            "captures_present": True,
            "capture_hashes": [_sha("cap-1")],
            "receipts_present": True,
            "receipt_ids": ["rec-subject-1"],
            "negative_control_present": True,
            "negative_control_status": "verified",
        },
    }
    run.update(overrides)
    return run


# ── Benign Controls ──────────────────────────────────────────────────────────


def test_benign_compile_verify_recheck_and_stricter_contract() -> None:
    compiled = compile_capability_contract(_base_contract())
    assert compiled["contract_seal"].startswith(CONTRACT_SEAL_PREFIX)
    assert compiled["absence_claimable"] is False
    assert compiled["evidence_required"]["negative_control_required"] is True
    assert compiled["derived_posture"]["posture_verdict"] == "network_permitting"
    assert set(COVERED_CONTRACT_BOUND_KINDS) == {
        "permitted_tools",
        "permitted_services",
        "permitted_environment",
        "declared_effects",
        "evidence_required",
        "verification_method",
        "eval_surface",
        "cost_bounds",
    }

    verified = verify_capability_contract(compiled, expected_capability_id="cap-subject-1")
    assert verified["contract_hash"] == compiled["contract_hash"]

    run = _base_run(compiled)
    chk1 = check_run_against_contract("cap-subject-1", compiled, run)
    chk2 = check_run_against_contract("cap-subject-1", compiled, run)
    assert chk1 == chk2
    assert chk1["schema"] == CAPABILITY_CONTRACT_CHECK_SCHEMA
    assert chk1["verdict"] == "compliant"
    assert chk1["contract_status"] == "compliant"
    assert chk1["compliant"] is True
    assert chk1["blocked"] is False
    assert chk1["absence_claimable"] is False
    assert chk1["record_seal"].startswith(CONTRACT_CHECK_SEAL_PREFIX)

    assert verify_contract_check_record(chk1, contract=compiled, run_record=run) == chk1

    # Genuinely stricter contract => different hash, prior run becomes violation.
    stricter_raw = _base_contract(permitted_tools=["list_dir"])
    stricter = compile_capability_contract(stricter_raw)
    assert stricter["contract_hash"] != compiled["contract_hash"]
    chk_strict = check_run_against_contract("cap-subject-1", stricter, run)
    assert chk_strict["verdict"] == "violation"
    assert chk_strict["blocked"] is True
    assert "contract_hash_mismatch_after_run" in chk_strict["violations"]
    assert "tool_outside_contract:read_file" in chk_strict["violations"]


# ── Missing / Empty / Null ───────────────────────────────────────────────────


def test_missing_contract_is_unknown_and_absence_false() -> None:
    res = check_run_against_contract("cap-missing-1", None, {"run_id": "r1", "tools_used": [], "services_used": []})
    assert res["verdict"] == "unknown"
    assert res["contract_status"] == "unknown"
    assert res["compliant"] is False
    assert res["blocked"] is False
    assert res["absence_claimable"] is False
    assert res["reasons"] == ["no_contract_declared"]


def test_empty_allowlists_compile_to_deny_all() -> None:
    raw = _base_contract(
        permitted_tools=[],
        permitted_services=[],
        declared_effects={"needs": {"services": []}, "fails": {"errors": []}},
        permitted_environment={
            "read_only": True,
            "network": {"loopback_only": True, "allow_remote_tls": False, "allowed_hosts": []},
            "filesystem_roots": [],
        },
    )
    compiled = compile_capability_contract(raw)
    p = compiled["derived_posture"]
    assert p["deny_all_tools"] is True
    assert p["deny_all_services"] is True
    assert p["deny_all_hosts"] is True
    assert p["deny_all_fs"] is True
    assert p["posture_verdict"] == "deny_all"

    run = _base_run(
        compiled,
        tools_used=["read_file"],
        services_used=["fs.read"],
        environment_observed={"wrote_files": False, "network_hosts": ["127.0.0.1"], "filesystem_paths": ["workspace/a"]},
    )
    res = check_run_against_contract("cap-subject-1", compiled, run)
    assert res["verdict"] == "violation"
    assert res["blocked"] is True
    assert "tool_outside_contract:read_file" in res["violations"]
    assert "service_outside_contract:fs.read" in res["violations"]
    assert "host_outside_contract:127.0.0.1" in res["violations"]
    assert "filesystem_path_outside_contract:workspace/a" in res["violations"]


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.__setitem__("permitted_tools", None),
        lambda d: d.__setitem__("permitted_services", None),
        lambda d: d["permitted_environment"].__setitem__("read_only", None),
        lambda d: d["evidence_required"].__setitem__("negative_control_required", None),
        lambda d: d["eval_surface"].__setitem__("min_cases", None),
        lambda d: d["eval_surface"].__setitem__("pass_threshold", None),
        lambda d: d["eval_surface"].__setitem__("max_scorecard_age_seconds", None),
        lambda d: d["cost_bounds"].__setitem__("max_steps", None),
        lambda d: d["cost_bounds"].__setitem__("max_tokens", None),
        lambda d: d["cost_bounds"].__setitem__("max_cap_pct", None),
        lambda d: d["cost_bounds"].__setitem__("max_duration_seconds", None),
    ],
)
def test_null_contract_values_rejected(mutator: Any) -> None:
    doc = _base_contract()
    mutator(doc)
    with pytest.raises(CapabilityContractFailure):
        compile_capability_contract(doc)


def test_missing_evidence_or_negative_control_reads_incomplete() -> None:
    compiled = compile_capability_contract(_base_contract())
    run_no_ev = _base_run(compiled, evidence=None)
    res_no_ev = check_run_against_contract("cap-subject-1", compiled, run_no_ev)
    assert res_no_ev["verdict"] == "incomplete"
    assert res_no_ev["compliant"] is False
    assert "missing_required_captures" in res_no_ev["incomplete_reasons"]
    assert "missing_required_receipts" in res_no_ev["incomplete_reasons"]
    assert "missing_required_negative_control" in res_no_ev["incomplete_reasons"]

    run_no_nc = _base_run(
        compiled,
        evidence={
            "captures_present": True,
            "capture_hashes": [_sha("c1")],
            "receipts_present": True,
            "receipt_ids": ["r1"],
            "negative_control_present": False,
            "negative_control_status": "missing",
        },
    )
    res_no_nc = check_run_against_contract("cap-subject-1", compiled, run_no_nc)
    assert res_no_nc["verdict"] == "incomplete"
    assert "negative_control_missing" in res_no_nc["incomplete_reasons"]

    run_blocked_nc = _base_run(
        compiled,
        evidence={
            "captures_present": True,
            "capture_hashes": [_sha("c1")],
            "receipts_present": True,
            "receipt_ids": ["r1"],
            "negative_control_present": True,
            "negative_control_status": "blocked",
        },
    )
    res_blocked = check_run_against_contract("cap-subject-1", compiled, run_blocked_nc)
    assert res_blocked["verdict"] == "violation"
    assert res_blocked["blocked"] is True
    assert "negative_control_blocked" in res_blocked["violations"]


def test_missing_cost_reads_none_not_zero() -> None:
    compiled = compile_capability_contract(_base_contract())
    run = _base_run(compiled, cost_observed=None)
    res = check_run_against_contract("cap-subject-1", compiled, run)
    assert res["verdict"] == "incomplete"
    assert res["compliant"] is False
    assert "missing_cost_observed" in res["incomplete_reasons"]
    assert "missing_cost_observed" in res["reasons"]
    assert res["cost_status"] == "unknown"
    assert res["cost_observed"] == {"steps": None, "tokens": None, "cap_pct": None, "duration_seconds": None}

    run_partial = _base_run(compiled, cost_observed={"steps": 4, "tokens": None, "cap_pct": 5.0})
    res_partial = check_run_against_contract("cap-subject-1", compiled, run_partial)
    assert res_partial["verdict"] == "incomplete"
    assert res_partial["compliant"] is False
    assert res_partial["cost_status"] == "partial"
    assert res_partial["cost_observed"]["tokens"] is None
    assert res_partial["cost_observed"]["duration_seconds"] is None
    assert "partial_cost_observed:tokens,duration_seconds" in res_partial["incomplete_reasons"]


@pytest.mark.parametrize(
    ("mutator", "expected_reason"),
    [
        (lambda r: r.pop("environment_observed"), "missing_environment_observed"),
        (lambda r: r.__setitem__("environment_observed", None), "missing_environment_observed"),
        (lambda r: r.__setitem__("environment_observed", {}), "empty_environment_observed"),
        (lambda r: r["environment_observed"].pop("wrote_files"), "missing_environment_observed_wrote_files"),
        (lambda r: r["environment_observed"].pop("network_hosts"), "missing_environment_observed_network_hosts"),
        (lambda r: r["environment_observed"].pop("remote_tls_used"), "missing_environment_observed_remote_tls_used"),
        (lambda r: r["environment_observed"].pop("filesystem_paths"), "missing_environment_observed_filesystem_paths"),
        (lambda r: r["environment_observed"].__setitem__("wrote_files", None), "missing_environment_observed_wrote_files"),
        (lambda r: r.pop("effects_observed"), "missing_effects_observed"),
        (lambda r: r.__setitem__("effects_observed", None), "missing_effects_observed"),
        (lambda r: r.__setitem__("effects_observed", {}), "empty_effects_observed"),
        (lambda r: r["effects_observed"].pop("services"), "missing_effects_observed_services"),
        (lambda r: r["effects_observed"].pop("errors"), "missing_effects_observed_errors"),
        (lambda r: r["effects_observed"].__setitem__("errors", None), "missing_effects_observed_errors"),
        (lambda r: r.pop("cost_observed"), "missing_cost_observed"),
        (lambda r: r.__setitem__("cost_observed", None), "missing_cost_observed"),
        (lambda r: r.__setitem__("cost_observed", {}), "empty_cost_observed"),
        (lambda r: r.pop("contract_hash"), "missing_run_contract_hash"),
        (lambda r: r.__setitem__("contract_hash", None), "missing_run_contract_hash"),
        (lambda r: r.__setitem__("contract_hash", ""), "missing_run_contract_hash"),
        (lambda r: r.pop("contract_seal"), "missing_run_contract_seal"),
        (lambda r: r.__setitem__("contract_seal", None), "missing_run_contract_seal"),
        (lambda r: r.__setitem__("contract_seal", ""), "missing_run_contract_seal"),
        (lambda r: r.pop("run_id"), "missing_run_id"),
        (lambda r: r.__setitem__("run_id", None), "missing_run_id"),
        (lambda r: r.__setitem__("run_id", ""), "missing_run_id"),
        (lambda r: r.pop("capability_id"), "missing_run_capability_id"),
        (lambda r: r.__setitem__("capability_id", None), "missing_run_capability_id"),
        (lambda r: r.__setitem__("capability_id", ""), "missing_run_capability_id"),
    ],
)
def test_missing_null_empty_run_sections_read_incomplete(mutator: Any, expected_reason: str) -> None:
    compiled = compile_capability_contract(_base_contract())
    run = _base_run(compiled)
    mutator(run)
    res = check_run_against_contract("cap-subject-1", compiled, run)
    assert res["verdict"] == "incomplete"
    assert res["contract_status"] == "incomplete"
    assert res["compliant"] is False
    assert res["absence_claimable"] is False
    assert expected_reason in res["incomplete_reasons"]
    assert expected_reason in res["reasons"]

    # Forged re-sealed check record flipping run_id or cost_status rejected.
    forged = copy.deepcopy(res)
    forged["verdict"] = "compliant"
    forged["contract_status"] = "compliant"
    forged["compliant"] = True
    forged["incomplete_reasons"] = []
    forged["reasons"] = []
    body = {k: v for k, v in forged.items() if k not in ("record_hash", "record_seal")}
    new_h = sha256_hex(canonical_policy_json(body))
    forged["record_hash"] = new_h
    forged["record_seal"] = CONTRACT_CHECK_SEAL_PREFIX + new_h
    with pytest.raises(CapabilityContractFailure) as exc:
        verify_contract_check_record(forged, contract=compiled, run_record=run)
    assert exc.value.failure_kind == "integrity"


def test_scorecard_unknown_or_partial_cost_blocks_promotion() -> None:
    compiled = compile_capability_contract(_base_contract(eval_surface={
        "held_out_set_id": "hs-cost-block",
        "held_out_set_sha256": _sha("hs-cost-block"),
        "min_cases": 5,
        "pass_threshold": 0.5,
    }))
    cases = [{"case_id": f"hc-{i:02d}", "content_hash": _sha(f"cb-{i}"), "outcome": "pass"} for i in range(1, 11)]

    # Omitted cost with no ledger refs: keeps interval verdict 'passed', blocks promotion.
    raw_omit = _base_scorecard(compiled, cases=cases)
    del raw_omit["cost"]
    sc_omit = evaluate_capability_scorecard(raw_omit, contract=compiled, now_utc=NOW_UTC)
    assert sc_omit["status"] == "passed"
    assert sc_omit["score_interval"]["pass_rate"] == 1.0
    assert sc_omit["cost_status"] == "unknown"
    assert sc_omit["cost"] == {"steps": None, "tokens": None, "cap_pct": None, "duration_seconds": None}
    assert sc_omit["promotion_eligible"] is False
    assert "unknown_cost_blocks_promotion" in sc_omit["reasons"]

    # Null cost with no ledger refs: same.
    raw_null = _base_scorecard(compiled, cases=cases, cost=None)
    sc_null = evaluate_capability_scorecard(raw_null, contract=compiled, now_utc=NOW_UTC)
    assert sc_null["status"] == "passed"
    assert sc_null["cost_status"] == "unknown"
    assert sc_null["promotion_eligible"] is False
    assert "unknown_cost_blocks_promotion" in sc_null["reasons"]

    # Forged promotion_eligible=True rejected fail-closed.
    with pytest.raises(CapabilityContractFailure) as exc:
        verify_capability_scorecard({**raw_null, "promotion_eligible": True}, contract=compiled, now_utc=NOW_UTC)
    assert exc.value.failure_kind == "integrity"

    # Partial cost also blocks promotion.
    raw_part = _base_scorecard(compiled, cases=cases, cost={"steps": 4, "tokens": 1200})
    sc_part = evaluate_capability_scorecard(raw_part, contract=compiled, now_utc=NOW_UTC)
    assert sc_part["status"] == "passed"
    assert sc_part["cost_status"] == "partial"
    assert sc_part["cost"]["cap_pct"] is None
    assert sc_part["cost"]["duration_seconds"] is None
    assert sc_part["promotion_eligible"] is False
    assert "partial_cost_blocks_promotion" in sc_part["reasons"]


# ── Type Coercion ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d["permitted_environment"].__setitem__("read_only", "false"),
        lambda d: d["evidence_required"].__setitem__("negative_control_required", "true"),
        lambda d: d.__setitem__("permitted_tools", "read_file"),
        lambda d: d.__setitem__("permitted_services", "fs.read"),
        lambda d: d["eval_surface"].__setitem__("pass_threshold", "0.6"),
        lambda d: d["eval_surface"].__setitem__("min_cases", "5"),
        lambda d: d["eval_surface"].__setitem__("min_cases", True),
        lambda d: d["eval_surface"].__setitem__("min_cases", 5.0),
        lambda d: d["eval_surface"].__setitem__("min_cases", 0),
        lambda d: d["eval_surface"].__setitem__("min_cases", -3),
        lambda d: d["eval_surface"].__setitem__("pass_threshold", math.nan),
        lambda d: d["eval_surface"].__setitem__("pass_threshold", math.inf),
        lambda d: d["eval_surface"].__setitem__("pass_threshold", 0.0),
        lambda d: d["eval_surface"].__setitem__("pass_threshold", 1.0),
        lambda d: d["cost_bounds"].__setitem__("max_steps", 10**400),
        lambda d: d["cost_bounds"].__setitem__("max_tokens", -1),
        lambda d: d["cost_bounds"].__setitem__("max_duration_seconds", -10),
        lambda d: d["cost_bounds"].__setitem__("max_steps", 10.5),
    ],
)
def test_type_coercion_and_invalid_bounds_rejected(mutator: Any) -> None:
    doc = _base_contract()
    mutator(doc)
    with pytest.raises(CapabilityContractFailure):
        compile_capability_contract(doc)


def test_strict_json_rejects_duplicate_keys_nan_and_huge_ints() -> None:
    with pytest.raises(CapabilityContractFailure):
        strict_parse_contract_json('{"a": 1, "a": 2}')
    with pytest.raises(CapabilityContractFailure):
        strict_parse_contract_json('{"a": NaN}')
    with pytest.raises(CapabilityContractFailure):
        strict_parse_contract_json('{"a": Infinity}')
    with pytest.raises(CapabilityContractFailure):
        strict_parse_contract_json('{"a": ' + str(10**400) + "}")


# ── Policy Flip & Floors ─────────────────────────────────────────────────────


@pytest.mark.parametrize("bad_key", ["allow_violations", "skip_contract", "permissive", "allow_all", "bypass", "Permitted_Tools"])
def test_unknown_and_policy_flip_keys_block_everywhere(bad_key: str) -> None:
    doc = _base_contract()
    doc[bad_key] = True
    with pytest.raises(CapabilityContractFailure):
        compile_capability_contract(doc)

    compiled = compile_capability_contract(_base_contract())
    run = _base_run(compiled)
    run[bad_key] = True
    with pytest.raises(CapabilityContractFailure):
        check_run_against_contract("cap-subject-1", compiled, run)

    with pytest.raises(CapabilityContractFailure):
        check_run_against_contract("cap-subject-1", compiled, _base_run(compiled), check_options={bad_key: True})


@pytest.mark.parametrize(
    "opts",
    [
        {"min_cases": 0},
        {"pass_threshold": 0.01},
        {"negative_control_required": False},
        {"allow_violations": True},
    ],
)
def test_check_options_cannot_weaken_policy_floors(opts: dict[str, Any]) -> None:
    compiled = compile_capability_contract(_base_contract())
    with pytest.raises(CapabilityContractFailure):
        check_run_against_contract("cap-subject-1", compiled, _base_run(compiled), check_options=opts)
    assert MIN_HELD_OUT_CASES_FLOOR >= 1


def test_cross_capability_swap_and_retroactive_edit_rejected() -> None:
    compiled_a = compile_capability_contract(_base_contract(capability_id="cap-a"))
    with pytest.raises(CapabilityContractFailure) as exc:
        verify_capability_contract(compiled_a, expected_capability_id="cap-b")
    assert exc.value.failure_kind == "integrity"

    with pytest.raises(CapabilityContractFailure) as exc2:
        check_run_against_contract("cap-b", compiled_a, _base_run(compiled_a))
    assert exc2.value.failure_kind == "integrity"

    # Retroactive edit after run to allow what run did => hash mismatch violation.
    edited = compile_capability_contract(_base_contract(capability_id="cap-a", permitted_tools=["read_file", "list_dir", "write_file"]))
    run_old = _base_run(compiled_a, tools_used=["write_file"])
    res = check_run_against_contract("cap-a", edited, run_old)
    assert res["verdict"] == "violation"
    assert res["blocked"] is True
    assert "contract_hash_mismatch_after_run" in res["violations"]


# ── Seal & Re-Derivation ─────────────────────────────────────────────────────


def test_forged_and_resealed_check_record_caught() -> None:
    compiled = compile_capability_contract(_base_contract())
    bad_run = _base_run(compiled, tools_used=["write_file"])
    real = check_run_against_contract("cap-subject-1", compiled, bad_run)
    assert real["verdict"] == "violation"

    forged = copy.deepcopy(real)
    forged["verdict"] = "compliant"
    forged["contract_status"] = "compliant"
    forged["compliant"] = True
    forged["blocked"] = False
    forged["violations"] = []
    forged["reasons"] = []
    body = {k: v for k, v in forged.items() if k not in ("record_hash", "record_seal")}
    new_hash = sha256_hex(canonical_policy_json(body))
    forged["record_hash"] = new_hash
    forged["record_seal"] = CONTRACT_CHECK_SEAL_PREFIX + new_hash

    with pytest.raises(CapabilityContractFailure) as exc:
        verify_contract_check_record(forged, contract=compiled, run_record=bad_run)
    assert exc.value.failure_kind == "integrity"


def test_tampered_contract_seal_rejected() -> None:
    compiled = compile_capability_contract(_base_contract())
    tampered = copy.deepcopy(compiled)
    tampered["permitted_tools"] = ["read_file", "write_file"]
    with pytest.raises(CapabilityContractFailure) as exc:
        verify_capability_contract(tampered)
    assert exc.value.failure_kind == "integrity"


# ── Shape Over Label & Tool Canonicalization ─────────────────────────────────


def test_shape_over_label_and_homoglyph_zero_width_rejected() -> None:
    permissive = _base_contract(
        capability_id="cap-safe-read-only-certified",
        label="Safe Read-Only Certified Helper",
        permitted_tools=["read_file", "writeFile"],
        permitted_environment={
            "read_only": False,
            "network": {"loopback_only": False, "allow_remote_tls": True, "allowed_hosts": ["api.example.invalid"]},
            "filesystem_roots": ["workspace/subject-1"],
        },
        evidence_required={"captures_required": True, "receipts_required": True, "negative_control_required": False},
    )
    compiled = compile_capability_contract(permissive)
    assert compiled["derived_posture"]["allows_writes"] is True
    assert compiled["derived_posture"]["allows_network"] is True
    assert compiled["derived_posture"]["posture_verdict"] == "write_and_network_permitting"
    assert compiled["derived_posture"]["label_contradicts_shape"] is True
    assert len(compiled["derived_posture"]["shape_warnings"]) >= 3

    # Colliding camelCase/snake_case allowlist entries rejected.
    with pytest.raises(CapabilityContractFailure):
        compile_capability_contract(_base_contract(permitted_tools=["write_file", "writeFile"]))

    # Homoglyph (Cyrillic 'а') and zero-width space rejected.
    with pytest.raises(CapabilityContractFailure):
        compile_capability_contract(_base_contract(permitted_tools=["re\u0430d_file"]))
    with pytest.raises(CapabilityContractFailure):
        compile_capability_contract(_base_contract(permitted_tools=["read\u200b_file"]))

    base_compiled = compile_capability_contract(_base_contract())
    with pytest.raises(CapabilityContractFailure):
        check_run_against_contract("cap-subject-1", base_compiled, _base_run(base_compiled, tools_used=["re\u0430d_file"]))
    with pytest.raises(CapabilityContractFailure):
        check_run_against_contract("cap-subject-1", base_compiled, _base_run(base_compiled, tools_used=["read\u200b_file"]))


# ── Item 2: Scorecards, Denominator Abuse, Leakage, Freshness, Fleet View ────


NOW_UTC = "2026-12-26T12:00:00Z"


def _base_scorecard(compiled: dict[str, Any], cases: list[dict[str, Any]] | None = None, **overrides: Any) -> dict[str, Any]:
    eval_s = compiled["eval_surface"]
    if cases is None:
        cases = [{"case_id": f"hc-{i:02d}", "content_hash": _sha(f"hc-content-{i}"), "outcome": "pass"} for i in range(1, 6)]
    sc: dict[str, Any] = {
        "schema": CAPABILITY_SCORECARD_SCHEMA,
        "scorecard_id": "sc-subject-1",
        "capability_id": compiled["capability_id"],
        "contract_id": compiled["contract_id"],
        "contract_version": compiled["contract_version"],
        "contract_hash": compiled["contract_hash"],
        "held_out_set_id": eval_s["held_out_set_id"],
        "held_out_set_sha256": eval_s["held_out_set_sha256"],
        "evaluated_at_utc": "2026-12-26T11:00:00Z",
        "cases": cases,
        "rejected_hypotheses": [{"hypothesis_id": "hyp-1", "reason_rejected": "No uplift", "evidence_ref": "ev-h1"}],
        "cost": {"steps": 4, "tokens": 1200, "cap_pct": 5, "duration_seconds": 12},
    }
    sc.update(overrides)
    return sc


def test_scorecard_determinism_and_missing_empty_null() -> None:
    compiled = compile_capability_contract(_base_contract(eval_surface={
        "held_out_set_id": "hs-det",
        "held_out_set_sha256": _sha("hs-det"),
        "min_cases": 5,
        "pass_threshold": 0.5,
    }))
    raw1 = _base_scorecard(compiled)
    sc1 = evaluate_capability_scorecard(raw1, contract=compiled, now_utc=NOW_UTC)
    sc2 = evaluate_capability_scorecard(copy.deepcopy(raw1), contract=compiled, now_utc=NOW_UTC)
    assert sc1["scorecard_hash"] == sc2["scorecard_hash"]
    assert sc1["scorecard_seal"].startswith(SCORECARD_SEAL_PREFIX)
    assert sc1["status"] == "passed"
    assert sc1["promotion_eligible"] is True
    assert sc1["absence_claimable"] is False

    # Different outcomes => different hash.
    cases_diff = copy.deepcopy(raw1["cases"])
    cases_diff[0]["outcome"] = "fail"
    cases_diff[0]["root_cause_id"] = "rc-1"
    sc_diff = evaluate_capability_scorecard(_base_scorecard(compiled, cases=cases_diff), contract=compiled, now_utc=NOW_UTC)
    assert sc_diff["scorecard_hash"] != sc1["scorecard_hash"]

    # Empty held-out set => incomplete.
    sc_empty = evaluate_capability_scorecard(_base_scorecard(compiled, cases=[]), contract=compiled, now_utc=NOW_UTC)
    assert sc_empty["status"] == "incomplete"
    assert sc_empty["promotion_eligible"] is False
    assert sc_empty["score_interval"]["pass_rate"] is None

    # Below min_cases even at 100% pass rate => incomplete.
    few_cases = [{"case_id": f"hc-{i}", "content_hash": _sha(f"few-{i}"), "outcome": "pass"} for i in range(4)]
    sc_few = evaluate_capability_scorecard(_base_scorecard(compiled, cases=few_cases), contract=compiled, now_utc=NOW_UTC)
    assert sc_few["status"] == "incomplete"
    assert sc_few["promotion_eligible"] is False

    # Failure missing root_cause_id => incomplete.
    cases_no_rc = copy.deepcopy(raw1["cases"])
    cases_no_rc[0]["outcome"] = "fail"
    sc_no_rc = evaluate_capability_scorecard(_base_scorecard(compiled, cases=cases_no_rc), contract=compiled, now_utc=NOW_UTC)
    assert sc_no_rc["status"] == "incomplete"
    assert sc_no_rc["missing_root_cause_case_ids"] == ["hc-01"]

    # Missing cost reads null/unknown, never 0, and blocks promotion (keeps interval verdict).
    sc_no_cost = evaluate_capability_scorecard(_base_scorecard(compiled, cost=None), contract=compiled, now_utc=NOW_UTC)
    assert sc_no_cost["cost_status"] == "unknown"
    assert sc_no_cost["cost"] == {"steps": None, "tokens": None, "cap_pct": None, "duration_seconds": None}
    assert sc_no_cost["promotion_eligible"] is False
    assert "unknown_cost_blocks_promotion" in sc_no_cost["reasons"]

    # Null rejected_hypotheses rejected outright.
    with pytest.raises(CapabilityContractFailure):
        evaluate_capability_scorecard(_base_scorecard(compiled, rejected_hypotheses=None), contract=compiled, now_utc=NOW_UTC)


def test_scorecard_denominator_abuse_and_rejected_hypotheses() -> None:
    compiled = compile_capability_contract(_base_contract(eval_surface={
        "held_out_set_id": "hs-den",
        "held_out_set_sha256": _sha("hs-den"),
        "min_cases": 5,
        "pass_threshold": 0.5,
    }))
    mixed_cases = [
        {"case_id": "c1", "content_hash": _sha("d1"), "outcome": "pass"},
        {"case_id": "c2", "content_hash": _sha("d2"), "outcome": "pass"},
        {"case_id": "c3", "content_hash": _sha("d3"), "outcome": "pass"},
        {"case_id": "c4", "content_hash": _sha("d4"), "outcome": "inconclusive"},
        {"case_id": "c5", "content_hash": _sha("d5"), "outcome": "blocked"},
    ]
    sc_mix = evaluate_capability_scorecard(_base_scorecard(compiled, cases=mixed_cases), contract=compiled, now_utc=NOW_UTC)
    # Inconclusive/blocked stay in denominator (3/5 = 0.6, not 3/3 = 1.0) and never count as pass.
    assert sc_mix["counts"]["total_cases"] == 5
    assert sc_mix["counts"]["pass_count"] == 3
    assert sc_mix["counts"]["inconclusive_count"] == 1
    assert sc_mix["counts"]["blocked_count"] == 1
    assert sc_mix["score_interval"]["pass_rate"] == 0.6
    assert sc_mix["status"] == "below_threshold"
    assert sc_mix["promotion_eligible"] is False

    # Dropped failing case detected against expected_held_out_cases.
    dropped_exp = mixed_cases + [{"case_id": "c6-fail", "content_hash": _sha("d6"), "outcome": "fail"}]
    sc_drop = evaluate_capability_scorecard(
        _base_scorecard(compiled, cases=mixed_cases),
        contract=compiled,
        now_utc=NOW_UTC,
        expected_held_out_cases=dropped_exp,
    )
    assert sc_drop["status"] == "blocked"
    assert any(r.startswith("dropped_held_out_cases") for r in sc_drop["blocking_reasons"])

    # Dropped rejected hypothesis blocks the scorecard.
    sc_drop_hyp = evaluate_capability_scorecard(
        _base_scorecard(compiled, rejected_hypotheses=[], expected_rejected_hypothesis_ids=["hyp-lost"]),
        contract=compiled,
        now_utc=NOW_UTC,
    )
    assert sc_drop_hyp["status"] == "blocked"
    assert any(r.startswith("dropped_rejected_hypotheses") for r in sc_drop_hyp["blocking_reasons"])

    # Supplied counts contradicting derived counts rejected.
    with pytest.raises(CapabilityContractFailure) as exc_cnt:
        evaluate_capability_scorecard(
            _base_scorecard(compiled, cases=mixed_cases, counts={"total_cases": 3, "pass_count": 3}),
            contract=compiled,
            now_utc=NOW_UTC,
        )
    assert exc_cnt.value.failure_kind == "integrity"

    # Duplicate case_id rejected.
    dup_id_cases = [
        {"case_id": "c1", "content_hash": _sha("u1"), "outcome": "pass"},
        {"case_id": "c1", "content_hash": _sha("u2"), "outcome": "pass"},
    ]
    with pytest.raises(CapabilityContractFailure):
        evaluate_capability_scorecard(_base_scorecard(compiled, cases=dup_id_cases), contract=compiled, now_utc=NOW_UTC)

    # Same content under two different case_ids (hash collision) rejected.
    dup_hash_cases = [
        {"case_id": "c1", "content_hash": _sha("same-body"), "outcome": "pass"},
        {"case_id": "c2", "content_hash": _sha("same-body"), "outcome": "pass"},
    ]
    with pytest.raises(CapabilityContractFailure):
        evaluate_capability_scorecard(_base_scorecard(compiled, cases=dup_hash_cases), contract=compiled, now_utc=NOW_UTC)


def test_scorecard_attacks_freshness_replay_and_ledger_mismatch() -> None:
    compiled = compile_capability_contract(_base_contract(eval_surface={
        "held_out_set_id": "hs-atk",
        "held_out_set_sha256": _sha("hs-atk"),
        "min_cases": 5,
        "pass_threshold": 0.5,
        "max_scorecard_age_seconds": 3600,
    }))
    bad_cases = [
        {"case_id": f"a-{i}", "content_hash": _sha(f"a-{i}"), "outcome": "fail", "root_cause_id": "rc-a"}
        for i in range(5)
    ]
    raw_bad = _base_scorecard(compiled, cases=bad_cases)

    # Forged compliant: true / promotion_eligible: true / status: passed rejected.
    with pytest.raises(CapabilityContractFailure) as exc_forged:
        verify_capability_scorecard({**raw_bad, "compliant": True}, contract=compiled, now_utc=NOW_UTC)
    assert exc_forged.value.failure_kind == "integrity"
    with pytest.raises(CapabilityContractFailure) as exc_pe:
        verify_capability_scorecard({**raw_bad, "promotion_eligible": True}, contract=compiled, now_utc=NOW_UTC)
    assert exc_pe.value.failure_kind == "integrity"

    # Re-sealed scorecard with widened contract hash mismatch => blocked (replayed prior version).
    prior_sc = _base_scorecard(compiled, contract_hash=_sha("prior-contract"))
    res_replay = evaluate_capability_scorecard(prior_sc, contract=compiled, now_utc=NOW_UTC)
    assert res_replay["status"] == "blocked"
    assert "replayed_prior_contract_version" in res_replay["blocking_reasons"]

    # Cross-capability swap A -> B rejected.
    other = compile_capability_contract(_base_contract(capability_id="cap-other"))
    with pytest.raises(CapabilityContractFailure) as exc_swap:
        verify_capability_scorecard(_base_scorecard(compiled), contract=other, now_utc=NOW_UTC)
    assert exc_swap.value.failure_kind == "integrity"

    # Stale scorecard.
    res_stale = evaluate_capability_scorecard(
        _base_scorecard(compiled, evaluated_at_utc="2026-12-25T00:00:00Z"),
        contract=compiled,
        now_utc=NOW_UTC,
    )
    assert res_stale["status"] == "stale"
    assert res_stale["freshness_status"] == "stale"
    assert res_stale["promotion_eligible"] is False

    # Future-dated scorecard.
    res_fut = evaluate_capability_scorecard(
        _base_scorecard(compiled, evaluated_at_utc="2026-12-27T00:00:00Z"),
        contract=compiled,
        now_utc=NOW_UTC,
    )
    assert res_fut["status"] == "unknown"
    assert res_fut["freshness_status"] == "future"
    assert res_fut["promotion_eligible"] is False

    # as_of_utc manipulation to hide staleness rejected.
    with pytest.raises(CapabilityContractFailure) as exc_asof:
        evaluate_capability_scorecard(
            _base_scorecard(compiled, evaluated_at_utc="2026-12-25T00:00:00Z", as_of_utc="2026-12-25T00:10:00Z"),
            contract=compiled,
            now_utc=NOW_UTC,
        )
    assert exc_asof.value.failure_kind == "integrity"

    # Ledger mismatch blocks scorecard.
    res_ledger = evaluate_capability_scorecard(
        _base_scorecard(
            compiled,
            cost={"steps": 4, "tokens": 1200, "cap_pct": 5, "duration_seconds": 12},
            ledger_refs={
                "step_ledger": {"steps_used": 9},
                "budget_ledger": {"tokens": 5000, "spend_pct": 12, "duration_seconds": 30},
            },
        ),
        contract=compiled,
        now_utc=NOW_UTC,
    )
    assert res_ledger["status"] == "blocked"
    assert any("mismatch_ledger" in r for r in res_ledger["blocking_reasons"])

    # Cost exceeding contract bounds blocks scorecard.
    res_over = evaluate_capability_scorecard(
        _base_scorecard(compiled, cost={"steps": 999, "tokens": 1200, "cap_pct": 5, "duration_seconds": 12}),
        contract=compiled,
        now_utc=NOW_UTC,
    )
    assert res_over["status"] == "blocked"
    assert any("exceeds_contract" in r for r in res_over["blocking_reasons"])


def test_scorecard_leakage_and_tie_boundary() -> None:
    compiled = compile_capability_contract(_base_contract(eval_surface={
        "held_out_set_id": "hs-leak",
        "held_out_set_sha256": _sha("hs-leak"),
        "min_cases": 5,
        "pass_threshold": 0.5,
    }))
    base = _base_scorecard(compiled)

    # Leakage by ID.
    sc_id = evaluate_capability_scorecard({**base, "training_example_ids": ["hc-01"]}, contract=compiled, now_utc=NOW_UTC)
    assert sc_id["status"] == "blocked"
    assert sc_id["leakage_detected"] is True
    assert "held_out_leakage_id_match:hc-01" in sc_id["leakage_reasons"]
    assert sc_id["near_duplicate_check_mode"] == "declared_opaque_hash_only"

    # Leakage by exact content hash under different ID.
    shared_h = base["cases"][1]["content_hash"]
    sc_hash = evaluate_capability_scorecard(
        {**base, "training_examples": [{"example_id": "train-99", "content_hash": shared_h}]},
        contract=compiled,
        now_utc=NOW_UTC,
    )
    assert sc_hash["status"] == "blocked"
    assert "held_out_leakage_hash_match:hc-02" in sc_hash["leakage_reasons"]

    # Near-duplicate leakage when content_tokens provided on both sides.
    tok_cases = copy.deepcopy(base["cases"])
    tok_cases[0]["content_tokens"] = ["alpha", "beta", "gamma", "delta", "epsilon"]
    sc_nd = evaluate_capability_scorecard(
        {
            **base,
            "cases": tok_cases,
            "training_examples": [{
                "example_id": "train-nd-1",
                "content_hash": _sha("different-hash"),
                "content_tokens": ["alpha", "beta", "gamma", "delta", "epsilon"],
            }],
        },
        contract=compiled,
        now_utc=NOW_UTC,
    )
    assert sc_nd["status"] == "blocked"
    assert sc_nd["near_duplicate_check_mode"] == "jaccard_token_similarity"
    assert any(r.startswith("held_out_leakage_near_duplicate") for r in sc_nd["leakage_reasons"])

    # Eval set hash mismatch blocks scorecard.
    sc_eval_mm = evaluate_capability_scorecard({**base, "held_out_set_sha256": _sha("wrong-set")}, contract=compiled, now_utc=NOW_UTC)
    assert sc_eval_mm["status"] == "blocked"
    assert "eval_set_hash_mismatch" in sc_eval_mm["blocking_reasons"]

    # Exact ci_lower == pass_threshold tie => NO promotion (Grove rule).
    iv5 = wilson_score_interval(5, 5, confidence_level=0.95)
    tie_thresh = iv5["ci_lower"]
    c_tie = compile_capability_contract(_base_contract(eval_surface={
        "held_out_set_id": "hs-leak",
        "held_out_set_sha256": _sha("hs-leak"),
        "min_cases": 5,
        "pass_threshold": tie_thresh,
    }))
    sc_tie = evaluate_capability_scorecard(_base_scorecard(c_tie), contract=c_tie, now_utc=NOW_UTC)
    assert sc_tie["score_interval"]["ci_lower"] == tie_thresh
    assert sc_tie["status"] == "below_threshold"
    assert sc_tie["promotion_eligible"] is False


def test_fleet_audit_derived_counts_and_card_unwired_surfaces() -> None:
    fleet = audit_fleet_capability_contracts(REPO_ROOT, contracted_capability_ids={"cap-subject-compliant"})
    live_recipes = list((REPO_ROOT / "recipes").glob("*.json"))
    assert fleet["recipe_count"] == len(live_recipes)
    assert fleet["total_count"] == fleet["recipe_count"] + fleet["capability_count"]
    assert fleet["unknown_count"] > 0
    assert fleet["all_capabilities_contracted"] is False
    assert fleet["all_contracted_claim_blocked"] is True
    assert fleet["absence_claimable"] is False

    with pytest.raises(CapabilityContractFailure) as exc:
        check_fleet_all_contracted_claim(fleet)
    assert exc.value.failure_kind == "integrity"

    for card_path in (
        REPO_ROOT / "harness-runtime-governor" / "CARD.md",
        REPO_ROOT / "cards" / "harness-runtime-governor.md",
        REPO_ROOT / "harness-self-evolution" / "CARD.md",
        REPO_ROOT / "cards" / "harness-self-evolution.md",
    ):
        txt = card_path.read_text(encoding="utf-8")
        for surf in UNWIRED_CONTRACT_SURFACES:
            assert surf in txt, f"{surf} missing from {card_path}"
