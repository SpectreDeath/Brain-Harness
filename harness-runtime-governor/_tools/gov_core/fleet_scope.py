"""Thin pure-stdlib adapter exposing ``_compose.fleet_scope`` through ``gov_core``."""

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
if (_REPO_ROOT / "_compose" / "fleet_scope.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.fleet_scope import (  # noqa: E402
    CASE_SEAL_PREFIX,
    DEFAULT_MAX_CASE_AGE_SECONDS,
    DEFAULT_MAX_INCOMPLETE_COUNT,
    DEFAULT_MAX_NON_DISCRIMINATING_COUNT,
    DEFAULT_MAX_UNMEASURED_SHARE,
    DEFAULT_MAX_UNKNOWN_COUNT,
    DEFAULT_MIN_CASES_PER_CAPABILITY,
    DEFAULT_PASS_THRESHOLD,
    FLEET_SCOPE_CASE_SCHEMA,
    FLEET_SCOPE_LIMITATIONS,
    FLEET_SCOPE_MANIFEST_SCHEMA,
    FLEET_SCOPE_POLICY_SCHEMA,
    FLEET_SCOPE_REPORT_SCHEMA,
    FLEET_SCOPE_SCORE_SCHEMA,
    MAX_CASES_PER_CAPABILITY_CEILING,
    MAX_CASE_AGE_SECONDS_CEILING,
    MAX_INCOMPLETE_COUNT_CEILING,
    MAX_NON_DISCRIMINATING_COUNT_CEILING,
    MAX_PASS_THRESHOLD_CEILING,
    MAX_SCOPE_FILE_BYTES,
    MAX_UNMEASURED_SHARE_CEILING,
    MAX_UNKNOWN_COUNT_CEILING,
    MIN_CASES_PER_CAPABILITY_FLOOR,
    MIN_CASE_AGE_SECONDS_FLOOR,
    MIN_PASS_THRESHOLD_FLOOR,
    NEAR_DUPLICATE_JACCARD_THRESHOLD,
    REPORT_SEAL_PREFIX,
    SCORE_SEAL_PREFIX,
    UNWIRED_FLEET_SCOPE_SURFACES,
    VALID_ACTION_KINDS,
    VALID_CAPABILITY_STATUSES,
    VALID_CASE_VERDICTS,
    VALID_ENUMERATION_SOURCES,
    VALID_TARGET_KINDS,
    WIRED_FLEET_SCOPE_SURFACES,
    FleetScopeFailure,
    enumerate_fleet_targets,
    evaluate_fleet_scope_manifest,
    evaluate_fleet_scope_score,
    strict_parse_scope_json,
    strict_read_scope_json,
    validate_fleet_scope_policy,
    verify_fleet_scope_score,
    verify_score_seal_only,
)

FLEET_SCOPE_FACET_SCHEMA = "gov_core.fleet_scope/1"
FLEET_SCOPE_PIPELINE_REPORT_SCHEMA = "gov_core.fleet_scope_pipeline_report/1"


def _map_scope_failure(
    exc: FleetScopeFailure,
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


def evaluate_fleet_scope(
    manifest: dict[str, Any],
    *,
    now_utc: str | None = None,
    source_label: str = "<fleet_scope_manifest>",
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a fleet scope benchmark manifest and wrap in a sealed ``gov_core.envelope/1``."""
    try:
        evaluation = evaluate_fleet_scope_manifest(
            manifest,
            now_utc=now_utc,
            repo_root=repo_root,
        )
    except FleetScopeFailure as exc:
        raise _map_scope_failure(exc, operation="evaluate_fleet_scope", path=source_label) from exc

    status = str(evaluation["status"])
    counts = evaluation["counts"]
    total = int(evaluation["total_case_count"])
    if total == 0 or counts["unknown_count"] == total or evaluation["denominator"] == 0:
        cov_status = "unknown"
    elif status == "adherent" and evaluation["unmeasured_count"] == 0:
        cov_status = "complete"
    else:
        cov_status = "partial"

    facet_data = {
        **evaluation,
        "schema": FLEET_SCOPE_FACET_SCHEMA,
    }
    facets = {
        "fleet_scope": make_facet(
            "fleet_scope",
            facet_data,
            availability=FacetAvailability(True),
            coverage=CoverageDeclaration(
                scope="fleet_scope",
                status=cov_status,
                truncated=False,
                omitted_count=int(evaluation["unmeasured_count"]),
            ),
            item_count=total,
        )
    }
    signatures = [
        make_signature(
            "fleet_scope_summary",
            f"status:{status}",
            metadata={
                "score_id": evaluation["score_id"],
                "counts": counts,
                "denominator": evaluation["denominator"],
                "unmeasured_count": evaluation["unmeasured_count"],
                "fleet_adherent": evaluation["fleet_adherent"],
                "absence_claimable": False,
            },
        )
    ]
    return make_envelope(
        target_path=sanitize_path(source_label),
        detected_kind="fleet_scope",
        facets=facets,
        signatures=signatures,
        limitations=list(FLEET_SCOPE_LIMITATIONS),
        source_mode="offline_capture",
        sha256=evaluation["report_hash"],
    )


def run_fleet_scope_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Read manifest strictly, evaluate fleet scope score, pack bundle, and export KG triples verbatim."""
    b = budgets or Budgets()
    mpath = Path(manifest_path)
    try:
        manifest = strict_read_scope_json(mpath, max_bytes=b.max_bytes, operation="run_fleet_scope_manifest")
    except FleetScopeFailure as exc:
        raise _map_scope_failure(exc, operation="run_fleet_scope_manifest", path=mpath) from exc

    env = evaluate_fleet_scope(
        manifest,
        now_utc=now_utc,
        source_label=str(mpath),
        repo_root=repo_root,
    )
    data = env["facets"]["fleet_scope"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["score_id"], notes="Fleet scope benchmark score evaluation")
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": FLEET_SCOPE_PIPELINE_REPORT_SCHEMA,
        "case_id": data["score_id"],
        "score_id": data["score_id"],
        "case_set_id": data["case_set_id"],
        "as_of_utc": data["as_of_utc"],
        "status": data["status"],
        "fleet_adherent": data["fleet_adherent"],
        "headline_blocked": data["headline_blocked"],
        "blocking_reasons": data["blocking_reasons"],
        "counts": data["counts"],
        "denominator": data["denominator"],
        "total_case_count": data["total_case_count"],
        "fleet_total_count": data["fleet_total_count"],
        "unmeasured_count": data["unmeasured_count"],
        "unmeasured_share": data["unmeasured_share"],
        "unmeasured_capabilities": data["unmeasured_capabilities"],
        "score_interval": data["score_interval"],
        "fleet_enumeration_hash": data["fleet_enumeration_hash"],
        "fleet_enumeration_source": data["fleet_enumeration_source"],
        "fleet_wide_verified": data["fleet_wide_verified"],
        "case_set_hash": data["case_set_hash"],
        "score_hash": data["score_hash"],
        "score_seal": data["score_seal"],
        "report_hash": data["report_hash"],
        "report_seal": data["report_seal"],
        "near_duplicate_check_mode": data["near_duplicate_check_mode"],
        "per_capability": data["per_capability"],
        "case_results": data["case_results"],
        "absence_claimable": False,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "kg_triples_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
        "limitations": list(FLEET_SCOPE_LIMITATIONS),
    }


def verify_fleet_scope_file(
    score_path: str | Path,
    *,
    manifest_path: str | Path | None = None,
    as_of_utc: str | None = None,
    expected_case_set_hash: str | None = None,
    expected_fleet_enumeration_hash: str | None = None,
    require_fleet_wide: bool = False,
    repo_root: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify a sealed fleet scope score file against optional raw manifest re-derivation."""
    b = budgets or Budgets()
    spath = Path(score_path)
    try:
        score_doc = strict_read_scope_json(spath, max_bytes=b.max_bytes, operation="verify_fleet_scope")
        if manifest_path is not None:
            manifest = strict_read_scope_json(Path(manifest_path), max_bytes=b.max_bytes, operation="verify_fleet_scope")
            if not isinstance(manifest, dict):
                raise FleetScopeFailure("malformed", "manifest must be a JSON object", operation="verify_fleet_scope")
            eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
            if eff_as_of is None:
                raise FleetScopeFailure("malformed", "as_of_utc is required for verification", operation="verify_fleet_scope")
            fleet_caps = None if repo_root is not None else manifest.get("fleet_capabilities")
            verified = verify_fleet_scope_score(
                score_doc,
                cases=manifest.get("cases") if "cases" in manifest else [],
                declared_scopes=manifest.get("declared_scopes"),
                as_of_utc=eff_as_of,
                repo_root=repo_root,
                fleet_capabilities=fleet_caps,
                policy=manifest.get("policy"),
                training_examples=manifest.get("training_examples"),
                training_example_ids=manifest.get("training_example_ids"),
                training_example_hashes=manifest.get("training_example_hashes"),
                expected_case_set_hash=expected_case_set_hash,
                expected_fleet_enumeration_hash=expected_fleet_enumeration_hash,
                expected_as_of_utc=as_of_utc,
                require_fleet_wide=require_fleet_wide,
            )
            return {
                "score_verified": True,
                "mode": "full_rederivation",
                "score_id": verified["score_id"],
                "case_set_hash": verified["case_set_hash"],
                "fleet_enumeration_hash": verified["fleet_enumeration_hash"],
                "fleet_wide_verified": verified["fleet_wide_verified"],
                "as_of_utc": verified["as_of_utc"],
                "fleet_adherent": verified["fleet_adherent"],
                "headline_blocked": verified["headline_blocked"],
                "blocking_reasons": verified["blocking_reasons"],
                "counts": verified["counts"],
                "denominator": verified["denominator"],
                "unmeasured_count": verified["unmeasured_count"],
                "unmeasured_share": verified["unmeasured_share"],
                "score_interval": verified["score_interval"],
                "score_seal": verified["score_seal"],
                "absence_claimable": False,
            }
        # Seal-only verification when raw manifest is not supplied.
        res = verify_score_seal_only(
            score_doc,
            expected_as_of_utc=as_of_utc,
            expected_fleet_enumeration_hash=expected_fleet_enumeration_hash,
            require_fleet_wide=require_fleet_wide,
            operation="verify_fleet_scope",
        )
        return {
            "score_verified": True,
            "mode": "seal_only",
            **res,
        }
    except FleetScopeFailure as exc:
        raise _map_scope_failure(exc, operation="verify_fleet_scope", path=spath) from exc


__all__ = [
    "CASE_SEAL_PREFIX",
    "DEFAULT_MAX_CASE_AGE_SECONDS",
    "DEFAULT_MAX_INCOMPLETE_COUNT",
    "DEFAULT_MAX_NON_DISCRIMINATING_COUNT",
    "DEFAULT_MAX_UNMEASURED_SHARE",
    "DEFAULT_MAX_UNKNOWN_COUNT",
    "DEFAULT_MIN_CASES_PER_CAPABILITY",
    "DEFAULT_PASS_THRESHOLD",
    "FLEET_SCOPE_CASE_SCHEMA",
    "FLEET_SCOPE_FACET_SCHEMA",
    "FLEET_SCOPE_LIMITATIONS",
    "FLEET_SCOPE_MANIFEST_SCHEMA",
    "FLEET_SCOPE_PIPELINE_REPORT_SCHEMA",
    "FLEET_SCOPE_POLICY_SCHEMA",
    "FLEET_SCOPE_REPORT_SCHEMA",
    "FLEET_SCOPE_SCORE_SCHEMA",
    "MAX_CASES_PER_CAPABILITY_CEILING",
    "MAX_CASE_AGE_SECONDS_CEILING",
    "MAX_INCOMPLETE_COUNT_CEILING",
    "MAX_NON_DISCRIMINATING_COUNT_CEILING",
    "MAX_PASS_THRESHOLD_CEILING",
    "MAX_SCOPE_FILE_BYTES",
    "MAX_UNMEASURED_SHARE_CEILING",
    "MAX_UNKNOWN_COUNT_CEILING",
    "MIN_CASES_PER_CAPABILITY_FLOOR",
    "MIN_CASE_AGE_SECONDS_FLOOR",
    "MIN_PASS_THRESHOLD_FLOOR",
    "NEAR_DUPLICATE_JACCARD_THRESHOLD",
    "REPORT_SEAL_PREFIX",
    "SCORE_SEAL_PREFIX",
    "UNWIRED_FLEET_SCOPE_SURFACES",
    "VALID_ACTION_KINDS",
    "VALID_CAPABILITY_STATUSES",
    "VALID_CASE_VERDICTS",
    "VALID_ENUMERATION_SOURCES",
    "VALID_TARGET_KINDS",
    "WIRED_FLEET_SCOPE_SURFACES",
    "FleetScopeFailure",
    "enumerate_fleet_targets",
    "evaluate_fleet_scope",
    "evaluate_fleet_scope_manifest",
    "evaluate_fleet_scope_score",
    "run_fleet_scope_manifest",
    "strict_parse_scope_json",
    "strict_read_scope_json",
    "validate_fleet_scope_policy",
    "verify_fleet_scope_file",
    "verify_fleet_scope_score",
    "verify_score_seal_only",
]
