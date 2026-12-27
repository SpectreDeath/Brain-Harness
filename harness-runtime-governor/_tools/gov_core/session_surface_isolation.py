"""Runtime-governor core seam for t3os #4 private session surface isolation with reclaim window.

Wires three live offline governance surfaces:
1. ``confinement`` — enforces private surface/profile isolation, headless-by-default, and no child inheritance.
2. ``steering_inbox`` — enforces view-only default grant and explicit time-boxed takeover boundaries.
3. ``policy_compile`` — enforces bounded reclaim window ([60, 1800]s), waiting cap, and policy floors.

De-scoped (unwired) surfaces: ``live_vnc_server``,
``live_x11_display_manager``, ``live_browser_profile_launcher``,
``live_input_event_injector``.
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
if (_REPO_ROOT / "_compose" / "session_surface_isolation.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.session_surface_isolation import (  # noqa: E402
    DE_SCOPED_SURFACES,
    SESSION_SURFACE_ISOLATION_LIMITATIONS,
    WIRED_SURFACES,
    SessionSurfaceIsolationFailure,
    evaluate_session_surface_isolation,
    export_session_surface_isolation_kg_triples,
    project_to_confinement,
    project_to_policy_compile,
    project_to_steering_inbox,
    strict_loads,
)

SESSION_SURFACE_ISOLATION_MANIFEST_SCHEMA = "gov_core.session_surface_isolation_manifest/1"
SESSION_SURFACE_ISOLATION_FACET_SCHEMA = "gov_core.session_surface_isolation/1"
SESSION_SURFACE_ISOLATION_PIPELINE_REPORT_SCHEMA = "gov_core.session_surface_isolation_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "allocations",
        "grants",
        "teardowns",
        "ledger_proof",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SessionSurfaceIsolationFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_session_surface_isolation_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case session surface isolation manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise SessionSurfaceIsolationFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != SESSION_SURFACE_ISOLATION_MANIFEST_SCHEMA:
        raise SessionSurfaceIsolationFailure("invalid_manifest_schema", f"schema must be {SESSION_SURFACE_ISOLATION_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise SessionSurfaceIsolationFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SessionSurfaceIsolationFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise SessionSurfaceIsolationFailure("missing_as_of_utc", "manifest requires as_of_utc")
    fleet_id = (
        _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
        if ("fleet_id" in manifest and manifest["fleet_id"] is not None)
        else "fleet-gov-1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise SessionSurfaceIsolationFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise SessionSurfaceIsolationFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SessionSurfaceIsolationFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise SessionSurfaceIsolationFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise SessionSurfaceIsolationFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "confinement"
        )
        if surface not in WIRED_SURFACES:
            raise SessionSurfaceIsolationFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "fleet_id": fleet_id,
            "allocations": c.get("allocations"),
            "grants": c.get("grants"),
            "teardowns": c.get("teardowns"),
            "ledger_proof": c.get("ledger_proof"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_session_surface_isolation(**verify_source)
        kg_obj = export_session_surface_isolation_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "partial": report["partial"],
                "headless_by_default": report["headless_by_default"],
                "default_grant_mode": report["default_grant_mode"],
                "shared_surface_allowed": report["shared_surface_allowed"],
                "profile_merge_allowed": report["profile_merge_allowed"],
                "cross_session_reclaim_allowed": report["cross_session_reclaim_allowed"],
                "child_inheritance_allowed": report["child_inheritance_allowed"],
                "ledger_proof_valid": report["ledger_proof_valid"],
                "waiting_count_overflow": report["waiting_count_overflow"],
                "active_cap_exceeded": report["active_cap_exceeded"],
                "fleet_wide_verified": False,
                "refusals": report["refusals"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "allocation_audits": report["allocation_audits"],
                "confinement_projection": project_to_confinement(report, verify_source=verify_source),
                "steering_inbox_projection": project_to_steering_inbox(report, verify_source=verify_source),
                "policy_compile_projection": project_to_policy_compile(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": SESSION_SURFACE_ISOLATION_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SESSION_SURFACE_ISOLATION_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="session_surface_isolation",
        facets={
            "session_surface_isolation": make_facet(
                "session_surface_isolation",
                facet_data,
                coverage=CoverageDeclaration(scope="session_surface_isolation", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("session_surface_isolation", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Private session surface isolation with reclaim window across confinement, steering_inbox, and policy_compile (t3os #4)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": SESSION_SURFACE_ISOLATION_PIPELINE_REPORT_SCHEMA,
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


def run_session_surface_isolation_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_session_surface_isolation_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_session_surface_isolation_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, SessionSurfaceIsolationFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_session_surface_isolation_manifest", path=str(mp)) from exc
