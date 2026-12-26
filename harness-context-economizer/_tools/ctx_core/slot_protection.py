"""Context-economizer core seam for Strata #3 side-request slot protection + shared-prefix batching.

Wires two live offline surfaces:
1. ``context_economizer`` — protected ``main`` (slot 0 analogue) and isolated
   ``side`` context slots with Strata #1 main-tier eviction policy and
   context-economizer budget/shared-prefix projections.
2. ``patchbay_session_graph`` — ingests inert ``gov_core.patchbay_graph/1``
   session graphs into typed slot-protection requests (mapping parallel
   delegated steps to shared-prefix batches and approvals to side slots) and
   emits Patchbay session-graph slot annotations.

De-scoped (unwired) surfaces: ``live_model_gateway``,
``live_kv_cache_allocator``, ``live_streaming_scheduler``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .ctx_bundle import pack_ctx_bundle
from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_bytes

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "slot_protection.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.slot_protection import (  # noqa: E402
    DE_SCOPED_SURFACES,
    SLOT_PROTECTION_LIMITATIONS,
    WIRED_SURFACES,
    SlotProtectionFailure,
    build_requests_from_patchbay_graph,
    evaluate_slot_protection,
    export_slot_protection_kg_triples,
    project_to_context_economizer_budget,
    project_to_patchbay_session_annotations,
    strict_loads,
)

SLOT_PROTECTION_MANIFEST_SCHEMA = "ctx_core.slot_protection_manifest/1"
SLOT_PROTECTION_FACET_SCHEMA = "ctx_core.slot_protection/1"
SLOT_PROTECTION_PIPELINE_REPORT_SCHEMA = "ctx_core.slot_protection_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "case_id",
        "surface",
        "capability_id",
        "slots",
        "initial_residents",
        "requests",
        "patchbay_graph",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SlotProtectionFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_slot_protection_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case slot-protection manifest across both wired surfaces and emit source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise SlotProtectionFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SlotProtectionFailure("unknown_key", f"Unknown key(s) in slot-protection manifest: {unknown_manifest}")
    if manifest.get("schema") != SLOT_PROTECTION_MANIFEST_SCHEMA:
        raise SlotProtectionFailure("invalid_manifest_schema", f"schema must be {SLOT_PROTECTION_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise SlotProtectionFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SlotProtectionFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise SlotProtectionFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-ctx-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise SlotProtectionFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise SlotProtectionFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SlotProtectionFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "case_id" not in c:
            raise SlotProtectionFailure("invalid_case", f"cases[{idx}] missing case_id")
        cid = _require_strict_str(c["case_id"], f"cases[{idx}].case_id")
        if cid in seen_case_ids:
            raise SlotProtectionFailure("duplicate_case_id", f"Duplicate case_id in manifest: {cid!r}")
        seen_case_ids.add(cid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "context_economizer"
        )
        if surface not in WIRED_SURFACES:
            raise SlotProtectionFailure("unsupported_surface", f"{cid}: unsupported surface {surface!r}")

        cap_id = (
            _require_strict_str(c["capability_id"], f"cases[{idx}].capability_id")
            if ("capability_id" in c and c["capability_id"] is not None)
            else None
        )

        if surface == "patchbay_session_graph" and "patchbay_graph" in c and c["patchbay_graph"] is not None:
            if "requests" in c and c["requests"] is not None:
                raise SlotProtectionFailure(
                    "ambiguous_case_inputs",
                    f"{cid}: specify either 'patchbay_graph' or 'requests', not both",
                )
            reqs = build_requests_from_patchbay_graph(
                c["patchbay_graph"],
                as_of_utc=eff_as_of,
                surface=surface,
                fleet_id=fleet_id,
            )
        else:
            reqs = c.get("requests")

        verify_source = {
            "case_id": cid,
            "surface": surface,
            "fleet_id": fleet_id,
            "capability_id": cap_id,
            "as_of_utc": eff_as_of,
            "slots": c.get("slots"),
            "initial_residents": c.get("initial_residents"),
            "requests": reqs,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_slot_protection(**verify_source)
        kg_obj = export_slot_protection_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "surface": surface,
                "verdict": report["verdict"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "main_protected": report["main_protected"],
                "main_evictions_by_side": report["main_evictions_by_side"],
                "primary_main_slot_id": report["primary_main_slot_id"],
                "total_requests": report["total_requests"],
                "total_hits": report["total_hits"],
                "total_misses": report["total_misses"],
                "main_hits": report["main_hits"],
                "main_misses": report["main_misses"],
                "side_hits": report["side_hits"],
                "side_misses": report["side_misses"],
                "unresident_misses": report["unresident_misses"],
                "admit_rejected_count": report["admit_rejected_count"],
                "reclassified_count": report["reclassified_count"],
                "main_protection_denied_count": report["main_protection_denied_count"],
                "oversize_side_reclassified_count": report["oversize_side_reclassified_count"],
                "miss_status": report["miss_status"],
                "eviction_count": report["eviction_count"],
                "main_eviction_count": report["main_eviction_count"],
                "side_eviction_count": report["side_eviction_count"],
                "evictions": report["evictions"],
                "shared_prefix_batch_count": report["shared_prefix_batch_count"],
                "shared_prefix_batches": report["shared_prefix_batches"],
                "total_shared_prefix_saved_tokens": report["total_shared_prefix_saved_tokens"],
                "slots": report["slots"],
                "context_economizer_budget": project_to_context_economizer_budget(report),
                "patchbay_annotations": project_to_patchbay_session_annotations(report),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": SLOT_PROTECTION_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SLOT_PROTECTION_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="slot_protection",
        facets={
            "slot_protection": make_facet(
                "slot_protection",
                facet_data,
                coverage=CoverageDeclaration(scope="slot_protection", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("slot_protection", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_ctx_bundle(
        [env],
        case_id=case_id,
        notes="Side-request slot protection and shared-prefix batching across context_economizer and patchbay_session_graph (Strata #3)",
    )
    kg_triples = {
        "schema": "ctx_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": SLOT_PROTECTION_PIPELINE_REPORT_SCHEMA,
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


def run_slot_protection_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_slot_protection_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_slot_protection_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, SlotProtectionFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_slot_protection_manifest", path=str(mp)) from exc
