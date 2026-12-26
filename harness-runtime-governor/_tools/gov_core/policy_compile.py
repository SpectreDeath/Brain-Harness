"""Thin pure-stdlib adapter exposing `_compose.policy_compile` through `gov_core`."""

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
if (_REPO_ROOT / "_compose" / "policy_compile.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.policy_compile import (  # noqa: E402
    COMPILED_POLICY_PAYLOAD_SCHEMA,
    COMPILED_POLICY_SCHEMA,
    COVERED_BOUND_KINDS,
    MUTATING_TOOL_VERBS,
    POLICY_COMPILE_LIMITATIONS,
    POLICY_DRIFT_REPORT_SCHEMA,
    POLICY_DRIFT_SEAL_PREFIX,
    POLICY_MANIFEST_SCHEMA,
    POLICY_RECORD_SEAL_PREFIX,
    POLICY_SEAL_PREFIX,
    POLICY_SOURCE_SCHEMA,
    SUPPORTED_SURFACES,
    UNWIRED_SURFACES,
    WIRED_SURFACES,
    PolicyCompileFailure,
    canonical_policy_json,
    canonicalize_endpoint_label,
    canonicalize_hostname,
    canonicalize_tool_name,
    compile_policy_bundle,
    compile_policy_for_surface,
    detect_policy_drift,
    evaluate_policy_compile_manifest,
    is_mutating_tool_name,
    is_tool_denied_by_verbs,
    strict_parse_policy_json,
    strict_read_policy_json,
    tool_collapsed_key,
    validate_policy_source,
    verify_compiled_policy,
    verify_policy_drift_report,
)

POLICY_COMPILE_FACET_SCHEMA = "gov_core.policy_compile/1"
POLICY_COMPILE_REPORT_SCHEMA = "gov_core.policy_compile_pipeline_report/1"


def _map_policy_failure(exc: PolicyCompileFailure, *, operation: str, path: Path | str | None = None) -> TargetFailure:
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


def evaluate_policy_compile(
    manifest: dict[str, Any],
    *,
    now_utc: str | None = None,
    source_label: str = "<policy_compile_manifest>",
) -> dict[str, Any]:
    """Evaluate a policy compile & drift manifest and wrap results in a sealed gov_core.envelope/1."""
    try:
        evaluation = evaluate_policy_compile_manifest(manifest, now_utc=now_utc)
    except PolicyCompileFailure as exc:
        raise _map_policy_failure(exc, operation="evaluate_policy_compile", path=source_label) from exc

    status = str(evaluation["status"])
    cov_status = "unknown" if status == "unknown" else ("partial" if status in ("drift", "partial") else "complete")
    facet_data = {
        **evaluation,
        "schema": POLICY_COMPILE_FACET_SCHEMA,
    }
    facets = {
        "policy_compile": make_facet(
            "policy_compile",
            facet_data,
            availability=FacetAvailability(True),
            coverage=CoverageDeclaration(
                scope="policy_compile",
                status=cov_status,
                truncated=False,
                omitted_count=0,
            ),
            item_count=evaluation["counts"]["case_count"],
        )
    }
    signatures = [
        make_signature(
            "policy_compile_summary",
            f"status:{status}",
            metadata={
                "case_id": evaluation["case_id"],
                "policy_consistent": evaluation["policy_consistent"],
                "counts": evaluation["counts"],
            },
        )
    ]
    return make_envelope(
        target_path=sanitize_path(source_label),
        detected_kind="policy_compile",
        facets=facets,
        signatures=signatures,
        limitations=list(POLICY_COMPILE_LIMITATIONS),
        source_mode="offline_capture",
    )


def run_policy_compile_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run policy compilation and drift checks from a manifest file, packing bundle/2 and kg_triples/1."""
    b = budgets or Budgets()
    mpath = Path(manifest_path)
    try:
        manifest = strict_read_policy_json(mpath, max_bytes=b.max_bytes, operation="run_policy_compile_manifest")
    except PolicyCompileFailure as exc:
        raise _map_policy_failure(exc, operation="run_policy_compile_manifest", path=mpath) from exc

    env = evaluate_policy_compile(manifest, now_utc=now_utc, source_label=str(mpath))
    data = env["facets"]["policy_compile"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Deterministic policy compile + drift report")
    kg = export_knowledge_graph_triples(bundle)

    return {
        "schema": POLICY_COMPILE_REPORT_SCHEMA,
        "harness": "harness-runtime-governor",
        "case_id": data["case_id"],
        "status": data["status"],
        "policy_consistent": data["policy_consistent"],
        "absence_claimable": False,
        "counts": data["counts"],
        "covered_bound_kinds": data["covered_bound_kinds"],
        "wired_surfaces": data["wired_surfaces"],
        "unwired_surfaces": data["unwired_surfaces"],
        "cases": [
            {
                "case_id": c["case_id"],
                "policy_id": c["policy_id"],
                "policy_version": c["policy_version"],
                "fleet_status": c["fleet_status"],
                "policy_consistent": c["policy_consistent"],
                "absence_claimable": False,
                "counts": c["counts"],
                "report_seal": c["report_seal"],
                "surfaces": {
                    sid: {
                        "policy_status": sv["policy_status"],
                        "match": sv["match"],
                        "fail_closed": sv["fail_closed"],
                        "posture_verdict": sv["posture_verdict"],
                        "label_contradicts_shape": sv["label_contradicts_shape"],
                        "reasons": sv["reasons"],
                        "absence_claimable": False,
                    }
                    for sid, sv in c["surfaces"].items()
                },
            }
            for c in data["cases"]
        ],
        "limitations": list(POLICY_COMPILE_LIMITATIONS),
        "bundle_id": bundle["bundle_id"],
        "triple_count": kg["triple_count"],
        "bundle": bundle,
        "kg_triples": kg,
    }


def verify_policy_artifact_or_report_file(
    artifact_path: str | Path,
    *,
    surface_id: str | None = None,
    source_path: str | Path | None = None,
    expected_hash: str | None = None,
    as_of_utc: str | None = None,
    max_compile_age_seconds: int | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify a compiled policy artifact (or policy drift report) from disk fail-closed."""
    b = budgets or Budgets()
    apath = Path(artifact_path)
    try:
        doc = strict_read_policy_json(apath, max_bytes=b.max_bytes, operation="verify_policy")
        src = (
            strict_read_policy_json(Path(source_path), max_bytes=b.max_bytes, operation="verify_policy")
            if source_path is not None
            else None
        )
        if not isinstance(doc, dict):
            raise PolicyCompileFailure("integrity", "Policy artifact/report JSON root must be an object", operation="verify_policy")
        if doc.get("schema") == COMPILED_POLICY_SCHEMA:
            target_surface = surface_id or doc.get("surface_id")
            if not isinstance(target_surface, str) or not target_surface:
                raise PolicyCompileFailure("selection", "--surface-id is required to verify a compiled policy artifact", operation="verify_policy")
            return verify_compiled_policy(
                doc,
                expected_surface_id=target_surface,
                policy_source=src,
                expected_policy_hash=expected_hash,
                as_of_utc=as_of_utc,
                max_compile_age_seconds=max_compile_age_seconds,
                operation="verify_policy",
            )
        if doc.get("schema") == POLICY_DRIFT_REPORT_SCHEMA:
            if src is None:
                raise PolicyCompileFailure("selection", "--source is required to re-derive a policy drift report", operation="verify_policy")
            raise PolicyCompileFailure(
                "selection",
                "Use detect_policy_drift / verify_policy_drift_report with installed artifacts to verify a drift report",
                operation="verify_policy",
            )
        raise PolicyCompileFailure(
            "integrity",
            f"Unsupported policy document schema {doc.get('schema')!r}; expected {COMPILED_POLICY_SCHEMA!r}",
            operation="verify_policy",
        )
    except PolicyCompileFailure as exc:
        raise _map_policy_failure(exc, operation="verify_policy", path=apath) from exc


__all__ = [
    "COMPILED_POLICY_PAYLOAD_SCHEMA",
    "COMPILED_POLICY_SCHEMA",
    "COVERED_BOUND_KINDS",
    "MUTATING_TOOL_VERBS",
    "POLICY_COMPILE_FACET_SCHEMA",
    "POLICY_COMPILE_LIMITATIONS",
    "POLICY_COMPILE_REPORT_SCHEMA",
    "POLICY_DRIFT_REPORT_SCHEMA",
    "POLICY_DRIFT_SEAL_PREFIX",
    "POLICY_MANIFEST_SCHEMA",
    "POLICY_RECORD_SEAL_PREFIX",
    "POLICY_SEAL_PREFIX",
    "POLICY_SOURCE_SCHEMA",
    "SUPPORTED_SURFACES",
    "UNWIRED_SURFACES",
    "WIRED_SURFACES",
    "PolicyCompileFailure",
    "canonical_policy_json",
    "canonicalize_endpoint_label",
    "canonicalize_hostname",
    "canonicalize_tool_name",
    "compile_policy_bundle",
    "compile_policy_for_surface",
    "detect_policy_drift",
    "evaluate_policy_compile",
    "evaluate_policy_compile_manifest",
    "is_mutating_tool_name",
    "is_tool_denied_by_verbs",
    "run_policy_compile_manifest",
    "strict_parse_policy_json",
    "strict_read_policy_json",
    "tool_collapsed_key",
    "validate_policy_source",
    "verify_compiled_policy",
    "verify_policy_artifact_or_report_file",
    "verify_policy_drift_report",
]
