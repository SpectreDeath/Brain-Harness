"""Thin pure-stdlib adapter exposing ``_compose.capability_contracts`` through ``gov_core``."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .envelope import (
    CoverageDeclaration,
    FacetAvailability,
    make_envelope,
    make_facet,
    make_signature,
)
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, sanitize_path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "capability_contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.capability_contracts import (  # noqa: E402
    CAPABILITY_CONTRACTS_LIMITATIONS,
    CAPABILITY_CONTRACTS_MANIFEST_SCHEMA,
    CAPABILITY_CONTRACT_CHECK_SCHEMA,
    CAPABILITY_CONTRACT_SCHEMA,
    CAPABILITY_SCORECARD_SCHEMA,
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
    NEAR_DUPLICATE_JACCARD_THRESHOLD,
    REPORT_SEAL_PREFIX,
    SCORECARD_SEAL_PREFIX,
    SUPPORTED_CONFIDENCE_LEVELS,
    UNWIRED_CONTRACT_SURFACES,
    VALID_CASE_OUTCOMES,
    VALID_NEGATIVE_CONTROL_STATUSES,
    VALID_VERIFICATION_METHODS,
    WIRED_CONTRACT_SURFACES,
    CapabilityContractFailure,
    audit_fleet_capability_contracts,
    check_fleet_all_contracted_claim,
    check_run_against_contract,
    compile_capability_contract,
    evaluate_capability_contracts_manifest,
    evaluate_capability_scorecard,
    strict_parse_contract_json,
    strict_read_contract_json,
    verify_capability_contract,
    verify_capability_scorecard,
    verify_contract_check_record,
    wilson_score_interval,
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


def evaluate_capability_contracts(
    manifest: dict[str, Any],
    *,
    now_utc: str | None = None,
    source_label: str = "<capability_contracts_manifest>",
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a capability contracts & scorecards manifest and wrap in a sealed ``gov_core.envelope/1``."""
    try:
        evaluation = evaluate_capability_contracts_manifest(
            manifest,
            now_utc=now_utc,
            repo_root=repo_root,
        )
    except CapabilityContractFailure as exc:
        raise _map_contract_failure(exc, operation="evaluate_capability_contracts", path=source_label) from exc

    status = str(evaluation["status"])
    cov_status = "unknown" if evaluation["counts"]["unknown_count"] == evaluation["counts"]["case_count"] else ("partial" if status in ("violation", "partial") else "complete")
    facet_data = {
        **evaluation,
        "schema": CAPABILITY_CONTRACTS_FACET_SCHEMA,
    }
    facets = {
        "capability_contracts": make_facet(
            "capability_contracts",
            facet_data,
            availability=FacetAvailability(True),
            coverage=CoverageDeclaration(
                scope="capability_contracts",
                status=cov_status,
                truncated=False,
                omitted_count=0,
            ),
            item_count=evaluation["counts"]["case_count"],
        )
    }
    signatures = [
        make_signature(
            "capability_contracts_summary",
            f"status:{status}",
            metadata={
                "case_id": evaluation["case_id"],
                "counts": evaluation["counts"],
                "absence_claimable": False,
            },
        )
    ]
    return make_envelope(
        target_path=sanitize_path(source_label),
        detected_kind="capability_contracts",
        facets=facets,
        signatures=signatures,
        limitations=list(CAPABILITY_CONTRACTS_LIMITATIONS),
        source_mode="offline_capture",
        sha256=evaluation["report_hash"],
    )


def run_capability_contracts_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Read manifest strictly, evaluate capability contracts + scorecards, pack bundle, export KG triples."""
    b = budgets or Budgets()
    mpath = Path(manifest_path)
    try:
        manifest = strict_read_contract_json(mpath, max_bytes=b.max_bytes, operation="run_capability_contracts_manifest")
    except CapabilityContractFailure as exc:
        raise _map_contract_failure(exc, operation="run_capability_contracts_manifest", path=mpath) from exc

    env = evaluate_capability_contracts(
        manifest,
        now_utc=now_utc,
        source_label=str(mpath),
        repo_root=repo_root,
    )
    data = env["facets"]["capability_contracts"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Capability contracts and scorecards evaluation")
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": CAPABILITY_CONTRACTS_REPORT_SCHEMA,
        "case_id": data["case_id"],
        "status": data["status"],
        "as_of_utc": data["as_of_utc"],
        "absence_claimable": False,
        "report_hash": data["report_hash"],
        "report_seal": data["report_seal"],
        "counts": data["counts"],
        "fleet_view": data["fleet_view"],
        "cases": data["cases"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "kg_triples_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
        "limitations": list(CAPABILITY_CONTRACTS_LIMITATIONS),
    }


def verify_capability_contract_file(
    contract_path: str | Path,
    *,
    capability_id: str | None = None,
    run_file: str | Path | None = None,
    scorecard_file: str | Path | None = None,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify a capability contract file and optional run record / scorecard from disk fail-closed."""
    b = budgets or Budgets()
    cpath = Path(contract_path)
    try:
        contract_doc = strict_read_contract_json(cpath, max_bytes=b.max_bytes, operation="verify_capability_contract")
        verified = verify_capability_contract(
            contract_doc,
            expected_capability_id=capability_id,
            operation="verify_capability_contract",
        )
        out: dict[str, Any] = {
            "contract_verified": True,
            "capability_id": verified["capability_id"],
            "contract_id": verified["contract_id"],
            "contract_version": verified["contract_version"],
            "contract_hash": verified["contract_hash"],
            "contract_seal": verified["contract_seal"],
            "derived_posture": verified["derived_posture"],
            "absence_claimable": False,
        }
        if run_file is not None:
            run_doc = strict_read_contract_json(Path(run_file), max_bytes=b.max_bytes, operation="verify_capability_contract")
            out["run_check"] = check_run_against_contract(verified["capability_id"], verified, run_doc, operation="verify_capability_contract")
        if scorecard_file is not None:
            sc_doc = strict_read_contract_json(Path(scorecard_file), max_bytes=b.max_bytes, operation="verify_capability_contract")
            out["scorecard"] = verify_capability_scorecard(
                sc_doc,
                contract=verified,
                expected_capability_id=verified["capability_id"],
                now_utc=now_utc,
            )
        return out
    except CapabilityContractFailure as exc:
        raise _map_contract_failure(exc, operation="verify_capability_contract", path=cpath) from exc


__all__ = [
    "CAPABILITY_CONTRACTS_FACET_SCHEMA",
    "CAPABILITY_CONTRACTS_LIMITATIONS",
    "CAPABILITY_CONTRACTS_MANIFEST_SCHEMA",
    "CAPABILITY_CONTRACTS_REPORT_SCHEMA",
    "CAPABILITY_CONTRACT_CHECK_SCHEMA",
    "CAPABILITY_CONTRACT_SCHEMA",
    "CAPABILITY_SCORECARD_SCHEMA",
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
    "NEAR_DUPLICATE_JACCARD_THRESHOLD",
    "REPORT_SEAL_PREFIX",
    "SCORECARD_SEAL_PREFIX",
    "SUPPORTED_CONFIDENCE_LEVELS",
    "UNWIRED_CONTRACT_SURFACES",
    "VALID_CASE_OUTCOMES",
    "VALID_NEGATIVE_CONTROL_STATUSES",
    "VALID_VERIFICATION_METHODS",
    "WIRED_CONTRACT_SURFACES",
    "CapabilityContractFailure",
    "audit_fleet_capability_contracts",
    "check_fleet_all_contracted_claim",
    "check_run_against_contract",
    "check_run_checked",
    "compile_capability_contract",
    "compile_contract_checked",
    "evaluate_capability_contracts",
    "evaluate_capability_contracts_manifest",
    "evaluate_capability_scorecard",
    "run_capability_contracts_manifest",
    "strict_parse_contract_json",
    "strict_read_contract_json",
    "verify_capability_contract",
    "verify_capability_contract_file",
    "verify_capability_scorecard",
    "verify_contract_check_record",
    "verify_contract_checked",
    "wilson_score_interval",
]
