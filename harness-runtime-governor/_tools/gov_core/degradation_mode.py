"""Runtime-governor core seam for Strata #8 declared degradation mode & variance disclosure.

Wires three live offline governance surfaces:
1. ``gateway_decision`` — routing & mode metadata projection (never silently upgrades degraded runs).
2. ``capability_scorecard`` — promotion-gate projection (degraded/blocked runs cannot promote as full).
3. ``evidence_packet`` — claim-admissibility projection (undeclared/blocked/degraded cannot satisfy full claim).

De-scoped (unwired) surfaces: ``live_model_gateway_faster_mode``,
``live_kv_expert_residency_probe``, ``live_draft_acceptance_telemetry``.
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
if (_REPO_ROOT / "_compose" / "degradation_mode.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.degradation_mode import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DEGRADATION_LIMITATIONS,
    WIRED_SURFACES,
    DegradationModeFailure,
    evaluate_degradation_run,
    export_degradation_kg_triples,
    gate_promotion,
    project_to_capability_scorecard,
    project_to_evidence_packet,
    project_to_gateway_decision,
    strict_loads,
)

DEGRADATION_MODE_MANIFEST_SCHEMA = "gov_core.degradation_mode_manifest/1"
DEGRADATION_MODE_FACET_SCHEMA = "gov_core.degradation_mode/1"
DEGRADATION_MODE_PIPELINE_REPORT_SCHEMA = "gov_core.degradation_mode_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "capability_id",
        "receipt",
        "contract",
        "policy",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise DegradationModeFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_degradation_mode_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case degradation-mode manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise DegradationModeFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in degradation-mode manifest: {unknown_manifest}")
    if manifest.get("schema") != DEGRADATION_MODE_MANIFEST_SCHEMA:
        raise DegradationModeFailure("invalid_manifest_schema", f"schema must be {DEGRADATION_MODE_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise DegradationModeFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise DegradationModeFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise DegradationModeFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise DegradationModeFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_run_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise DegradationModeFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise DegradationModeFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise DegradationModeFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_run_ids:
            raise DegradationModeFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_run_ids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "gateway_decision"
        )
        if surface not in WIRED_SURFACES:
            raise DegradationModeFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        cap_id = (
            _require_strict_str(c["capability_id"], f"cases[{idx}].capability_id")
            if ("capability_id" in c and c["capability_id"] is not None)
            else None
        )

        verify_source = {
            "receipt": c.get("receipt"),
            "contract": c.get("contract"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "surface": surface,
            "fleet_id": fleet_id,
            "capability_id": cap_id,
        }
        report = evaluate_degradation_run(**verify_source)
        kg_obj = export_degradation_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "verdict": report["verdict"],
                "is_degraded": report["is_degraded"],
                "degradation_declared": report["degradation_declared"],
                "degradation_undeclared": report["degradation_undeclared"],
                "declaration_status": report["declaration_status"],
                "reduced_dimensions": report["reduced_dimensions"],
                "quality_cost": report["quality_cost"],
                "selector_claim": report["selector_claim"],
                "variance_status": report["variance_status"],
                "variance_disclosed": report["variance_disclosed"],
                "unrecorded_variance_kinds": report["unrecorded_variance_kinds"],
                "reproducibility_eligible": report["reproducibility_eligible"],
                "full_contract_satisfied": report["full_contract_satisfied"],
                "degradation_allowance_used": report["degradation_allowance_used"],
                "promotion_eligible": report["promotion_eligible"],
                "claim_blocked": report["claim_blocked"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "contradictions": report["contradictions"],
                "reasons": report["reasons"],
                "gateway_decision_projection": project_to_gateway_decision(report),
                "capability_scorecard_projection": project_to_capability_scorecard(report),
                "evidence_packet_projection": project_to_evidence_packet(report),
                "promotion_gate_full": gate_promotion(report, require_full_contract=True),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": DEGRADATION_MODE_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DEGRADATION_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="degradation_mode",
        facets={
            "degradation_mode": make_facet(
                "degradation_mode",
                facet_data,
                coverage=CoverageDeclaration(scope="degradation_mode", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("degradation_mode", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Declared degradation mode & variance disclosure evaluations across gateway_decision, capability_scorecard, and evidence_packet (Strata #8)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": DEGRADATION_MODE_PIPELINE_REPORT_SCHEMA,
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


def run_degradation_mode_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_degradation_mode_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_degradation_mode_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, DegradationModeFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_degradation_mode_manifest", path=str(mp)) from exc
