"""Tests for gov_core capability_contracts adapter and CARD parity (Item 1)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = HARNESS_ROOT.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import (  # noqa: E402
    CAPABILITY_CONTRACT_SCHEMA,
    TargetFailure,
    check_run_checked,
    compile_contract_checked,
    run_capability_contracts_manifest,
    verify_contract_checked,
)


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def test_gov_core_adapter_compile_verify_check_and_failure_mapping() -> None:
    raw = {
        "schema": CAPABILITY_CONTRACT_SCHEMA,
        "contract_id": "cc-gov-1",
        "capability_id": "cap-gov-1",
        "contract_version": "1.0.0",
        "label": "Subject-1",
        "issued_at_utc": "2026-12-26T08:00:00Z",
        "permitted_tools": ["read_file"],
        "permitted_services": ["fs.read"],
        "permitted_environment": {
            "read_only": True,
            "network": {"loopback_only": True, "allow_remote_tls": False, "allowed_hosts": []},
            "filesystem_roots": ["workspace/subject-1"],
        },
        "declared_effects": {
            "needs": {"services": ["fs.read"]},
            "fails": {"errors": ["io"]},
        },
        "evidence_required": {"captures_required": True, "receipts_required": True},
        "verification_method": "receipt_binding",
        "eval_surface": {
            "held_out_set_id": "hs-1",
            "held_out_set_sha256": _sha("hs-1"),
            "min_cases": 1,
            "pass_threshold": 0.5,
        },
        "cost_bounds": {
            "max_steps": 10,
            "max_tokens": 5000,
            "max_cap_pct": 10,
            "max_duration_seconds": 30,
        },
    }
    compiled = compile_contract_checked(raw)
    assert verify_contract_checked(compiled, expected_capability_id="cap-gov-1")["contract_hash"] == compiled["contract_hash"]

    unknown = check_run_checked("cap-gov-none", None, None)
    assert unknown["verdict"] == "unknown"
    assert unknown["absence_claimable"] is False

    with pytest.raises(TargetFailure) as exc:
        compile_contract_checked({**raw, "allow_violations": True})
    assert exc.value.failure_kind == "malformed"


def test_card_copies_identical_item1() -> None:
    src = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    mirror = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert src == mirror
    assert "Capability contracts & scorecards scope (`capability_contracts`, `verify-capability-contract`)" in src


def test_fixture_case_capcontract_1_verdicts_kg_and_cli() -> None:
    fixture = HARNESS_ROOT / "fixtures" / "capability_contracts_manifest.json"
    report = run_capability_contracts_manifest(fixture, now_utc="2026-12-26T12:00:00Z")
    assert report["case_id"] == "Case-CapContract-1"
    assert report["status"] == "violation"
    assert report["absence_claimable"] is False

    by_id = {c["case_id"]: c for c in report["cases"]}
    assert by_id["Case-A"]["verdict"] == "compliant"
    assert by_id["Case-A"]["scorecard"]["status"] == "passed"
    assert by_id["Case-A"]["scorecard"]["promotion_eligible"] is True
    assert by_id["Case-B"]["verdict"] == "violation"
    assert by_id["Case-C"]["verdict"] == "incomplete"
    assert by_id["Case-D"]["verdict"] == "compliant"
    assert by_id["Case-D"]["scorecard"]["status"] == "below_threshold"
    assert by_id["Case-D"]["scorecard"]["promotion_eligible"] is False
    assert by_id["Case-D"]["scorecard"]["score_interval"]["pass_rate"] == 0.6
    assert by_id["Case-D"]["scorecard"]["rejected_hypothesis_count"] == 2
    assert by_id["Case-E"]["scorecard"]["status"] == "blocked"
    assert by_id["Case-E"]["scorecard"]["leakage_detected"] is True
    assert by_id["Case-F"]["verdict"] == "unknown"
    assert by_id["Case-F"]["absence_claimable"] is False
    assert by_id["Case-G"]["contract_check"]["posture_verdict"] == "write_and_network_permitting"
    assert by_id["Case-G"]["contract_check"]["label_contradicts_shape"] is True

    # KG triples preserve verdicts & intervals verbatim without upgrading.
    triples = report["kg_triples"]["triples"]
    verdicts_by_subj = {
        t["subject"]: t["object"]
        for t in triples
        if t["predicate"] == "has_contract_verdict"
    }
    assert verdicts_by_subj["capability_case:Case-CapContract-1:Case-B"] == "violation"
    assert verdicts_by_subj["capability_case:Case-CapContract-1:Case-C"] == "incomplete"
    assert verdicts_by_subj["capability_case:Case-CapContract-1:Case-F"] == "unknown"
    sc_status_by_subj = {
        t["subject"]: t["object"]
        for t in triples
        if t["predicate"] == "has_scorecard_status"
    }
    assert sc_status_by_subj["capability_scorecard:Case-CapContract-1:Case-A"] == "passed"
    assert sc_status_by_subj["capability_scorecard:Case-CapContract-1:Case-D"] == "below_threshold"
    assert sc_status_by_subj["capability_scorecard:Case-CapContract-1:Case-E"] == "blocked"

    # CLI smoke for capability-contracts and verify-capability-contract.
    cli = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
    p1 = subprocess.run(
        [sys.executable, str(cli), "capability-contracts", str(fixture), "--now-utc", "2026-12-26T12:00:00Z", "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    out = json.loads(p1.stdout)
    assert out["case_id"] == "Case-CapContract-1"
    assert out["counts"]["violation_count"] == 1
    assert out["counts"]["unknown_count"] == 1

    # Write Case-A contract/run/scorecard to verify CLI verify-capability-contract.
    tmp_dir = HARNESS_ROOT / ".pytest_cache" / "cc_cli_smoke"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    case_a = json.loads(fixture.read_text(encoding="utf-8"))["cases"][0]
    c_file = tmp_dir / "c.json"
    r_file = tmp_dir / "r.json"
    s_file = tmp_dir / "s.json"
    c_file.write_text(json.dumps(case_a["contract"]), encoding="utf-8")
    r_file.write_text(json.dumps(case_a["run_record"]), encoding="utf-8")
    s_file.write_text(json.dumps(case_a["scorecard"]), encoding="utf-8")
    p2 = subprocess.run(
        [
            sys.executable, str(cli), "verify-capability-contract", str(c_file),
            "--capability-id", "cap-subject-compliant",
            "--run-file", str(r_file),
            "--scorecard-file", str(s_file),
            "--now-utc", "2026-12-26T12:00:00Z",
        ],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    vout = json.loads(p2.stdout)
    assert vout["contract_verified"] is True
    assert vout["run_check"]["verdict"] == "compliant"
    assert vout["scorecard"]["status"] == "passed"

    # Negative CLI: cross-capability swap exits 2 with integrity error.
    p3 = subprocess.run(
        [sys.executable, str(cli), "verify-capability-contract", str(c_file), "--capability-id", "cap-wrong"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert p3.returncode == 2
    assert json.loads(p3.stderr)["failure_kind"] == "integrity"
