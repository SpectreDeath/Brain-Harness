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
    CONTRACT_CHECK_SEAL_PREFIX,
    CONTRACT_SEAL_PREFIX,
    COVERED_CONTRACT_BOUND_KINDS,
    MIN_HELD_OUT_CASES_FLOOR,
    CapabilityContractFailure,
    check_run_against_contract,
    compile_capability_contract,
    strict_parse_contract_json,
    verify_capability_contract,
    verify_contract_check_record,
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
    assert res["verdict"] == "compliant"
    assert res["cost_status"] == "unknown"
    assert res["cost_observed"] == {"steps": None, "tokens": None, "cap_pct": None, "duration_seconds": None}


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
