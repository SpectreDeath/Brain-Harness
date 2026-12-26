"""Tests for gov_core capability_contracts adapter and CARD parity (Item 1)."""

from __future__ import annotations

import hashlib
from pathlib import Path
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
    assert "Capability contracts scope (`capability_contracts`)" in src
