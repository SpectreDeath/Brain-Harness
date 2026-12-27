"""Runtime-governor core seam for t3os #3 three-way update reconciliation.

Wires three live offline governance surfaces:
1. ``task_workspace`` — enforces local-change-wins preservation and pre-change backup completeness.
2. ``sync_sequence`` — enforces monotonic history ordering, idempotent resume, and declined-version gating.
3. ``policy_compile`` — enforces strict policy floors (``unknown_digest_is_clean: false``, ``cross_version_consent_allowed: false``).

De-scoped (unwired) surfaces: ``live_filesystem_updater``,
``live_service_manager_ctl``, ``live_package_manager_bridge``,
``live_session_restarter``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_bytes

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "three_way_update.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.three_way_update import (  # noqa: E402
    DE_SCOPED_SURFACES,
    THREE_WAY_UPDATE_LIMITATIONS,
    WIRED_SURFACES,
    ThreeWayUpdateFailure,
    evaluate_three_way_update,
    export_three_way_update_kg_triples,
    project_to_policy_compile,
    project_to_sync_sequence,
    project_to_task_workspace,
    strict_loads,
)

THREE_WAY_UPDATE_MANIFEST_SCHEMA = "gov_core.three_way_update_manifest/1"
THREE_WAY_UPDATE_FACET_SCHEMA = "gov_core.three_way_update/1"
THREE_WAY_UPDATE_PIPELINE_REPORT_SCHEMA = "gov_core.three_way_update_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "base_version",
        "target_version",
        "items",
        "history",
        "backup_manifest",
        "declined_versions",
        "consent",
        "doctor_before",
        "doctor_after",
        "expected_history_event_ids",
        "restart_performed_in_session",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ThreeWayUpdateFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_three_way_update_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case three-way update manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise ThreeWayUpdateFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != THREE_WAY_UPDATE_MANIFEST_SCHEMA:
        raise ThreeWayUpdateFailure("invalid_manifest_schema", f"schema must be {THREE_WAY_UPDATE_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise ThreeWayUpdateFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise ThreeWayUpdateFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise ThreeWayUpdateFailure("missing_as_of_utc", "manifest requires as_of_utc")
    fleet_id = (
        _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
        if ("fleet_id" in manifest and manifest["fleet_id"] is not None)
        else "fleet-gov-1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ThreeWayUpdateFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise ThreeWayUpdateFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise ThreeWayUpdateFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise ThreeWayUpdateFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise ThreeWayUpdateFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "task_workspace"
        )
        if surface not in WIRED_SURFACES:
            raise ThreeWayUpdateFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "fleet_id": fleet_id,
            "base_version": c.get("base_version"),
            "target_version": c.get("target_version"),
            "items": c.get("items"),
            "history": c.get("history"),
            "backup_manifest": c.get("backup_manifest"),
            "declined_versions": c.get("declined_versions"),
            "consent": c.get("consent"),
            "doctor_before": c.get("doctor_before"),
            "doctor_after": c.get("doctor_after"),
            "expected_history_event_ids": c.get("expected_history_event_ids"),
            "restart_performed_in_session": c.get("restart_performed_in_session", False),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_three_way_update(**verify_source)
        kg_obj = export_three_way_update_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "target_version": report["target_version"],
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "partial": report["partial"],
                "local_change_wins": report["local_change_wins"],
                "overwrite_allowed": report["overwrite_allowed"],
                "pending_restart_required": report["pending_restart_required"],
                "restart_performed_in_session": report["restart_performed_in_session"],
                "declined_version_blocked": report["declined_version_blocked"],
                "interrupted_resume_detected": report["interrupted_resume_detected"],
                "backup_manifest_complete": report["backup_manifest_complete"],
                "worsened_checks": report["worsened_checks"],
                "dropped_doctor_checks": report["dropped_doctor_checks"],
                "fleet_wide_verified": False,
                "refusals": report["refusals"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "item_audits": report["item_audits"],
                "task_workspace_projection": project_to_task_workspace(report, verify_source=verify_source),
                "sync_sequence_projection": project_to_sync_sequence(report, verify_source=verify_source),
                "policy_compile_projection": project_to_policy_compile(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": THREE_WAY_UPDATE_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(THREE_WAY_UPDATE_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="three_way_update",
        facets={
            "three_way_update": make_facet(
                "three_way_update",
                facet_data,
                coverage=CoverageDeclaration(scope="three_way_update", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("three_way_update", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Three-way update reconciliation preserving local change across task_workspace, sync_sequence, and policy_compile (t3os #3)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": THREE_WAY_UPDATE_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_three_way_update_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_three_way_update_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_three_way_update_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, ThreeWayUpdateFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_three_way_update_manifest", path=str(mp)) from exc
