"""Context-economizer core seam for Strata #1 residency planner.

Wires two live offline surfaces:
1. ``context_economizer`` — instruction/skill/observation items (size measured
   in estimated tokens or bytes) planned under hard hot/warm/cold budgets.
2. ``knowledge_image_mount`` — verified read-only ``knowledge_image`` mounted
   views projected into residency items while preserving ``claim_proven: False``
   and ``absence_claimable: False``.

De-scoped (unwired) surfaces: ``skill_runtime_loader``,
``live_drive_archive_tier``, ``live_model_kv_cache``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import sys
from typing import Any

from .ctx_bundle import pack_ctx_bundle
from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "residency_planner.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.knowledge_image import mount_image  # noqa: E402
from _compose.residency_planner import (  # noqa: E402
    DE_SCOPED_SURFACES,
    RESIDENCY_LIMITATIONS,
    ResidencyPlannerFailure,
    build_items_from_knowledge_mount,
    export_residency_kg_triples,
    plan_residency,
    verify_plan_receipt,
)

RESIDENCY_MANIFEST_SCHEMA = "ctx_core.residency_manifest/1"
RESIDENCY_FACET_SCHEMA = "ctx_core.residency_plan/1"
RESIDENCY_PIPELINE_REPORT_SCHEMA = "ctx_core.residency_pipeline_report/1"
WIRED_SURFACES: tuple[str, ...] = ("context_economizer", "knowledge_image_mount")


def plan_context_economizer_residency(
    *,
    case_id: str,
    tier_budgets: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    access_events: Sequence[Mapping[str, Any]],
    as_of_utc: str,
    fleet_id: str = "fleet-ctx-1",
    policy: Mapping[str, Any] | None = None,
    profile: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Plan residency for context-economizer items and verify the derived receipt."""
    plan = plan_residency(
        case_id=case_id,
        surface="context_economizer",
        fleet_id=fleet_id,
        as_of_utc=as_of_utc,
        tier_budgets=tier_budgets,
        items=items,
        access_events=access_events,
        policy=policy,
        profile=profile,
        declared_label=declared_label,
    )
    verify_plan_receipt(
        plan,
        case_id=case_id,
        surface="context_economizer",
        fleet_id=fleet_id,
        as_of_utc=as_of_utc,
        tier_budgets=tier_budgets,
        items=items,
        access_events=access_events,
        policy=policy,
        profile=profile,
        declared_label=declared_label,
    )
    return plan


def plan_knowledge_image_residency(
    *,
    case_id: str,
    image_manifest: Mapping[str, Any],
    tier_budgets: Mapping[str, Any],
    access_events: Sequence[Mapping[str, Any]],
    as_of_utc: str,
    fleet_id: str = "fleet-ctx-1",
    policy: Mapping[str, Any] | None = None,
    profile: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Mount a ``knowledge_image`` read-only, verify it, and plan residency for its entries."""
    mounted = mount_image(dict(image_manifest), as_of=as_of_utc)
    items, mount_meta = build_items_from_knowledge_mount(mounted)
    plan = plan_residency(
        case_id=case_id,
        surface="knowledge_image_mount",
        fleet_id=fleet_id,
        as_of_utc=as_of_utc,
        tier_budgets=tier_budgets,
        items=items,
        access_events=access_events,
        policy=policy,
        profile=profile,
        declared_label=declared_label,
    )
    verify_plan_receipt(
        plan,
        case_id=case_id,
        surface="knowledge_image_mount",
        fleet_id=fleet_id,
        as_of_utc=as_of_utc,
        tier_budgets=tier_budgets,
        items=items,
        access_events=access_events,
        policy=policy,
        profile=profile,
        declared_label=declared_label,
    )
    return plan, mount_meta


def evaluate_residency_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Evaluate a multi-case residency manifest across both wired surfaces and emit KG triples."""
    if not isinstance(manifest, dict):
        raise ResidencyPlannerFailure("invalid_manifest", "manifest must be a JSON object")
    if manifest.get("schema") != RESIDENCY_MANIFEST_SCHEMA:
        raise ResidencyPlannerFailure("invalid_manifest_schema", f"schema must be {RESIDENCY_MANIFEST_SCHEMA!r}")
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise ResidencyPlannerFailure("missing_case_id", "manifest missing required case_id")
    eff_as_of = as_of_utc or manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise ResidencyPlannerFailure("missing_as_of_utc", "manifest requires as_of_utc")
    fleet_id = str(manifest.get("fleet_id") or "fleet-ctx-1").strip()
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ResidencyPlannerFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []

    for c in cases:
        if not isinstance(c, dict) or not str(c.get("case_id") or "").strip():
            raise ResidencyPlannerFailure("invalid_case", "each case must be an object with case_id")
        cid = str(c["case_id"]).strip()
        surface = str(c.get("surface") or "context_economizer")
        mount_meta: dict[str, Any] | None = None

        if surface == "knowledge_image_mount":
            ki_manifest = c.get("knowledge_image_manifest")
            if not isinstance(ki_manifest, Mapping):
                raise ResidencyPlannerFailure("missing_knowledge_image_manifest", f"{cid}: missing knowledge_image_manifest")
            plan, mount_meta = plan_knowledge_image_residency(
                case_id=cid,
                image_manifest=ki_manifest,
                tier_budgets=c.get("tier_budgets") or {},
                access_events=c.get("access_events") or [],
                as_of_utc=eff_as_of,
                fleet_id=fleet_id,
                policy=c.get("policy"),
                profile=c.get("profile"),
                declared_label=c.get("declared_label"),
            )
        elif surface == "context_economizer":
            plan = plan_context_economizer_residency(
                case_id=cid,
                tier_budgets=c.get("tier_budgets") or {},
                items=c.get("items") or [],
                access_events=c.get("access_events") or [],
                as_of_utc=eff_as_of,
                fleet_id=fleet_id,
                policy=c.get("policy"),
                profile=c.get("profile"),
                declared_label=c.get("declared_label"),
            )
        else:
            raise ResidencyPlannerFailure("unsupported_surface", f"{cid}: unsupported surface {surface!r}")

        kg_obj = export_residency_kg_triples(plan)
        combined_triples.extend(kg_obj["triples"])

        case_entry: dict[str, Any] = {
            "case_id": cid,
            "surface": surface,
            "verdict": plan["verdict"],
            "reasons": plan["reasons"],
            "adaptation_mode": plan["adaptation_mode"],
            "adaptation_regressed": plan["adaptation_regressed"],
            "recommended_action": plan["recommended_action"],
            "active_hot_hit_rate": plan["active_hot_hit_rate"],
            "static_baseline_hot_hit_rate": plan["static_baseline_hot_hit_rate"],
            "hit_rate_delta": plan["hit_rate_delta"],
            "swaps_executed": plan["swaps_executed"],
            "total_accesses": plan["total_accesses"],
            "hot_hits": plan["hot_hits"],
            "hot_misses": plan["hot_misses"],
            "warm_hits": plan["warm_hits"],
            "cold_hits": plan["cold_hits"],
            "unresident_misses": plan["unresident_misses"],
            "unknown_item_misses": plan["unknown_item_misses"],
            "eviction_count": plan["eviction_count"],
            "evictions": plan["evictions"],
            "prefilled_hot_ids": plan["prefilled_hot_ids"],
            "profile_status": plan["profile_status"],
            "profile_stale": plan["profile_stale"],
            "profile_is_claim_not_truth": plan["profile_is_claim_not_truth"],
            "label_contradicts_shape": plan["label_contradicts_shape"],
            "contradictions": plan["contradictions"],
            "residents": plan["residents"],
            "plan_seal": plan["plan_seal"],
            "absence_claimable": False,
        }
        if mount_meta is not None:
            case_entry["knowledge_mount_meta"] = mount_meta
        case_results.append(case_entry)

    facet_data = {
        "schema": RESIDENCY_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "limitations": list(RESIDENCY_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="residency_plan",
        facets={
            "residency_plan": make_facet(
                "residency_plan",
                facet_data,
                coverage=CoverageDeclaration(scope="residency_plan", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("residency_plan", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_ctx_bundle(
        [env],
        case_id=case_id,
        notes="Measured working-set residency planner under hard tier budgets (Strata #1)",
    )
    kg_triples = {
        "schema": "ctx_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": RESIDENCY_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_residency_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_residency_manifest")
    try:
        return evaluate_residency_manifest(manifest, as_of_utc=as_of_utc)
    except ResidencyPlannerFailure as exc:
        raise TargetFailure("malformed", str(exc), operation="run_residency_manifest", path=str(mp)) from exc
