"""Thin pure-stdlib adapter exposing ``_compose.time_window`` through ``gov_core``."""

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
if (_REPO_ROOT / "_compose" / "time_window.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.time_window import (  # noqa: E402
    BOUND_SEAL_PREFIX,
    DECISION_SEAL_PREFIX,
    MAX_ABSOLUTE_WINDOW_DURATION_SECONDS,
    MAX_CLOCK_SKEW_SECONDS,
    MAX_FRESHNESS_BOUND_SECONDS,
    MAX_TIME_WINDOW_FILE_BYTES,
    MIN_WINDOW_DURATION_SECONDS,
    PAUSE_STATE_SEAL_PREFIX,
    REPORT_SEAL_PREFIX,
    SUPPORTED_WINDOW_KINDS,
    TIME_WINDOW_BOUND_SCHEMA,
    TIME_WINDOW_DECISION_SCHEMA,
    TIME_WINDOW_LIMITATIONS,
    TIME_WINDOW_MANIFEST_SCHEMA,
    TIME_WINDOW_PAUSE_STATE_SCHEMA,
    TIME_WINDOW_REPORT_SCHEMA,
    UNRESTRICTED_CONTINUOUS_SECONDS,
    UNWIRED_TIME_WINDOW_SURFACES,
    VALID_WEEKDAYS,
    WIRED_TIME_WINDOW_SURFACES,
    TimeWindowFailure,
    audit_fleet_time_windows,
    check_fleet_all_time_bounded_claim,
    compile_time_window_bound,
    create_pause_state,
    evaluate_resume_from_pause,
    evaluate_time_window,
    evaluate_time_window_manifest,
    parse_aware_iso_timestamp,
    strict_parse_time_window_json,
    strict_read_time_window_json,
    validate_timezone_name,
    verify_time_window_bound,
    verify_time_window_decision,
)

TIME_WINDOW_FACET_SCHEMA = "gov_core.time_window/1"
TIME_WINDOW_PIPELINE_REPORT_SCHEMA = "gov_core.time_window_pipeline_report/1"


def _map_time_window_failure(
    exc: TimeWindowFailure,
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


def compile_time_window_checked(raw_bound: dict[str, Any]) -> dict[str, Any]:
    """Compile a time-window bound, mapping failures to ``TargetFailure``."""
    try:
        return compile_time_window_bound(raw_bound)
    except TimeWindowFailure as exc:
        raise _map_time_window_failure(exc, operation="compile_time_window_bound") from exc


def verify_time_window_checked(
    bound: dict[str, Any],
    *,
    expected_bound_hash: str | None = None,
) -> dict[str, Any]:
    """Verify a time-window bound, mapping failures to ``TargetFailure``."""
    try:
        return verify_time_window_bound(bound, expected_bound_hash=expected_bound_hash)
    except TimeWindowFailure as exc:
        raise _map_time_window_failure(exc, operation="verify_time_window_bound") from exc


def evaluate_time_window_checked(
    surface_id: str,
    bound: dict[str, Any] | None,
    *,
    as_of: str,
    check_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a time-window bound at ``as_of``, mapping failures to ``TargetFailure``."""
    try:
        return evaluate_time_window(surface_id, bound, as_of=as_of, check_options=check_options)
    except TimeWindowFailure as exc:
        raise _map_time_window_failure(exc, operation="evaluate_time_window") from exc


def evaluate_time_window_envelope(
    manifest: dict[str, Any],
    *,
    now_utc: str | None = None,
    source_label: str = "<time_window_manifest>",
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a time-window manifest and wrap in a sealed ``gov_core.envelope/1``."""
    try:
        evaluation = evaluate_time_window_manifest(manifest, now_utc=now_utc, repo_root=repo_root)
    except TimeWindowFailure as exc:
        raise _map_time_window_failure(exc, operation="evaluate_time_window_manifest", path=source_label) from exc

    status = str(evaluation["status"])
    counts = evaluation["counts"]
    cov_status = "unknown" if counts["unknown_count"] == counts["case_count"] else ("partial" if status != "inside_authorized" else "complete")
    facet_data = {
        **evaluation,
        "schema": TIME_WINDOW_FACET_SCHEMA,
    }
    facets = {
        "time_window": make_facet(
            "time_window",
            facet_data,
            availability=FacetAvailability(True),
            coverage=CoverageDeclaration(
                scope="time_window",
                status=cov_status,
                truncated=False,
                omitted_count=0,
            ),
            item_count=counts["case_count"],
        )
    }
    signatures = [
        make_signature(
            "time_window_summary",
            f"status:{status}",
            metadata={
                "case_id": evaluation["case_id"],
                "counts": counts,
                "absence_claimable": False,
            },
        )
    ]
    return make_envelope(
        target_path=sanitize_path(source_label),
        detected_kind="time_window",
        facets=facets,
        signatures=signatures,
        limitations=list(TIME_WINDOW_LIMITATIONS),
        source_mode="offline_capture",
        sha256=evaluation["report_hash"],
    )


def run_time_window_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Read manifest strictly, evaluate time windows, pack bundle, export KG triples."""
    b = budgets or Budgets()
    mpath = Path(manifest_path)
    try:
        manifest = strict_read_time_window_json(mpath, max_bytes=b.max_bytes, operation="run_time_window_manifest")
    except TimeWindowFailure as exc:
        raise _map_time_window_failure(exc, operation="run_time_window_manifest", path=mpath) from exc

    env = evaluate_time_window_envelope(
        manifest,
        now_utc=now_utc,
        source_label=str(mpath),
        repo_root=repo_root,
    )
    data = env["facets"]["time_window"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Time-window bounds evaluation")
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": TIME_WINDOW_PIPELINE_REPORT_SCHEMA,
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
        "limitations": list(TIME_WINDOW_LIMITATIONS),
    }


def verify_time_window_file(
    bound_path: str | Path,
    *,
    surface_id: str | None = None,
    as_of: str | None = None,
    decision_file: str | Path | None = None,
    expected_bound_hash: str | None = None,
    capability_id: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify a time-window bound and optional decision file at ``as_of`` fail-closed."""
    b = budgets or Budgets()
    bpath = Path(bound_path)
    try:
        bound_doc = strict_read_time_window_json(bpath, max_bytes=b.max_bytes, operation="verify_time_window")
        verified = verify_time_window_bound(
            bound_doc,
            expected_bound_hash=expected_bound_hash,
            operation="verify_time_window",
        )
        out: dict[str, Any] = {
            "bound_verified": True,
            "bound_id": verified["bound_id"],
            "timezone": verified["timezone"],
            "bound_hash": verified["bound_hash"],
            "bound_seal": verified["bound_seal"],
            "derived_shape": verified["derived_shape"],
            "absence_claimable": False,
        }
        opts = {"capability_id": capability_id} if capability_id is not None else None
        if as_of is not None:
            if surface_id is None:
                raise TimeWindowFailure("malformed", "--surface-id is required when --as-of is provided", operation="verify_time_window")
            out["evaluation"] = evaluate_time_window(surface_id, verified, as_of=as_of, check_options=opts, operation="verify_time_window")
        if decision_file is not None:
            if surface_id is None or as_of is None:
                raise TimeWindowFailure("malformed", "--surface-id and --as-of are required when --decision-file is provided", operation="verify_time_window")
            dec_doc = strict_read_time_window_json(Path(decision_file), max_bytes=b.max_bytes, operation="verify_time_window")
            out["decision_verified"] = True
            out["decision"] = verify_time_window_decision(
                dec_doc,
                bound=verified,
                surface_id=surface_id,
                as_of=as_of,
                check_options=opts,
                operation="verify_time_window",
            )
        return out
    except TimeWindowFailure as exc:
        raise _map_time_window_failure(exc, operation="verify_time_window", path=bpath) from exc


__all__ = [
    "BOUND_SEAL_PREFIX",
    "DECISION_SEAL_PREFIX",
    "MAX_ABSOLUTE_WINDOW_DURATION_SECONDS",
    "MAX_CLOCK_SKEW_SECONDS",
    "MAX_FRESHNESS_BOUND_SECONDS",
    "MAX_TIME_WINDOW_FILE_BYTES",
    "MIN_WINDOW_DURATION_SECONDS",
    "PAUSE_STATE_SEAL_PREFIX",
    "REPORT_SEAL_PREFIX",
    "SUPPORTED_WINDOW_KINDS",
    "TIME_WINDOW_BOUND_SCHEMA",
    "TIME_WINDOW_DECISION_SCHEMA",
    "TIME_WINDOW_FACET_SCHEMA",
    "TIME_WINDOW_LIMITATIONS",
    "TIME_WINDOW_MANIFEST_SCHEMA",
    "TIME_WINDOW_PAUSE_STATE_SCHEMA",
    "TIME_WINDOW_PIPELINE_REPORT_SCHEMA",
    "TIME_WINDOW_REPORT_SCHEMA",
    "UNRESTRICTED_CONTINUOUS_SECONDS",
    "UNWIRED_TIME_WINDOW_SURFACES",
    "VALID_WEEKDAYS",
    "WIRED_TIME_WINDOW_SURFACES",
    "TimeWindowFailure",
    "audit_fleet_time_windows",
    "check_fleet_all_time_bounded_claim",
    "compile_time_window_bound",
    "compile_time_window_checked",
    "create_pause_state",
    "evaluate_resume_from_pause",
    "evaluate_time_window",
    "evaluate_time_window_checked",
    "evaluate_time_window_envelope",
    "evaluate_time_window_manifest",
    "parse_aware_iso_timestamp",
    "run_time_window_manifest",
    "strict_parse_time_window_json",
    "strict_read_time_window_json",
    "validate_timezone_name",
    "verify_time_window_bound",
    "verify_time_window_checked",
    "verify_time_window_decision",
    "verify_time_window_file",
]
