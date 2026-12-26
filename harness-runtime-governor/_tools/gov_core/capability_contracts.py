"""Thin pure-stdlib adapter exposing ``_compose.capability_contracts`` through ``gov_core``."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .io_guard import TargetFailure

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "capability_contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.capability_contracts import (  # noqa: E402
    CAPABILITY_CONTRACTS_LIMITATIONS,
    CAPABILITY_CONTRACT_CHECK_SCHEMA,
    CAPABILITY_CONTRACT_SCHEMA,
    CONTRACT_CHECK_SEAL_PREFIX,
    CONTRACT_SEAL_PREFIX,
    COVERED_CONTRACT_BOUND_KINDS,
    DEFAULT_CONFIDENCE_LEVEL,
    DEFAULT_MAX_SCORECARD_AGE_SECONDS,
    MAX_CAP_PCT,
    MAX_CONTRACT_FILE_BYTES,
    MAX_DURATION_SECONDS,
    MAX_FRESHNESS_AGE_SECONDS,
    MAX_HELD_OUT_CASES,
    MAX_MAX_STEPS,
    MAX_MAX_TOKENS,
    MAX_PASS_THRESHOLD_CEILING,
    MIN_HELD_OUT_CASES_FLOOR,
    MIN_MAX_STEPS,
    MIN_MAX_TOKENS,
    MIN_PASS_THRESHOLD_FLOOR,
    MUTATING_TOOL_VERBS,
    SUPPORTED_CONFIDENCE_LEVELS,
    UNWIRED_CONTRACT_SURFACES,
    VALID_NEGATIVE_CONTROL_STATUSES,
    VALID_VERIFICATION_METHODS,
    WIRED_CONTRACT_SURFACES,
    CapabilityContractFailure,
    check_run_against_contract,
    compile_capability_contract,
    strict_parse_contract_json,
    strict_read_contract_json,
    verify_capability_contract,
    verify_contract_check_record,
)

CAPABILITY_CONTRACTS_FACET_SCHEMA = "gov_core.capability_contracts/1"
CAPABILITY_CONTRACTS_REPORT_SCHEMA = "gov_core.capability_contracts_pipeline_report/1"


def _map_contract_failure(
    exc: CapabilityContractFailure,
    *,
    operation: str,
    path: Path | str | None = None,
) -> TargetFailure:
    kind_map = {
        "malformed": "malformed",
        "conflict": "conflict",
        "access": "access",
        "integrity": "integrity",
        "selection": "selection",
        "io": "io",
        "truncated": "truncated",
    }
    return TargetFailure(
        kind_map.get(exc.failure_kind, "malformed"),
        exc.reason,
        operation=operation,
        path=path,
        integrity_check=exc.integrity_check,
    )


def compile_contract_checked(raw_contract: dict[str, Any]) -> dict[str, Any]:
    """Compile a capability contract, mapping failures to ``TargetFailure``."""
    try:
        return compile_capability_contract(raw_contract)
    except CapabilityContractFailure as exc:
        raise _map_contract_failure(exc, operation="compile_capability_contract") from exc


def verify_contract_checked(
    contract: dict[str, Any],
    *,
    expected_capability_id: str | None = None,
    expected_contract_hash: str | None = None,
) -> dict[str, Any]:
    """Verify a capability contract, mapping failures to ``TargetFailure``."""
    try:
        return verify_capability_contract(
            contract,
            expected_capability_id=expected_capability_id,
            expected_contract_hash=expected_contract_hash,
        )
    except CapabilityContractFailure as exc:
        raise _map_contract_failure(exc, operation="verify_capability_contract") from exc


def check_run_checked(
    capability_id: str,
    contract: dict[str, Any] | None,
    run_record: dict[str, Any] | None,
    *,
    check_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check a run record against a contract, mapping failures to ``TargetFailure``."""
    try:
        return check_run_against_contract(
            capability_id,
            contract,
            run_record,
            check_options=check_options,
        )
    except CapabilityContractFailure as exc:
        raise _map_contract_failure(exc, operation="check_run_against_contract") from exc


__all__ = [
    "CAPABILITY_CONTRACTS_FACET_SCHEMA",
    "CAPABILITY_CONTRACTS_LIMITATIONS",
    "CAPABILITY_CONTRACTS_REPORT_SCHEMA",
    "CAPABILITY_CONTRACT_CHECK_SCHEMA",
    "CAPABILITY_CONTRACT_SCHEMA",
    "CONTRACT_CHECK_SEAL_PREFIX",
    "CONTRACT_SEAL_PREFIX",
    "COVERED_CONTRACT_BOUND_KINDS",
    "DEFAULT_CONFIDENCE_LEVEL",
    "DEFAULT_MAX_SCORECARD_AGE_SECONDS",
    "MAX_CAP_PCT",
    "MAX_CONTRACT_FILE_BYTES",
    "MAX_DURATION_SECONDS",
    "MAX_FRESHNESS_AGE_SECONDS",
    "MAX_HELD_OUT_CASES",
    "MAX_MAX_STEPS",
    "MAX_MAX_TOKENS",
    "MAX_PASS_THRESHOLD_CEILING",
    "MIN_HELD_OUT_CASES_FLOOR",
    "MIN_MAX_STEPS",
    "MIN_MAX_TOKENS",
    "MIN_PASS_THRESHOLD_FLOOR",
    "MUTATING_TOOL_VERBS",
    "SUPPORTED_CONFIDENCE_LEVELS",
    "UNWIRED_CONTRACT_SURFACES",
    "VALID_NEGATIVE_CONTROL_STATUSES",
    "VALID_VERIFICATION_METHODS",
    "WIRED_CONTRACT_SURFACES",
    "CapabilityContractFailure",
    "check_run_against_contract",
    "check_run_checked",
    "compile_capability_contract",
    "compile_contract_checked",
    "strict_parse_contract_json",
    "strict_read_contract_json",
    "verify_capability_contract",
    "verify_contract_check_record",
    "verify_contract_checked",
]
