"""Runtime-governor core seam for Strata #4 regime-conditional defaults registry.

Wires two live offline default surfaces:
1. ``residency_adaptation`` — resolves ``residency.adaptation_mode``
   (conservative ``"off"``, aligned with ``_compose.residency_planner.DEFAULT_POLICY``)
   per declared regime with regression attachment.
2. ``injection_shield_ttl`` — resolves ``injection_shield.freshness_ttl_seconds``
   (conservative ``3600``, aligned with ``_compose.injection_shield.DEFAULT_FRESHNESS_TTL_SECONDS``)
   per declared regime with regression attachment.

De-scoped (unwired) surfaces: ``live_model_gateway_loop_count``,
``live_cuda_hip_runtime_probe``, ``live_kv_cache_defaults``.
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
if (_REPO_ROOT / "_compose" / "regime_defaults.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.regime_defaults import (  # noqa: E402
    DE_SCOPED_SURFACES,
    REGIME_DEFAULTS_LIMITATIONS,
    WIRED_SURFACES,
    RegimeDefaultsFailure,
    evaluate_regime_defaults,
    export_regime_defaults_kg_triples,
    project_to_injection_shield_ttl_default,
    project_to_residency_adaptation_default,
    strict_loads,
)

REGIME_DEFAULTS_MANIFEST_SCHEMA = "gov_core.regime_defaults_manifest/1"
REGIME_DEFAULTS_FACET_SCHEMA = "gov_core.regime_defaults/1"
REGIME_DEFAULTS_PIPELINE_REPORT_SCHEMA = "gov_core.regime_defaults_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "case_id",
        "surface",
        "capability_id",
        "entries",
        "target_default",
        "target_regime",
        "conservative_fallback",
        "flip_requests",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise RegimeDefaultsFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_regime_defaults_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case regime-defaults manifest across wired surfaces and emit source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise RegimeDefaultsFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in regime-defaults manifest: {unknown_manifest}")
    if manifest.get("schema") != REGIME_DEFAULTS_MANIFEST_SCHEMA:
        raise RegimeDefaultsFailure("invalid_manifest_schema", f"schema must be {REGIME_DEFAULTS_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise RegimeDefaultsFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise RegimeDefaultsFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise RegimeDefaultsFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise RegimeDefaultsFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise RegimeDefaultsFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "case_id" not in c:
            raise RegimeDefaultsFailure("invalid_case", f"cases[{idx}] missing case_id")
        cid = _require_strict_str(c["case_id"], f"cases[{idx}].case_id")
        if cid in seen_case_ids:
            raise RegimeDefaultsFailure("duplicate_case_id", f"Duplicate case_id in manifest: {cid!r}")
        seen_case_ids.add(cid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "residency_adaptation"
        )
        if surface not in WIRED_SURFACES:
            raise RegimeDefaultsFailure("unsupported_surface", f"{cid}: unsupported surface {surface!r}")

        cap_id = (
            _require_strict_str(c["capability_id"], f"cases[{idx}].capability_id")
            if ("capability_id" in c and c["capability_id"] is not None)
            else None
        )

        verify_source = {
            "case_id": cid,
            "surface": surface,
            "fleet_id": fleet_id,
            "capability_id": cap_id,
            "as_of_utc": eff_as_of,
            "entries": c.get("entries"),
            "target_default": c.get("target_default"),
            "target_regime": c.get("target_regime"),
            "conservative_fallback": c.get("conservative_fallback"),
            "flip_requests": c.get("flip_requests"),
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_regime_defaults(**verify_source)
        kg_obj = export_regime_defaults_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "surface": surface,
                "verdict": report["verdict"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "entry_count": report["entry_count"],
                "measured_entry_count": report["measured_entry_count"],
                "unmeasured_entry_count": report["unmeasured_entry_count"],
                "harmful_entry_count": report["harmful_entry_count"],
                "stale_entry_count": report["stale_entry_count"],
                "total_losing_cells": report["total_losing_cells"],
                "resolution": report["resolution"],
                "flip_results": report["flip_results"],
                "residency_adaptation_projection": project_to_residency_adaptation_default(report),
                "injection_shield_ttl_projection": project_to_injection_shield_ttl_default(report),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": REGIME_DEFAULTS_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(REGIME_DEFAULTS_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="regime_defaults",
        facets={
            "regime_defaults": make_facet(
                "regime_defaults",
                facet_data,
                coverage=CoverageDeclaration(scope="regime_defaults", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("regime_defaults", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Regime-conditional defaults registry evaluations across residency_adaptation and injection_shield_ttl (Strata #4)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": REGIME_DEFAULTS_PIPELINE_REPORT_SCHEMA,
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


def run_regime_defaults_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_regime_defaults_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_regime_defaults_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, RegimeDefaultsFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_regime_defaults_manifest", path=str(mp)) from exc
