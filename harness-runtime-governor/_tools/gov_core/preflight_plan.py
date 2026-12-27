"""Runtime-governor core seam for Strata #7 preflight plan + per-surface connect check.

Wires three live offline governance surfaces:
1. ``budget_ledger`` — pre-spend reservation/refusal projection (never coerces unknown to 0).
2. ``capability_contracts`` — cost-bounds compatibility projection.
3. ``probe_certify`` — per-surface connect-check readiness projection (offline never live_certified).

De-scoped (unwired) surfaces: ``live_model_gateway_preflight``,
``live_mcp_connect_probe``, ``live_cloud_quota_api``, ``live_disk_statvfs_probe``.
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
if (_REPO_ROOT / "_compose" / "preflight_plan.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.preflight_plan import (  # noqa: E402
    DE_SCOPED_SURFACES,
    PREFLIGHT_LIMITATIONS,
    WIRED_SURFACES,
    PreflightPlanFailure,
    evaluate_preflight_plan,
    export_preflight_kg_triples,
    project_to_budget_ledger_preflight,
    project_to_capability_contract_preflight,
    project_to_probe_certify_readiness,
    strict_loads,
)

PREFLIGHT_PLAN_MANIFEST_SCHEMA = "gov_core.preflight_plan_manifest/1"
PREFLIGHT_PLAN_FACET_SCHEMA = "gov_core.preflight_plan/1"
PREFLIGHT_PLAN_PIPELINE_REPORT_SCHEMA = "gov_core.preflight_plan_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "plan_id",
        "recipe_id",
        "recipe_digest",
        "surface",
        "capability_id",
        "steps",
        "bounds",
        "connect_checks",
        "actuals",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise PreflightPlanFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_preflight_plan_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case preflight-plan manifest across wired surfaces and emit source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise PreflightPlanFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise PreflightPlanFailure("unknown_key", f"Unknown key(s) in preflight-plan manifest: {unknown_manifest}")
    if manifest.get("schema") != PREFLIGHT_PLAN_MANIFEST_SCHEMA:
        raise PreflightPlanFailure("invalid_manifest_schema", f"schema must be {PREFLIGHT_PLAN_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise PreflightPlanFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise PreflightPlanFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise PreflightPlanFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise PreflightPlanFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_plan_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise PreflightPlanFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise PreflightPlanFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "plan_id" not in c:
            raise PreflightPlanFailure("invalid_case", f"cases[{idx}] missing plan_id")
        pid = _require_strict_str(c["plan_id"], f"cases[{idx}].plan_id")
        if pid in seen_plan_ids:
            raise PreflightPlanFailure("duplicate_plan_id", f"Duplicate plan_id in manifest: {pid!r}")
        seen_plan_ids.add(pid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "budget_ledger"
        )
        if surface not in WIRED_SURFACES:
            raise PreflightPlanFailure("unsupported_surface", f"{pid}: unsupported surface {surface!r}")

        rid = _require_strict_str(c["recipe_id"], f"cases[{idx}].recipe_id") if c.get("recipe_id") is not None else None
        cap_id = (
            _require_strict_str(c["capability_id"], f"cases[{idx}].capability_id")
            if ("capability_id" in c and c["capability_id"] is not None)
            else None
        )

        verify_source = {
            "plan_id": pid,
            "recipe_id": rid,
            "recipe_digest": c.get("recipe_digest"),
            "surface": surface,
            "fleet_id": fleet_id,
            "capability_id": cap_id,
            "as_of_utc": eff_as_of,
            "steps": c.get("steps"),
            "bounds": c.get("bounds"),
            "connect_checks": c.get("connect_checks"),
            "actuals": c.get("actuals"),
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_preflight_plan(**verify_source)
        kg_obj = export_preflight_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "plan_id": pid,
                "recipe_id": report["recipe_id"],
                "surface": surface,
                "verdict": report["verdict"],
                "proceed_allowed": report["proceed_allowed"],
                "pre_spend_refused": report["pre_spend_refused"],
                "spend_incurred": report["spend_incurred"],
                "refusal_reasons": report["refusal_reasons"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "planned_totals": report["planned_totals"],
                "denominator": report["denominator"],
                "refusal_record": report["refusal_record"],
                "reconciliation": report["reconciliation"],
                "budget_ledger_projection": project_to_budget_ledger_preflight(report),
                "capability_contract_projection": project_to_capability_contract_preflight(report),
                "probe_certify_projection": project_to_probe_certify_readiness(report),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": PREFLIGHT_PLAN_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PREFLIGHT_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="preflight_plan",
        facets={
            "preflight_plan": make_facet(
                "preflight_plan",
                facet_data,
                coverage=CoverageDeclaration(scope="preflight_plan", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("preflight_plan", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Preflight plan & per-surface connect-check evaluations across budget_ledger, capability_contracts, and probe_certify (Strata #7)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": PREFLIGHT_PLAN_PIPELINE_REPORT_SCHEMA,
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


def run_preflight_plan_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_preflight_plan_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_preflight_plan_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, PreflightPlanFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_preflight_plan_manifest", path=str(mp)) from exc
